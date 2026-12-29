"""Round trips against a throwaway InvenTree, checking the server behaviour
the guards rely on. The offline suite skips them, and they have not yet
been run against a server.

Start an empty InvenTree on this machine, make a token for an admin user,
then:

    INVENTREE_CLI_LIVE_URL=http://localhost:8000 \\
    INVENTREE_CLI_LIVE_TOKEN=inv-... .venv/bin/pytest -q tests/live

Nothing they create is removed. They refuse a host that is not this
machine, and a server holding a part they did not make, since a forwarded
port can lead anywhere.
"""

import json
import os
import uuid
from urllib.parse import urlsplit

import pytest
import requests

from inventree_cli.__main__ import main
from inventree_cli.config import Config

URL = os.environ.get("INVENTREE_CLI_LIVE_URL")
TOKEN = os.environ.get("INVENTREE_CLI_LIVE_TOKEN")
PREFIX = "LIVETEST-"

pytestmark = pytest.mark.skipif(not (URL and TOKEN), reason="no throwaway server named")


class Server:
    """Direct access, to set records up and to see what a command did."""

    def __init__(self, url: str, token: str):
        host = urlsplit(url).hostname
        if host not in ("localhost", "127.0.0.1", "::1"):
            raise RuntimeError(f"{host} is not this machine; these tests write to the server")
        self.api = f"{url.rstrip('/')}/api/"
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Token {token}"

    def send(self, method: str, path: str, payload: dict | None = None, **params):
        r = self.session.request(method, self.api + path, json=payload, params=params,
                                 timeout=30)
        assert r.ok, f"{method} {path}: {r.status_code} {r.text[:500]}"
        return r.json()

    def get(self, path: str, **params):
        return self.send("GET", path, **params)

    def exists(self, path: str) -> bool:
        return self.session.get(self.api + path, timeout=30).status_code != 404


@pytest.fixture(scope="module")
def server():
    s = Server(URL, TOKEN)
    parts = s.get("part/", limit=1000)
    if (parts["count"] > len(parts["results"])
            or any(not p["name"].startswith(PREFIX) for p in parts["results"])):
        pytest.fail("the server holds parts these tests did not make")
    return s


@pytest.fixture
def cli(tmp_path, capsys):
    config = Config(server=URL, token=TOKEN, log=tmp_path / "writes.jsonl")

    def run(*argv, code=0):
        got = main([str(x) for x in argv], config=config)
        out, err = capsys.readouterr()
        assert got == code, f"exit {got}: {out}{err}"
        return out + err

    run.log = lambda: [json.loads(line) for line in config.log.read_text().splitlines()]
    return run


@pytest.fixture
def made(server):
    name = PREFIX + uuid.uuid4().hex[:8]

    def part(suffix="", **flags):
        return server.send("POST", "part/", {"name": name + suffix, "description": "live test",
                                             "component": True, "purchaseable": True, **flags})

    class Made:
        a = server.send("POST", "stock/location/", {"name": f"{name}-A"})
        b = server.send("POST", "stock/location/", {"name": f"{name}-B"})

    Made.name = name
    Made.part = part()
    Made.tracked = part("-T", trackable=True)

    def item(quantity, part=None, **fields):
        return server.send("POST", "stock/", {
            "part": (part or Made.part)["pk"], "quantity": quantity, "location": Made.a["pk"],
            "delete_on_deplete": True, **fields})[0]

    Made.item = staticmethod(item)
    return Made


def test_emptying_an_item_is_refused_until_it_is_kept(server, cli, made):
    pk = made.item(2)["pk"]
    remove = ("stock", "remove", f"pk:{pk}", "--quantity", 2, "--notes", "live", "--apply")
    assert "delete_on_deplete" in cli(*remove, code=1)
    assert server.get(f"stock/{pk}/")["quantity"] == 2
    cli("stock", "set", f"pk:{pk}", "--keep-when-empty", "--apply")
    cli(*remove)
    assert server.get(f"stock/{pk}/")["quantity"] == 0


def test_allow_delete_deletes_and_keeps_a_copy_in_the_log(server, cli, made):
    pk = made.item(1)["pk"]
    cli("stock", "remove", f"pk:{pk}", "--quantity", 1, "--notes", "live", "--allow-delete",
        "--apply")
    assert not server.exists(f"stock/{pk}/")
    entry = cli.log()[-1]
    assert entry["after"] == {"deleted": True}
    assert entry["snapshot"]["history"]


def test_the_server_ignores_remove_on_a_serialised_item(server, made):
    pk = made.item(1, part=made.tracked, serial_numbers=str(uuid.uuid4().int % 10**9))["pk"]
    server.send("POST", "stock/remove/", {"items": [{"pk": pk, "quantity": 1}]})
    assert server.get(f"stock/{pk}/")["quantity"] == 1


def test_a_barcode_is_not_replaced(cli, made):
    part, first = f"pk:{made.part['pk']}", f"{made.name}-code-1"
    cli("barcode", "link", "part", part, first, "--apply")
    assert "already has a custom barcode" in cli(
        "barcode", "link", "part", part, f"{made.name}-code-2", "--apply", code=1)
    assert "already answers" in cli("barcode", "link", "part", part, first, "--apply")
    assert f"(pk {made.part['pk']})" in cli("barcode", "scan", first)
    assert "no record" in cli("barcode", "scan", f"{made.name}-none", code=1)


def test_adding_a_tag_keeps_the_others(server, cli, made):
    pk = made.part["pk"]
    cli("tag", "add", "part", f"pk:{pk}", "first", "--apply")
    cli("tag", "add", "part", f"pk:{pk}", "second", "--apply")
    assert sorted(server.get(f"part/{pk}/", tags="true")["tags"]) == ["first", "second"]


def test_a_field_named_with_clear_is_stored_empty(server, cli, made):
    pk, part = made.item(1, expiry_date="2030-01-01", packaging="reel",
                         link="https://acme.example/reel")["pk"], made.part["pk"]
    cli("stock", "set", f"pk:{pk}", "--clear", "expiry", "--clear", "packaging", "--clear",
        "link", "--apply")
    item = server.get(f"stock/{pk}/")
    assert (item["expiry_date"], item["packaging"], item["link"]) == (None, "", "")
    cli("part", "set", f"pk:{part}", "--default-location", f"pk:{made.a['pk']}", "--apply")
    cli("part", "set", f"pk:{part}", "--clear", "default-location", "--apply")
    assert server.get(f"part/{part}/")["default_location"] is None


def test_unchanged_notes_are_not_sent(cli, made):
    cli("part", "set-notes", made.name, "--notes", "live", "--apply")
    assert "no change" in cli("part", "set-notes", made.name, "--notes", "live", "--apply")


def test_a_split_logs_the_new_item(cli, made):
    pk = made.item(3)["pk"]
    cli("stock", "split", f"pk:{pk}", "--quantity", 1, "--apply")
    created = cli.log()[-1]["created"]
    assert [item["quantity"] for item in created] == [1]


def test_goods_receipt(server, cli, made):
    name = f"{made.name} Ltd"
    cli("company", "create", "--name", name, "--apply")
    cli("company", "part-add", name, "--part", f"pk:{made.part['pk']}", "--sku", made.name,
        "--apply")
    cli("po", "create", "--supplier", name, "--apply")
    supplier = server.get("company/", search=name, limit=10)["results"][0]["pk"]
    po = server.get("order/po/", supplier=supplier, limit=10)["results"][0]
    ref = po["reference"]
    cli("po", "add-line", ref, "--supplier-part", made.name, "--quantity", 2, "--price", 1,
        "--apply")
    cli("po", "issue", ref, "--apply")
    line = server.get("order/po-line/", order=po["pk"], limit=10)["results"][0]["pk"]
    receipt = cli("po", "receive", ref, "--line", f"pk:{line}", "--quantity", 2, "--location",
                  f"pk:{made.a['pk']}", "--apply")
    # The receipt fills the only line, and the server then completes the
    # order itself unless its setting says otherwise; `po complete` would be
    # refused on an order that is Complete already.
    auto = server.get("settings/global/PURCHASEORDER_AUTO_COMPLETE/")["value"]
    if str(auto).lower() == "false":
        cli("po", "complete", ref, "--apply")
    else:
        assert "so the server completes the order" in receipt
        assert f"{ref} is now Complete" in receipt
        assert "is already Complete, completed" in cli("po", "complete", ref, "--apply", code=1)
    assert server.get(f"order/po/{po['pk']}/")["status"] == 30


def test_a_transfer_order_moves_what_was_allocated(server, cli, made):
    server.send("PATCH", "settings/global/TRANSFERORDER_ENABLED/", {"value": True})
    stock = made.item(3)["pk"]
    cli("to", "create", "--from", f"pk:{made.a['pk']}", "--to", f"pk:{made.b['pk']}",
        "--description", made.name, "--apply")
    order = server.get("order/transfer-order/", search=made.name, limit=10)["results"][0]
    ref = order["reference"]
    cli("to", "add-line", ref, "--part", f"pk:{made.part['pk']}", "--quantity", 1, "--apply")
    cli("to", "issue", ref, "--apply")
    cli("to", "allocate", ref, "--line", made.name, "--stock", f"pk:{stock}",
        "--quantity", 1, "--apply")
    cli("to", "complete", ref, "--apply")
    moved = server.get("stock/", location=made.b["pk"], limit=10)["results"]
    assert [item["quantity"] for item in moved] == [1]
    assert server.get(f"stock/{stock}/")["quantity"] == 2


def test_notes_given_to_new_stock_are_stored(cli, made):
    cli("stock", "create", "--part", f"pk:{made.part['pk']}", "--quantity", 1,
        "--location", f"pk:{made.a['pk']}", "--notes", "kept with it", "--apply")
    pk = cli.log()[-1]["response"]["model_id"]
    assert "kept with it" in cli("stock", "show", f"pk:{pk}")
