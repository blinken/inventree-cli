"""Command-level tests for the sales order verbs: argument wiring, the
requests each verb builds, and that a refused or dry-run command sends
nothing. A stub stands in for the server; the rules themselves are in
test_shipments.py."""

import argparse
import datetime as dt
import itertools
import json

import pytest
from conftest import check_write

from inventree_cli import CliError, SentError, cmd_so, resolve
from inventree_cli.__main__ import _common
from inventree_cli.testing import FakeClient

SO = {"pk": 72, "reference": "SO-0012", "status": 15, "issue_date": "2003-09-05",
      "customer": 531}
SHIP = {"pk": 91, "order": 72, "reference": "1", "shipment_date": None,
        "delivery_date": None, "checked_by": 7,
        "checked_by_detail": {"username": "alice"},
        "tracking_number": "TRKAAA1", "allocated_items": 2}
USER = {"pk": 7, "username": "alice"}


PKS = itertools.count(701)


def item(serial, status=10, **kw):
    """An allocation of one serialised stock item, each its own."""
    pk = next(PKS)
    return {"pk": 95, "line": 81, "item": pk, "serial": serial, "quantity": 1,
            "part": 435, "part_detail": {"name": "GADGET-A"},
            "item_detail": {"pk": pk, "serial": serial, "quantity": 1, "status": status,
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
                            "order/so-line/": [], "order/so-extra-line/": [],
                            "company/531/": {"pk": 531, "name": "Globex"},
                            "user/me/": USER, **data})
        self.apply = apply
        self.contexts = []
        self.seq = {}
        self.writes = []
        self.gets = []
        self.outcome = "applied"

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
              context=None, final=None):
        check_write(method, url, payload, record_url)
        self.writes.append({"method": method, "url": url, "payload": payload,
                            "target": target, "record_url": record_url,
                            **({"final": final} if final else {})})
        self.contexts.append(context)
        self.requests = (*self.requests, {"outcome": self.outcome})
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

def test_ship_needs_a_shipment_and_takes_today_where_no_date_is_given():
    with pytest.raises(SystemExit):
        parse("shipment-ship", "SO-0012", "--date", "2003-09-09")
    today = dt.date.today().isoformat()
    c = Stub()
    cmd_so.run(c, parse("shipment-ship", "SO-0012", "--shipment", "1"))
    assert c.writes[0]["payload"] == {"shipment_date": today}
    assert c.writes[0]["target"] == (
        f"SO SO-0012 (Globex) shipment 1: send 2 item(s) on {today}, tracking TRKAAA1")


def test_defaults_are_the_safe_ones():
    a = parse("shipment-ship", "SO-0012", "--shipment", "1", "--date", "2003-09-09")
    assert (a.apply, a.no_tracking, a.tracking, a.delivery_date, a.accept_status,
            a.concession, a.unchecked) == (False, False, None, None, None, None, False)
    assert parse("shipment-check", "SO-0012", "--shipment", "1").uncheck is False
    a = parse("allocate", "SO-0012", "--line", "81", "--serials", "1")
    assert (a.accept_status, a.shipment) == (None, None)
    assert parse("shipment-set", "SO-0012", "--shipment", "1").replace is False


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
        "target": "SO SO-0012 (Globex) shipment 1: send 2 item(s) on 2003-09-09, tracking "
                  "TRKAAA1",
        "record_url": ["order/so/shipment/91/",
                       "order/so-allocation/?shipment=91&item_detail=true&limit=2"]}]
    assert ("order/so-allocation/", {"shipment": 91, "item_detail": "true",
                                     "part_detail": "true"}) in c.lists


def test_ship_dry_run_does_not_wait_for_the_server(capsys):
    c = Stub()
    run_ship(c)
    assert c.gets == []
    assert capsys.readouterr().out.splitlines() == [
        "sending 2 item(s): 2 OK", "  2 of GADGET-A: Q341, Q342",
        "warning: this moves the stock to the customer and this tool cannot undo it"]


def test_ship_applied_reports_the_server_result(capsys):
    c = Stub(apply=True)
    c.seq["order/so/shipment/91/"] = [{"shipment_date": "2003-09-09",
                                       "tracking_number": "TRKAAA1"}]
    run_ship(c)
    assert "sent: shipment 1 shipped 2003-09-09, tracking TRKAAA1" in capsys.readouterr().out


def test_ship_applied_is_not_reported_as_done_before_the_server_has_finished():
    """The request has gone, so this is neither a success nor a refusal."""
    c = Stub(apply=True)
    c.seq["order/so/shipment/91/"] = [{"shipment_date": None}]
    with pytest.raises(SentError) as e:
        run_ship(c)
    assert e.value.exit_code == 3
    assert str(e.value) == (
        "shipment 1 shows no shipment date yet: the server has the request and finishes it in "
        "the background. Do not send it again; check `so show SO-0012`")


def test_a_shipment_still_queued_is_not_waited_for_again(capsys):
    """write() has waited as long as INVENTREE_CLI_WAIT says, and its last
    line stands: one that is contradicted by the next helps nobody."""
    c = Stub(apply=True)
    c.outcome = "queued"
    run_ship(c)
    assert "order/so/shipment/91/" not in c.gets
    assert "sent:" not in capsys.readouterr().out


@pytest.mark.parametrize("shipment, extra, message", [
    ({"checked_by": None}, [], "shipment 1 has not been checked; have it checked with `so "
                               "shipment-check`, or give --unchecked to send it with no check "
                               "on record"),
    ({"shipment_date": "2003-09-09"}, [], "shipment 1 is already sent, on 2003-09-09; there is "
                                          "nothing to do"),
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
    assert str(e.value) == ("SO-0012 has no shipment '2'; it has 1. `so shipment-add` adds one")
    assert c.writes == []


def test_ship_refuses_stock_that_holds_less_than_is_allocated():
    short = {"pk": 96, "line": 81, "item": 605, "serial": None, "quantity": 10.0, "part": 435,
             "item_detail": {"pk": 605, "serial": None, "quantity": 6.0, "status": 10,
                             "in_stock": True, "is_building": False}}
    c = Stub(**{"order/so/shipment/": [{**SHIP, "allocated_items": 1}],
                "order/so-allocation/": [short]})
    with pytest.raises(CliError) as e:
        run_ship(c)
    assert str(e.value) == ("cannot send: stock pk 605 holds 6, less than the 10 allocated "
                            "to this shipment")
    assert c.writes == []


def test_ship_refuses_no_tracking_where_a_number_is_on_record():
    c = Stub()
    with pytest.raises(CliError) as e:
        run_ship(c, "--no-tracking")
    assert str(e.value) == ("shipment 1 has tracking number 'TRKAAA1' on record; "
                            "--no-tracking contradicts it")
    assert c.writes == []


def test_ship_says_whether_the_concession_was_needed(capsys):
    run_ship(Stub(), "--accept-status", "damaged", "--concession", "WAIVER-A")
    assert capsys.readouterr().out.splitlines()[:4] == [
        "sending 2 item(s): 2 OK", "  2 of GADGET-A: Q341, Q342",
        "concession: WAIVER-A is not needed: none of this stock is damaged",
        "warning: this moves the stock to the customer and this tool cannot undo it"]
    run_ship(Stub(**{"order/so/shipment/": [{**SHIP, "allocated_items": 3}],
                     "order/so-allocation/": ALLOCS + [item("Q343", 55)]}),
             "--accept-status", "damaged", "--concession", "WAIVER-A")
    assert capsys.readouterr().out.splitlines()[:3] == [
        "sending 3 item(s): 2 OK, 1 Damaged", "  3 of GADGET-A: Q341, Q342, Q343",
        "concession: WAIVER-A; damaged stock is sent as if OK"]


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
    assert str(e.value) == ("cannot send: Q343 is damaged, not OK; if a recorded decision "
                            "releases it, give --accept-status damaged --concession <its "
                            "reference>")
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
                            "attention, damaged or returned stock can be")
    assert c.writes == []


# -- allocate under a concession -----------------------------------------

def stock_of(statuses):
    """What the server holds under each serial, on the part asked for."""
    def stock(serial, part, part_detail):
        return [{"pk": {"Q343": 603, "Q344": 604}[serial], "serial": serial, "part": part,
                 "in_stock": True, "status": statuses[serial], "allocated": 0}]
    return {"stock/": stock}


def run_allocate(c, *extra):
    cmd_so.run(c, parse("allocate", "SO-0012", "--line", "81", "--serials",
                        "Q343,Q344", "--shipment", "1", *extra))


def test_allocate_damaged_stock_under_a_concession():
    line = {"pk": 81, "order": 72, "part": 435, "quantity": 7, "allocated": 3, "shipped": 0}
    unchecked = {**SHIP, "checked_by": None}
    base = {"order/so-line/": [line], "order/so/shipment/": [unchecked],
            **stock_of({"Q343": 55, "Q344": 55})}

    c = Stub(**base)
    with pytest.raises(CliError) as e:
        run_allocate(c)
    assert str(e.value) == ("cannot allocate: each of Q343, Q344 is damaged, not OK; if a "
                            "recorded decision releases it, give --accept-status damaged "
                            "--concession <its reference>")
    assert c.writes == []

    c = Stub(**base)
    run_allocate(c, "--accept-status", "damaged", "--concession", "WAIVER-A")
    assert c.writes == [{
        "method": "POST", "url": "order/so/72/allocate/",
        "payload": {"items": [{"line_item": 81, "stock_item": 603, "quantity": 1},
                              {"line_item": 81, "stock_item": 604, "quantity": 1}],
                    "shipment": 91},
        "target": "SO SO-0012 (In Progress): allocate Q343, Q344 to line 81, shipment 1",
        "record_url": "order/so-line/81/"}]
    assert sorted(c.contexts[0]) == ["items", "line", "shipment", "so"]
    assert [i["serial"] for i in c.contexts[0]["items"]] == ["Q343", "Q344"]


def test_allocate_into_a_checked_shipment_is_refused():
    line = {"pk": 81, "order": 72, "part": 435, "quantity": 7, "allocated": 3, "shipped": 0}
    c = Stub(**{"order/so-line/": [line], **stock_of({"Q343": 10, "Q344": 10})})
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
        "target": "SO SO-0012 (Globex) shipment 1: checked by alice",
        "record_url": "order/so/shipment/91/"}]
    assert capsys.readouterr().out.splitlines() == [
        "shipment 1 holds 2 allocated item(s): 2 OK", "  2 of GADGET-A: Q341, Q342",
        "state: pending -> checked"]


def test_check_when_already_checked_writes_nothing(capsys):
    c = Stub()
    cmd_so.run(c, parse("shipment-check", "SO-0012", "--shipment", "1"))
    assert c.writes == []
    assert "no change: shipment 1 is already checked" in capsys.readouterr().out


def test_uncheck_withdraws_the_check_and_says_whose_it_is(capsys):
    bobs = {**SHIP, "checked_by": 8, "checked_by_detail": {"username": "bob"}}
    c = Stub(**{"order/so/shipment/": [bobs]})
    cmd_so.run(c, parse("shipment-check", "SO-0012", "--shipment", "1", "--uncheck"))
    assert c.writes[0]["payload"] == {"checked_by": None}
    assert c.writes[0]["target"] == (
        "SO SO-0012 (Globex) shipment 1: withdraw the check by bob")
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
        "target": "SO SO-0012: complete 1 line(s), 1 shipment(s) sent: In Progress -> "
                  "Shipped; run `so complete` again for Complete",
        "record_url": "order/so/72/"}]


def test_complete_reports_the_resulting_status(capsys):
    c = Stub(apply=True, **{"order/so-line/": [LINE], "order/so/shipment/": [SENT],
                            "order/so/72/": {"status_text": "Complete", "status": 30}})
    cmd_so.run(c, parse("complete", "SO-0012"))
    assert "status: Complete" in capsys.readouterr().out


def test_the_servers_name_for_completing_short_is_no_flag():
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
                "order/so-extra-line/": [{"pk": 89, "reference": "Packing", "quantity": 1.0,
                                          "price": 9.0, "price_currency": "EUR"}]})
    cmd_so.run(c, parse("show", "SO-0012"))
    out = capsys.readouterr().out
    header = next(ln for ln in out.splitlines() if ln.startswith("pk") and "state" in ln)
    row = next(ln for ln in out.splitlines() if ln.startswith("91"))
    assert header.split() == ["pk", "ref", "state", "items", "checked", "by", "shipped",
                              "delivered", "tracking", "invoice"]
    assert row.split() == ["91", "1", "checked", "2", "alice", "TRKAAA1"]
    extra = out.splitlines().index("extra lines:")
    assert [ln.split() for ln in out.splitlines()[extra + 1:extra + 3]] == [
        ["pk", "reference", "qty", "price", "currency"], ["89", "Packing", "1", "9", "EUR"]]


def test_show_says_nothing_of_extra_lines_where_there_are_none(capsys):
    cmd_so.run(Stub(), parse("show", "SO-0012"))
    assert "extra lines" not in capsys.readouterr().out


def test_show_as_json_holds_the_extra_lines(capsys):
    extra = {"pk": 89, "order": 72, "reference": "Packing"}
    c = Stub(**{"order/so-line/": [LINE], "order/so-extra-line/": [extra]})
    cmd_so.run(c, parse("show", "SO-0012", "--json"))
    assert json.loads(capsys.readouterr().out) == {
        **SO, "lines": [LINE], "shipments": [SHIP], "extra_lines": [extra]}
    assert ("order/so-extra-line/", {"order": 72}) in c.lists


# -- sending a shipment that nobody has checked ------------------------------

UNCHECKED = {"order/so/shipment/": [{**SHIP, "checked_by": None, "checked_by_detail": None}]}
REQUIRES_CHECK = "settings/global/SALESORDER_SHIPMENT_REQUIRES_CHECK/"


@pytest.mark.parametrize("answer", [{"value": False}, {"value": "False"}])
def test_an_unchecked_shipment_is_sent_only_when_that_is_said(answer):
    c = Stub(**UNCHECKED, **{REQUIRES_CHECK: answer})
    run_ship(c, "--unchecked")
    assert c.writes[0]["payload"] == {"shipment_date": "2003-09-09"}
    assert c.writes[0]["target"] == (
        "SO SO-0012 (Globex) shipment 1: send 2 item(s) on 2003-09-09, tracking TRKAAA1, not "
        "checked")


@pytest.mark.parametrize("answer, message", [
    ({"value": True}, "this server sends no shipment that has not been checked "
     "(SALESORDER_SHIPMENT_REQUIRES_CHECK); have it checked with `so shipment-check` first"),
    (None, "this server may send no shipment that has not been checked: its setting "
     "SALESORDER_SHIPMENT_REQUIRES_CHECK cannot be read; have it checked with `so "
     "shipment-check` first"),
])
def test_an_unchecked_shipment_is_held_to_the_servers_own_setting(answer, message):
    c = Stub(**UNCHECKED, **{REQUIRES_CHECK: answer})
    with pytest.raises(CliError) as e:
        run_ship(c, "--unchecked")
    assert str(e.value) == message
    assert c.writes == []


def test_unchecked_makes_no_difference_to_a_checked_shipment():
    """The setting is not read either."""
    class NoSettings(Stub):
        def get_or_none(self, url):
            assert url != REQUIRES_CHECK
            return super().get_or_none(url)

    c = NoSettings()
    run_ship(c, "--unchecked")
    assert c.writes[0]["target"] == (
        "SO SO-0012 (Globex) shipment 1: send 2 item(s) on 2003-09-09, tracking TRKAAA1")


# -- what a despatch says of itself ------------------------------------------

def test_ship_says_when_there_is_no_tracking_number_and_no_customer_to_name():
    c = Stub(**{"order/so/shipment/": [{**SHIP, "tracking_number": ""}], "company/531/": None})
    run_ship(c, "--no-tracking")
    assert c.writes[0]["target"] == (
        "SO SO-0012 shipment 1: send 2 item(s) on 2003-09-09, no tracking number")


def test_ship_dated_before_the_order_was_issued_says_so():
    """The server sets the issue date anew each time an order comes off
    hold, so goods may well have left before it."""
    c = Stub()
    cmd_so.run(c, parse("shipment-ship", "SO-0012", "--shipment", "1", "--date", "2003-09-02",
                        "--tracking", "TRKBBB2"))
    assert c.writes[0]["payload"] == {"shipment_date": "2003-09-02",
                                      "tracking_number": "TRKBBB2"}
    assert c.writes[0]["target"] == (
        "SO SO-0012 (Globex) shipment 1: send 2 item(s) on 2003-09-02, before the order was "
        "issued (2003-09-05), tracking TRKBBB2")


def test_ship_names_a_variant_and_the_part_it_was_ordered_as(capsys):
    red = {**item("Q390"), "part": 436, "part_detail": {"name": "GADGET-RED"}}
    line = {"pk": 81, "part": 435, "part_detail": {"name": "GADGET"}}
    c = Stub(**{"order/so/shipment/": [{**SHIP, "allocated_items": 1}],
                "order/so-allocation/": [red], "order/so-line/": [line]})
    run_ship(c)
    assert capsys.readouterr().out.splitlines()[:2] == [
        "sending 1 item(s): 1 OK", "  1 of GADGET-RED (for GADGET): Q390"]
