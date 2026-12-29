"""Offline tests for the shipment life cycle, order completion and the
concession rule (validate.py).

Each refusal asserts the whole message, so a rule that changes meaning or
is quietly dropped fails here. The later sections run the order's own verbs
through the command: what the server would get wrong or store differently,
what a policy is told, and what the log holds of a shipment sent."""

import datetime as dt
import itertools

import pytest
from support import Recorder, applied, lost, refusal, sent

from inventree_cli import CliError
from inventree_cli import validate as v
from inventree_cli.api import LIST_ALL
from inventree_cli.config import Config
from inventree_cli.testing import FakeClient, run

TODAY = dt.date(2003, 9, 23)

SO = {"pk": 72, "reference": "SO-0012", "status": 15, "issue_date": "2003-09-05"}
SHIP = {"pk": 91, "order": 72, "reference": "1", "shipment_date": None,
        "delivery_date": None, "checked_by": None, "tracking_number": "",
        "allocated_items": 2}
CHECKED = {**SHIP, "checked_by": 7, "checked_by_detail": {"username": "alice"}}
SENT = {**CHECKED, "shipment_date": "2003-09-09", "tracking_number": "TRKAAA1"}
USER = {"pk": 7, "username": "alice"}


def err(fn, *args, **kw):
    with pytest.raises(CliError) as e:
        fn(*args, **kw)
    return str(e.value)


PKS = itertools.count(701)  # clear of the pks the tests name


def alloc(serial, status=10, **item):
    """An allocation of one serialised stock item, each its own."""
    pk = next(PKS)
    return {"pk": 95, "line": 81, "item": pk, "serial": serial, "quantity": 1, "part": 435,
            "part_detail": {"name": "GADGET-A"},
            "item_detail": {"pk": pk, "serial": serial, "quantity": 1, "status": status,
                            "in_stock": True, "is_building": False, **item}}


def bulk(quantity, held, pk=605, **item):
    """An allocation of unserialised stock, and what the item holds now."""
    return {"pk": 96, "line": 81, "item": pk, "serial": None, "quantity": quantity,
            "part": 435, "part_detail": {"name": "GADGET-A"},
            "item_detail": {"pk": pk, "serial": None, "quantity": held, "status": 10,
                            "in_stock": True, "is_building": False, **item}}


ALLOCS = [alloc("Q341"), alloc("Q342")]


# -- order states ---------------------------------------------------------

def test_the_states_an_order_is_open_or_held_in():
    assert v.SO_OPEN == v.SO_EDITABLE == {10, 15, 25}
    assert {10, 15} == v.SO_HOLDABLE
    assert [v.SO_STATUS[s] for s in (v.SO_PENDING, v.SO_IN_PROGRESS, v.SO_SHIPPED,
                                     v.SO_ON_HOLD, v.SO_COMPLETE)] == [
        "Pending", "In Progress", "Shipped", "On Hold", "Complete"]


# -- shipment state -------------------------------------------------------

def test_shipment_state():
    assert v.shipment_state(SHIP) == "pending"
    assert v.shipment_state(CHECKED) == "checked"
    assert v.shipment_state(SENT) == "shipped"
    assert v.shipment_state({**SENT, "delivery_date": "2003-09-24"}) == "delivered"
    assert v.shipment_state({**SHIP, "delivery_date": "2003-09-24"}) == "inconsistent"


# -- tracking number ------------------------------------------------------

def test_tracking_accepted():
    assert v.check_tracking(" TRKAAA1 ") == "TRKAAA1"
    assert v.check_tracking("AB/cd.e_f-g") == "AB/cd.e_f-g"
    # as a carrier prints it, and the two numbers of a shipment of two parcels
    assert v.check_tracking("1234 5678 9012") == "1234 5678 9012"
    assert v.check_tracking("-TRKAAA1; TRKBBB2") == "-TRKAAA1; TRKBBB2"
    assert v.check_tracking("Z" * 100) == "Z" * 100


def test_tracking_refused():
    assert err(v.check_tracking, "  ") == \
        "--tracking is empty; give the number, or leave it out"
    assert err(v.check_tracking, None) == \
        "--tracking is empty; give the number, or leave it out"
    assert err(v.check_tracking, "Z" * 101) == \
        "tracking number is 101 characters; InvenTree allows 100"


def test_a_tracking_number_is_on_one_line():
    data = server(**{"order/so/shipment/": [OPEN_SHIP]})
    assert refusal("so", "shipment-set", "pk:72", "--shipment", "1", "--tracking", "A1\nB2",
                   data=data) == (
        "tracking_number holds a line break. The server removes line breaks, tabs and control "
        "characters from text and still reports success, so this is not sent: put the text on "
        "one line")


# -- shipment-set ---------------------------------------------------------

def test_set_tracking_before_despatch():
    assert v.check_shipment_set(SO, SHIP, "TRKAAA1", None, TODAY) == \
        {"tracking_number": "TRKAAA1"}
    assert v.check_shipment_set(SO, {**SHIP, "tracking_number": "OLD1"}, "TRKAAA1",
                                None, TODAY) == {"tracking_number": "TRKAAA1"}


def test_set_tracking_unchanged_is_a_no_op():
    assert v.check_shipment_set(SO, {**SHIP, "tracking_number": "TRKAAA1"},
                                " TRKAAA1 ", None, TODAY) is None


def test_set_tracking_after_despatch():
    assert v.check_shipment_set(SO, {**SENT, "tracking_number": ""}, "TRKAAA1",
                                None, TODAY) == {"tracking_number": "TRKAAA1"}
    assert err(v.check_shipment_set, SO, SENT, "TRKBBB2", None, TODAY) == \
        "shipment 1 was sent with tracking number 'TRKAAA1'; give --replace to replace it"
    assert v.check_shipment_set(SO, SENT, "TRKBBB2", None, TODAY, replace=True) == \
        {"tracking_number": "TRKBBB2"}
    assert v.check_shipment_set(SO, SENT, "TRKAAA1", None, TODAY) is None
    assert v.check_shipment_set(SO, SENT, "TRKAAA1", None, TODAY, replace=True) is None


def test_set_delivery_date():
    assert v.check_shipment_set(SO, SENT, None, "2003-09-23", TODAY) == \
        {"delivery_date": "2003-09-23"}
    assert v.check_shipment_set(SO, SENT, None, "2003-09-09", TODAY) == \
        {"delivery_date": "2003-09-09"}


def test_set_tracking_and_delivery_together():
    sent = {**SENT, "tracking_number": ""}
    assert v.check_shipment_set(SO, sent, "TRKAAA1", "2003-09-16", TODAY) == \
        {"tracking_number": "TRKAAA1", "delivery_date": "2003-09-16"}


def test_set_delivery_date_refusals():
    assert err(v.check_shipment_set, SO, CHECKED, None, "2003-09-16", TODAY) == \
        "shipment 1 has not been sent; a delivery date is recorded after despatch"
    assert err(v.check_shipment_set, SO, SENT, None, "2003-09-05", TODAY) == \
        "delivery date 2003-09-05 is before the shipment date 2003-09-09"
    assert err(v.check_shipment_set, SO, SENT, None, "2003-09-24", TODAY) == \
        "delivery date 2003-09-24 is in the future"
    assert err(v.check_shipment_set, SO, SENT, None, "23/09/2003", TODAY) == \
        "delivery date must be YYYY-MM-DD, got '23/09/2003'"
    delivered = {**SENT, "delivery_date": "2003-09-23"}
    assert err(v.check_shipment_set, SO, delivered, None, "2003-09-16", TODAY) == \
        "shipment 1 records delivery on 2003-09-23; give --replace to replace it"
    assert v.check_shipment_set(SO, delivered, None, "2003-09-23", TODAY) is None


def test_a_corrected_delivery_date_is_held_to_the_same_rules():
    delivered = {**SENT, "delivery_date": "2003-09-23"}
    assert v.check_shipment_set(SO, delivered, None, "2003-09-16", TODAY, replace=True) == \
        {"delivery_date": "2003-09-16"}
    assert err(v.check_shipment_set, SO, delivered, None, "2003-09-05", TODAY, replace=True) == \
        "delivery date 2003-09-05 is before the shipment date 2003-09-09"
    assert err(v.check_shipment_set, SO, delivered, None, "2003-09-24", TODAY, replace=True) == \
        "delivery date 2003-09-24 is in the future"
    assert err(v.check_shipment_set, SO, CHECKED, None, "2003-09-16", TODAY, replace=True) == \
        "shipment 1 has not been sent; a delivery date is recorded after despatch"


def test_the_address_of_a_sent_shipment_is_changed_only_with_replace():
    order = {**SO, "customer": 532}
    assert v.check_shipment_set(order, SHIP, None, None, TODAY, address=ADDRESS) == \
        {"shipment_address": 216}
    assert err(v.check_shipment_set, order, SENT, None, None, TODAY, address=ADDRESS) == \
        "shipment 1 has been sent; give --replace to change its address"
    assert v.check_shipment_set(order, SENT, None, None, TODAY, address=ADDRESS,
                                replace=True) == {"shipment_address": 216}


def test_a_recorded_tracking_number_is_corrected_with_old_and_new_shown(capsys):
    argv = ("so", "shipment-set", "pk:72", "--shipment", "1", "--tracking", "TRKBBB2")
    data = server(**{"order/so/shipment/": [SENT]})
    assert refusal(*argv, data=data) == (
        "shipment 1 was sent with tracking number 'TRKAAA1'; give --replace to replace it")
    assert sent(*argv, "--replace", data=data) == (
        "so.shipment-set", "PATCH", "order/so/shipment/91/", {"tracking_number": "TRKBBB2"})
    assert capsys.readouterr().out.splitlines()[0] == "tracking_number: 'TRKAAA1' -> 'TRKBBB2'"


def test_set_never_touches_the_shipment_date():
    for tracking, delivery in (("TRKAAA1", None), (None, "2003-09-23"),
                               ("TRKAAA1", "2003-09-23")):
        payload = v.check_shipment_set(SO, {**SENT, "tracking_number": ""}, tracking,
                                       delivery, TODAY)
        assert "shipment_date" not in payload and "checked_by" not in payload


def test_set_refusals():
    assert err(v.check_shipment_set, SO, SHIP, None, None, TODAY) == "nothing to set"
    assert err(v.check_shipment_set, SO, {**SHIP, "order": 79}, "1", None, TODAY) == \
        "shipment 1 is not on SO-0012"
    assert err(v.check_shipment_set, {**SO, "status": 40}, SHIP, "1", None, TODAY) == \
        "SO-0012 is Cancelled; its shipment details are changed in the web UI"
    assert err(v.check_shipment_set, SO, {**SHIP, "delivery_date": "2003-09-23"}, "1",
               None, TODAY) == \
        "shipment 1 has a delivery date but no shipment date; take that date off first (`so " \
        "shipment-set --clear delivery-date`)"
    assert err(v.check_shipment_set, SO, SHIP, " ", None, TODAY) == \
        "--tracking is empty; give the number, or leave it out"


@pytest.mark.parametrize("status", [10, 15, 20, 25, 30])
def test_shipment_details_are_recorded_from_the_first_draft_of_an_order(status):
    assert v.check_shipment_set({**SO, "status": status}, SHIP, "TRKAAA1", None, TODAY) == \
        {"tracking_number": "TRKAAA1"}


def test_set_allowed_on_a_completed_order():
    done = {**SO, "status": 30}
    assert v.check_shipment_set(done, SENT, None, "2003-09-23", TODAY) == \
        {"delivery_date": "2003-09-23"}


# -- shipment-check -------------------------------------------------------

def test_check():
    assert v.check_shipment_check(SO, SHIP, USER) == {"checked_by": 7}
    assert v.check_shipment_check(SO, CHECKED, USER) is None


def test_check_refusals():
    assert err(v.check_shipment_check, SO, {**SHIP, "allocated_items": 0}, USER) == \
        "shipment 1 has no stock allocated; there is nothing to check"
    assert err(v.check_shipment_check, SO, SENT, USER) == \
        "shipment 1 has already been sent"
    assert err(v.check_shipment_check, {**SO, "status": 30}, SHIP, USER) == \
        "SO-0012 is Complete; a shipment is checked while the order is Pending, In Progress " \
        "or On Hold"
    assert err(v.check_shipment_check, SO, {**SHIP, "order": 79}, USER) == \
        "shipment 1 is not on SO-0012"
    other = {**CHECKED, "checked_by": 8, "checked_by_detail": {"username": "bob"}}
    assert err(v.check_shipment_check, SO, other, USER) == \
        "shipment 1 was checked by bob; withdraw that check first (--uncheck) to check it as yourself"


def test_uncheck():
    assert v.check_shipment_check(SO, CHECKED, USER, uncheck=True) == {"checked_by": None}
    assert v.check_shipment_check(SO, SHIP, USER, uncheck=True) is None
    assert err(v.check_shipment_check, SO, SENT, USER, True) == \
        "shipment 1 has already been sent"


# -- shipment-ship --------------------------------------------------------

def ship(shipment=None, allocs=None, date="2003-09-09", tracking=None, no_tracking=False,
         delivery=None, accepted=None, so=None):
    return v.check_shipment_ship(
        so or SO, shipment or {**CHECKED, "tracking_number": "TRKAAA1"},
        ALLOCS if allocs is None else allocs, date, tracking, no_tracking, delivery,
        accepted, TODAY)


def test_ship_payload():
    assert ship() == {"shipment_date": "2003-09-09"}
    assert ship(tracking="TRKAAA1") == {"shipment_date": "2003-09-09"}
    assert ship(tracking="TRKBBB2") == \
        {"shipment_date": "2003-09-09", "tracking_number": "TRKBBB2"}
    assert ship(shipment=CHECKED, tracking="TRKAAA1") == \
        {"shipment_date": "2003-09-09", "tracking_number": "TRKAAA1"}
    assert ship(delivery="2003-09-23") == \
        {"shipment_date": "2003-09-09", "delivery_date": "2003-09-23"}
    assert ship(shipment=CHECKED, no_tracking=True) == {"shipment_date": "2003-09-09"}
    assert ship(date="2003-09-05") == {"shipment_date": "2003-09-05"}
    assert ship(date="2003-09-23") == {"shipment_date": "2003-09-23"}
    assert ship(date=None) == {"shipment_date": "2003-09-23"}


def test_ship_state_refusals():
    assert err(ship, shipment={**SHIP, "tracking_number": "1"}) == \
        "shipment 1 has not been checked; have it checked with `so shipment-check`, or give " \
        "--unchecked to send it with no check on record"
    done = "shipment 1 is already sent, on 2003-09-09; there is nothing to do"
    assert err(ship, shipment=SENT) == done
    # a despatch that is run again once the order is closed as well
    assert err(ship, shipment=SENT, so={**SO, "status": 30}) == done
    assert err(ship, so={**SO, "status": 20}) == \
        "SO-0012 is Shipped; only the shipment of an In Progress order is sent"
    assert err(ship, so={**SO, "status": 10}) == \
        "SO-0012 is Pending; only the shipment of an In Progress order is sent; issue it first " \
        "(`so issue`)"
    assert err(ship, so={**SO, "status": 25}) == \
        "SO-0012 is On Hold; only the shipment of an In Progress order is sent; it was stopped " \
        "on purpose. Once that is settled, `so issue` takes it off hold"
    assert err(ship, shipment={**CHECKED, "order": 79, "tracking_number": "1"}) == \
        "shipment 1 is not on SO-0012"


def test_ship_allocation_refusals():
    base = {**CHECKED, "tracking_number": "TRKAAA1"}
    assert err(ship, shipment={**base, "allocated_items": 0}, allocs=[]) == \
        "shipment 1 has no stock allocated; allocate it first (`so allocate`)"
    assert err(ship, allocs=[]) == \
        "shipment 1 has no stock allocated; allocate it first (`so allocate`)"
    assert err(ship, shipment={**base, "allocated_items": 3}) == \
        "shipment 1: the server counts 3 allocated item(s) but 2 allocation record(s) were read"


def test_ship_tracking_refusals():
    assert err(ship, shipment=CHECKED) == \
        "shipment 1 has no tracking number; give --tracking, or --no-tracking if there is none"
    assert err(ship, shipment=CHECKED, tracking="TRKAAA1", no_tracking=True) == \
        "--tracking and --no-tracking contradict each other"
    assert ship(tracking="AB CD") == {"shipment_date": "2003-09-09", "tracking_number": "AB CD"}


def test_ship_date_refusals():
    assert err(ship, date="2003-09-24") == "shipment date 2003-09-24 is in the future"
    assert err(ship, date="yesterday") == "shipment date must be YYYY-MM-DD, got 'yesterday'"
    assert err(ship, delivery="2003-09-05") == \
        "delivery date 2003-09-05 is before the shipment date 2003-09-09"
    assert err(ship, delivery="2003-09-24") == "delivery date 2003-09-24 is in the future"


def test_a_despatch_before_the_order_was_issued_is_noted():
    """The server sets the issue date anew on every issue, also when an
    order comes off hold (1.7.7 source, 2026-12-26)."""
    assert ship(date="2003-09-02") == {"shipment_date": "2003-09-02"}
    assert v.before_issue_note(SO, "2003-09-02") == \
        ", before the order was issued (2003-09-05)"
    assert v.before_issue_note(SO, "2003-09-05") == ""
    assert v.before_issue_note({**SO, "issue_date": None}, "2003-09-02") == ""


UNLESS = "; if a recorded decision releases it, give --accept-status {} --concession <its reference>"


def test_ship_refuses_stock_that_is_not_ok():
    bad = ALLOCS + [alloc("Q343", 55), alloc("Q344", 65)]
    base = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 4}
    assert err(ship, shipment=base, allocs=bad) == \
        f"cannot send: Q343 is damaged, not OK{UNLESS.format('damaged')}; Q344 is rejected, not OK"


def test_ship_concession_releases_only_the_accepted_status():
    damaged = v.STOCK_STATUS["damaged"]
    mixed = ALLOCS + [alloc("Q343", damaged)]
    base = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 3}
    assert ship(shipment=base, allocs=mixed, accepted=damaged) == {"shipment_date": "2003-09-09"}
    both = mixed + [alloc("Q344", v.STOCK_STATUS["rejected"])]
    base4 = {**base, "allocated_items": 4}
    assert err(ship, shipment=base4, allocs=both, accepted=damaged) == \
        "cannot send: Q344 is rejected; only OK or damaged stock is accepted here"
    attention = v.STOCK_STATUS["attention"]
    assert err(ship, shipment=base, allocs=mixed, accepted=attention) == \
        "cannot send: Q343 is damaged; only OK or attention stock is accepted here"


def test_ship_refuses_unfinished_or_missing_stock():
    base = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 1}
    assert err(ship, shipment=base, allocs=[alloc("Q341", is_building=True)]) == \
        "cannot send: Q341 is still in production"
    assert err(ship, shipment=base, allocs=[alloc("Q341", in_stock=False)]) == \
        "cannot send: Q341 is not in stock"
    assert err(ship, shipment=base, allocs=[{"pk": 95, "item": 601, "serial": "Q341"}]) == \
        "cannot send: Q341 has no stock item detail"


def test_ship_refuses_stock_that_no_longer_holds_what_is_allocated():
    """The server sends what the item holds and still counts the whole
    allocation as shipped (1.7.7 source, read 2026-12-25)."""
    one = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 1}
    two = {**one, "allocated_items": 2}
    assert err(ship, shipment=one, allocs=[bulk(10.0, 6.0)]) == \
        "cannot send: stock pk 605 holds 6, less than the 10 allocated to this shipment"
    # two lines that draw on one item
    assert err(ship, shipment=two, allocs=[bulk(4.0, 6.0), bulk(4.0, 6.0)]) == \
        "cannot send: stock pk 605 holds 6, less than the 8 allocated to this shipment"
    assert err(ship, shipment=two, allocs=[bulk(4.0, 6.0), alloc("Q345", quantity=0)]) == \
        "cannot send: Q345 holds 0, less than the 1 allocated to this shipment"
    assert ship(shipment=one, allocs=[bulk(6.0, 6.0)]) == {"shipment_date": "2003-09-09"}
    assert ship(shipment=two, allocs=[bulk(0.1, 0.3), bulk(0.2, 0.3)]) == \
        {"shipment_date": "2003-09-09"}
    assert ship(shipment=two, allocs=[bulk(4.0, 6.0), bulk(4.0, 6.0, pk=606)]) == \
        {"shipment_date": "2003-09-09"}


def test_ship_is_not_sent_by_the_concession_alone():
    damaged = v.STOCK_STATUS["damaged"]
    mixed = ALLOCS + [alloc("Q343", damaged)]
    base = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 3}
    assert err(ship, shipment={**base, "checked_by": None}, allocs=mixed, accepted=damaged) == \
        "shipment 1 has not been checked; have it checked with `so shipment-check`, or give " \
        "--unchecked to send it with no check on record"


# -- concession -----------------------------------------------------------

def test_concession_none_claimed():
    assert v.check_concession(None, None) is None


def test_concession_accepted():
    assert v.check_concession("damaged", "WAIVER-A") == 55
    assert v.check_concession(" Attention ", " WAIVER-A ") == 50
    assert v.check_concession("returned", "WAIVER-A") == 85


def test_concession_refusals():
    together = ("--accept-status and --concession go together: the status accepted "
                "and the reference of the record that says why")
    assert err(v.check_concession, "damaged", None) == together
    assert err(v.check_concession, "damaged", "  ") == together
    assert err(v.check_concession, None, "WAIVER-A") == together
    for status in ("ok", "rejected", "quarantined", "destroyed", "lost", "nonsense"):
        assert err(v.check_concession, status, "WAIVER-A") == \
            f"status {status!r} cannot be accepted under concession; only attention, damaged " \
            "or returned stock can be"


# -- allocation under a concession ---------------------------------------

AL_SO = {"pk": 72, "reference": "SO-0012", "status": 15}
AL_LINE = {"pk": 81, "order": 72, "part": 435, "quantity": 7, "allocated": 3, "shipped": 0}
AL_SHIP = {"pk": 91, "reference": "1", "order": 72, "shipment_date": None, "checked_by": None}


def stock(serial, status):
    return {"pk": next(PKS), "serial": serial, "part": 435, "in_stock": True,
            "status": status, "allocated": 0}


def test_allocate_concession():
    items = [stock("Q343", 55), stock("Q344", 55)]
    v.check_so_allocate(AL_SO, AL_LINE, AL_SHIP, items, 55)
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, items) == \
        f"cannot allocate: each of Q343, Q344 is damaged, not OK{UNLESS.format('damaged')}"
    v.check_so_allocate(AL_SO, AL_LINE, AL_SHIP, [stock("Q343", 85)], 85)
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP,
               [stock("Q343", 65)], 55) == \
        "cannot allocate: Q343 is rejected; only OK or damaged stock is accepted here"
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP,
               [stock("Q343", 75)], 55) == \
        "cannot allocate: Q343 is quarantined; only OK or damaged stock is accepted here"


def test_allocate_still_needs_room_on_the_line_under_a_concession():
    items = [stock(f"Q35{i}", 55) for i in range(5)]
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, items, 55) == \
        "5 item(s) given; line 81 needs 4 more"


def test_allocate_refused_into_a_checked_shipment():
    assert err(v.check_so_allocate, AL_SO, AL_LINE, {**AL_SHIP, "checked_by": 7},
               [stock("Q343", 10)]) == \
        "shipment 1 has been checked, and this allocation would change what was checked; " \
        "withdraw the check (`so shipment-check --uncheck`), allocate, then check it again"


# -- order completion -----------------------------------------------------

ACCEPT = ("if the rest will not be shipped, give --accept-short to close the order without it")
SHORT = (". Ship what is missing (`so shipment-add`); "
         f"{ACCEPT}")
NO_LINES = "; add one first (`so add-line`, or `so add-extra` for what is not stock)"


def line(shipped=7, quantity=7, **kw):
    return {"pk": 81, "part": 435, "quantity": quantity, "shipped": shipped,
            "part_detail": {"name": "GADGET-A"}, **kw}


def test_complete():
    assert v.check_so_complete(SO, [line()], [SENT]) == {"accept_incomplete": False}
    assert v.check_so_complete({**SO, "status": 20}, [line()], [SENT]) == \
        {"accept_incomplete": False}


def test_complete_refusals():
    assert err(v.check_so_complete, {**SO, "status": 30}, [line()], [SENT]) == \
        "SO SO-0012 is already Complete; there is nothing to do"
    assert err(v.check_so_complete, {**SO, "status": 30, "shipment_date": "2003-09-23"},
               [line()], [SENT]) == \
        "SO SO-0012 is already Complete, shipped 2003-09-23; there is nothing to do"
    assert err(v.check_so_complete, {**SO, "status": 40}, [line()], [SENT]) == \
        "SO-0012 is Cancelled; only an In Progress or Shipped order is completed"
    assert err(v.check_so_complete, {**SO, "status": 10}, [line()], [SENT]) == \
        "SO-0012 is Pending; only an In Progress or Shipped order is completed; issue it " \
        "first (`so issue`)"
    assert err(v.check_so_complete, {**SO, "status": 25}, [line()], [SENT]) == \
        "SO-0012 is On Hold; only an In Progress or Shipped order is completed; it was " \
        "stopped on purpose. Once that is settled, `so issue` takes it off hold"
    assert err(v.check_so_complete, SO, [line()], []) == \
        "SO-0012 has no shipments; add one with `so shipment-add`"
    assert err(v.check_so_complete, {**SO, "status": 20}, [line()], []) == \
        "SO-0012 has no shipments; complete it in the web UI"
    assert err(v.check_so_complete, SO, [line()], [SENT, {**SHIP, "reference": "2"}]) == \
        "shipment(s) 2 not sent; send them, or remove an unused shipment in the web UI"
    assert err(v.check_so_complete, SO, [line(shipped=3)], [SENT]) == \
        f"SO-0012 is short: line 81 GADGET-A 3 of 7 shipped{SHORT}"
    # nothing more is shipped on a Shipped order, nor is its line lowered
    assert err(v.check_so_complete, {**SO, "status": 20}, [line(shipped=3)], [SENT]) == \
        f"SO-0012 is short: line 81 GADGET-A 3 of 7 shipped; {ACCEPT}"
    assert err(v.check_so_complete, SO, [], [SENT]) == f"SO-0012 has no lines{NO_LINES}"
    assert err(v.check_so_complete, SO, [], []) == f"SO-0012 has no lines{NO_LINES}"


def test_an_order_with_nothing_to_ship_is_completed_without_a_shipment():
    virtual = line(shipped=0, part_detail={"name": "Design", "virtual": True})
    fee = {"pk": 89, "order": 72, "reference": "Repair", "quantity": 1}
    done = {"accept_incomplete": False}
    assert v.check_so_complete(SO, [virtual], []) == done
    assert v.check_so_complete(SO, [], [], [fee]) == done
    assert err(v.check_so_complete, SO, [virtual, line(shipped=0)], []) == \
        "SO-0012 has no shipments; add one with `so shipment-add`"
    # the server completes no order that has a shipment waiting
    assert err(v.check_so_complete, SO, [virtual], [SHIP]) == \
        "shipment(s) 1 not sent; send them, or remove an unused shipment in the web UI"


def test_complete_ignores_virtual_lines():
    virtual = line(shipped=0, part_detail={"name": "Packing", "virtual": True})
    assert v.check_so_complete(SO, [line(), virtual], [SENT]) == {"accept_incomplete": False}


def test_an_order_is_completed_short_only_when_that_is_asked_for():
    virtual = line(shipped=0, part_detail={"name": "Packing", "virtual": True})
    part_sent = [line(), line(pk=82, shipped=3), virtual]
    assert v.so_short_lines(part_sent) == ["line 82 GADGET-A 3 of 7 shipped"]
    for status in (15, 20):
        order = {**SO, "status": status}
        assert v.check_so_complete(order, part_sent, [SENT], accept_short=True) == {
            "accept_incomplete": True}
        assert v.check_so_complete(order, [line(), virtual], [SENT], accept_short=True) == {
            "accept_incomplete": False}
    # a shipment that waits is sent or removed first, whatever the flag
    assert err(v.check_so_complete, SO, part_sent, [SENT, {**SHIP, "reference": "2"}],
               accept_short=True) == \
        "shipment(s) 2 not sent; send them, or remove an unused shipment in the web UI"


def test_an_order_with_nothing_shipped_is_not_completed_short():
    """That would be a cancel, so no shipment is asked for either."""
    nothing = "nothing has been shipped on SO-0012; cancel it in the web UI"
    virtual = line(shipped=0, part_detail={"name": "Packing", "virtual": True})
    fee = {"pk": 89, "order": 72, "reference": "Repair", "quantity": 1}
    for ships in ([], [SENT]):
        assert err(v.check_so_complete, SO, [line(shipped=0)], ships, accept_short=True) == nothing
        # a service may have been delivered, and the tool cannot tell
        for lines, extra in (([line(shipped=0), virtual], []),
                             ([line(shipped=0), {**virtual, "shipped": 7}], []),
                             ([line(shipped=0)], [fee])):
            assert err(v.check_so_complete, SO, lines, ships, extra, accept_short=True) == \
                "nothing has been shipped on SO-0012; complete it in the web UI if the other " \
                "lines were delivered, else cancel it there"
    assert err(v.check_so_complete, SO, [line(shipped=0)], [SENT]) == \
        "SO-0012 is short: line 81 GADGET-A 0 of 7 shipped. Ship what is missing (`so " \
        "shipment-add`); if none of it will be shipped, " \
        "cancel SO-0012 in the web UI"
    # shipped, by a figure no shipment on record bears out: as without the flag
    assert err(v.check_so_complete, SO, [line(shipped=3)], [], accept_short=True) == \
        "SO-0012 has no shipments; add one with `so shipment-add`"


# -- summary --------------------------------------------------------------

def test_summarise_allocations():
    assert v.summarise_allocations(ALLOCS) == "2 OK"
    assert v.summarise_allocations(ALLOCS + [alloc("a", 55), alloc("b", 55)]) == \
        "2 OK, 2 Damaged"
    assert v.summarise_allocations([alloc("a", 55), alloc("b", 65)]) == \
        "1 Damaged, 1 Rejected"
    assert v.summarise_allocations([]) == ""


# -- header, lines and issue, through the command -------------------------

GLOBEX = {"pk": 532, "name": "Globex", "is_customer": True, "active": True}
GADGET = {"pk": 435, "name": "GADGET-A", "active": True, "salable": True}
CODES = [{"pk": 301, "code": "P-1"}, {"pk": 302, "code": "P-2"}]
SO_LINE = {"pk": 81, "order": 72, "part": 435, "quantity": 7,
           "part_detail": {"name": "GADGET-A"}}


def server(order={}, **more):
    return {"order/so/72/": {**SO, **order}, "part/435/": GADGET, "company/532/": GLOBEX,
            "project-code/": CODES, "order/so-line/": [SO_LINE], **more}


SET = ("so", "set", "pk:72")
ADD_LINE = ("so", "add-line", "pk:72", "--part", "pk:435", "--quantity")
ISSUE = ("so", "issue", "pk:72")
CREATE = ("so", "create", "--customer", "pk:532", "--reference", "SO-0013", "--project-code")


def test_so_set_sends_only_what_differs(capsys):
    assert sent(*SET, "--description", "Spares", "--target", "2999-01-01",
                "--customer-reference", "GLX-0007",
                data=server({"description": "Spares"})) == (
        "so.set", "PATCH", "order/so/72/",
        {"target_date": "2999-01-01", "customer_reference": "GLX-0007"})
    assert capsys.readouterr().out.splitlines()[:3] == [
        "target_date: None -> '2999-01-01'", "customer_reference: None -> 'GLX-0007'",
        "target:  SO SO-0012 (In Progress): target_date, customer_reference"]


def test_so_set_that_changes_nothing_is_not_sent(capsys):
    policy = Recorder()
    run(FakeClient(policy, **server({"description": "Spares"})), *SET,
        "--description", " Spares ")
    assert policy.seen == []
    assert capsys.readouterr().out == "no change: SO-0012 already reads as given\n"


@pytest.mark.parametrize("given", ["P-2", "302"])
def test_so_create_takes_a_project_code_by_label_or_pk(given):
    assert sent(*CREATE, given, data=server()) == (
        "so.create", "POST", "order/so/",
        {"customer": 532, "reference": "SO-0013", "description": "",
         "customer_reference": "", "responsible": 1, "project_code": 302})


def test_so_add_line(capsys):
    assert sent(*ADD_LINE, "2", data=server()) == (
        "so.add-line", "POST", "order/so-line/", {"order": 72, "part": 435, "quantity": 2.0})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012 (In Progress): line GADGET-A x 2 with no price; the order already has line 81 for this part (7)")
    assert sent(*ADD_LINE, "2", "--price", "12.5", "--currency", "GBP",
                data=server(**{"order/so-line/": []}))[3] == {
        "order": 72, "part": 435, "quantity": 2.0, "sale_price": 12.5,
        "sale_price_currency": "GBP"}
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012 (In Progress): line GADGET-A x 2 at 12.5 GBP")


def test_a_further_line_for_a_part_says_which_is_the_same_again(capsys):
    held = {**SO_LINE, "sale_price": 12.5, "sale_price_currency": "GBP"}
    data = server(**{"order/so-line/": [held]})
    c = FakeClient(Recorder(), **data)
    run(c, *ADD_LINE, "7", "--price", "12.5", "--currency", "GBP")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012 (In Progress): line GADGET-A x 7 at 12.5 GBP; the order already has line 81 for "
        "this part (7), identical")
    assert ("order/so-line/", {"order": 72}) in c.lists


def test_so_issue(capsys):
    client = FakeClient(Recorder(), **server({"status": 10}))
    run(client, *ISSUE)
    assert client.lists == [("order/so-line/", {"order": 72})]
    (event, given), = client.policy.seen
    assert (event, given["method"], given["url"], given["payload"]) == (
        "so.issue", "POST", "order/so/72/issue/", {})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012 (Pending) -> In Progress; the server replaces its issue date, "
        "2003-09-05, with today's")
    # an order that comes off hold is seen to have been on hold
    run(FakeClient(**server({"status": 25, "issue_date": None})), *ISSUE)
    assert target(capsys) == "target:  SO SO-0012 (On Hold) -> In Progress"


@pytest.mark.parametrize("argv, change, message", [
    (SET, {}, "nothing to set"),
    ((*SET, "--description", "Spares"), {"order": {"status": 40}},
     "SO SO-0012 is Cancelled; it can only be edited while Pending, In Progress, Shipped or On "
     "Hold"),
    ((*CREATE, "P-9"), {}, "project code 'P-9' not found (tried as code)"),
    ((*CREATE, "302"), {"project-code/": [*CODES, {"pk": 303, "code": "302"}]},
     "project code '302' is ambiguous: code matches pk 303 (302), and pk 302 is P-2. "
     "Use pk:<n>"),
    ((*ADD_LINE, "2", "--price", "-1"), {}, "price must not be negative"),
    ((*ADD_LINE, "2"), {"order": {"status": 30}},
     "SO SO-0012 is Complete; the quantities of a closed order are fixed, and it takes no new "
     "part line"),
    (ISSUE, {}, "SO SO-0012 is already In Progress, issued 2003-09-05; there is nothing to do"),
    (ISSUE, {"order": {"status": 20}},
     "SO SO-0012 is Shipped; only a Pending or On Hold order can be issued"),
    (ISSUE, {"order": {"status": 10}, "order/so-line/": []}, f"SO SO-0012 has no lines{NO_LINES}"),
])
def test_so_writes_that_are_refused(argv, change, message):
    assert refusal(*argv, data=server(**change)) == message


@pytest.mark.parametrize("argv, status, answer, wrote, printed", [
    ((*SET, "--description", "Spares"), 15, {"pk": 72, "description": "Spares"},
     ("PATCH", "order/so/72/", {"description": "Spares"}), "applied: pk 72"),
    ((*ADD_LINE, "2"), 15, {"pk": 82, "order": 72},
     ("POST", "order/so-line/", {"order": 72, "part": 435, "quantity": 2.0}),
     "applied: pk 82"),
    (ISSUE, 10, {}, ("POST", "order/so/72/issue/", {}), "applied: pk 72"),
])
def test_an_applied_so_write_logs_the_order_either_side(argv, status, answer, wrote, printed,
                                                         monkeypatch, capsys):
    before = {**SO, "status": status}
    after = {**before, "status_text": "as the server has it afterwards"}
    c = applied(monkeypatch, *argv, data=server({"status": status}), answer=answer,
                after={"order/so/72/": after})
    assert c.sent == [(*wrote, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(before, after)]
    assert capsys.readouterr().out.splitlines()[-1] == printed


# -- what the server would get wrong, through the command -------------------

LOOSE = {"pk": 605, "serial": None, "part": 435, "quantity": 0.3, "allocated": 0.1,
         "status": 10, "in_stock": True}
UNIT = {"pk": 603, "serial": "100", "part": 435, "quantity": 1, "allocated": 0,
        "status": 10, "in_stock": True}
OPEN_SHIP = {**SHIP, "allocated_items": 0}
ALLOCATE = ("so", "allocate", "pk:72", "--line", "81")
SET_LINE = ("so", "set-line", "pk:72", "--line", "81")
SHIP_IT = ("so", "shipment-ship", "pk:72", "--shipment", "1", "--date", "2003-09-09")
COMPLETE = ("so", "complete", "pk:72")
UNCHECK = ("so", "shipment-check", "pk:72", "--shipment", "1", "--uncheck")


def shipping(**more):
    return server(**{"order/so/shipment/": [OPEN_SHIP], **more})


def test_a_fractional_allocation_is_compared_as_the_server_holds_it():
    line = {**AL_LINE, "quantity": 0.5, "allocated": 0.3}
    v.check_so_allocate_quantity(AL_SO, line, AL_SHIP, LOOSE, 0.2)
    assert err(v.check_so_allocate_quantity, AL_SO, line, AL_SHIP, LOOSE, 0.21) == \
        "stock pk 605 has 0.2 free; cannot allocate 0.21"
    assert err(v.check_so_allocate_quantity, AL_SO, {**line, "allocated": 0.4}, AL_SHIP, LOOSE,
               0.2) == "line 81 needs 0.1 more; cannot allocate 0.2"
    data = shipping(**{"stock/605/": LOOSE, "order/so-line/": [{**SO_LINE, "allocated": 6.8}]})
    assert sent(*ALLOCATE, "--stock", "pk:605", "--quantity", "0.2", data=data)[3] == {
        "items": [{"line_item": 81, "stock_item": 605, "quantity": 0.2}], "shipment": 91}


def test_a_serial_is_looked_for_on_the_lines_part_first():
    """The server keeps serials apart per part unless set otherwise, so
    another part may carry the same one."""
    other = {**UNIT, "pk": 604, "part": 436}
    data = shipping(stock=None, **{
        "stock/": lambda part=None, **q: [UNIT] if part == 435 else [UNIT, other]})
    client = FakeClient(Recorder(), **data)
    run(client, *ALLOCATE, "--serials", "100")
    (event, given), = client.policy.seen
    assert given["payload"] == {
        "items": [{"line_item": 81, "stock_item": 603, "quantity": 1}], "shipment": 91}
    assert ("stock/", {"serial": "100", "part_detail": "true", "part": 435}) in client.lists


def test_the_lines_part_decides_between_the_holders_of_a_serial():
    other = {**UNIT, "pk": 604, "part": 436}
    assert v.check_so_serial(AL_LINE, "100", [other, UNIT]) == UNIT
    # one holder on another part, or under serials kept unique overall: refused
    # afterwards as the wrong part
    assert v.check_so_serial(AL_LINE, "100", [other]) == other
    assert v.check_so_serial(AL_LINE, "100", []) is None
    assert err(v.check_so_serial, AL_LINE, "100", [UNIT, other, {**UNIT, "pk": 606}]) == \
        "serial '100' names 2 stock items for line 81 (pk 603, 606); allocate the one " \
        "meant in the web UI"
    assert err(v.check_so_serial, AL_LINE, "100", [other, {**other, "pk": 607}]) == \
        "serial '100' names 2 stock items for line 81 (pk 604, 607); allocate the one " \
        "meant in the web UI"


def test_a_serial_that_a_variant_carries_as_well_is_not_guessed():
    """A variant fills the line as well as its own part does, so the
    line's part no longer decides."""
    red, other = {**UNIT, "pk": 604, "part": 436}, {**UNIT, "pk": 607, "part": 499}
    assert v.check_so_serial(AL_LINE, "100", [red, other], {436}) == red
    assert v.check_so_serial(AL_LINE, "100", [UNIT, other], set()) == UNIT
    assert v.check_so_serial(AL_LINE, "100", [other], {436}) == other
    assert err(v.check_so_serial, AL_LINE, "100", [red, UNIT], {436}) == \
        "serial '100' names 2 stock items for line 81 (pk 604, 603); give the one meant as pk:<n>"
    assert err(v.check_so_serial, AL_LINE, "100", [red, {**red, "pk": 608, "part": 437}],
               {436, 437}) == \
        "serial '100' names 2 stock items for line 81 (pk 604, 608); give the one meant as pk:<n>"


@pytest.mark.parametrize("held, message", [
    # only on another part: the mismatch is named
    ({435: [], None: [{**UNIT, "pk": 604, "part": 436}]},
     "cannot allocate: 100 is part 436, not the line's part 435 or a variant of it"),
    ({435: [], None: []}, "stock item with serial 'serial:100' not found"),
    ({435: [UNIT, {**UNIT, "pk": 606}], None: []},
     "serial '100' names 2 stock items for line 81 (pk 603, 606); give the one meant as "
     "pk:<n>"),
])
def test_a_serial_that_names_no_one_item_of_the_part_is_refused(held, message):
    data = shipping(**{"stock/": lambda part=None, **q: held[part],
                       "part/436/": {"pk": 436, "variant_of": None}})
    assert refusal(*ALLOCATE, "--serials", "100", data=data) == message


# GADGET-RED is a variant of GADGET-A, and GADGET-RED-L of that one
VARIANTS = {"part/436/": {"pk": 436, "variant_of": 435},
            "part/437/": {"pk": 437, "variant_of": 436},
            "part/499/": {"pk": 499, "variant_of": None}}
RED = {**UNIT, "pk": 604, "serial": "Q390", "part": 436, "part_detail": {"name": "GADGET-RED"}}
TEMPLATE_LINE = {**SO_LINE, "part_detail": {"name": "GADGET-A"}}


def test_a_variant_of_the_lines_part_is_allocated_and_named(capsys):
    large = {**RED, "pk": 607, "serial": "Q391", "part": 437,
             "part_detail": {"name": "GADGET-RED-L"}}
    by_serial = {"Q390": [RED], "Q391": [large], "100": [UNIT]}
    data = shipping(**VARIANTS, **{
        "order/so-line/": [TEMPLATE_LINE], "stock/": lambda serial, **q: by_serial[serial]})
    assert sent(*ALLOCATE, "--serials", "Q390,100,Q391", data=data)[3] == {
        "items": [{"line_item": 81, "stock_item": pk, "quantity": 1} for pk in (604, 603, 607)],
        "shipment": 91}
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012 (In Progress): allocate Q390, 100, Q391 to line 81, shipment 1; Q390 is "
        "GADGET-RED, a variant of the line's part GADGET-A; Q391 is GADGET-RED-L, a variant of "
        "the line's part GADGET-A")


def test_a_quantity_of_a_variant_is_allocated_and_named(capsys):
    data = shipping(**VARIANTS, **{"order/so-line/": [TEMPLATE_LINE], "stock/605/": {
        **LOOSE, "part": 436, "part_detail": {"name": "GADGET-RED"}}})
    argv = (*ALLOCATE, "--stock", "pk:605", "--quantity", "0.2")
    assert sent(*argv, data=data)[3] == {
        "items": [{"line_item": 81, "stock_item": 605, "quantity": 0.2}], "shipment": 91}
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012 (In Progress): allocate 0.2 of stock pk 605 (GADGET-RED) to line 81, shipment 1; "
        "stock pk 605 is GADGET-RED, a variant of the line's part GADGET-A")
    data["stock/605/"]["part"] = 499
    assert refusal(*argv, data=data) == (
        "stock pk 605 is part 499, not the line's part 435 or a variant of it")


def test_the_variants_of_one_kind_are_named_together():
    line = {"part": 435, "part_detail": {"name": "GADGET-A"}}
    assert v.variant_note(line, [RED, {**RED, "pk": 608, "serial": "Q392"}, UNIT]) == \
        "; Q390, Q392 are GADGET-RED, a variant of the line's part GADGET-A"
    assert v.variant_note(line, [UNIT]) == ""
    assert v.variant_note({"part": 435}, [{"pk": 605, "part": 436}]) == \
        "; stock pk 605 is part 436, a variant of the line's part 435"


def test_a_serial_of_two_items_is_settled_by_its_pk(capsys):
    """The refusal has a way out: --serials takes pk:<n> as well."""
    twin = {**RED, "serial": "100"}
    data = shipping(**VARIANTS, **{"order/so-line/": [TEMPLATE_LINE], "stock/": [UNIT, twin],
                                   "stock/604/": twin, "stock/605/": LOOSE})
    assert refusal(*ALLOCATE, "--serials", "100", data=data) == (
        "serial '100' names 2 stock items for line 81 (pk 603, 604); give the one meant as "
        "pk:<n>")
    assert sent(*ALLOCATE, "--serials", "pk:604", data=data)[3] == {
        "items": [{"line_item": 81, "stock_item": 604, "quantity": 1}], "shipment": 91}
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012 (In Progress): allocate 100 (pk 604) to line 81, shipment 1; 100 is GADGET-RED, "
        "a variant of the line's part GADGET-A")
    assert refusal(*ALLOCATE, "--serials", "pk:605", data=data) == (
        "cannot allocate: stock pk 605 has no serial number; give it with --stock and --quantity")


# -- the shipment stock goes into where none is named -------------------------

def test_stock_goes_into_the_one_unsent_shipment():
    """The first has gone, and 2 is the one being packed."""
    second = {**OPEN_SHIP, "pk": 92, "reference": "2"}
    data = shipping(**{"order/so/shipment/": [SENT, second], "stock/": [UNIT]})
    assert sent(*ALLOCATE, "--serials", "100", data=data)[3]["shipment"] == 92
    data["order/so/shipment/"] = [OPEN_SHIP, second]
    assert refusal(*ALLOCATE, "--serials", "100", data=data) == (
        "SO-0012 has 2 unsent shipments (1, 2); give --shipment")
    assert sent(*ALLOCATE, "--serials", "100", "--shipment", "1",
                data=data)[3]["shipment"] == 91
    for none in ([], [SENT]):
        data["order/so/shipment/"] = none
        assert refusal(*ALLOCATE, "--serials", "100", data=data) == (
            "SO-0012 has no unsent shipment; add one with `so shipment-add`")
    # not advice that shipment-add would refuse
    data["order/so/72/"] = {**SO, "status": 20}
    assert refusal(*ALLOCATE, "--serials", "100", data=data) == (
        "SO SO-0012 is Shipped; stock is allocated while Pending, In Progress or On Hold")


def test_a_shipment_that_is_not_there_is_refused_with_those_that_are():
    argv = ("so", "shipment-check", "pk:72", "--shipment", "3")
    data = server(**{"order/so/shipment/": []})
    assert refusal(*argv, data=data) == (
        "SO-0012 has no shipment '3'; it has none. `so shipment-add` adds one")
    data["order/so/shipment/"] = [{**OPEN_SHIP, "reference": str(n)} for n in (1, 2)]
    assert refusal(*argv, data=data) == (
        "SO-0012 has no shipment '3'; it has 1, 2. `so shipment-add` adds one")
    data["order/so/72/"] = {**SO, "status": 30}
    assert refusal("so", "shipment-notes", *argv[2:], "--notes", "x", data=data) == (
        "SO-0012 has no shipment '3'; it has 1, 2")


def test_a_serial_given_twice_is_refused():
    data = shipping(**{"stock/": [UNIT]})
    assert refusal(*ALLOCATE, "--serials", "100, 100", data=data) == \
        "cannot allocate: 100 is listed twice"
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, [UNIT, UNIT]) == \
        "cannot allocate: 100 is listed twice"


@pytest.mark.parametrize("extra, message", [
    (("--stock", ""), "--stock needs --quantity"),
    (("--stock", "", "--quantity", "1"), "stock item reference '' is empty"),
    (("--serials", ""), "no stock items given"),
    (("--serials", "100", "--quantity", "1"),
     "--quantity goes with --stock; serials are counted"),
])
def test_an_empty_stock_reference_is_refused_not_read_as_absent(extra, message):
    assert refusal(*ALLOCATE, *extra, data=shipping()) == message


@pytest.mark.parametrize("line, message", [
    ("pk:abc", "line pk must be numeric, got 'abc'"),
    ("pk:9:5", "line pk must be numeric, got '9:5'"),
    ("pk:", "line reference 'pk:' is empty"),
    ("", "line reference '' is empty"),
    ("\N{SUPERSCRIPT TWO}", "part '\N{SUPERSCRIPT TWO}' not found (tried as IPN or name)"),
    ("82", "SO-0012 has no line with pk 82. A bare number is a line's pk: to name the "
           "line by its part, use ipn:<IPN> or name:<name>"),
])
def test_a_line_reference_that_cannot_be_read_is_refused(line, message):
    for verb, rest in (("allocate", ("--serials", "100")), ("set-line", ("--quantity", "2"))):
        assert refusal("so", verb, "pk:72", "--line", line, *rest, data=shipping()) == message


def test_a_line_is_named_by_its_part():
    data = shipping(**{"part/": [{**GADGET, "IPN": "GADGET-A"}]})
    assert sent("so", "set-line", "pk:72", "--line", "GADGET-A", "--quantity", "8",
                data=data)[2] == "order/so-line/81/"


def test_an_extra_line_is_named_by_its_pk_either_way():
    extra = {"pk": 89, "order": 72, "reference": "Packing", "quantity": 1.0, "price": 9.0}
    data = server(**{"order/so-extra-line/": [extra]})
    for line in ("89", "pk:89"):
        assert sent("so", "set-extra", "pk:72", "--line", line, "--price", "10",
                    data=data) == ("so.set-extra", "PATCH", "order/so-extra-line/89/",
                                   {"order": 72, "price": 10.0})
    assert refusal("so", "set-extra", "pk:72", "--line", "pk:88", "--price", "10",
                   data=data) == "SO-0012 has no extra line with pk 88"
    assert refusal("so", "set-extra", "pk:72", "--line", "pk:abc", "--price", "10",
                   data=data) == "extra line pk must be numeric, got 'abc'"


@pytest.mark.parametrize("status", [10, 15, 25])
def test_a_check_is_withdrawn_wherever_stock_can_still_be_allocated(status):
    """Allocating into a checked shipment is refused with the advice to
    withdraw the check, on a Pending or On Hold order too."""
    so = {**SO, "status": status}
    assert v.check_shipment_check(so, CHECKED, USER, uncheck=True) == {"checked_by": None}
    assert sent(*UNCHECK, data=server({"status": status}, **{
        "order/so/shipment/": [CHECKED]})) == (
        "so.shipment-check", "PATCH", "order/so/shipment/91/", {"checked_by": None})


@pytest.mark.parametrize("status", [10, 15, 25])
def test_a_shipment_is_checked_while_the_order_is_open(status):
    """Goods are packed and checked while an order waits to be paid for;
    sending them still needs an order in progress."""
    order = {**SO, "status": status}
    assert v.check_shipment_check(order, SHIP, USER) == {"checked_by": 7}


def test_a_check_is_not_withdrawn_nor_set_on_a_closed_order():
    assert err(v.check_shipment_check, {**SO, "status": 30}, CHECKED, USER, True) == \
        "SO-0012 is Complete; a check is withdrawn while the order is Pending, In Progress " \
        "or On Hold"
    assert err(v.check_shipment_check, {**SO, "status": 20}, SHIP, USER) == \
        "SO-0012 is Shipped; a shipment is checked while the order is Pending, In Progress " \
        "or On Hold"


def test_a_trackable_line_keeps_a_whole_quantity():
    tracked = {**SO_LINE, "part_detail": {"name": "GADGET-A", "trackable": True}}
    assert refusal(*SET_LINE, "--quantity", "2.5",
                   data=server(**{"order/so-line/": [tracked]})) == \
        "part GADGET-A is trackable; quantity must be a whole number"
    assert err(v.check_so_line_set, AL_SO, tracked, 2.5, None, None, None, None) == \
        "part GADGET-A is trackable; quantity must be a whole number"
    assert v.check_so_line_set(AL_SO, tracked, 3.0, None, None, None, None) == \
        {"quantity": 3.0}
    loose = {**SO_LINE, "part_detail": {"name": "GADGET-A", "trackable": False}}
    client = FakeClient(Recorder(), **server(**{"order/so-line/": [loose]}))
    run(client, *SET_LINE, "--quantity", "2.5")
    assert client.policy.seen[0][1]["payload"] == {"order": 72, "part": 435, "quantity": 2.5}
    assert client.lists == [("order/so-line/", {"order": 72, "part_detail": "true"})]


def test_the_day_an_order_was_issued_is_never_in_the_future():
    """The issue date is the server's, which may be a day ahead of the
    clock here."""
    ahead = {**SO, "issue_date": "2003-09-24"}
    assert ship(so=ahead, date="2003-09-24") == {"shipment_date": "2003-09-24"}
    assert ship(so=ahead, date="2003-09-24", delivery="2003-09-24") == \
        {"shipment_date": "2003-09-24", "delivery_date": "2003-09-24"}
    assert ship(so=ahead, date=None) == {"shipment_date": "2003-09-24"}
    assert err(ship, so=ahead, date="2003-09-25") == "shipment date 2003-09-25 is in the future"
    assert err(ship, so=ahead, date="2003-09-24", delivery="2003-09-25") == \
        "delivery date 2003-09-25 is in the future"
    sent_ahead = {**SENT, "shipment_date": "2003-09-24"}
    assert v.check_shipment_set(ahead, sent_ahead, None, "2003-09-24", TODAY) == \
        {"delivery_date": "2003-09-24"}
    assert err(v.check_shipment_set, ahead, sent_ahead, None, "2003-09-25", TODAY) == \
        "delivery date 2003-09-25 is in the future"


def test_no_tracking_is_refused_where_a_number_is_on_record():
    assert err(ship, no_tracking=True) == \
        "shipment 1 has tracking number 'TRKAAA1' on record; --no-tracking contradicts it"


# -- concessions that release nothing -----------------------------------------

def test_a_concession_is_used_only_where_stock_is_in_the_status_it_accepts():
    damaged, ok = stock("Q343", 55), stock("Q344", 10)
    assert v.concession_used([ok, damaged], 55) is True
    assert v.concession_used([ok], 55) is False
    assert v.concession_used([damaged], 50) is False
    assert v.concession_used([damaged], None) is False


@pytest.mark.parametrize("status, said", [
    (10, "concession: WAIVER-A is not needed: none of this stock is damaged"),
    (55, "concession: WAIVER-A; damaged stock is allocated as if OK"),
])
def test_allocating_says_whether_the_concession_was_needed(status, said, capsys):
    data = shipping(**{"stock/": [{**UNIT, "status": status}]})
    run(FakeClient(**data), *ALLOCATE, "--serials", "100", "--accept-status", "Damaged",
        "--concession", " WAIVER-A ")
    assert capsys.readouterr().out.splitlines()[0] == said
    data = shipping(**{"stock/605/": {**LOOSE, "quantity": 5.0, "status": status}})
    run(FakeClient(**data), *ALLOCATE, "--stock", "pk:605", "--quantity", "1",
        "--accept-status", "Damaged", "--concession", " WAIVER-A ")
    assert capsys.readouterr().out.splitlines()[0] == said


# -- what a policy is told ----------------------------------------------------

SHIPPING = {"order/so/shipment/": [{**CHECKED, "tracking_number": "TRKAAA1"}],
            "order/so-allocation/": ALLOCS}
ADDRESS = {"pk": 216, "company": 532}


@pytest.mark.parametrize("argv, order, more, told", [
    ((*SET, "--description", "Spares"), {}, {}, {"so": 72}),
    ((*ADD_LINE, "2"), {}, {}, {"so": 72, "part": 435}),
    (ISSUE, {"status": 10}, {}, {"so": 72}),
    (("so", "shipment-set", "pk:72", "--shipment", "1", "--invoice", "INV-A"), {}, SHIPPING,
     {"so": 72, "shipment": 91}),
    (("so", "shipment-set", "pk:72", "--shipment", "1", "--address", "216"),
     {"customer": 532}, {**SHIPPING, "company/address/216/": ADDRESS},
     {"so": 72, "shipment": 91, "address": 216}),
    (UNCHECK, {}, SHIPPING, {"so": 72, "shipment": 91, "allocations": [95, 95]}),
    (COMPLETE, {}, {"order/so/shipment/": [SENT],
                    "order/so-line/": [{**SO_LINE, "shipped": 7}]}, {"so": 72}),
    (("so", "shipment-notes", "pk:72", "--shipment", "1", "--notes", "Keep upright."), {},
     SHIPPING, {"so": 72, "shipment": 91}),
], ids=["set", "add-line", "issue", "shipment-set", "shipment-set --address",
        "shipment-check", "complete", "shipment-notes"])
def test_every_sales_order_write_tells_the_policy_what_it_resolved(argv, order, more, told):
    client = FakeClient(Recorder(), **server(order, **more))
    run(client, *argv)
    (event, given), = client.policy.seen
    assert event == f"so.{argv[1]}"
    context = {k: v for k, v in given.items()
               if k not in ("client", "args", "method", "url", "payload", "lifted")}
    assert {k: [r["pk"] for r in v] if isinstance(v, list) else v["pk"]
            for k, v in context.items()} == told


def test_an_attachment_tells_the_policy_the_order(tmp_path):
    f = tmp_path / "packing.pdf"
    f.write_bytes(b"%PDF")
    client = FakeClient(Recorder(), **server())
    run(client, "so", "attach", "pk:72", str(f))
    (event, given), = client.policy.seen
    assert (event, given["so"]["pk"]) == ("so.attach", 72)


# -- sending: what the log holds ----------------------------------------------

def test_an_applied_shipment_logs_the_shipment_and_its_stock_either_side(monkeypatch, capsys):
    """Sending changes every allocated stock item, and cannot be undone."""
    checked = {**CHECKED, "tracking_number": "TRKAAA1"}
    listed = "order/so-allocation/?shipment=91&item_detail=true&limit=2"
    gone = [{**a, "item_detail": {**a["item_detail"], "customer": 532}} for a in ALLOCS]
    c = applied(monkeypatch, *SHIP_IT,
                data=server(**{"order/so/shipment/": [checked], "order/so-allocation/": ALLOCS,
                               "order/so/shipment/91/": checked,
                               listed: {"count": 2, "results": ALLOCS}}),
                answer={}, after={"order/so/shipment/91/": SENT,
                                  listed: {"count": 2, "results": gone}})
    assert c.sent == [("POST", "order/so/shipment/91/ship/", {"shipment_date": "2003-09-09"},
                       {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [
        ([checked, {"count": 2, "results": ALLOCS}], [SENT, {"count": 2, "results": gone}])]
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "applied: pk 91", "sent: shipment 1 shipped 2003-09-09, tracking TRKAAA1"]


def test_unserialised_stock_is_sent_with_how_much_of_what(capsys):
    data = server(**{"order/so/shipment/": [{**CHECKED, "tracking_number": "TRKAAA1",
                                             "allocated_items": 1}],
                     "order/so-allocation/": [bulk(4.0, 6.0)]})
    run(FakeClient(**data), *SHIP_IT)
    assert capsys.readouterr().out.splitlines()[:4] == [
        "sending 1 item(s): 1 OK", "  4 of GADGET-A: stock pk 605",
        "warning: this moves the stock to the customer and this tool cannot undo it",
        "target:  SO SO-0012 shipment 1: send 1 item(s) on 2003-09-09, tracking TRKAAA1"]
    data["order/so-allocation/"] = [bulk(4.0, 6.0), alloc("Q346")]
    data["order/so/shipment/"][0]["allocated_items"] = 2
    run(FakeClient(**data), *SHIP_IT)
    assert capsys.readouterr().out.splitlines()[:2] == [
        "sending 2 item(s): 2 OK", "  5 of GADGET-A: stock pk 605, Q346"]


def test_the_contents_of_a_shipment_are_a_line_per_part():
    red = [{**alloc(q), "part": 436, "part_detail": {"name": "GADGET-RED"}, "line": 82}
           for q in ("Q390", "Q391")]
    bolts = {**bulk(5000, 6000), "part": 440, "part_detail": {"name": "BOLT-M3"}, "line": 83}
    lines = [{"pk": 81, "part": 435, "part_detail": {"name": "GADGET-A"}},
             {"pk": 82, "part": 434, "part_detail": {"name": "GADGET"}},
             {"pk": 83, "part": 440, "part_detail": {"name": "BOLT-M3"}}]
    assert v.shipment_contents([red[0], bolts, *ALLOCS, red[1]], lines) == [
        "2 of GADGET-RED (for GADGET): Q390, Q391", "5000 of BOLT-M3: stock pk 605",
        "2 of GADGET-A: Q341, Q342"]
    assert v.shipment_contents([{"pk": 95, "item": 605, "quantity": 0.5, "part": 440}]) == [
        "0.5 of part 440: stock pk 605"]


# -- completion: Shipped comes before Complete --------------------------------

def test_completing_leaves_an_order_shipped_unless_the_server_skips_that():
    assert v.so_complete_outcome(SO, None) == v.SO_SHIPPED == 20
    assert v.so_complete_outcome(SO, False) == 20
    assert v.so_complete_outcome(SO, "False") == 20
    assert v.so_complete_outcome(SO, True) == v.SO_COMPLETE == 30
    assert v.so_complete_outcome(SO, "True") == 30
    assert v.so_complete_outcome({**SO, "status": 20}, False) == 30


@pytest.mark.parametrize("status, skip, outcome", [
    (15, None, "In Progress -> Shipped; run `so complete` again for Complete"),
    (15, {"value": True}, "In Progress -> Complete"),
    (20, None, "Shipped -> Complete"),
])
def test_completing_names_the_status_it_leaves(status, skip, outcome, capsys):
    data = server({"status": status}, **{
        "order/so/shipment/": [SENT], "order/so-line/": [{**SO_LINE, "shipped": 7}],
        "settings/global/SALESORDER_SHIP_COMPLETE/": skip})
    run(FakeClient(**data), *COMPLETE)
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"target:  SO SO-0012: complete 1 line(s), 1 shipment(s) sent: {outcome}"
    # only the step that closes the order for good has the warning
    final = "warning: a Complete order is not opened again, here or in the web UI"
    assert (final in out) is outcome.endswith("-> Complete")


@pytest.mark.parametrize("status, skip, outcome", [
    (15, None, "In Progress -> Shipped, short: line 81 GADGET-A 3 of 7 shipped; run `so "
               "complete` again for Complete, with --accept-short again"),
    (15, {"value": True}, "In Progress -> Complete, short: line 81 GADGET-A 3 of 7 shipped"),
    (20, None, "Shipped -> Complete, short: line 81 GADGET-A 3 of 7 shipped"),
])
def test_completing_short_names_the_lines_and_the_step_that_is_left(status, skip, outcome,
                                                                    capsys):
    """The server asks at either step whether a short line is accepted."""
    short = {**SO_LINE, "shipped": 3, "part_detail": {"name": "GADGET-A"}}
    data = server({"status": status}, **{
        "order/so/shipment/": [SENT], "order/so-line/": [short],
        "settings/global/SALESORDER_SHIP_COMPLETE/": skip})
    assert sent(*COMPLETE, "--accept-short", data=data) == (
        "so.complete", "POST", "order/so/72/complete/", {"accept_incomplete": True})
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  SO SO-0012: complete 1 line(s), 1 shipment(s) sent: {outcome}")


def test_the_flag_is_said_not_to_be_needed_where_all_was_shipped(capsys):
    data = server(**{"order/so/shipment/": [SENT],
                     "order/so-line/": [{**SO_LINE, "shipped": 7}]})
    assert sent(*COMPLETE, "--accept-short", data=data)[3] == {"accept_incomplete": False}
    assert capsys.readouterr().out.splitlines()[:2] == [
        "note: --accept-short is not needed here",
        "target:  SO SO-0012: complete 1 line(s), 1 shipment(s) sent: In Progress -> Shipped; "
        "run `so complete` again for Complete"]


def test_an_order_left_shipped_short_says_to_give_the_flag_again(monkeypatch, capsys):
    c = applied(monkeypatch, *COMPLETE, "--accept-short", answer={},
                after={"order/so/72/": {**SO, "status": 20, "status_text": "Shipped"}},
                data=server(**{"order/so/shipment/": [SENT],
                               "order/so-line/": [{**SO_LINE, "shipped": 3}]}))
    assert c.sent == [("POST", "order/so/72/complete/", {"accept_incomplete": True}, {})]
    assert capsys.readouterr().out.splitlines()[-1] == (
        "the order is Shipped, not yet Complete: run `so complete` again, with --accept-short "
        "again")


def test_an_order_with_nothing_shipped_is_not_always_to_be_cancelled():
    """Its extra lines are read for that, beside its part lines."""
    fee = {"pk": 89, "order": 72, "reference": "Repair", "quantity": 1}
    data = server(**{"order/so/shipment/": [SENT], "order/so-line/": [{**SO_LINE, "shipped": 0}]})
    assert refusal(*COMPLETE, "--accept-short", data=data) == (
        "nothing has been shipped on SO-0012; cancel it in the web UI")
    assert refusal(*COMPLETE, "--accept-short", data={**data, "order/so-extra-line/": [fee]}) == (
        "nothing has been shipped on SO-0012; complete it in the web UI if the other lines were "
        "delivered, else cancel it there")


def test_an_order_of_extra_lines_is_issued_and_completed(capsys):
    fee = {"pk": 89, "order": 72, "reference": "Repair", "quantity": 1}
    data = server({"status": 10}, **{"order/so-line/": [], "order/so-extra-line/": [fee]})
    assert sent(*ISSUE, data=data)[:3] == ("so.issue", "POST", "order/so/72/issue/")
    data["order/so/72/"] = SO
    capsys.readouterr()
    assert sent(*COMPLETE, data=data) == (
        "so.complete", "POST", "order/so/72/complete/", {"accept_incomplete": False})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  SO SO-0012: complete 1 extra line(s), 0 shipment(s) sent: In Progress -> "
        "Shipped; run `so complete` again for Complete")


def test_an_order_left_shipped_says_to_complete_it_again(monkeypatch, capsys):
    shipped = {**SO, "status": 20, "status_text": "Shipped"}
    c = applied(monkeypatch, *COMPLETE, answer={}, after={"order/so/72/": shipped},
                data=server(**{"order/so/shipment/": [SENT],
                               "order/so-line/": [{**SO_LINE, "shipped": 7}]}))
    assert c.sent == [("POST", "order/so/72/complete/", {"accept_incomplete": False}, {})]
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "applied: pk 72", "status: Shipped",
        "the order is Shipped, not yet Complete: run `so complete` again"]


def test_a_completion_that_cannot_be_read_again_is_no_failure(monkeypatch, capsys):
    applied(monkeypatch, *COMPLETE, answer={}, after={"order/so/72/": lost("order/so/72/")},
            data=server(**{"order/so/shipment/": [SENT],
                           "order/so-line/": [{**SO_LINE, "shipped": 7}]}))
    out, err_ = capsys.readouterr()
    assert (out.splitlines()[-1], err_) == (
        "applied: pk 72", "note: SO-0012 could not be read again (GET order/so/72/: HTTP 502: "
        "Bad Gateway); what was sent stands\n")


def test_a_shipment_that_cannot_be_read_again_may_not_have_gone(monkeypatch):
    """That read decides something: whether the server has sent it."""
    with pytest.raises(CliError) as e:
        applied(monkeypatch, *SHIP_IT, answer={}, data=server(**{
            "order/so/shipment/": [{**CHECKED, "tracking_number": "TRKAAA1"}],
            "order/so-allocation/": ALLOCS}),
                after={"order/so/shipment/91/": lost("order/so/shipment/91/")})
    assert str(e.value) == "GET order/so/shipment/91/: HTTP 502: Bad Gateway"


# -- expired stock --------------------------------------------------------------

NO_EXPIRED_SALE = {"settings/global/STOCK_ENABLE_EXPIRY/": {"value": True},
                   "settings/global/STOCK_ALLOW_EXPIRED_SALE/": {"value": False}}
OFF = "(STOCK_ALLOW_EXPIRED_SALE is off)"


def test_expired_stock_is_sold_only_where_the_server_allows_it():
    assert v.sells_expired(None, None) is True
    assert v.sells_expired(False, False) is True
    assert v.sells_expired("True", "True") is True
    assert v.sells_expired(True, True) is True
    assert v.sells_expired(True, False) is False
    assert v.sells_expired("True", "False") is False
    assert v.sells_expired(True, None) is False


def test_expired_stock_is_refused_once_its_date_has_passed():
    old = {**stock("Q343", 10), "expiry_date": "2003-09-22"}
    good = {**stock("Q344", 10), "expiry_date": "2003-09-23"}
    v.check_so_allocate(AL_SO, AL_LINE, AL_SHIP, [old, good])
    v.check_so_allocate(AL_SO, AL_LINE, AL_SHIP, [good, stock("Q345", 10)], None, TODAY)
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, [old, good], None, TODAY) == \
        f"cannot allocate: Q343 expired on 2003-09-22 {OFF}"
    loose = {**LOOSE, "expiry_date": "2003-09-22"}
    v.check_so_allocate_quantity(AL_SO, AL_LINE, AL_SHIP, loose, 0.1)
    assert err(v.check_so_allocate_quantity, AL_SO, AL_LINE, AL_SHIP, loose, 0.1, None,
               TODAY) == f"cannot allocate: stock pk 605 expired on 2003-09-22 {OFF}"
    one = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 1}
    stale = [bulk(4.0, 6.0, expiry_date="2003-09-22")]
    assert ship(shipment=one, allocs=stale) == {"shipment_date": "2003-09-09"}
    assert err(v.check_shipment_ship, SO, one, stale, "2003-09-09", None, False, None, None,
               TODAY, TODAY) == f"cannot send: stock pk 605 expired on 2003-09-22 {OFF}"


@pytest.mark.parametrize("argv, more, message", [
    ((*ALLOCATE, "--serials", "100"), {"stock/": [{**UNIT, "expiry_date": "2003-01-01"}]},
     f"cannot allocate: 100 expired on 2003-01-01 {OFF}"),
    ((*ALLOCATE, "--stock", "pk:605", "--quantity", "0.1"),
     {"stock/605/": {**LOOSE, "expiry_date": "2003-01-01"}},
     f"cannot allocate: stock pk 605 expired on 2003-01-01 {OFF}"),
    (SHIP_IT, {"order/so/shipment/": [{**CHECKED, "tracking_number": "TRKAAA1",
                                       "allocated_items": 1}],
               "order/so-allocation/": [bulk(4.0, 6.0, expiry_date="2003-01-01")]},
     f"cannot send: stock pk 605 expired on 2003-01-01 {OFF}"),
], ids=["serials", "stock", "ship"])
def test_the_server_setting_against_selling_expired_stock_is_held_to(argv, more, message):
    data = shipping(**more)
    assert sent(*argv, data=data)[0] == f"so.{argv[1]}"
    assert refusal(*argv, data={**data, **NO_EXPIRED_SALE}) == message


# -- creating and adding lines ------------------------------------------------

def test_sales_orders_turned_off_on_the_server_are_not_created():
    off = {"settings/global/SALESORDER_ENABLED/": {"key": "SALESORDER_ENABLED",
                                                   "value": "False"}}
    assert refusal(*CREATE, "P-2", data=server(**off)) == (
        "sales orders are turned off on this server (SALESORDER_ENABLED); one created now "
        "would not show in the web UI")


class Paged(FakeClient):
    """A list read for display is cut at its limit, as the real client
    cuts it. One read whole is left to list_all, which refuses it when it
    is too long."""

    def list(self, url, /, limit=200, **params):
        rows = super().list(url, limit=limit, **params)
        return rows if limit >= LIST_ALL else rows[:limit]


def test_a_check_reads_every_line_and_shipment_of_the_order():
    """A list cut short would pass what the rest of it forbids."""
    lines = [{**SO_LINE, "pk": 1000 + n, "shipped": 7} for n in range(200)]
    ships = [{**SENT, "pk": 2000 + n, "reference": str(n)} for n in range(1, 51)]
    late = {**SHIP, "pk": 2051, "reference": "51"}
    full = {"order/so-line/": lines, "order/so/shipment/": ships}

    def refused_(*argv, **more):
        with pytest.raises(CliError) as e:
            run(Paged(**server(**{**full, **more})), *argv)
        return str(e.value)

    run(Paged(**server(**full)), *COMPLETE)
    assert refused_(*COMPLETE, **{"order/so-line/": [*lines, {**SO_LINE, "shipped": 6}]}) == \
        f"SO-0012 is short: line 81 GADGET-A 6 of 7 shipped{SHORT}"
    assert refused_(*COMPLETE, **{"order/so/shipment/": [*ships, late]}) == \
        "shipment(s) 51 not sent; send them, or remove an unused shipment in the web UI"
    assert refused_("so", "shipment-add", "pk:72", "--shipment", "51",
                    **{"order/so/shipment/": [*ships, late]}) == \
        "SO-0012 already has shipment '51'"
    assert refused_("so", "shipment-check", "pk:72", "--shipment", "51",
                    **{"order/so/shipment/": [*ships, {**late, "allocated_items": 0}]}) == \
        "shipment 51 has no stock allocated; there is nothing to check"
    client = Paged(Recorder(), **server(**{"order/so-line/": [*lines, SO_LINE]}))
    run(client, "so", "set-line", "pk:72", "--line", "81", "--quantity", "8")
    assert client.policy.seen[0][1]["url"] == "order/so-line/81/"
    assert refused_(*COMPLETE, **{"order/so-line/": lines * 26}) == (
        "GET order/so-line/: the server holds 5200 records and this command reads at most "
        "5000 before it decides. Refused, because it would decide on part of them")


def test_a_project_code_is_found_however_many_there_are(capsys):
    codes = [{"pk": 300 + n, "code": f"P-{n}"} for n in range(1, 251)]
    client = Paged(Recorder(), **server(**{"project-code/": codes}))
    run(client, *CREATE, "P-250")
    assert client.policy.seen[0][1]["payload"]["project_code"] == 550
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new SO SO-0013 for Globex (pk 532), project code P-250")


@pytest.mark.parametrize("argv, message", [
    ((*CREATE, ""), "project code reference '' is empty"),
    ((*CREATE, "P-2", "--target", ""), "target date must be YYYY-MM-DD, got ''"),
    ((*CREATE, "P-2", "--target", "29990101"),
     "target date must be YYYY-MM-DD, got '29990101'"),
    ((*CREATE, "P-2", "--description", "x" * 251),
     "description is 251 characters; InvenTree allows 250"),
    ((*SET, "--target", "29990101"), "target date must be YYYY-MM-DD, got '29990101'"),
    ((*ADD_LINE, "2", "--currency", "GBP"),
     "--currency is given without --price; a line with no price takes no currency"),
    (("so", "add-extra", "pk:72", "--reference", "Packing", "--quantity", "1", "--currency",
      "GBP"), "--currency is given without --price; a line with no price takes no currency"),
    ((*ADD_LINE, "0.30000000000000004"),
     "quantity 0.30000000000000004 has more than five decimal places, the most the server "
     "holds"),
    ((*ADD_LINE, "0.000001"),
     "quantity 0.000001 has more than five decimal places, the most the server holds"),
    (("so", "add-extra", "pk:72", "--reference", "Packing", "--quantity", "1.000001"),
     "quantity 1.000001 has more than five decimal places, the most the server holds"),
    (("so", "add-extra", "pk:72", "--reference", "Packing", "--quantity", "0"),
     "quantity must be positive"),
    ((*SET_LINE, "--quantity", "7.000001"),
     "quantity 7.000001 has more than five decimal places, the most the server holds"),
    ((*ALLOCATE, "--stock", "pk:605", "--quantity", "0.123456"),
     "quantity 0.123456 has more than five decimal places, the most the server holds"),
    ((*ALLOCATE, "--serials", "100"),
     "SO SO-0012 is Complete; stock is allocated while Pending, In Progress or On Hold"),
])
def test_what_the_server_would_store_differently_is_refused(argv, message):
    change = {"order": {"status": 30}} if "Complete" in message else {}
    data = server(**{"order/so/shipment/": [OPEN_SHIP], "stock/605/": LOOSE,
                     "stock/": [UNIT], **change})
    assert refusal(*argv, data=data) == message


def test_a_date_that_reads_the_same_is_no_change(capsys):
    """Only YYYY-MM-DD is taken, so the date compares as text with the one
    on record."""
    data = server({"target_date": "2999-01-01"})
    run(FakeClient(**data), *SET, "--target", "2999-01-01")
    assert capsys.readouterr().out == "no change: SO-0012 already reads as given\n"


@pytest.mark.parametrize("number", ["nan", "inf", "-inf", "1e999"])
def test_a_number_that_is_not_finite_is_a_usage_error(number, capsys):
    for argv in ((*ADD_LINE[:-1], f"--quantity={number}"),
                 (*ADD_LINE, "1", f"--price={number}"),
                 (*SET_LINE, f"--quantity={number}"),
                 (*ALLOCATE, "--stock", "pk:605", f"--quantity={number}"),
                 ("so", "add-extra", "pk:72", "--reference", "Packing", f"--quantity={number}")):
        with pytest.raises(SystemExit) as e:
            run(FakeClient(**server()), *argv)
        assert e.value.code == 2
        flag = argv[-1].split("=")[0]
        assert capsys.readouterr().err.splitlines()[-1].endswith(
            f"error: argument {flag}: invalid finite_number value: '{number}'")


def test_a_new_order_and_a_new_line_are_checked_before_the_server_is():
    assert err(v.check_so_create, GLOBEX, "", TODAY) == \
        "target date must be YYYY-MM-DD, got ''"
    assert err(v.check_so_create, GLOBEX, None, TODAY, "x" * 251) == \
        "description is 251 characters; InvenTree allows 250"
    v.check_so_create(GLOBEX, "2003-09-23", TODAY, " " + "x" * 250)
    v.check_so_add_line(AL_SO, GADGET, 0.00001, 1.5, "GBP")
    v.check_so_add_line(AL_SO, GADGET, 2, 0)
    assert err(v.check_so_add_line, AL_SO, GADGET, 2, None, "GBP") == \
        "--currency is given without --price; a line with no price takes no currency"
    assert err(v.check_so_add_line, AL_SO, GADGET, 2, -1, "GBP") == \
        "price must not be negative"
    assert err(v.check_so_add_line, AL_SO, GADGET, 0.000004) == \
        "quantity 0.000004 has more than five decimal places, the most the server holds"
    assert err(v.check_so_add_line, AL_SO, GADGET, 0) == "quantity must be positive"
    v.check_so_add_extra(AL_SO, 1.5, 9, "GBP")
    assert err(v.check_so_add_extra, AL_SO, 1, None, "GBP") == \
        "--currency is given without --price; a line with no price takes no currency"
    v.check_so_add_extra(AL_SO, 1, -9)


def test_the_checks_refuse_a_number_that_is_not_finite_themselves():
    part = {**GADGET, "trackable": True}
    for number in (float("inf"), float("nan")):
        assert err(v.check_so_add_line, AL_SO, part, number) == \
            f"quantity must be a finite number, got {number}"
        assert err(v.check_so_line_set, AL_SO, AL_LINE, number, None, None, None, None) == \
            f"quantity must be a finite number, got {number}"
        assert err(v.check_so_add_extra, AL_SO, number) == \
            f"quantity must be a finite number, got {number}"
    assert err(v.check_so_add_extra, AL_SO, 1, float("inf")) == \
        "price must be a finite number, got inf"


# -- targets say what will happen ---------------------------------------------

@pytest.mark.parametrize("argv, more, target", [
    ((*ADD_LINE, "1234567"), {"order/so-line/": []}, "SO SO-0012 (In Progress): line GADGET-A x 1234567 with no price"),
    ((*ADD_LINE, "0.00001"), {"order/so-line/": []}, "SO SO-0012 (In Progress): line GADGET-A x 0.00001 with no price"),
    ((*SET_LINE, "--quantity", "12345.67", "--notes", "spare"), {},
     "SO SO-0012 (In Progress): line 81 GADGET-A: quantity, notes"),
    ((*ALLOCATE, "--stock", "pk:605", "--quantity", "0.2"),
     {"stock/605/": {**LOOSE, "part_detail": {"IPN": "GA-1", "name": "GADGET-A"}}},
     "SO SO-0012 (In Progress): allocate 0.2 of stock pk 605 (GA-1 GADGET-A) to line 81, shipment 1"),
    ((*ALLOCATE, "--serials", "100"), {"stock/": [UNIT]},
     "SO SO-0012 (In Progress): allocate 100 to line 81, shipment 1"),
])
def test_a_target_names_the_change_in_full(argv, more, target, capsys):
    run(FakeClient(**shipping(**more)), *argv)
    out = capsys.readouterr().out.splitlines()
    assert next(line for line in out if line.startswith("target:")) == f"target:  {target}"


def test_help_says_what_each_verb_takes(capsys):
    with pytest.raises(SystemExit):
        run(FakeClient(), "so", "--help")
    said = " ".join(capsys.readouterr().out.split())
    assert "list sales orders" in said
    assert "issue issue a Pending or On Hold order (write)" in said
    assert "hold put an order on hold (write)" in said
    assert ("allocate allocate stock to a line in a shipment: serialised items by serial, "
            "or a quantity of one unserialised item (write)") in said
    assert ("shipment-set record a shipment's tracking number, delivery date, invoice "
            "number, link or address (write)") in said


# -- stock the server does not count as in stock --------------------------------

def test_held_stock_that_is_not_ok_is_refused_by_its_state():
    """The server's in_stock flag is false as well for stock held in a
    state such as Quarantined. Asked first, it gave "not in stock" for an
    item that is on the shelf."""
    held = {**stock("Q346", 75), "in_stock": False}
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, [held]) == (
        "cannot allocate: Q346 is quarantined, not OK")
    loose = {**LOOSE, "status": 75, "in_stock": False}
    assert err(v.check_so_allocate_quantity, AL_SO, AL_LINE, AL_SHIP, loose, 0.1) == (
        "cannot allocate: stock pk 605 is quarantined, not OK")
    one = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 1}
    assert err(ship, shipment=one, allocs=[alloc("Q347", 75, in_stock=False)]) == (
        "cannot send: Q347 is quarantined, not OK")
    # stock that is OK and not in stock has gone
    gone = {**stock("Q348", 10), "in_stock": False}
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, [gone]) == (
        "cannot allocate: Q348 is not in stock")
    assert err(v.check_so_allocate_quantity, AL_SO, AL_LINE, AL_SHIP,
               {**LOOSE, "in_stock": False}, 0.1) == "stock pk 605 is not in stock"


def test_an_item_that_does_not_say_what_it_holds_is_not_sent():
    """Sending cannot be undone, and whether the item still holds what is
    allocated of it is then not known."""
    unknown = alloc("Q349")
    del unknown["item_detail"]["quantity"]
    one = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 1}
    assert err(ship, shipment=one, allocs=[unknown]) == (
        "cannot send: the server does not say how much Q349 holds")


# -- a price and its currency -------------------------------------------------

EUROS = {"order_currency": "EUR"}
EXTRA = {"pk": 89, "order": 72, "reference": "Packing", "quantity": 2.0, "price": 9.0,
         "price_currency": "EUR", "discount": 0.0}
ADD_EXTRA = ("so", "add-extra", "pk:72", "--reference", "Discount", "--quantity", "1")
SET_EXTRA = ("so", "set-extra", "pk:72", "--line", "89")


def target(capsys):
    return next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("target:"))


def dollars():
    return Config(server="https://inventree.example", token="unused", log=None, currency="USD")


def test_a_price_is_in_the_currency_of_its_order_whatever_the_site_uses(capsys):
    data = server(EUROS, **{"order/so-line/": []})
    assert sent(*ADD_LINE, "2", "--price", "5", data=data, config=dollars())[3] == {
        "order": 72, "part": 435, "quantity": 2.0, "sale_price": 5.0,
        "sale_price_currency": "EUR"}
    assert target(capsys) == "target:  SO SO-0012 (In Progress): line GADGET-A x 2 at 5 EUR"
    # the order names none, its customer does
    data = server({"customer": 532}, **{"company/532/": {**GLOBEX, "currency": "GBP"}})
    assert sent(*ADD_EXTRA, "--price", "5", data=data, config=dollars())[3] == {
        "order": 72, "reference": "Discount", "quantity": 1.0, "price": 5.0,
        "price_currency": "GBP"}
    assert target(capsys) == "target:  SO SO-0012 (In Progress): extra line 'Discount' x 1 at 5 GBP"
    assert sent(*ADD_EXTRA, "--price", "5", data=server(), config=dollars())[3][
        "price_currency"] == "USD"


def test_no_currency_is_read_where_there_is_no_price(capsys):
    class NoCompany(FakeClient):
        def get_or_none(self, url):
            assert not url.startswith("company/")
            return super().get_or_none(url)

    run(NoCompany(**server({"customer": 532})), *ADD_EXTRA)
    assert target(capsys) == "target:  SO SO-0012 (In Progress): extra line 'Discount' x 1 with no price"


def test_the_first_price_of_a_line_takes_the_currency_of_the_order(capsys):
    """A PATCH that names no currency leaves the one the line has, which on
    a line with no price is the server's default (1.7.7 source,
    2026-12-26). A price there already keeps its own."""
    bare = {**SO_LINE, "sale_price": None, "sale_price_currency": "USD"}
    argv = (*SET_LINE, "--price", "5")
    assert sent(*argv, data=server(EUROS, **{"order/so-line/": [bare]}))[3] == {
        "order": 72, "part": 435, "sale_price": 5.0, "sale_price_currency": "EUR"}
    assert target(capsys) == (
        "target:  SO SO-0012 (In Progress): line 81 GADGET-A: sale_price, sale_price_currency; price 5 EUR")
    priced = {**bare, "sale_price": 4.0}
    assert sent(*argv, data=server(EUROS, **{"order/so-line/": [priced]}))[3] == {
        "order": 72, "part": 435, "sale_price": 5.0}
    assert target(capsys) == "target:  SO SO-0012 (In Progress): line 81 GADGET-A: sale_price; price 5 USD"


def test_an_extra_line_may_be_a_credit(capsys):
    data = server({**EUROS, "total_price": 100.0}, **{"order/so-extra-line/": [EXTRA]})
    assert sent(*ADD_EXTRA, "--price", "-50", data=data)[3] == {
        "order": 72, "reference": "Discount", "quantity": 1.0, "price": -50.0,
        "price_currency": "EUR"}
    assert target(capsys) == (
        "target:  SO SO-0012 (In Progress): extra line 'Discount' x 1 at -50 EUR, a credit")
    assert sent(*ADD_EXTRA, "--price=-100.5", data=data)[3]["price"] == -100.5
    below = ("; the order's total is then below zero, and the server takes no change to the "
             "order itself until a line is altered")
    assert target(capsys) == (
        f"target:  SO SO-0012 (In Progress): extra line 'Discount' x 1 at -100.5 EUR, a credit{below}")
    # 100 less the 18 the line is worth now, less 2 x 41.5
    assert sent(*SET_EXTRA, "--price=-41", data=data)[3] == {"order": 72, "price": -41.0}
    assert target(capsys) == "target:  SO SO-0012 (In Progress): extra line 89 'Packing': price; price -41 EUR, a credit"
    assert sent(*SET_EXTRA, "--price=-41.5", data=data)[3] == {"order": 72, "price": -41.5}
    assert target(capsys) == (
        f"target:  SO SO-0012 (In Progress): extra line 89 'Packing': price; price -41.5 EUR, a credit{below}")


def test_more_of_a_credit_is_said_to_be_one(capsys):
    credit = {**EXTRA, "price": -9.0}
    data = server({**EUROS, "total_price": 10.0}, **{"order/so-extra-line/": [credit]})
    run(FakeClient(**data), *SET_EXTRA, "--quantity", "3")
    assert target(capsys) == (
        "target:  SO SO-0012 (In Progress): extra line 89 'Packing': quantity; price -9 EUR, a credit")
    run(FakeClient(**data), *SET_EXTRA, "--notes", "agreed")
    assert target(capsys) == "target:  SO SO-0012 (In Progress): extra line 89 'Packing': notes"


def test_the_total_of_an_order_is_in_its_customers_currency_where_it_names_none(capsys):
    data = server({"customer": 532, "total_price": 10.0},
                  **{"company/532/": {**GLOBEX, "currency": "GBP"}})
    run(FakeClient(**data), *ADD_EXTRA, "--price=-11", "--currency", "GBP")
    assert target(capsys) == (
        "target:  SO SO-0012 (In Progress): extra line 'Discount' x 1 at -11 GBP, a credit; the "
        "order's total is then below zero, and the server takes no change to the order itself "
        "until a line is altered")


def test_a_part_line_is_never_a_credit():
    assert err(v.check_so_line_set, AL_SO, SO_LINE, None, -1, None, None, None) == \
        "price must not be negative"
    assert v.check_so_line_set(AL_SO, EXTRA, None, -1, None, None, None) == {"price": -1}


# -- a closed order is corrected where the server allows it -------------------

UNLOCKED = {"settings/global/SALESORDER_EDIT_COMPLETED_ORDERS/": {"value": True}}
CORRECTIONS = [
    ((*SET, "--description", "Spares"), "description"),
    ((*SET_LINE, "--notes", "spare"), "line 81 GADGET-A: notes"),
    ((*SET_EXTRA, "--quantity", "3"), "extra line 89 'Packing': quantity"),
    (ADD_EXTRA, "extra line 'Discount' x 1 with no price"),
]


@pytest.mark.parametrize("argv, said", CORRECTIONS, ids=[c[0][1] for c in CORRECTIONS])
def test_a_closed_order_takes_corrections_where_the_server_does(argv, said, capsys):
    held = {"order/so-extra-line/": [EXTRA]}
    run(FakeClient(**server({"status": 20}, **held)), *argv)
    assert target(capsys) == f"target:  SO SO-0012 (Shipped): {said}"
    run(FakeClient(**server({"status": 30}, **held, **UNLOCKED)), *argv)
    assert target(capsys) == f"target:  SO SO-0012 (Complete): {said}"
    off = {"settings/global/SALESORDER_EDIT_COMPLETED_ORDERS/": {"value": False}}
    assert refusal(*argv, data=server({"status": 30}, **held, **off)) == (
        "SO SO-0012 is Complete, and this server locks a completed order: its setting "
        "SALESORDER_EDIT_COMPLETED_ORDERS is off. If the order is to be corrected, an "
        "administrator turns that on first")
    assert refusal(*argv, data=server({"status": 40}, **held)) == (
        "SO SO-0012 is Cancelled; it can only be edited while Pending, In Progress, Shipped or "
        "On Hold")


@pytest.mark.parametrize("status, state", [(20, "Shipped"), (30, "Complete")])
def test_the_quantities_and_part_lines_of_a_closed_order_are_fixed(status, state):
    data = server({"status": status}, **UNLOCKED, **{"order/so/shipment/": [SENT]})
    for argv in ((*SET_LINE, "--quantity", "8", "--price", "5"), (*ADD_LINE, "1")):
        assert refusal(*argv, data=data) == (
            f"SO SO-0012 is {state}; the quantities of a closed order are fixed, and it takes no "
            "new part line")
    assert refusal("so", "shipment-add", "pk:72", data=data) == (
        f"SO SO-0012 is {state}; a shipment is added while Pending, In Progress or On Hold")


# -- entering an order --------------------------------------------------------

def test_a_past_target_date_is_taken_and_said(capsys):
    past = "; target date 2003-05-09 is in the past"
    line = {**SO_LINE, "target_date": "2003-05-09"}
    data = server(**{"order/so-line/": [line], "order/so-extra-line/": [EXTRA]})
    for argv, said in [
            ((*CREATE, "P-2"), "new SO SO-0013 for Globex (pk 532), project code P-2"),
            (SET, "SO SO-0012 (In Progress): target_date"),
            (SET_EXTRA, "SO SO-0012 (In Progress): extra line 89 'Packing': target_date")]:
        assert sent(*argv, "--target", "2003-05-09", data=data)[3]["target_date"] == "2003-05-09"
        assert target(capsys) == f"target:  {said}{past}"
    # the date on record again is no change, whatever today is
    run(FakeClient(**data), *SET_LINE, "--target", "2003-05-09")
    assert capsys.readouterr().out == "no change: line 81 GADGET-A already reads as given\n"
    run(FakeClient(**data), *SET_LINE, "--target", "2003-05-09", "--notes", "late")
    assert target(capsys) == "target:  SO SO-0012 (In Progress): line 81 GADGET-A: notes"


def test_an_inactive_project_code_is_said_and_told_to_the_policy(capsys):
    codes = [{"pk": 303, "code": "GLOBEX-SHED", "active": False}]
    policy = Recorder()
    run(FakeClient(policy, **server(**{"project-code/": codes})), *CREATE, "GLOBEX-SHED")
    assert target(capsys) == (
        "target:  new SO SO-0013 for Globex (pk 532), project code GLOBEX-SHED (inactive)")
    assert policy.seen[0][1]["project_code"] == codes[0]


def test_a_customer_is_named_in_full_when_an_order_is_created():
    """An import that runs before Smith is on record would otherwise raise
    the order for Smith & Jones."""
    smiths = [{**GLOBEX, "pk": 533, "name": "Smith & Jones"}]
    data = server(**{"company/": smiths, "order/so/": []})
    assert refusal("so", "create", "--customer", "Smith", data=data) == (
        "company 'Smith' is not the whole name of a company; it is part of: pk 533: Smith & "
        "Jones. Give the whole name or pk:<n>")
    client = FakeClient(**data)
    run(client, "so", "list", "--customer", "Smith")
    assert client.lists[-1][1]["customer"] == 533


def test_an_order_may_be_given_to_a_person():
    owners = {"user/owner/": [{"pk": 63, "owner_model": "user", "owner_id": 7, "name": "alice"}]}
    assert sent(*BY_REFERENCE, "", "--responsible", "user:alice",
                data=server(**owners))[3]["responsible"] == 63


def test_holding_an_order_that_is_on_hold_is_no_change(capsys):
    run(FakeClient(**server({"status": 25})), "so", "hold", "pk:72")
    assert capsys.readouterr().out == "no change: SO SO-0012 is already On Hold\n"
    assert refusal("so", "hold", "pk:72", data=server({"status": 20})) == (
        "SO SO-0012 is Shipped; a hold needs Pending or In Progress")


def test_a_customer_an_order_cannot_be_raised_for():
    assert err(v.check_so_create, {**GLOBEX, "is_customer": False}, None) == \
        "company Globex is not flagged as a customer; if it is to be one, set that flag " \
        "first (`company set pk:532 --customer`)"
    assert err(v.check_so_create, {**GLOBEX, "active": False}, None) == \
        "customer Globex is inactive; if it is to be used again, make it active first " \
        "(`company set pk:532 --active`)"


def test_a_part_that_cannot_be_sold():
    assert err(v.check_so_add_line, AL_SO, {**GADGET, "active": False}, 1) == \
        "part GADGET-A is inactive; if it is to be used again, make it active first " \
        "(`part set pk:435 --active`)"
    assert err(v.check_so_add_line, AL_SO, {**GADGET, "salable": False}, 1) == \
        "part GADGET-A is not salable; if it is to be sold, set that flag first " \
        "(`part set pk:435 --salable`)"


BY_REFERENCE = ("so", "create", "--customer", "pk:532", "--reference", "SO-0013",
                "--customer-reference")


def test_an_order_that_may_be_entered_twice_is_noted(capsys):
    first = {"pk": 67, "reference": "SO-0007", "status": 15, "customer": 532,
             "customer_reference": "GLX-0007"}

    def orders(reference=None, **params):
        if reference is not None:
            return []
        assert params == {"customer": 532, "outstanding": "true"}
        return [first, {**first, "reference": "SO-0008", "customer_reference": "GLX-0008"},
                {**first, "reference": "SO-0009", "customer": 533},
                {**first, "reference": "SO-0010", "status": 30}]

    data = server(**{"order/so/": orders})
    assert sent(*BY_REFERENCE, " GLX-0007 ", data=data)[3]["customer_reference"] == "GLX-0007"
    assert target(capsys) == (
        "target:  new SO SO-0013 for Globex (pk 532); SO-0007 of this customer, In Progress, has "
        "the same customer reference")
    client = FakeClient(**data)
    run(client, "so", "create", "--customer", "pk:532", "--reference", "SO-0013")
    assert ("order/so/", {"customer": 532, "outstanding": "true"}) not in client.lists


def test_the_many_orders_of_one_customer_reference_are_counted():
    """A blanket order has one number for every release."""
    held = [{"reference": f"SO-00{n}", "status": 10 if n % 2 else 20, "customer": 532,
             "customer_reference": "GLX-0007"} for n in range(20, 28)]
    assert v.same_reference_note(held[:2], 532, "GLX-0007") == (
        "; SO-0020 (Shipped) and SO-0021 (Pending) of this customer have the same customer "
        "reference")
    assert v.same_reference_note(held, 532, "GLX-0007") == (
        "; SO-0020 (Shipped), SO-0021 (Pending), SO-0022 (Shipped) and 5 more of this customer "
        "have the same customer reference")
    assert v.same_reference_note(held, 532, "") == ""
    assert v.same_reference_note([{**held[0], "customer_reference": ""}], 532, "") == ""


# -- the list of late orders --------------------------------------------------

def test_late_orders_are_picked_out_of_every_order_with_a_target_date(capsys):
    """The server cannot filter for a despatch after the target date, so a
    list cut at --limit before it is picked over would lose orders."""
    late = {"status": 30, "target_date": "2003-02-03", "shipment_date": "2003-02-07"}
    rows = [*({"pk": n, "status": 30, "target_date": "2003-02-03",
               "shipment_date": "2003-02-01"} for n in range(300)),
            *({**late, "pk": 400 + n, "reference": f"SO-040{n}"} for n in range(3))]
    client = Paged(**{"order/so/": rows})
    run(client, "so", "list", "--late", "--limit", "2")
    out, said = capsys.readouterr()
    assert [ln.split()[0] for ln in out.splitlines()] == ["pk", "400", "401"]
    assert said == "warning: 3 results, showing 2 (raise --limit)\n"
    assert client.lists == [("order/so/", {"ordering": "-reference", "has_target_date": "true",
                                           "customer_detail": "true"})]


# -- a shipment's notes ---------------------------------------------------------

SHIPMENT_NOTES = ("so", "shipment-notes", "pk:72", "--shipment", "1")


@pytest.mark.parametrize("status", [30, 40])
def test_shipment_notes_are_written_whatever_the_state_of_the_order(status, capsys):
    """They print on paperwork that is sometimes made out again later."""
    note = {"pk": 126, "model_id": 91, "primary": True, "content": "<p>Fragile.</p>"}
    data = server({"status": status}, **{"order/so/shipment/": [SENT], "note/": [note]})
    assert sent(*SHIPMENT_NOTES, "--notes", "Keep upright.", data=data) == (
        "so.shipment-notes", "PATCH", "note/126/", {"content": "<p>Keep upright.</p>"})
    assert capsys.readouterr().out.splitlines()[:2] == [
        "current: Fragile.", "target:  SO SO-0012 shipment 1: notes replaced"]
    assert sent(*SHIPMENT_NOTES, "--append", "Keep upright.", data=data)[3] == {
        "content": "<p>Fragile.</p><p>Keep upright.</p>"}
    assert refusal(*SHIPMENT_NOTES, "--notes", " ", data=data) == (
        "notes are empty; a note is replaced, never cleared, by this tool")
    data["order/so/shipment/"] = [{**SENT, "order": 79}]
    assert refusal(*SHIPMENT_NOTES, "--notes", "x", data=data) == "shipment 1 is not on SO-0012"


# -- what the server would refuse once it is sent -------------------------------

def test_an_order_that_still_holds_stock_is_not_completed():
    """The server allows an allocation without a shipment, and completes no
    order that has one, whatever is accepted short."""
    held = {**SO_LINE, "shipped": 3, "allocated": 5}
    data = server(**{"order/so-line/": [held], "order/so/shipment/": [SENT]})
    message = ("line 81 GADGET-A has 2 allocated to no shipment. The server does not complete an "
               "order that still holds stock: take it off, or put it in a shipment, in the web UI")
    for flags in ((), ("--accept-short",)):
        assert refusal("so", "complete", "pk:72", *flags, data=data) == message
    # a line that has shipped in full may have some to spare as well
    data["order/so-line/"] = [{**held, "shipped": 7, "allocated": 9}]
    assert refusal("so", "complete", "pk:72", data=data) == message
    data["order/so-line/"] = [{**held, "shipped": 7, "allocated": 7}]
    assert sent("so", "complete", "pk:72", data=data)[3] == {"accept_incomplete": False}


def test_stock_of_a_part_that_is_not_sold_is_not_allocated():
    red = {"pk": 436, "name": "GADGET-RED", "salable": False}
    line = {**SO_LINE, "allocated": 0, "shipped": 0}
    message = ("{} is GADGET-RED, which is not salable; if it is to be sold, set that flag first "
               "(`part set pk:436 --salable`)")
    items = [{"pk": 630, "serial": "Q390", "part": 436, "part_detail": red, "in_stock": True,
              "status": 10, "quantity": 1}]
    assert err(v.check_so_allocate, SO, line, SHIP, items, variants={436}) == (
        f"cannot allocate: {message.format('Q390')}")
    loose = {**items[0], "serial": None, "quantity": 5.0}
    assert err(v.check_so_allocate_quantity, SO, line, SHIP, loose, 2.0, variants={436}) == (
        message.format("stock pk 630"))
    # a record that does not say is left to the server
    loose["part_detail"] = {"name": "GADGET-RED"}
    assert v.check_so_allocate_quantity(SO, line, SHIP, loose, 2.0, variants={436}) is None


def test_a_target_before_the_start_date_of_an_order_is_refused():
    data = server({"start_date": "2027-02-01"})
    assert refusal(*SET, "--target", "2025-03-01", data=data) == (
        "target date 2025-03-01 is before the start date 2027-02-01 of SO-0012; change the start "
        "date in the web UI first")
    assert sent(*SET, "--target", "2027-02-01", data=data)[3] == {"target_date": "2027-02-01"}
    # the date on record is no change, however it came to be there
    held = server({"start_date": "2027-02-01", "target_date": "2025-03-01"})
    assert sent(*SET, "--target", "2025-03-01", "--description", "Spares", data=held)[3] == {
        "description": "Spares"}


def test_a_delivery_date_without_a_shipment_date_can_be_taken_off(capsys):
    odd = {**SHIP, "delivery_date": "2003-06-23"}
    data = server(**{"order/so/shipment/": [odd]})
    argv = ("so", "shipment-set", "pk:72", "--shipment", "1")
    way = ("shipment 1 has a delivery date but no shipment date; take that date off first (`so "
           "shipment-set --clear delivery-date`)")
    assert refusal(*argv, "--tracking", "TRKAAA1", data=data) == way
    assert refusal("so", "shipment-ship", "pk:72", "--shipment", "1", data=data) == way
    assert sent(*argv, "--clear", "delivery-date", data=data)[3] == {"delivery_date": None}


def test_an_empty_tracking_number_is_refused_with_what_to_give_instead():
    data = server(**{"order/so/shipment/": [CHECKED], "order/so-allocation/": ALLOCS})
    assert refusal("so", "shipment-ship", "pk:72", "--shipment", "1", "--tracking", "",
                   data=data) == (
        "--tracking is empty; give the number, or --no-tracking if there is none")
    assert refusal("so", "shipment-add", "pk:72", "--tracking", "", data=data) == (
        "--tracking is empty; give the number, or leave it out")
    assert refusal("so", "shipment-set", "pk:72", "--shipment", "1", "--tracking", "",
                   data=data) == "tracking_number is empty; to empty the field use --clear tracking"


def test_a_price_that_comes_as_text_is_a_number(capsys):
    """As the published schema has it. Version 1.7.7 sends a number."""
    data = server(**{"order/so-extra-line/": [{**EXTRA, "price": "-5.000000"}]})
    assert sent(*SET_EXTRA, "--notes", "late", data=data)[3] == {"order": 72, "notes": "late"}
    assert target(capsys) == "target:  SO SO-0012 (In Progress): extra line 89 'Packing': notes"
    sent(*SET_EXTRA, "--quantity", "3", data=data)
    assert target(capsys) == ("target:  SO SO-0012 (In Progress): extra line 89 'Packing': "
                              "quantity; price -5 EUR, a credit")


def test_an_order_is_shown_with_the_date_it_was_issued(capsys):
    run(FakeClient(**server({"creation_date": "2003-09-01", "customer": 532})), "so", "show",
        "pk:72")
    out = capsys.readouterr().out.splitlines()
    assert (out[2], out[5:7]) == ("customer      532 Globex", [
        "created       2003-09-01", "issued        2003-09-05"])
