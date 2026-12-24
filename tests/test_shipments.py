"""Offline tests for the shipment life cycle, order completion and the
concession rule (validate.py).

Each refusal asserts the whole message, so a rule that changes meaning or
is quietly dropped fails here. The last section runs the order's own verbs
(set, create, add-line, issue) through the command."""

import datetime as dt

import pytest
from support import Recorder, applied, refusal, sent

from inventree_cli import CliError
from inventree_cli import validate as v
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


def alloc(serial, status=10, **item):
    return {"pk": 95, "item": 601, "serial": serial, "quantity": 1,
            "item_detail": {"pk": 601, "serial": serial, "status": status,
                            "in_stock": True, "is_building": False, **item}}


ALLOCS = [alloc("Q341"), alloc("Q342")]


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


def test_tracking_refused():
    assert err(v.check_tracking, "  ") == \
        "tracking number is empty; it is replaced, never cleared, by this tool"
    assert err(v.check_tracking, None) == \
        "tracking number is empty; it is replaced, never cleared, by this tool"
    assert err(v.check_tracking, "Z" * 101) == \
        "tracking number is 101 characters; InvenTree allows 100"
    assert err(v.check_tracking, "TRK AAA1") == \
        "tracking number 'TRK AAA1' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"
    assert err(v.check_tracking, "-TRKAAA1") == \
        "tracking number '-TRKAAA1' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"
    assert err(v.check_tracking, "TRK;rm") == \
        "tracking number 'TRK;rm' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"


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
        "shipment 1 was sent with tracking number 'TRKAAA1'; correct a recorded " \
        "tracking number in the web UI"
    assert v.check_shipment_set(SO, SENT, "TRKAAA1", None, TODAY) is None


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
        "shipment 1 records delivery on 2003-09-23; correct a recorded delivery date " \
        "in the web UI"
    assert v.check_shipment_set(SO, delivered, None, "2003-09-23", TODAY) is None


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
    assert err(v.check_shipment_set, {**SO, "status": 10}, SHIP, "1", None, TODAY) == \
        "SO-0012 is Pending; shipment details are recorded on an issued order, until it closes"
    assert err(v.check_shipment_set, {**SO, "status": 40}, SHIP, "1", None, TODAY) == \
        "SO-0012 is Cancelled; shipment details are recorded on an issued order, until it closes"
    assert err(v.check_shipment_set, SO, {**SHIP, "delivery_date": "2003-09-23"}, "1",
               None, TODAY) == \
        "shipment 1 has a delivery date but no shipment date; correct it in the web UI first"
    assert err(v.check_shipment_set, SO, SHIP, " ", None, TODAY) == \
        "tracking number is empty; it is replaced, never cleared, by this tool"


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
        "SO-0012 is Complete; only the shipment of an In Progress order is checked"
    assert err(v.check_shipment_check, {**SO, "status": 10}, SHIP, USER) == \
        "SO-0012 is Pending; only the shipment of an In Progress order is checked"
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


def test_ship_state_refusals():
    assert err(ship, shipment={**SHIP, "tracking_number": "1"}) == \
        "shipment 1 has not been checked; run so shipment-check first"
    assert err(ship, shipment=SENT) == "shipment 1 has already been sent"
    assert err(ship, so={**SO, "status": 20}) == \
        "SO-0012 is Shipped; only the shipment of an In Progress order is sent"
    assert err(ship, so={**SO, "status": 10}) == \
        "SO-0012 is Pending; only the shipment of an In Progress order is sent"
    assert err(ship, shipment={**CHECKED, "order": 79, "tracking_number": "1"}) == \
        "shipment 1 is not on SO-0012"


def test_ship_allocation_refusals():
    base = {**CHECKED, "tracking_number": "TRKAAA1"}
    assert err(ship, shipment={**base, "allocated_items": 0}, allocs=[]) == \
        "shipment 1 has no stock allocated"
    assert err(ship, allocs=[]) == "shipment 1 has no stock allocated"
    assert err(ship, shipment={**base, "allocated_items": 3}) == \
        "shipment 1: the server counts 3 allocated item(s) but 2 allocation record(s) were read"


def test_ship_tracking_refusals():
    assert err(ship, shipment=CHECKED) == \
        "shipment 1 has no tracking number; give --tracking, or --no-tracking if there is none"
    assert err(ship, shipment=CHECKED, tracking="TRKAAA1", no_tracking=True) == \
        "--tracking and --no-tracking contradict each other"
    assert err(ship, tracking="AB CD") == \
        "tracking number 'AB CD' may hold letters, digits, '.', '_', '/' and '-' only, with no spaces"


def test_ship_date_refusals():
    assert err(ship, date="2003-09-24") == "shipment date 2003-09-24 is in the future"
    assert err(ship, date="2003-09-02") == \
        "shipment date 2003-09-02 is before the date the order was issued 2003-09-05"
    assert err(ship, date="yesterday") == "shipment date must be YYYY-MM-DD, got 'yesterday'"
    assert err(ship, delivery="2003-09-05") == \
        "delivery date 2003-09-05 is before the shipment date 2003-09-09"
    assert err(ship, delivery="2003-09-24") == "delivery date 2003-09-24 is in the future"


def test_ship_refuses_stock_that_is_not_ok():
    bad = ALLOCS + [alloc("Q343", 55), alloc("Q344", 65)]
    base = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 4}
    assert err(ship, shipment=base, allocs=bad) == \
        "cannot send: Q343 is damaged, not OK; Q344 is rejected, not OK"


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


def test_ship_is_not_sent_by_the_concession_alone():
    damaged = v.STOCK_STATUS["damaged"]
    mixed = ALLOCS + [alloc("Q343", damaged)]
    base = {**CHECKED, "tracking_number": "TRKAAA1", "allocated_items": 3}
    assert err(ship, shipment={**base, "checked_by": None}, allocs=mixed, accepted=damaged) == \
        "shipment 1 has not been checked; run so shipment-check first"


# -- concession -----------------------------------------------------------

def test_concession_none_claimed():
    assert v.check_concession(None, None) is None


def test_concession_accepted():
    assert v.check_concession("damaged", "WAIVER-A") == 55
    assert v.check_concession(" Attention ", " WAIVER-A ") == 50


def test_concession_refusals():
    together = ("--accept-status and --concession go together: the status accepted "
                "and the reference of the record that says why")
    assert err(v.check_concession, "damaged", None) == together
    assert err(v.check_concession, "damaged", "  ") == together
    assert err(v.check_concession, None, "WAIVER-A") == together
    for status in ("ok", "rejected", "quarantined", "destroyed", "lost", "returned",
                   "nonsense"):
        assert err(v.check_concession, status, "WAIVER-A") == \
            f"status {status!r} cannot be accepted under concession; only attention or " \
            "damaged stock can be"


# -- allocation under a concession ---------------------------------------

AL_SO = {"pk": 72, "reference": "SO-0012", "status": 15}
AL_LINE = {"pk": 81, "order": 72, "part": 435, "quantity": 7, "allocated": 3, "shipped": 0}
AL_SHIP = {"pk": 91, "reference": "1", "order": 72, "shipment_date": None, "checked_by": None}


def stock(serial, status):
    return {"pk": 601, "serial": serial, "part": 435, "in_stock": True, "status": status,
            "allocated": 0}


def test_allocate_concession():
    items = [stock("Q343", 55), stock("Q344", 55)]
    v.check_so_allocate(AL_SO, AL_LINE, AL_SHIP, items, 55)
    assert err(v.check_so_allocate, AL_SO, AL_LINE, AL_SHIP, items) == \
        "cannot allocate: Q343 is damaged, not OK; Q344 is damaged, not OK"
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
        "withdraw the check (so shipment-check --uncheck), allocate, then check it again"


# -- order completion -----------------------------------------------------

def line(shipped=7, quantity=7, **kw):
    return {"pk": 81, "part": 435, "quantity": quantity, "shipped": shipped,
            "part_detail": {"name": "GADGET-A"}, **kw}


def test_complete():
    assert v.check_so_complete(SO, [line()], [SENT]) == {"accept_incomplete": False}
    assert v.check_so_complete({**SO, "status": 20}, [line()], [SENT]) == \
        {"accept_incomplete": False}


def test_complete_refusals():
    assert err(v.check_so_complete, {**SO, "status": 30}, [line()], [SENT]) == \
        "SO-0012 is Complete; only an In Progress or Shipped order is completed"
    assert err(v.check_so_complete, {**SO, "status": 10}, [line()], [SENT]) == \
        "SO-0012 is Pending; only an In Progress or Shipped order is completed"
    assert err(v.check_so_complete, SO, [line()], []) == "SO-0012 has no shipments"
    assert err(v.check_so_complete, SO, [line()], [SENT, {**SHIP, "reference": "2"}]) == \
        "shipment(s) 2 not sent; send them, or remove an unused shipment in the web UI"
    assert err(v.check_so_complete, SO, [line(shipped=3)], [SENT]) == \
        "lines not shipped in full: line 81 GADGET-A 3/7"
    assert err(v.check_so_complete, SO, [], [SENT]) == "SO-0012 has no lines"


def test_complete_ignores_virtual_lines():
    virtual = line(shipped=0, part_detail={"name": "Packing", "virtual": True})
    assert v.check_so_complete(SO, [line(), virtual], [SENT]) == {"accept_incomplete": False}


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
SO_LINE = {"pk": 81, "order": 72, "part": 435, "quantity": 7}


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
        "target:  SO SO-0012: target_date, customer_reference"]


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
    assert capsys.readouterr().out.splitlines()[0] == "target:  SO SO-0012: line GADGET-A x 2"
    assert sent(*ADD_LINE, "2", "--price", "12.5", "--currency", "GBP", data=server())[3] == {
        "order": 72, "part": 435, "quantity": 2.0, "sale_price": 12.5,
        "sale_price_currency": "GBP"}


def test_so_issue(capsys):
    client = FakeClient(Recorder(), **server({"status": 10}))
    run(client, *ISSUE)
    assert client.lists == [("order/so-line/", {"order": 72})]
    (event, given), = client.policy.seen
    assert (event, given["method"], given["url"], given["payload"]) == (
        "so.issue", "POST", "order/so/72/issue/", {})
    assert capsys.readouterr().out.splitlines()[0] == "target:  SO SO-0012 -> In Progress"


@pytest.mark.parametrize("argv, change, message", [
    (SET, {}, "nothing to set"),
    ((*SET, "--description", "Spares"), {"order": {"status": 30}},
     "SO SO-0012 is Complete; it can only be edited while Pending, In Progress or On Hold"),
    ((*CREATE, "P-9"), {}, "project code 'P-9' matches 0 codes"),
    ((*CREATE, "302"), {"project-code/": [*CODES, {"pk": 303, "code": "302"}]},
     "project code '302' matches 2 codes"),
    ((*ADD_LINE, "2", "--price", "-1"), {}, "price must not be negative"),
    ((*ADD_LINE, "2"), {"order": {"status": 30}},
     "SO SO-0012 is Complete; lines are added while Pending, In Progress or On Hold"),
    (ISSUE, {}, "SO SO-0012 is In Progress; only a Pending or On Hold order can be issued"),
    (ISSUE, {"order": {"status": 10}, "order/so-line/": []}, "SO SO-0012 has no lines"),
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
