"""Return orders."""

import pytest

from inventree_cli import resolve

from support import refusal, sent

RO = {"pk": 4, "reference": "RMA-0004", "status": 20, "customer": 97,
      "status_text": "In Progress"}
ITEM = {"pk": 863, "serial": "A-7", "part": 248, "quantity": 1.0, "customer": 97}
LINE = {"pk": 11, "order": 4, "item": 863, "quantity": 1.0, "received_date": None}
SHELF = {"pk": 3, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}


@pytest.fixture(autouse=True)
def records(monkeypatch):
    def put(**found):
        for kind, record in found.items():
            monkeypatch.setattr(resolve, kind,
                                lambda c, ref, *a, record=record, **k: record)
    put(ro=RO, stock=ITEM, location=SHELF)
    return put


def test_add_line_takes_only_what_the_customer_holds(records):
    assert sent("ro", "add-line", "4", "--item", "A-7") == (
        "ro.add-line", "POST", "order/ro-line/",
        {"order": 4, "item": 863, "quantity": 1.0, "notes": ""})
    records(stock={**ITEM, "customer": 5})
    assert refusal("ro", "add-line", "4", "--item", "A-7") == (
        "stock pk 863 is not with the customer of RMA-0004")


def test_receive_quarantines_by_default():
    data = {"order/ro-line/": [LINE], "stock/863/": ITEM}
    assert sent("ro", "receive", "4", "--line", "11", "--location", "Shelf",
                data=data) == (
        "ro.receive", "POST", "order/ro/4/receive/",
        {"items": [{"item": 11, "status": 75}], "location": 3, "note": ""})
    data["order/ro-line/"] = [{**LINE, "received_date": "2026-12-01"}]
    assert refusal("ro", "receive", "4", "--line", "11", "--location", "Shelf",
                   data=data) == "line 11 was received on 2026-12-01"


@pytest.mark.parametrize("item, line, message", [
    ({**ITEM, "customer": None}, LINE,
     "stock pk 863 is no longer with the customer of RMA-0004"),
    (ITEM, {**LINE, "quantity": 3.0}, "stock pk 863 holds 1; line 11 returns 3"),
])
def test_receive_takes_only_stock_still_out(item, line, message):
    data = {"order/ro-line/": [line], "stock/863/": item}
    assert refusal("ro", "receive", "4", "--line", "11", "--location", "Shelf",
                   data=data) == message


def test_complete_needs_every_line_back(records):
    assert refusal("ro", "complete", "4", data={"order/ro-line/": [LINE]}) == (
        "line(s) 11 not received; receive them, or complete in the web UI")
    assert sent("ro", "complete", "4",
                data={"order/ro-line/": [{**LINE, "received_date": "2026-12-01"}]}) == (
        "ro.complete", "POST", "order/ro/4/complete/", {})


def test_issue_and_hold(records):
    records(ro={**RO, "status": 10})
    assert sent("ro", "issue", "4", data={"order/ro-line/": [LINE]}) == (
        "ro.issue", "POST", "order/ro/4/issue/", {})
    assert sent("ro", "hold", "4") == ("ro.hold", "POST", "order/ro/4/hold/", {})
    assert refusal("ro", "issue", "4") == "return order RMA-0004 has no lines"
