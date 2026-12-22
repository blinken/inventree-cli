"""Offline tests for the shipment life cycle, order completion and the
concession rule (validate.py).

Each refusal asserts the whole message, so a rule that changes meaning or
is quietly dropped fails here."""

import datetime as dt

import pytest

from inventree_cli import CliError
from inventree_cli import validate as v

TODAY = dt.date(2026, 12, 14)

SO = {"pk": 21, "reference": "SO-0046", "status": 15, "issue_date": "2026-12-11"}
SHIP = {"pk": 28, "order": 21, "reference": "1", "shipment_date": None,
        "delivery_date": None, "checked_by": None, "tracking_number": "",
        "allocated_items": 2}
CHECKED = {**SHIP, "checked_by": 2, "checked_by_detail": {"username": "alice"}}
SENT = {**CHECKED, "shipment_date": "2026-12-12", "tracking_number": "1234567890"}
USER = {"pk": 2, "username": "alice"}


def err(fn, *args, **kw):
    with pytest.raises(CliError) as e:
        fn(*args, **kw)
    return str(e.value)


def alloc(serial, status=10, **item):
    return {"pk": 1, "item": 100, "serial": serial, "quantity": 1,
            "item_detail": {"pk": 100, "serial": serial, "status": status,
                            "in_stock": True, "is_building": False, **item}}


ALLOCS = [alloc("1301"), alloc("1302")]


# -- shipment state -------------------------------------------------------

def test_shipment_state():
    assert v.shipment_state(SHIP) == "pending"
    assert v.shipment_state(CHECKED) == "checked"
    assert v.shipment_state(SENT) == "shipped"
    assert v.shipment_state({**SENT, "delivery_date": "2026-12-15"}) == "delivered"
    assert v.shipment_state({**SHIP, "delivery_date": "2026-12-15"}) == "inconsistent"


# -- tracking number ------------------------------------------------------

def test_tracking_accepted():
    assert v.check_tracking(" 1234567890 ") == "1234567890"
    assert v.check_tracking("JD01/46.x_y-2") == "JD01/46.x_y-2"


def test_tracking_refused():
    assert err(v.check_tracking, "  ") == \
        "tracking number is empty; it is replaced, never cleared, by this tool"
    assert err(v.check_tracking, None) == \
        "tracking number is empty; it is replaced, never cleared, by this tool"
    assert err(v.check_tracking, "9" * 101) == \
        "tracking number is 101 characters; InvenTree allows 100"
    assert err(v.check_tracking, "1234 567890") == \
        "tracking number '1234 567890' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"
    assert err(v.check_tracking, "-1234567890") == \
        "tracking number '-1234567890' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"
    assert err(v.check_tracking, "1234;rm") == \
        "tracking number '1234;rm' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"


# -- shipment-set ---------------------------------------------------------

def test_set_tracking_before_despatch():
    assert v.check_shipment_set(SO, SHIP, "1234567890", None, TODAY) == \
        {"tracking_number": "1234567890"}
    assert v.check_shipment_set(SO, {**SHIP, "tracking_number": "111"}, "1234567890",
                                None, TODAY) == {"tracking_number": "1234567890"}


def test_set_tracking_unchanged_is_a_no_op():
    assert v.check_shipment_set(SO, {**SHIP, "tracking_number": "1234567890"},
                                " 1234567890 ", None, TODAY) is None


def test_set_tracking_after_despatch():
    assert v.check_shipment_set(SO, {**SENT, "tracking_number": ""}, "1234567890",
                                None, TODAY) == {"tracking_number": "1234567890"}
    assert err(v.check_shipment_set, SO, SENT, "0987654321", None, TODAY) == \
        "shipment 1 was sent with tracking number '1234567890'; correct a recorded " \
        "tracking number in the web UI"
    assert v.check_shipment_set(SO, SENT, "1234567890", None, TODAY) is None


def test_set_delivery_date():
    assert v.check_shipment_set(SO, SENT, None, "2026-12-14", TODAY) == \
        {"delivery_date": "2026-12-14"}
    assert v.check_shipment_set(SO, SENT, None, "2026-12-12", TODAY) == \
        {"delivery_date": "2026-12-12"}


def test_set_tracking_and_delivery_together():
    sent = {**SENT, "tracking_number": ""}
    assert v.check_shipment_set(SO, sent, "1234567890", "2026-12-13", TODAY) == \
        {"tracking_number": "1234567890", "delivery_date": "2026-12-13"}


def test_set_delivery_date_refusals():
    assert err(v.check_shipment_set, SO, CHECKED, None, "2026-12-13", TODAY) == \
        "shipment 1 has not been sent; a delivery date is recorded after despatch"
    assert err(v.check_shipment_set, SO, SENT, None, "2026-12-11", TODAY) == \
        "delivery date 2026-12-11 is before the shipment date 2026-12-12"
    assert err(v.check_shipment_set, SO, SENT, None, "2026-12-15", TODAY) == \
        "delivery date 2026-12-15 is in the future"
    assert err(v.check_shipment_set, SO, SENT, None, "14/12/2026", TODAY) == \
        "delivery date must be YYYY-MM-DD, got '14/12/2026'"
    delivered = {**SENT, "delivery_date": "2026-12-14"}
    assert err(v.check_shipment_set, SO, delivered, None, "2026-12-13", TODAY) == \
        "shipment 1 records delivery on 2026-12-14; correct a recorded delivery date " \
        "in the web UI"
    assert v.check_shipment_set(SO, delivered, None, "2026-12-14", TODAY) is None


def test_set_never_touches_the_shipment_date():
    for tracking, delivery in (("1234567890", None), (None, "2026-12-14"),
                               ("1234567890", "2026-12-14")):
        payload = v.check_shipment_set(SO, {**SENT, "tracking_number": ""}, tracking,
                                       delivery, TODAY)
        assert "shipment_date" not in payload and "checked_by" not in payload


def test_set_refusals():
    assert err(v.check_shipment_set, SO, SHIP, None, None, TODAY) == "nothing to set"
    assert err(v.check_shipment_set, SO, {**SHIP, "order": 20}, "1", None, TODAY) == \
        "shipment 1 is not on SO-0046"
    assert err(v.check_shipment_set, {**SO, "status": 10}, SHIP, "1", None, TODAY) == \
        "SO-0046 is Pending; shipment details are recorded on an issued order, until it closes"
    assert err(v.check_shipment_set, {**SO, "status": 40}, SHIP, "1", None, TODAY) == \
        "SO-0046 is Cancelled; shipment details are recorded on an issued order, until it closes"
    assert err(v.check_shipment_set, SO, {**SHIP, "delivery_date": "2026-12-14"}, "1",
               None, TODAY) == \
        "shipment 1 has a delivery date but no shipment date; correct it in the web UI first"
    assert err(v.check_shipment_set, SO, SHIP, " ", None, TODAY) == \
        "tracking number is empty; it is replaced, never cleared, by this tool"


def test_set_allowed_on_a_completed_order():
    done = {**SO, "status": 30}
    assert v.check_shipment_set(done, SENT, None, "2026-12-14", TODAY) == \
        {"delivery_date": "2026-12-14"}


# -- shipment-check -------------------------------------------------------

def test_check():
    assert v.check_shipment_check(SO, SHIP, USER) == {"checked_by": 2}
    assert v.check_shipment_check(SO, CHECKED, USER) is None


def test_check_refusals():
    assert err(v.check_shipment_check, SO, {**SHIP, "allocated_items": 0}, USER) == \
        "shipment 1 has no stock allocated; there is nothing to check"
    assert err(v.check_shipment_check, SO, SENT, USER) == \
        "shipment 1 has already been sent"
    assert err(v.check_shipment_check, {**SO, "status": 30}, SHIP, USER) == \
        "SO-0046 is Complete; only the shipment of an In Progress order is checked"
    assert err(v.check_shipment_check, {**SO, "status": 10}, SHIP, USER) == \
        "SO-0046 is Pending; only the shipment of an In Progress order is checked"
    assert err(v.check_shipment_check, SO, {**SHIP, "order": 3}, USER) == \
        "shipment 1 is not on SO-0046"
    other = {**CHECKED, "checked_by": 5, "checked_by_detail": {"username": "ian"}}
    assert err(v.check_shipment_check, SO, other, USER) == \
        "shipment 1 was checked by ian; withdraw that check first (--uncheck) to check it as yourself"


def test_uncheck():
    assert v.check_shipment_check(SO, CHECKED, USER, uncheck=True) == {"checked_by": None}
    assert v.check_shipment_check(SO, SHIP, USER, uncheck=True) is None
    assert err(v.check_shipment_check, SO, SENT, USER, True) == \
        "shipment 1 has already been sent"


# -- shipment-ship --------------------------------------------------------

def ship(shipment=None, allocs=None, date="2026-12-12", tracking=None, no_tracking=False,
         delivery=None, accepted=None, so=None):
    return v.check_shipment_ship(
        so or SO, shipment or {**CHECKED, "tracking_number": "1234567890"},
        ALLOCS if allocs is None else allocs, date, tracking, no_tracking, delivery,
        accepted, TODAY)


def test_ship_payload():
    assert ship() == {"shipment_date": "2026-12-12"}
    assert ship(tracking="1234567890") == {"shipment_date": "2026-12-12"}
    assert ship(tracking="0987654321") == \
        {"shipment_date": "2026-12-12", "tracking_number": "0987654321"}
    assert ship(shipment=CHECKED, tracking="1234567890") == \
        {"shipment_date": "2026-12-12", "tracking_number": "1234567890"}
    assert ship(delivery="2026-12-14") == \
        {"shipment_date": "2026-12-12", "delivery_date": "2026-12-14"}
    assert ship(shipment=CHECKED, no_tracking=True) == {"shipment_date": "2026-12-12"}
    assert ship(date="2026-12-11") == {"shipment_date": "2026-12-11"}
    assert ship(date="2026-12-14") == {"shipment_date": "2026-12-14"}


def test_ship_state_refusals():
    assert err(ship, shipment={**SHIP, "tracking_number": "1"}) == \
        "shipment 1 has not been checked; run so shipment-check first"
    assert err(ship, shipment=SENT) == "shipment 1 has already been sent"
    assert err(ship, so={**SO, "status": 20}) == \
        "SO-0046 is Shipped; only the shipment of an In Progress order is sent"
    assert err(ship, so={**SO, "status": 10}) == \
        "SO-0046 is Pending; only the shipment of an In Progress order is sent"
    assert err(ship, shipment={**CHECKED, "order": 9, "tracking_number": "1"}) == \
        "shipment 1 is not on SO-0046"


def test_ship_allocation_refusals():
    base = {**CHECKED, "tracking_number": "1234567890"}
    assert err(ship, shipment={**base, "allocated_items": 0}, allocs=[]) == \
        "shipment 1 has no stock allocated"
    assert err(ship, allocs=[]) == "shipment 1 has no stock allocated"
    assert err(ship, shipment={**base, "allocated_items": 3}) == \
        "shipment 1: the server counts 3 allocated item(s) but 2 allocation record(s) were read"


def test_ship_tracking_refusals():
    assert err(ship, shipment=CHECKED) == \
        "shipment 1 has no tracking number; give --tracking, or --no-tracking if there is none"
    assert err(ship, shipment=CHECKED, tracking="1234567890", no_tracking=True) == \
        "--tracking and --no-tracking contradict each other"
    assert err(ship, tracking="12 34") == \
        "tracking number '12 34' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"


def test_ship_date_refusals():
    assert err(ship, date="2026-12-15") == "shipment date 2026-12-15 is in the future"
    assert err(ship, date="2026-12-10") == \
        "shipment date 2026-12-10 is before the date the order was issued 2026-12-11"
    assert err(ship, date="yesterday") == "shipment date must be YYYY-MM-DD, got 'yesterday'"
    assert err(ship, delivery="2026-12-11") == \
        "delivery date 2026-12-11 is before the shipment date 2026-12-12"
    assert err(ship, delivery="2026-12-15") == "delivery date 2026-12-15 is in the future"


def test_ship_refuses_stock_that_is_not_ok():
    bad = ALLOCS + [alloc("1303", 55), alloc("1304", 65)]
    base = {**CHECKED, "tracking_number": "1234567890", "allocated_items": 4}
    assert err(ship, shipment=base, allocs=bad) == \
        "cannot send: 1303 is damaged, not OK; 1304 is rejected, not OK"


def test_ship_concession_releases_only_the_accepted_status():
    damaged = v.STOCK_STATUS["damaged"]
    mixed = ALLOCS + [alloc("1303", damaged)]
    base = {**CHECKED, "tracking_number": "1234567890", "allocated_items": 3}
    assert ship(shipment=base, allocs=mixed, accepted=damaged) == {"shipment_date": "2026-12-12"}
    both = mixed + [alloc("1304", v.STOCK_STATUS["rejected"])]
    base4 = {**base, "allocated_items": 4}
    assert err(ship, shipment=base4, allocs=both, accepted=damaged) == \
        "cannot send: 1304 is rejected; only OK or damaged stock is accepted here"
    attention = v.STOCK_STATUS["attention"]
    assert err(ship, shipment=base, allocs=mixed, accepted=attention) == \
        "cannot send: 1303 is damaged; only OK or attention stock is accepted here"


def test_ship_refuses_unfinished_or_missing_stock():
    base = {**CHECKED, "tracking_number": "1234567890", "allocated_items": 1}
    assert err(ship, shipment=base, allocs=[alloc("1301", is_building=True)]) == \
        "cannot send: 1301 is still in production"
    assert err(ship, shipment=base, allocs=[alloc("1301", in_stock=False)]) == \
        "cannot send: 1301 is not in stock"
    assert err(ship, shipment=base, allocs=[{"pk": 1, "item": 100, "serial": "1301"}]) == \
        "cannot send: 1301 has no stock item detail"


def test_ship_is_not_sent_by_the_concession_alone():
    damaged = v.STOCK_STATUS["damaged"]
    mixed = ALLOCS + [alloc("1303", damaged)]
    base = {**CHECKED, "tracking_number": "1234567890", "allocated_items": 3}
    assert err(ship, shipment={**base, "checked_by": None}, allocs=mixed, accepted=damaged) == \
        "shipment 1 has not been checked; run so shipment-check first"


# -- concession -----------------------------------------------------------

def test_concession_none_claimed():
    assert v.check_concession(None, None) is None


def test_concession_accepted():
    assert v.check_concession("damaged", "NCR-12") == 55
    assert v.check_concession(" Attention ", " NCR-12 ") == 50


def test_concession_refusals():
    together = ("--accept-status and --concession go together: the status accepted "
                "and the reference of the record that says why")
    assert err(v.check_concession, "damaged", None) == together
    assert err(v.check_concession, "damaged", "  ") == together
    assert err(v.check_concession, None, "NCR-12") == together
    for status in ("ok", "rejected", "quarantined", "destroyed", "lost", "returned",
                   "nonsense"):
        assert err(v.check_concession, status, "NCR-12") == \
            f"status {status!r} cannot be accepted under concession; only attention or " \
            "damaged stock can be"


# -- allocation under a concession ---------------------------------------

AL_SO = {"pk": 21, "reference": "SO-0046", "status": 15}
AL_LINE = {"pk": 63, "order": 21, "part": 266, "quantity": 39, "allocated": 35, "shipped": 0}
AL_SHIP = {"pk": 28, "reference": "1", "order": 21, "shipment_date": None, "checked_by": None}


def stock(serial, status):
    return {"pk": 1, "serial": serial, "part": 266, "in_stock": True, "status": status,
            "allocated": 0}


def test_allocate_concession():
    items = [stock("1303", 55), stock("1304", 55)]
    v.check_so_allocate(AL_SO, AL_LINE, AL_SHIP, items, 55)
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, items) == \
        "cannot allocate: 1303 is damaged, not OK; 1304 is damaged, not OK"
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP,
               [stock("1303", 65)], 55) == \
        "cannot allocate: 1303 is rejected; only OK or damaged stock is accepted here"
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP,
               [stock("1303", 75)], 55) == \
        "cannot allocate: 1303 is quarantined; only OK or damaged stock is accepted here"


def test_allocate_still_needs_room_on_the_line_under_a_concession():
    items = [stock(f"140{i}", 55) for i in range(5)]
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, items, 55) == \
        "5 item(s) given; line 63 needs 4 more"


def test_allocate_refused_into_a_checked_shipment():
    assert err(v.check_so_allocate, AL_SO, AL_LINE, {**AL_SHIP, "checked_by": 2},
               [stock("1303", 10)]) == \
        "shipment 1 has been checked, and this allocation would change what was checked; " \
        "withdraw the check (so shipment-check --uncheck), allocate, then check it again"


# -- order completion -----------------------------------------------------

def line(shipped=39, quantity=39, **kw):
    return {"pk": 63, "part": 266, "quantity": quantity, "shipped": shipped,
            "part_detail": {"name": "GX-100"}, **kw}


def test_complete():
    assert v.check_so_complete(SO, [line()], [SENT]) == {"accept_incomplete": False}
    assert v.check_so_complete({**SO, "status": 20}, [line()], [SENT]) == \
        {"accept_incomplete": False}


def test_complete_refusals():
    assert err(v.check_so_complete, {**SO, "status": 30}, [line()], [SENT]) == \
        "SO-0046 is Complete; only an In Progress or Shipped order is completed"
    assert err(v.check_so_complete, {**SO, "status": 10}, [line()], [SENT]) == \
        "SO-0046 is Pending; only an In Progress or Shipped order is completed"
    assert err(v.check_so_complete, SO, [line()], []) == "SO-0046 has no shipments"
    assert err(v.check_so_complete, SO, [line()], [SENT, {**SHIP, "reference": "2"}]) == \
        "shipment(s) 2 not sent; send them, or remove an unused shipment in the web UI"
    assert err(v.check_so_complete, SO, [line(shipped=35)], [SENT]) == \
        "lines not shipped in full: line 63 GX-100 35/39"
    assert err(v.check_so_complete, SO, [], [SENT]) == "SO-0046 has no lines"


def test_complete_ignores_virtual_lines():
    virtual = line(shipped=0, part_detail={"name": "Shipping", "virtual": True})
    assert v.check_so_complete(SO, [line(), virtual], [SENT]) == {"accept_incomplete": False}


# -- summary --------------------------------------------------------------

def test_summarise_allocations():
    assert v.summarise_allocations(ALLOCS) == "2 OK"
    assert v.summarise_allocations(ALLOCS + [alloc("a", 55), alloc("b", 55)]) == \
        "2 OK, 2 Damaged"
    assert v.summarise_allocations([alloc("a", 55), alloc("b", 65)]) == \
        "1 Damaged, 1 Rejected"
    assert v.summarise_allocations([]) == ""
