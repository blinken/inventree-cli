"""Every request a test makes through FakeClient, read or write, is held to
InvenTree's published schema (api_570.json). The server ignores a query
filter or a field it does not know, so a misspelt one would otherwise pass.

And no command that writes may have read with list(), which is for display:
it stops at --limit with a warning, and a check would decide on part of what
the server holds. A canned answer is short, so that would otherwise pass."""

import json
import re
from pathlib import Path

import pytest

from inventree_cli import __main__ as main_module
from inventree_cli.testing import FakeClient

CONTRACT = json.loads(Path(__file__).with_name("api_570.json").read_text())
PATHS = {key.split(" ")[1] for key in CONTRACT}


def published(url: str) -> str:
    """The path as the schema writes it. A record is named by its pk, and
    a setting by its key, which the schema does not list."""
    path = re.sub(r"(?<=/)[0-9]+(?=/)", "{}", url.split("?", maxsplit=1)[0])
    return re.sub(r"^(settings/global/)\w+(?=/$)", r"\1{}", path)


def operation(method: str, url: str):
    key = f"{method} {published(url)}"
    assert key in CONTRACT, f"the server has no {key}"
    return key, CONTRACT[key]


def check_path(url: str):
    """OPTIONS is not in the schema, so only the path can be held to it."""
    assert published(url) in PATHS, f"the server has no {published(url)}"


def check_query(url: str, params: dict):
    key, known = operation("GET", url)
    query = url.partition("?")[2]
    names = set(params) | {p.split("=")[0] for p in query.split("&") if p}
    # pagination and detail switches are accepted beyond what is published
    # tags=true is published only for parts, but every serializer with a
    # tags field honours it (read from 1.7.7 source 2026-12-22)
    unknown = {n for n in names - set(known) - {"limit", "offset", "ordering", "search", "tags"}
               if not n.endswith("_detail")}
    assert not unknown, f"{key} has no filter {sorted(unknown)}"


def check_body(method: str, url: str, payload: dict, fields: dict | None = None):
    if fields is None:
        key, fields = operation(method, url)
    else:
        key = url
    unknown = set(payload) - set(fields)
    assert not unknown, f"{key} takes no {sorted(unknown)}"
    for name, value in payload.items():
        if fields[name] and isinstance(value, list):
            for entry in value:
                check_body(method, f"{key} {name}[]", entry, fields[name])


def check_write(method: str, url: str, payload: dict, record_url=None):
    """A test client that answers a write itself calls this, so that what
    it is sent is held to the schema all the same."""
    check_body(method, url, payload)
    for u in record_url if isinstance(record_url, list) else [record_url] if record_url else []:
        check_query(u, {})


@pytest.fixture(autouse=True)
def no_installed_policy(monkeypatch):
    """main() takes up a site policy installed beside it, which must not
    decide a test here."""
    monkeypatch.setattr(main_module, "entry_points", lambda group: [])


@pytest.fixture(autouse=True)
def no_settings_of_the_shell(monkeypatch):
    """main() reads its settings from the environment, and those of whoever
    runs the tests must not decide one here."""
    for name in ("INVENTREE_API_TIMEOUT", "INVENTREE_CLI_WAIT", "INVENTREE_CLI_MAX_WRITES"):
        monkeypatch.delenv(name, raising=False)


def of_this_command(client) -> list[str]:
    """What the command that a client is running has read with list(). Each
    command has parsed arguments of its own."""
    held = vars(client).setdefault("read_for_display", {})
    if not held or held["by"] is not client.args:
        held.update(by=client.args, urls=[], whole=0)
    return held["urls"]


@pytest.fixture(autouse=True)
def hold_to_the_schema(monkeypatch):
    real_list, real_get, real_write = FakeClient.list, FakeClient.get, FakeClient.write
    real_scan, real_get_or_none = FakeClient.scan, FakeClient.get_or_none
    real_options = FakeClient.options
    real_list_all, real_exists = FakeClient.list_all, FakeClient.exists
    real_count = FakeClient.count

    def scan(self, barcode):
        check_body("POST", "barcode/", {"barcode": barcode})
        return real_scan(self, barcode)

    def list_(self, url, /, limit=200, **params):
        check_query(url, params)
        for_display = of_this_command(self)
        if not self.read_for_display["whole"]:
            for_display.append(url)
        return real_list(self, url, limit=limit, **params)

    def not_for_display(self, read, *given, **params):
        """list_all() and exists() read through list() here."""
        of_this_command(self)
        self.read_for_display["whole"] += 1
        try:
            return read(self, *given, **params)
        finally:
            self.read_for_display["whole"] -= 1

    def list_all(self, url, /, *limit, **params):
        check_query(url, params)
        return not_for_display(self, real_list_all, url, *limit, **params)

    def exists(self, url, /, **params):
        check_query(url, params)
        return not_for_display(self, real_exists, url, **params)

    def count(self, url, /, **params):
        check_query(url, params)
        return real_count(self, url, **params)

    def get(self, url, /, **params):
        check_query(url, params)
        return real_get(self, url, **params)

    def get_or_none(self, url):
        check_query(url, {})
        return real_get_or_none(self, url)

    def options(self, url):
        check_path(url)
        return real_options(self, url)

    def write(self, method, url, payload, **kw):
        check_write(method, url, payload, kw.get("record_url"))
        # these only run with --apply; run them here so that they cannot rot
        for hook in ("created", "done"):
            if kw.get(hook):
                kw[hook]()
        assert of_this_command(self) == [], "a write is decided on list_all(), not on list()"
        return real_write(self, method, url, payload, **kw)

    monkeypatch.setattr(FakeClient, "list", list_)
    monkeypatch.setattr(FakeClient, "list_all", list_all)
    monkeypatch.setattr(FakeClient, "exists", exists)
    monkeypatch.setattr(FakeClient, "count", count)
    monkeypatch.setattr(FakeClient, "get", get)
    monkeypatch.setattr(FakeClient, "write", write)
    monkeypatch.setattr(FakeClient, "scan", scan)
    monkeypatch.setattr(FakeClient, "get_or_none", get_or_none)
    monkeypatch.setattr(FakeClient, "options", options)
