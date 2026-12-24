"""Command-level tests for the sales order verbs: argument wiring, the
requests each verb builds, and that a refused or dry-run command sends
nothing. A stub stands in for the server; the rules themselves are in
test_shipments.py."""

import argparse

import pytest
from conftest import check_write

from inventree_cli import CliError, cmd_so, resolve
from inventree_cli.__main__ import _common
from inventree_cli.testing import FakeClient

SO = {"pk": 72, "reference": "SO-0012", "status": 15, "issue_date": "2003-09-05",
      "customer": 531}
SHIP = {"pk": 91, "order": 72, "reference": "1", "shipment_date": None,
        "delivery_date": None, "checked_by": 7,
        "checked_by_detail": {"username": "alice"},
        "tracking_number": "TRKAAA1", "allocated_items": 2}
USER = {"pk": 7, "username": "alice"}


def item(serial, status=10, **kw):
    return {"pk": 95, "item": 601, "serial": serial, "quantity": 1,
            "item_detail": {"pk": 601, "serial": serial, "status": status,
                            "in_stock": True, "is_building": False, **kw}}


ALLOCS = [item("Q341"), item("Q342")]


class Stub(FakeClient):
    """A FakeClient that answers a write itself, so that an applied verb
    can be followed without a server. `seq` maps a URL to the successive
    answers `get` gives; the last one repeats. `contexts` holds what each
    write passed for the site policy. A URL with no canned answer is a
    mistake in the test, not an empty answer."""

    def __init__(self, apply=False, **data):
        super().__init__(**{"order/so/shipment/": [SHIP], "order/so-allocation/": ALLOCS,
                            "order/so-line/": [], "user/me/": USER, **data})
        self.apply = apply
        self.contexts = []
        self.seq = {}
        self.writes = []
        self.gets = []

    def get(self, url, **params):
        self.gets.append(url)
        if url in self.seq:
            answers = self.seq[url]
            self.data[url] = answers.pop(0) if len(answers) > 1 else answers[0]
        if url not in self.data:
            raise KeyError(url)
        return super().get(url, **params)

    def list(self, url, limit=200, **params):
        if url not in self.data:
            raise KeyError(url)
        return super().list(url, limit=limit, **params)

    def write(self, method, url, payload, *, target, files=None, record_url=None,
              context=None):
        check_write(method, url, payload, record_url)
        self.writes.append({"method": method, "url": url, "payload": payload,
                            "target": target, "record_url": record_url})
        self.contexts.append(context)
        return {"task_id": "t1"} if self.apply else None


def parse(*argv):
    ap = argparse.ArgumentParser(parents=[_common(True)])
    sub = ap.add_subparsers(dest="noun", required=True)
    cmd_so.register(sub, _common(False))
    return ap.parse_args(["so", *argv])


@pytest.fixture(autouse=True)
def order(monkeypatch):
    monkeypatch.setattr(resolve, "so", lambda c, ref: SO)


# -- argument wiring ------------------------------------------------------

def test_ship_needs_a_date_and_a_shipment():
    with pytest.raises(SystemExit):
        parse("shipment-ship", "SO-0012", "--shipment", "1")
    with pytest.raises(SystemExit):
        parse("shipment-ship", "SO-0012", "--date", "2003-09-09")


def test_defaults_are_the_safe_ones():
    a = parse("shipment-ship", "SO-0012", "--shipment", "1", "--date", "2003-09-09")
    assert (a.apply, a.no_tracking, a.tracking, a.delivery_date, a.accept_status,
            a.concession) == (False, False, None, None, None, None)
    assert parse("shipment-check", "SO-0012", "--shipment", "1").uncheck is False
    assert parse("allocate", "SO-0012", "--line", "81", "--serials", "1").accept_status is None


# -- shipment-ship --------------------------------------------------------

def run_ship(c, *extra):
    cmd_so.run(c, parse("shipment-ship", "SO-0012", "--shipment", "1", "--date",
                        "2003-09-09", *extra))


def test_ship_builds_one_post_to_the_ship_endpoint():
    c = Stub()
    run_ship(c)
    assert c.writes == [{
        "method": "POST", "url": "order/so/shipment/91/ship/",
        "payload": {"shipment_date": "2003-09-09"},
        "target": "SO SO-0012 shipment 1: send 2 item(s) on 2003-09-09",
        "record_url": "order/so/shipment/91/"}]
    assert ("order/so-allocation/", {"shipment": 91, "item_detail": "true"}) in c.lists


def test_ship_dry_run_does_not_wait_for_the_server(capsys):
    c = Stub()
    run_ship(c)
    assert c.gets == []
    out = capsys.readouterr().out
    assert "sending 2 item(s): 2 OK" in out
    assert "serials: Q341, Q342" in out
    assert "warning: this moves the stock to the customer and this tool cannot undo it" in out


def test_ship_applied_reports_the_server_result(capsys):
    c = Stub(apply=True)
    c.seq["order/so/shipment/91/"] = [{"shipment_date": "2003-09-09",
                                       "tracking_number": "TRKAAA1"}]
    run_ship(c)
    assert "sent: shipment 1 shipped 2003-09-09, tracking TRKAAA1" in capsys.readouterr().out


def test_ship_applied_warns_when_the_server_has_not_finished(capsys, monkeypatch):
    monkeypatch.setattr(cmd_so, "_wait_sent", lambda c, pk: None)
    run_ship(Stub(apply=True))
    err = capsys.readouterr().err
    assert "warning: shipment 1 shows no shipment date yet" in err


def test_wait_sent_polls_then_gives_up():
    c = Stub()
    c.seq["order/so/shipment/91/"] = [{}, {}, {"shipment_date": "2003-09-09"}]
    slept = []
    assert cmd_so._wait_sent(c, 91, tries=5, delay=2.0, sleep=slept.append) == \
        {"shipment_date": "2003-09-09"}
    assert slept == [2.0, 2.0]
    c = Stub()
    c.seq["order/so/shipment/91/"] = [{}]
    slept = []
    assert cmd_so._wait_sent(c, 91, tries=3, delay=1.0, sleep=slept.append) is None
    assert slept == [1.0, 1.0]
    assert len(c.gets) == 3


@pytest.mark.parametrize("shipment, extra, message", [
    ({"checked_by": None}, [], "shipment 1 has not been checked; run so shipment-check first"),
    ({"shipment_date": "2003-09-09"}, [], "shipment 1 has already been sent"),
    ({"tracking_number": ""}, [], "shipment 1 has no tracking number; give --tracking, or "
                                  "--no-tracking if there is none"),
    ({"allocated_items": 3}, [], "shipment 1: the server counts 3 allocated item(s) but 2 "
                                 "allocation record(s) were read"),
])
def test_ship_refusals_send_nothing(shipment, extra, message):
    c = Stub(**{"order/so/shipment/": [{**SHIP, **shipment}]})
    with pytest.raises(CliError) as e:
        run_ship(c, *extra)
    assert str(e.value) == message
    assert c.writes == []


def test_ship_refuses_a_date_after_today():
    c = Stub()
    with pytest.raises(CliError) as e:
        cmd_so.run(c, parse("shipment-ship", "SO-0012", "--shipment", "1", "--date",
                            "2999-01-01"))
    assert str(e.value) == "shipment date 2999-01-01 is in the future"
    assert c.writes == []


def test_ship_refuses_a_second_shipment_reference_that_does_not_exist():
    c = Stub()
    with pytest.raises(CliError) as e:
        cmd_so.run(c, parse("shipment-ship", "SO-0012", "--shipment", "2", "--date",
                            "2003-09-09"))
    assert str(e.value) == "SO-0012 has 0 shipment(s) with reference '2'"
    assert c.writes == []


def test_ship_with_tracking_and_delivery_date():
    c = Stub(**{"order/so/shipment/": [{**SHIP, "tracking_number": ""}]})
    run_ship(c, "--tracking", "TRKAAA1", "--delivery-date", "2003-09-23")
    assert c.writes[0]["payload"] == {"shipment_date": "2003-09-09",
                                      "tracking_number": "TRKAAA1",
                                      "delivery_date": "2003-09-23"}


def test_ship_damaged_stock_needs_a_concession_reference():
    damaged = ALLOCS + [item("Q343", 55)]
    shipment = {**SHIP, "allocated_items": 3}
    base = {"order/so/shipment/": [shipment], "order/so-allocation/": damaged}

    c = Stub(**base)
    with pytest.raises(CliError) as e:
        run_ship(c)
    assert str(e.value) == "cannot send: Q343 is damaged, not OK"
    assert c.writes == []

    c = Stub(**base)
    run_ship(c, "--accept-status", "damaged", "--concession", "WAIVER-A")
    assert c.writes[0]["payload"] == {"shipment_date": "2003-09-09"}
    assert c.contexts == [{"so": SO, "shipment": shipment, "allocations": damaged}]

    for extra in (("--accept-status", "damaged"),
                  ("--accept-status", "damaged", "--concession", " ")):
        c = Stub(**base)
        with pytest.raises(CliError) as e:
            run_ship(c, *extra)
        assert str(e.value) == ("--accept-status and --concession go together: the "
                                "status accepted and the reference of the record that "
                                "says why")
        assert c.writes == []

    c = Stub(**base)
    with pytest.raises(CliError) as e:
        run_ship(c, "--accept-status", "rejected", "--concession", "WAIVER-A")
    assert str(e.value) == ("status 'rejected' cannot be accepted under concession; only "
                            "attention or damaged stock can be")
    assert c.writes == []


# -- allocate under a concession -----------------------------------------

def stock_stub(monkeypatch, statuses):
    def stock(c, ref):
        serial = ref.split(":")[-1]
        return {"pk": {"Q343": 603, "Q344": 604}[serial], "serial": serial, "part": 435,
                "in_stock": True, "status": statuses[serial], "allocated": 0}
    monkeypatch.setattr(resolve, "stock", stock)


def run_allocate(c, *extra):
    cmd_so.run(c, parse("allocate", "SO-0012", "--line", "81", "--serials",
                        "Q343,Q344", "--shipment", "1", *extra))


def test_allocate_damaged_stock_under_a_concession(monkeypatch):
    stock_stub(monkeypatch, {"Q343": 55, "Q344": 55})
    line = {"pk": 81, "order": 72, "part": 435, "quantity": 7, "allocated": 3, "shipped": 0}
    unchecked = {**SHIP, "checked_by": None}
    base = {"order/so-line/": [line], "order/so/shipment/": [unchecked]}

    c = Stub(**base)
    with pytest.raises(CliError) as e:
        run_allocate(c)
    assert str(e.value) == ("cannot allocate: Q343 is damaged, not OK; "
                            "Q344 is damaged, not OK")
    assert c.writes == []

    c = Stub(**base)
    run_allocate(c, "--accept-status", "damaged", "--concession", "WAIVER-A")
    assert c.writes == [{
        "method": "POST", "url": "order/so/72/allocate/",
        "payload": {"items": [{"line_item": 81, "stock_item": 603, "quantity": 1},
                              {"line_item": 81, "stock_item": 604, "quantity": 1}],
                    "shipment": 91},
        "target": "SO SO-0012: allocate Q343, Q344 to line 81, shipment 1",
        "record_url": "order/so-line/81/"}]
    assert sorted(c.contexts[0]) == ["items", "line", "shipment", "so"]
    assert [i["serial"] for i in c.contexts[0]["items"]] == ["Q343", "Q344"]


def test_allocate_into_a_checked_shipment_is_refused(monkeypatch):
    stock_stub(monkeypatch, {"Q343": 10, "Q344": 10})
    line = {"pk": 81, "order": 72, "part": 435, "quantity": 7, "allocated": 3, "shipped": 0}
    c = Stub(**{"order/so-line/": [line]})
    with pytest.raises(CliError) as e:
        run_allocate(c)
    assert str(e.value).startswith("shipment 1 has been checked, and this allocation "
                                   "would change what was checked")
    assert c.writes == []


# -- shipment-check -------------------------------------------------------

def test_check_marks_the_shipment_as_the_current_user(capsys):
    c = Stub(**{"order/so/shipment/": [{**SHIP, "checked_by": None}]})
    cmd_so.run(c, parse("shipment-check", "SO-0012", "--shipment", "1"))
    assert c.writes == [{
        "method": "PATCH", "url": "order/so/shipment/91/", "payload": {"checked_by": 7},
        "target": "SO SO-0012 shipment 1: checked by alice",
        "record_url": "order/so/shipment/91/"}]
    out = capsys.readouterr().out
    assert "shipment 1 holds 2 allocated item(s): 2 OK" in out
    assert "state: pending -> checked" in out


def test_check_when_already_checked_writes_nothing(capsys):
    c = Stub()
    cmd_so.run(c, parse("shipment-check", "SO-0012", "--shipment", "1"))
    assert c.writes == []
    assert "no change: shipment 1 is already checked" in capsys.readouterr().out


def test_uncheck_withdraws_the_check(capsys):
    c = Stub()
    cmd_so.run(c, parse("shipment-check", "SO-0012", "--shipment", "1", "--uncheck"))
    assert c.writes[0]["payload"] == {"checked_by": None}
    assert c.writes[0]["target"] == "SO SO-0012 shipment 1: withdraw check"
    assert "state: checked -> pending" in capsys.readouterr().out


def test_uncheck_of_a_sent_shipment_is_refused():
    c = Stub(**{"order/so/shipment/": [{**SHIP, "shipment_date": "2003-09-09"}]})
    with pytest.raises(CliError) as e:
        cmd_so.run(c, parse("shipment-check", "SO-0012", "--shipment", "1", "--uncheck"))
    assert str(e.value) == "shipment 1 has already been sent"
    assert c.writes == []


# -- shipment-set ---------------------------------------------------------

def test_set_tracking():
    c = Stub(**{"order/so/shipment/": [{**SHIP, "tracking_number": ""}]})
    cmd_so.run(c, parse("shipment-set", "SO-0012", "--shipment", "1", "--tracking",
                        "TRKAAA1"))
    assert c.writes == [{
        "method": "PATCH", "url": "order/so/shipment/91/",
        "payload": {"tracking_number": "TRKAAA1"},
        "target": "SO SO-0012 shipment 1: tracking_number",
        "record_url": "order/so/shipment/91/"}]


def test_set_unchanged_writes_nothing(capsys):
    c = Stub()
    cmd_so.run(c, parse("shipment-set", "SO-0012", "--shipment", "1", "--tracking",
                        "TRKAAA1"))
    assert c.writes == []
    assert "no change: shipment 1 already reads as given" in capsys.readouterr().out


def test_set_delivery_date_after_despatch():
    sent = {**SHIP, "shipment_date": "2003-09-09"}
    c = Stub(**{"order/so/shipment/": [sent]})
    cmd_so.run(c, parse("shipment-set", "SO-0012", "--shipment", "1", "--delivery-date",
                        "2003-09-16"))
    assert c.writes[0]["payload"] == {"delivery_date": "2003-09-16"}


def test_set_cannot_send_the_shipment():
    with pytest.raises(SystemExit):
        parse("shipment-set", "SO-0012", "--shipment", "1", "--date", "2003-09-09")
    c = Stub()
    with pytest.raises(CliError) as e:
        cmd_so.run(c, parse("shipment-set", "SO-0012", "--shipment", "1"))
    assert str(e.value) == "nothing to set"
    assert c.writes == []


# -- complete -------------------------------------------------------------

LINE = {"pk": 81, "part": 435, "quantity": 7, "shipped": 7,
        "part_detail": {"name": "GADGET-A"}}
SENT = {**SHIP, "shipment_date": "2003-09-09"}


def test_complete_posts_without_accepting_incomplete():
    c = Stub(**{"order/so-line/": [LINE], "order/so/shipment/": [SENT]})
    cmd_so.run(c, parse("complete", "SO-0012"))
    assert c.writes == [{
        "method": "POST", "url": "order/so/72/complete/", "payload": {"accept_incomplete": False},
        "target": "SO SO-0012: complete 1 line(s), 1 shipment(s) sent",
        "record_url": "order/so/72/"}]


def test_complete_reports_the_resulting_status(capsys):
    c = Stub(apply=True, **{"order/so-line/": [LINE], "order/so/shipment/": [SENT],
                            "order/so/72/": {"status_text": "Complete"}})
    cmd_so.run(c, parse("complete", "SO-0012"))
    assert "status: Complete" in capsys.readouterr().out


def test_complete_has_no_way_to_accept_incomplete_lines():
    with pytest.raises(SystemExit):
        parse("complete", "SO-0012", "--accept-incomplete")


def test_complete_with_an_unsent_shipment_writes_nothing():
    c = Stub(**{"order/so-line/": [LINE], "order/so/shipment/": [SHIP]})
    with pytest.raises(CliError) as e:
        cmd_so.run(c, parse("complete", "SO-0012"))
    assert str(e.value) == ("shipment(s) 1 not sent; send them, or remove an unused "
                            "shipment in the web UI")
    assert c.writes == []


# -- show -----------------------------------------------------------------

def test_show_lists_the_shipment_state(capsys):
    c = Stub(**{"order/so-line/": [{**LINE, "allocated": 0, "sale_price": None,
                                    "target_date": None}],
                "company/531/": {"name": "Globex"}})
    cmd_so.run(c, parse("show", "SO-0012"))
    out = capsys.readouterr().out
    header = next(ln for ln in out.splitlines() if ln.startswith("pk") and "state" in ln)
    row = next(ln for ln in out.splitlines() if ln.startswith("91"))
    assert header.split() == ["pk", "ref", "state", "items", "checked", "by", "shipped",
                              "delivered", "tracking", "invoice"]
    assert row.split() == ["91", "1", "checked", "2", "alice", "TRKAAA1"]
