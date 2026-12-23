"""Return orders."""

import pytest

from inventree_cli import resolve

from support import refusal, sent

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
