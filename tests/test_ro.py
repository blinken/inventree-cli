"""Return orders."""

import json

import pytest

from inventree_cli import resolve
from inventree_cli.config import Config
from inventree_cli.testing import FakeClient, run

from support import Recorder, applied, next_reference, refusal, sent

RO = {"pk": 77, "reference": "RMA-0012", "status": 20, "customer": 531,
      "status_text": "In Progress"}
ITEM = {"pk": 607, "serial": "Q367", "part": 401, "quantity": 1.0, "customer": 531}
LINE = {"pk": 89, "order": 77, "item": 607, "quantity": 1.0, "received_date": None}
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}


@pytest.fixture(autouse=True)
def records(monkeypatch):
    def put(**found):
        for kind, record in found.items():
            monkeypatch.setattr(resolve, kind,
                                lambda c, ref, *a, record=record, **k: record)
    put(ro=RO, stock=ITEM, location=SHELF)
    return put


def test_add_line_takes_only_what_the_customer_holds(records):
    assert sent("ro", "add-line", "4", "--item", "Q367") == (
        "ro.add-line", "POST", "order/ro-line/",
        {"order": 77, "item": 607, "quantity": 1.0, "notes": ""})
    records(stock={**ITEM, "customer": 532})
    assert refusal("ro", "add-line", "4", "--item", "Q367") == (
        "stock pk 607 is not with the customer of RMA-0012")


def test_receive_quarantines_by_default():
    data = {"order/ro-line/": [LINE], "stock/607/": ITEM}
    assert sent("ro", "receive", "4", "--line", "89", "--location", "Shelf",
                data=data) == (
        "ro.receive", "POST", "order/ro/77/receive/",
        {"items": [{"item": 89, "status": 75}], "location": 203, "note": ""})
    data["order/ro-line/"] = [{**LINE, "received_date": "2003-07-02"}]
    assert refusal("ro", "receive", "4", "--line", "89", "--location", "Shelf",
                   data=data) == "line 89 was received on 2003-07-02"


@pytest.mark.parametrize("item, line, message", [
    ({**ITEM, "customer": None}, LINE,
     "stock pk 607 is no longer with the customer of RMA-0012"),
    (ITEM, {**LINE, "quantity": 3.0}, "stock pk 607 holds 1; line 89 returns 3"),
])
def test_receive_takes_only_stock_still_out(item, line, message):
    data = {"order/ro-line/": [line], "stock/607/": item}
    assert refusal("ro", "receive", "4", "--line", "89", "--location", "Shelf",
                   data=data) == message


def test_complete_needs_every_line_back(records):
    assert refusal("ro", "complete", "4", data={"order/ro-line/": [LINE]}) == (
        "line(s) 89 not received; receive them, or complete in the web UI")
    assert sent("ro", "complete", "4",
                data={"order/ro-line/": [{**LINE, "received_date": "2003-07-02"}]}) == (
        "ro.complete", "POST", "order/ro/77/complete/", {})


def test_issue_and_hold(records):
    records(ro={**RO, "status": 10})
    assert sent("ro", "issue", "4", data={"order/ro-line/": [LINE]}) == (
        "ro.issue", "POST", "order/ro/77/issue/", {})
    assert sent("ro", "hold", "4") == ("ro.hold", "POST", "order/ro/77/hold/", {})
    assert refusal("ro", "issue", "4") == "return order RMA-0012 has no lines"


ACME = {"pk": 531, "name": "Acme", "is_customer": True, "active": True}
CUSTOMER = {"company/531/": ACME}
EXTRA = {"pk": 93, "order": 77, "reference": "Carriage", "quantity": 1.0, "price": "12.50"}
LISTED = {**RO, "customer_detail": ACME, "creation_date": "2003-06-02",
          "issue_date": "2003-06-03", "target_date": "2003-07-01", "complete_date": None,
          "line_items": 1, "customer_reference": "ACME-0041", "description": "Noisy fan"}
SHOWN = {**LINE, "item_detail": {"serial": "Q367"}, "part_detail": {"name": "WIDGET-A"},
         "notes": "noisy"}


def test_list_asks_for_the_open_orders_of_one_customer(capsys):
    client = FakeClient(**CUSTOMER, **{"order/ro/": [dict(LISTED)]})
    run(client, "ro", "list", "--open", "--customer", "pk:531")
    assert client.lists == [("order/ro/", {
        "ordering": "-reference", "customer_detail": "true", "customer": 531,
        "outstanding": "true"})]
    assert capsys.readouterr().out.splitlines() == [
        "pk  ref       customer  status       created     target      complete  lines  "
        "customer ref",
        "77  RMA-0012  Acme      In Progress  2003-06-02  2003-07-01            1      "
        "ACME-0041"]


def test_show_prints_the_lines_and_the_extra_lines(records, capsys):
    records(ro=LISTED)
    client = FakeClient(**{"order/ro-line/": [SHOWN], "order/ro-extra-line/": [EXTRA]})
    run(client, "ro", "show", "4")
    assert client.lists == [
        ("order/ro-line/", {"order": 77, "item_detail": "true", "part_detail": "true"}),
        ("order/ro-extra-line/", {"order": 77})]
    assert capsys.readouterr().out.splitlines() == [
        "pk            77",
        "reference     RMA-0012",
        "customer      531",
        "customer ref  ACME-0041",
        "status        In Progress",
        "created       2003-06-02",
        "issued        2003-06-03",
        "target        2003-07-01",
        "complete      ",
        "description   Noisy fan",
        "lines:",
        "pk  stock  serial  part      qty  received  notes",
        "89  607    Q367    WIDGET-A  1              noisy",
        "extra lines:",
        "pk  reference  qty  price",
        "93  Carriage   1    12.50"]
    run(client, "ro", "show", "4", "--json")
    assert json.loads(capsys.readouterr().out) == {
        **LISTED, "lines": [SHOWN], "extra_lines": [EXTRA]}


CREATE = ("ro", "create", "--customer", "pk:531")


def test_create_takes_the_next_reference_from_the_server(monkeypatch, capsys):
    next_reference(monkeypatch, {"order/ro/": "RMA-0013"})
    assert sent(*CREATE, data=CUSTOMER) == (
        "ro.create", "POST", "order/ro/",
        {"customer": 531, "reference": "RMA-0013", "description": "",
         "customer_reference": "", "responsible": 1})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new RO RMA-0013 for Acme (pk 531)")
    taken = {**CUSTOMER, "order/ro/": lambda reference: [{"pk": 78, "reference": reference}]}
    assert refusal(*CREATE, data=taken) == "RO reference RMA-0013 already exists"
    next_reference(monkeypatch, {"order/ro/": None})
    assert refusal(*CREATE, data=CUSTOMER) == (
        "could not determine next RO reference; give --reference")


def test_create_sends_what_is_given():
    assert sent(*CREATE, "--reference", "RMA-0014", "--target", "2999-01-01",
                "--description", " Noisy fan ", "--customer-reference", " ACME-0041 ",
                data=CUSTOMER)[3] == {
        "customer": 531, "reference": "RMA-0014", "description": "Noisy fan",
        "customer_reference": "ACME-0041", "responsible": 1, "target_date": "2999-01-01"}


@pytest.mark.parametrize("more, data, message", [
    (["--reference", "RMA-0012"], {"order/ro/": lambda reference: [RO]},
     "RO reference RMA-0012 already exists"),
    (["--target", "2003-07-01"], {}, "target date 2003-07-01 is in the past"),
    ([], {"company/531/": {**ACME, "name": "Globex", "is_customer": False}},
     "company Globex is not flagged as a customer"),
])
def test_creations_that_are_refused(more, data, message):
    assert refusal(*CREATE, *more, data={**CUSTOMER, **data}) == message


ADD_EXTRA = ("ro", "add-extra", "4", "--reference", "Carriage", "--quantity")


@pytest.mark.parametrize("more, currency, payload", [
    ([], None, {}),
    (["--price", "12.5"], None, {"price": 12.5}),
    (["--price", "12.5"], "EUR", {"price": 12.5, "price_currency": "EUR"}),
    (["--price", "12.5", "--currency", "GBP"], "EUR", {"price": 12.5, "price_currency": "GBP"}),
])
def test_add_extra(more, currency, payload):
    config = Config(server="https://inventree.example", token="unused", log=None,
                    currency=currency)
    assert sent(*ADD_EXTRA, "1", *more, config=config) == (
        "ro.add-extra", "POST", "order/ro-extra-line/",
        {"order": 77, "reference": "Carriage", "quantity": 1.0, **payload})


def test_extra_lines_that_are_refused(records):
    assert refusal(*ADD_EXTRA, "0") == "quantity must be positive"
    assert refusal(*ADD_EXTRA, "1", "--price", "-1") == "price must not be negative"
    records(ro={**RO, "status": 30})
    assert refusal(*ADD_EXTRA, "1") == (
        "return order RMA-0012 is Complete; editing it needs Pending or In Progress or On Hold")


def test_set_sends_only_what_differs(records, capsys):
    records(ro={**RO, "description": "Noisy fan"})
    assert sent("ro", "set", "4", "--description", "Noisy fan", "--target", "2999-01-01",
                "--customer-reference", "ACME-0041") == (
        "ro.set", "PATCH", "order/ro/77/",
        {"customer_reference": "ACME-0041", "target_date": "2999-01-01"})
    assert capsys.readouterr().out.splitlines()[:3] == [
        "customer_reference: None -> 'ACME-0041'", "target_date: None -> '2999-01-01'",
        "target:  RO RMA-0012 (In Progress): customer_reference, target_date"]


def test_set_that_changes_nothing_is_not_sent(records, capsys):
    records(ro={**RO, "description": "Noisy fan"})
    policy = Recorder()
    run(FakeClient(policy), "ro", "set", "4", "--description", " Noisy fan ")
    assert policy.seen == []
    assert capsys.readouterr().out == "no change: RMA-0012 already reads as given\n"


@pytest.mark.parametrize("ro, more, message", [
    ({}, [], "nothing to set"),
    ({}, ["--description", " "],
     "description is empty; a field is replaced, never cleared, by this tool"),
    ({}, ["--target", "2003-07-01"], "target date 2003-07-01 is in the past"),
    ({"status": 30}, ["--description", "Noisy fan"],
     "return order RMA-0012 is Complete; editing it needs Pending or In Progress or On Hold"),
])
def test_settings_that_are_refused(records, ro, more, message):
    records(ro={**RO, **ro})
    assert refusal("ro", "set", "4", *more) == message


def test_an_applied_change_is_logged_with_the_order_either_side(monkeypatch, capsys):
    before, after = {**RO, "description": ""}, {**RO, "description": "Noisy fan"}
    c = applied(monkeypatch, "ro", "set", "4", "--description", "Noisy fan",
                data={"order/ro/77/": before}, answer=after, after={"order/ro/77/": after})
    assert c.sent == [("PATCH", "order/ro/77/", {"description": "Noisy fan"}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(before, after)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 77"


def test_an_applied_creation_reports_the_new_record(monkeypatch, capsys):
    c = applied(monkeypatch, *CREATE, "--reference", "RMA-0013", data=CUSTOMER,
                answer={"pk": 94})
    assert c.sent == [("POST", "order/ro/", {
        "customer": 531, "reference": "RMA-0013", "description": "",
        "customer_reference": "", "responsible": 1}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(None, None)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 94"


@pytest.mark.parametrize("argv, sent, changed", [
    (("ro", "add-line", "4", "--item", "Q367"),
     ("POST", "order/ro-line/", {"order": 77, "item": 607, "quantity": 1.0, "notes": ""}),
     {"line_items": 1}),
    ((*ADD_EXTRA, "1", "--price", "12.5"),
     ("POST", "order/ro-extra-line/",
      {"order": 77, "reference": "Carriage", "quantity": 1.0, "price": 12.5}),
     {"total_price": "12.50"}),
])
def test_an_applied_line_is_logged_with_the_order_either_side(monkeypatch, capsys, argv,
                                                              sent, changed):
    before = {**RO, "line_items": 0, "total_price": "0.00"}
    after = {**before, **changed}
    c = applied(monkeypatch, *argv, data={"order/ro/77/": before}, answer={"pk": 94},
                after={"order/ro/77/": after})
    assert c.sent == [(*sent, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(before, after)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 94"
