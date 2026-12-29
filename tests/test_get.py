"""The generic read, and stock states an instance has defined."""

import json

import pytest
from support import refusal, sent

from inventree_cli import cmd_get
from inventree_cli import validate as v
from inventree_cli.__main__ import build_parser
from inventree_cli.testing import FakeClient, refused, run

from test_client_write import client

COVERS = ("part/, stock/, order/, build/, company/, bom/, parameter/, pricing/, note/, "
          "project-code/, generic/status/, units/, attachment/, tag/, audit/, data-output/, "
          "label/template/, report/template/")


def test_get_prints_the_answer_and_limits_a_list(capsys):
    c = FakeClient(**{"part/category/tree/": lambda **params: params})
    run(c, "get", "part/category/tree", "--param", "search=box")
    assert json.loads(capsys.readouterr().out) == {"search": "box", "limit": 200}


def test_get_says_when_a_list_is_cut_short(capsys):
    run(FakeClient(**{"part/": {"count": 3, "results": [{"pk": 1}]}}), "get", "part/",
        "--limit", "1")
    assert capsys.readouterr().err == \
        "warning: 3 results, showing 1 (raise --limit, or --param offset=N)\n"


@pytest.mark.parametrize("path", [
    "part/../user/", "part/%2e%2e/user/", "/part/", "part//1", "part/?x=1",
    "https://inventree.example/api/part/", "part\\..\\user",
])
def test_get_takes_only_a_plain_path(path):
    assert refusal("get", path) == \
        f"{path!r} is not a path under api/; give filters with --param"


@pytest.mark.parametrize("path, shown", [
    ("user/", "user/"), ("settings/global", "settings/global/"), ("partial", "partial/"),
    ("generic", "generic/"), ("plugins/", "plugins/"), ("label/print", "label/print/"),
    ("user/token", "user/token/"), ("auth/", "auth/"),
])
def test_get_reads_records_only(path, shown):
    assert refusal("get", path) == f"{shown} is not readable by this command; it covers {COVERS}"


@pytest.mark.parametrize("param, message", [
    ("export=true", "--param export is not allowed"),
    ("export_plugin=x", "--param export_plugin is not allowed"),
    ("format=api", "--param format is not allowed"),
    ("active", "--param takes NAME=VALUE, got 'active'"),
])
def test_get_refuses_a_parameter(param, message):
    assert refusal("get", "part/", "--param", param) == message


def test_a_filter_may_be_named_as_the_clients_own_arguments_are():
    """The server ignores a filter it does not know, and a real client is
    used here since conftest holds FakeClient to the published filters."""
    c = client(False)
    c.api.get.return_value = {"count": 0, "results": []}
    cmd_get.run(c, build_parser().parse_args(
        ["get", "part/", "--param", "url=x", "--param", "self=y"]))
    c.api.get.assert_called_once_with("part/", params={"url": "x", "self": "y", "limit": 200})


STATES = {"StockStatus": {"values": {
    "OK": {"key": 10, "name": "OK", "custom": False},
    "Awaiting_test": {"key": 11, "logical_key": 10, "name": "Awaiting_test", "custom": True}}}}


@pytest.fixture
def standard_states(monkeypatch):
    """Names read from a server are kept, so each test starts from a copy."""
    monkeypatch.setattr(v.common, "STOCK_STATUS", dict(v.common.STOCK_STATUS))
    monkeypatch.setattr(v.common, "STOCK_STATUS_TEXT", dict(v.common.STOCK_STATUS_TEXT))
    monkeypatch.setattr(v, "STOCK_STATUS", v.common.STOCK_STATUS)
    monkeypatch.setattr(v, "STOCK_STATUS_TEXT", v.common.STOCK_STATUS_TEXT)


ITEM = {"pk": 405, "serial": "Q395", "status": 10, "status_text": "OK",
        "part_detail": {"name": "WIDGET-A"}}


def test_a_state_of_the_instance_is_read_from_the_server(standard_states):
    data = {"stock/405/": ITEM, "generic/status/": STATES}
    assert sent("stock", "status", "pk:405", "--status", "awaiting_test", data=data) == (
        "stock.status", "POST", "stock/change_status/", {"items": [405], "status": 11, "note": ""})


def test_leaving_an_instance_state_for_the_one_it_stands_for_is_a_change(standard_states):
    data = {"stock/405/": {**ITEM, "status_custom_key": 11}}
    assert sent("stock", "status", "pk:405", "--status", "ok", data=data)[3] == {
        "items": [405], "status": 10, "note": ""}


def test_an_unknown_state_is_still_refused(standard_states):
    assert refusal("stock", "status", "pk:405", "--status", "lost-ish",
                   data={"stock/405/": ITEM, "generic/status/": STATES}).startswith(
        "unknown stock status 'lost-ish'; one of ok, attention, damaged")


def test_get_reads_notes(capsys):
    rows = [{"pk": 127, "content": "<p>x</p>"}]
    run(FakeClient(**{"note/": lambda **params: {**params, "results": rows}}),
        "get", "note", "--param", "model_type=stock.stockitem", "--param", "model_id=405")
    assert json.loads(capsys.readouterr().out) == {
        "model_type": "stock.stockitem", "model_id": "405", "limit": 200, "results": rows}


@pytest.mark.parametrize("path", ["attachment", "attachment/159", "tag/", "data-output/142",
                                  "label/template/", "report/template/3"])
def test_get_reads_what_the_tools_own_messages_send_the_user_to(path, capsys):
    full = path.rstrip("/") + "/"
    run(FakeClient(**{full: lambda **params: params}), "get", path)
    assert json.loads(capsys.readouterr().out) == {"limit": 200}


def test_get_reads_the_history_of_records_and_of_nothing_else(capsys):
    c = FakeClient(**{"audit/": lambda **params: params})
    run(c, "get", "audit/", "--param", "model_type=order.purchaseorder", "--param",
        "model_id=73")
    assert json.loads(capsys.readouterr().out) == {
        "model_type": "order.purchaseorder", "model_id": "73", "limit": 200}
    for given in ((), ("--param", "model_type=auth.user"), ("--param", "model_type=user")):
        assert refused(c, "get", "audit/", *given) == (
            "audit/ is read for one type of record: give --param model_type=<app>.<model>, "
            "with part, stock, order, build, company or pricing as the app, e.g. "
            "stock.stockitem")


def test_get_keeps_to_one_page_with_json_as_without(capsys):
    """Its answer carries the count, so a part of the list does not pass
    for all of it."""
    run(FakeClient(**{"part/": lambda **params: params}), "get", "part/", "--json")
    assert json.loads(capsys.readouterr().out) == {"limit": 200}
    run(FakeClient(**{"part/": lambda **params: params}), "get", "part/", "--json", "--limit",
        "700")
    assert json.loads(capsys.readouterr().out) == {"limit": 700}
