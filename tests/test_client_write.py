"""The single write path (api.Client.write): a dry run sends nothing, only
POST and PATCH are possible, and an applied write is logged with the
record before and after."""

import argparse
import pathlib
from unittest import mock

import pytest
import requests

from inventree_cli import ApiError, CliError, api
from inventree_cli.api import Client
from inventree_cli.config import Config
from inventree_cli.policy import Policy

PACKAGE = pathlib.Path(api.__file__).parent


def client(apply, policy=None):
    c = Client.__new__(Client)  # no connection to the server
    c.config = Config(server="https://inventree.example", token="t",
                      log=pathlib.Path("unused.log"))
    c.policy = policy or Policy()
    c.apply = apply
    c.argv = ["so", "shipment-ship", "SO-0046"]
    c.args = argparse.Namespace(noun="so", verb="shipment-ship")
    c.api = mock.Mock()
    return c


def test_dry_run_sends_nothing_and_reads_nothing(capsys):
    c = client(False)
    result = c.write("POST", "order/so/shipment/28/ship/", {"shipment_date": "2026-12-12"},
                     target="SO SO-0046 shipment 1: send", record_url="order/so/shipment/28/")
    assert result is None
    assert c.api.mock_calls == []
    out = capsys.readouterr().out
    assert "target:  SO SO-0046 shipment 1: send" in out
    assert "request: POST order/so/shipment/28/ship/" in out
    assert '"shipment_date": "2026-12-12"' in out
    assert out.rstrip().endswith("dry run; re-run with --apply to send")


@pytest.mark.parametrize("method", ["DELETE", "PUT", "GET", "delete", "HEAD"])
def test_only_post_and_patch_are_possible(method):
    for apply in (False, True):
        c = client(apply)
        with pytest.raises(ApiError) as e:
            c.write(method, "order/so/shipment/28/", {}, target="x")
        assert str(e.value) == f"method {method.upper()} is not permitted by this tool"
        assert c.api.mock_calls == []


def test_applied_write_is_sent_once_and_logged(monkeypatch, capsys):
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.get.side_effect = [{"pk": 28, "checked_by": None}, {"pk": 28, "checked_by": 2}]
    c.api.request.return_value.json.return_value = {"pk": 28}
    result = c.write("PATCH", "order/so/shipment/28/", {"checked_by": 2},
                     target="SO SO-0046 shipment 1: checked", record_url="order/so/shipment/28/")
    assert result == {"pk": 28}
    c.api.request.assert_called_once_with(
        "order/so/shipment/28/", json={"checked_by": 2}, files={}, method="PATCH",
        params={"format": "json"})
    assert len(logged) == 1
    entry = logged[0]
    assert entry["method"] == "PATCH"
    assert entry["url"] == "order/so/shipment/28/"
    assert entry["payload"] == {"checked_by": 2}
    assert entry["before"] == {"pk": 28, "checked_by": None}
    assert entry["after"] == {"pk": 28, "checked_by": 2}
    assert entry["argv"] == ["so", "shipment-ship", "SO-0046"]
    assert entry["event"] == "so.shipment-ship"
    assert "applied: pk 28" in capsys.readouterr().out


def test_a_server_refusal_is_logged_and_raised(monkeypatch):
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.get.return_value = {"pk": 28}
    c.api.request.side_effect = RuntimeError("boom")
    with pytest.raises(ApiError) as e:
        c.write("POST", "order/so/shipment/28/ship/", {"shipment_date": "2026-12-12"},
                target="x", record_url="order/so/shipment/28/")
    assert str(e.value) == "POST order/so/shipment/28/ship/: boom"
    assert len(logged) == 1 and logged[0]["error"] == "boom"
    assert c.api.request.call_count == 1


class Recorder(Policy):
    def __init__(self, refuse=None):
        self.seen = []
        self.refuse = refuse

    def check(self, event, **given):
        self.seen.append((event, given))
        if self.refuse:
            raise CliError(self.refuse)


def test_the_policy_sees_every_write_with_what_the_verb_resolved():
    policy = Recorder()
    c = client(False, policy)
    shipment = {"pk": 28}
    c.write("POST", "order/so/shipment/28/ship/", {"shipment_date": "2026-12-12"},
            target="x", context={"shipment": shipment})
    assert policy.seen == [("so.shipment-ship", {
        "client": c, "args": c.args, "method": "POST",
        "url": "order/so/shipment/28/ship/",
        "payload": {"shipment_date": "2026-12-12"}, "shipment": shipment})]


@pytest.mark.parametrize("apply", [False, True])
def test_a_write_the_policy_refuses_prints_and_sends_nothing(apply, capsys):
    c = client(apply, Recorder(refuse="not on a Friday"))
    with pytest.raises(CliError) as e:
        c.write("POST", "order/so/shipment/28/ship/", {}, target="x",
                record_url="order/so/shipment/28/")
    assert str(e.value) == "not on a Friday"
    assert c.api.mock_calls == []
    assert capsys.readouterr().out == ""


def test_no_module_deletes():
    """No verb can delete: the only mention of DELETE is the refusal."""
    for path in PACKAGE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for needle in ('"DELETE"', "'DELETE'", ".delete(", 'method="DELETE"'):
            assert needle not in text, f"{path.name} contains {needle}"


class FakeLibrary:
    """Stands in for inventree.api.InvenTreeAPI."""

    made = []

    def __init__(self, host, token=None, connect=True):
        self.args = (host, token, connect)
        self.connected = False
        self.calls = []
        FakeLibrary.made.append(self)

    def get(self, url, **kw):
        self.calls.append((url, self.connected))
        return FakeLibrary.answer


def test_connecting_asks_once_with_the_token(monkeypatch):
    monkeypatch.setattr(api, "InvenTreeAPI", FakeLibrary)
    FakeLibrary.answer = {"server": "InvenTree", "apiVersion": 511}
    lib = api.connect(Config(server="https://inventree.example", token="t", log=None))
    assert lib.args == ("https://inventree.example", "t", False)
    # connected before the request, so the library does not run its
    # anonymous connection test first
    assert lib.calls == [("", True)]
    assert (lib.api_version, lib.server_details["server"]) == (511, "InvenTree")


def test_connecting_to_something_else_is_refused(monkeypatch):
    monkeypatch.setattr(api, "InvenTreeAPI", FakeLibrary)
    FakeLibrary.answer = {"server": "Wiki"}
    with pytest.raises(ApiError) as e:
        api.connect(Config(server="https://inventree.example", token="t", log=None))
    assert str(e.value) == "cannot connect to https://inventree.example: not an InvenTree server"


def applied(monkeypatch, response):
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.request.return_value.json.return_value = response
    return c, logged


def test_an_action_without_a_pk_reports_the_records_it_changed(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {"items": [863]})
    c.api.get.side_effect = [{"pk": 863, "quantity": 5}, {"pk": 863, "quantity": 3}]
    c.write("POST", "stock/transfer/", {}, target="x", record_url="stock/863/")
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 863"
    assert logged[0]["result_pks"] == [863]


def test_several_records_are_each_logged_before_and_after(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    c.api.get.side_effect = [{"pk": 1, "n": 0}, {"pk": 2, "n": 0},
                             {"pk": 1, "n": 1}, {"pk": 2, "n": 1}]
    c.write("POST", "stock/transfer/", {}, target="x", record_url=["stock/1/", "stock/2/"])
    assert logged[0]["before"] == [{"pk": 1, "n": 0}, {"pk": 2, "n": 0}]
    assert logged[0]["after"] == [{"pk": 1, "n": 1}, {"pk": 2, "n": 1}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 1, 2"


def test_records_the_server_creates_are_found_and_logged(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    c.api.get.return_value = {"pk": 5}
    answers = [[{"pk": 5}], [{"pk": 5}, {"pk": 9}]]
    c.write("POST", "stock/transfer/", {}, target="x", record_url="stock/5/",
            created=lambda: answers.pop(0))
    assert logged[0]["created"] == [{"pk": 9}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 5; new pk 9"


def test_a_success_with_no_body_is_not_logged_as_a_failure(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    c.api.request.return_value.json.side_effect = ValueError("no body")
    assert c.write("POST", "order/po/1/hold/", {}, target="x") == {}
    assert "error" not in logged[0]
    assert capsys.readouterr().out.splitlines()[-1] == "applied"


def test_a_deleted_record_is_logged_as_deleted_with_what_it_held(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    gone = requests.exceptions.HTTPError({"status_code": 404, "body": "not found"})
    c.api.get.side_effect = [{"pk": 5, "quantity": 1}, gone]
    c.write("POST", "stock/remove/", {}, target="x", record_url="stock/5/",
            snapshot={"history": [{"pk": 77}]})
    assert logged[0]["after"] == {"deleted": True}
    assert logged[0]["snapshot"] == {"history": [{"pk": 77}]}


@pytest.mark.parametrize("url", ["order/po/1/cancel/", "stock/merge/",
                                 "build/1/delete-outputs/", "barcode/unlink/"])
def test_destructive_endpoints_are_refused(url):
    for apply in (False, True):
        c = client(apply)
        with pytest.raises(ApiError) as e:
            c.write("POST", url, {}, target="x")
        assert str(e.value) == f"POST {url} is not permitted by this tool"
        assert c.api.mock_calls == []
