"""Transfer orders. The server checks little of this itself, so most of
what is tested here is a refusal."""

import json

import pytest
from support import Recorder, applied, next_reference, refusal, sent

from inventree_cli import CliError
from inventree_cli import validate as v
from inventree_cli.testing import FakeClient, refused, run

ORDER = {"pk": 75, "reference": "TO-0007", "status": 20, "status_text": "Issued",
         "take_from": 204, "destination": 205, "consume": False}
LINE = {"pk": 87, "order": 75, "part": 405, "quantity": 4, "allocated": 0}
ITEM = {"pk": 630, "part": 405, "quantity": 10, "allocated": 0, "in_stock": True,
        "location": 206, "serial": None, "delete_on_deplete": False,
        "part_detail": {"name": "WIDGET-A"}}
STORES = {"pk": 204, "name": "Stores", "pathstring": "Stores", "structural": False}
LINE_SIDE = {"pk": 205, "name": "Line", "pathstring": "Line", "structural": False}


def server(order={}, line={}, item={}, allocations=(), **more):
    order, line, item = {**ORDER, **order}, {**LINE, **line}, {**ITEM, **item}
    return {
        "order/transfer-order/75/": order,
        "order/transfer-order-line/": [line],
        "order/transfer-order-allocation/": list(allocations),
        "stock/630/": item,
        "stock/": [item],
        "stock/location/204/": STORES,
        "stock/location/206/": {"pk": 206, "pathstring": "Stores/Shelf"},
        "stock/location/205/": LINE_SIDE,
        "stock/location/207/": {"pk": 207, "pathstring": "Storeroom"},
        "user/me/": {"pk": 1, "username": "alice"},
        **more,
    }


ALLOCATE = ("to", "allocate", "pk:75", "--line", "87", "--stock", "pk:630", "--quantity", "4")


def test_allocating_from_under_the_source():
    assert sent(*ALLOCATE, data=server()) == (
        "to.allocate", "POST", "order/transfer-order/75/allocate/",
        {"items": [{"line_item": 87, "stock_item": 630, "quantity": 4.0}]})


def test_allocating_a_serial():
    data = server(item={"serial": "Q390", "quantity": 1})
    assert sent("to", "allocate", "pk:75", "--line", "87", "--serials", "Q390", data=data)[3] == {
        "items": [{"line_item": 87, "stock_item": 630, "quantity": 1}]}


def test_stock_of_a_variant_can_fill_the_line():
    data = server(item={"part": 406}, **{"part/406/": {"pk": 406, "variant_of": 405}})
    assert sent(*ALLOCATE, data=data)[2] == "order/transfer-order/75/allocate/"


@pytest.mark.parametrize("change, message", [
    ({"item": {"part": 406}, "part/406/": {"pk": 406, "variant_of": None}},
     "stock pk 630 is not the line's part or a variant of it"),
    ({"item": {"in_stock": False, "customer": 531}},
     "stock pk 630 is with a customer, not in stock"),
    ({"item": {"in_stock": False, "quantity": 0}}, "stock pk 630 has 0 free; cannot allocate 4"),
    ({"order": {"destination": 206}}, "stock pk 630 is already in the destination of TO-0007"),
    ({"order": {"take_from": None}, "item": {"location": 205}},
     "stock pk 630 is already in the destination of TO-0007"),
    ({"item": {"location": 207}}, "stock pk 630 is not under the source location of TO-0007"),
    ({"item": {"location": None}}, "stock pk 630 is not under the source location of TO-0007"),
    ({"item": {"allocated": 7}}, "stock pk 630 has 3 free; cannot allocate 4"),
    ({"line": {"allocated": 1}}, "line 87 needs 3 more; cannot allocate 4"),
    ({"item": {"serial": "Q390"}}, "stock pk 630 is serialised; use --serials"),
    ({"order": {"status": 30}},
     "transfer order TO-0007 is Complete; allocating needs Pending or Issued or On Hold"),
])
def test_allocations_that_are_refused(change, message):
    assert refusal(*ALLOCATE, data=server(**change)) == message


def test_a_serialised_item_cannot_be_consumed():
    data = server(order={"consume": True}, item={"serial": "Q390", "quantity": 1})
    assert refusal("to", "allocate", "pk:75", "--line", "87", "--serials", "Q390", data=data) == (
        "stock pk 630 is serialised, and the server fails to consume a serialised item on a "
        "transfer order. Remove it in the web UI")


# the item's allocated figure includes what this order holds of it
FILLED = {"line": {"allocated": 4}, "item": {"allocated": 4},
          "allocations": [{"item": 630, "quantity": 4}]}
COMPLETE = ("to", "complete", "pk:75")


def test_completing_a_move():
    policy = Recorder()
    run(FakeClient(policy, **server(**FILLED)), *COMPLETE)
    event, given = policy.seen[0]
    assert (event, given["url"], given["payload"]) == (
        "to.complete", "order/transfer-order/75/complete/",
        {"accept_incomplete_allocation": False})
    assert [i["pk"] for i in given["items"]] == [630]


@pytest.mark.parametrize("change, message", [
    ({**FILLED, "order": {"status": 10}},
     "transfer order TO-0007 is Pending; completing it needs Issued; issue it first "
     "(`to issue`)"),
    ({}, "TO-0007 is short: line 87 405 0 of 4 allocated. Allocate what is missing "
         "(`to allocate`); if none of it will be transferred, cancel TO-0007 in the web UI"),
    ({**FILLED, "item": {"quantity": 3, "allocated": 4}},
     "stock pk 630 holds 3 with 4 allocated; TO-0007 takes 4"),
    ({**FILLED, "item": {"quantity": 5, "allocated": 6}},
     "stock pk 630 holds 5 with 6 allocated; TO-0007 takes 4"),
    ({**FILLED, "item": {"quantity": 3, "allocated": 0}},
     "stock pk 630 holds 3 with 4 allocated; TO-0007 takes 4"),
    ({**FILLED, "item": {"in_stock": False, "consumed_by": 71}},
     "stock pk 630 is consumed by a build, not in stock"),
    ({"order/transfer-order-line/": []},
     "transfer order TO-0007 has no lines; add one first (`to add-line`)"),
    ({**FILLED, "order": {"destination": None}},
     "TO-0007 has no destination; give it one in the web UI"),
    ({**FILLED, "order": {"status": 30, "complete_date": "2003-08-04"}},
     "transfer order TO-0007 is already Complete, completed 2003-08-04; there is nothing to do"),
])
def test_completions_that_are_refused(change, message):
    assert refusal(*COMPLETE, data=server(**change)) == message


def test_an_order_is_closed_short_with_what_is_allocated(capsys):
    lines = [{**LINE, "allocated": 3, "part_detail": {"name": "WIDGET-A"}},
             {**LINE, "pk": 88, "part": 409, "quantity": 0.5, "allocated": 0},
             # nothing is ever allocated to it, and the server asks for nothing
             {**LINE, "pk": 89, "part_detail": {"name": "Design", "virtual": True}}]
    data = server(item={"allocated": 3}, allocations=[{"item": 630, "quantity": 3}],
                  **{"order/transfer-order-line/": lines})
    assert refusal(*COMPLETE, data=data) == (
        "TO-0007 is short: line 87 WIDGET-A 3 of 4 allocated; line 88 409 0 of 0.5 allocated. "
        "Allocate what is missing (`to allocate`); if the rest will not be transferred, give "
        "--accept-short to close the order without it")
    capsys.readouterr()
    assert sent(*COMPLETE, "--accept-short", data=data) == (
        "to.complete", "POST", "order/transfer-order/75/complete/",
        {"accept_incomplete_allocation": True})
    assert capsys.readouterr().out.splitlines()[:3] == [
        "move 3 of 10 from stock pk 630 (WIDGET-A)",
        "target:  TO TO-0007 (Issued) -> Complete, short: line 87 WIDGET-A 3 of 4 allocated; "
        "line 88 409 0 of 0.5 allocated; 1 stock item(s) moved to Line",
        "warning: a Complete order is not opened again, here or in the web UI"]


def test_an_order_with_nothing_allocated_is_not_closed_short():
    assert refusal(*COMPLETE, "--accept-short", data=server()) == (
        "nothing has been allocated on TO-0007; cancel it in the web UI")


def test_the_flag_lets_nothing_else_through(capsys):
    """It is about the quantities of the lines and not about the stock."""
    data = server(**{**FILLED, "order": {"consume": True}, "line": {"allocated": 3}, "item": {
        "allocated": 4, "in_stock": False, "status": 65, "status_text": "Rejected"}})
    assert refusal(*COMPLETE, "--accept-short", data=data) == (
        "stock pk 630 is Rejected, and TO-0007 consumes it. If it is to be written off in that "
        "state, give --accept-status rejected")
    assert sent(*COMPLETE, "--accept-short", data=server(**FILLED))[3] == {
        "accept_incomplete_allocation": False}
    assert capsys.readouterr().out.splitlines()[:3] == [
        "move 4 of 10 from stock pk 630 (WIDGET-A)",
        "note: --accept-short is not needed here",
        "target:  TO TO-0007 (Issued) -> Complete; 1 stock item(s) moved to Line"]


def test_consuming_the_last_of_an_item_leaves_it_at_zero(capsys):
    """The server keeps the item while the transfer order holds it."""
    data = server(**{**FILLED, "order": {"consume": True},
                     "item": {"quantity": 4, "allocated": 4, "delete_on_deplete": True}})
    assert sent(*COMPLETE, data=data)[2] == "order/transfer-order/75/complete/"
    assert capsys.readouterr().out.splitlines()[0] == (
        "consume 4 of 4 from stock pk 630 (WIDGET-A); it stays in stock records at 0")


@pytest.mark.parametrize("argv", [ALLOCATE, COMPLETE])
def test_an_older_server_is_not_trusted_with_transfer_allocations(argv):
    client = FakeClient(**server(**FILLED))
    client.api_version = 511
    assert refused(client, *argv) == (
        "the server is API 511; allocating and completing a transfer order need API 570 "
        "or later. Use the web UI")


CREATE = ("to", "create", "--from", "pk:204", "--to", "pk:205", "--reference", "TO-0009")


def test_creating_a_transfer_order():
    assert sent(*CREATE, data=server()) == (
        "to.create", "POST", "order/transfer-order/",
        {"reference": "TO-0009", "description": "", "consume": False, "responsible": 1,
         "take_from": 204, "destination": 205})


def test_a_target_date_that_is_past_is_sent_and_noted(capsys):
    assert sent(*CREATE, "--target", "2003-08-04", data=server())[3]["target_date"] == (
        "2003-08-04")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new TO TO-0009: from Stores, to Line; target date 2003-08-04 is in the past")


def test_create_gives_the_order_to_a_group_or_a_user():
    owners = server(**{"user/owner/": [
        {"pk": 1, "owner_model": "user", "owner_id": 1, "name": "alice"},
        {"pk": 2, "owner_model": "group", "owner_id": 1, "name": "Stores"}]})
    assert sent(*CREATE, "--responsible", "stores", data=owners)[3]["responsible"] == 2
    assert sent(*CREATE, "--responsible", "user:alice", data=owners)[3]["responsible"] == 1


@pytest.mark.parametrize("argv, message", [
    (("to", "create", "--to", "pk:205", "--target", "4/8/2003"),
     "target date must be YYYY-MM-DD, got '4/8/2003'"),
    (("to", "create"), "give --to, the destination, or --consume to remove the stock"),
    (("to", "create", "--to", "pk:205", "--consume"),
     "--consume removes the stock; it takes no --to"),
    (("to", "create", "--from", "pk:205", "--to", "pk:205"),
     "source and destination are the same location"),
])
def test_orders_that_make_no_sense(argv, message):
    assert refusal(*argv, data=server()) == message


@pytest.mark.parametrize("argv, key, what", [
    (CREATE, "TRANSFERORDER_ENABLED", "transfer orders"),
    (("ro", "create", "--customer", "Acme"), "RETURNORDER_ENABLED", "return orders"),
    (("po", "create", "--supplier", "Acme"), "PURCHASEORDER_ENABLED", "purchase orders"),
    (("build", "create", "--part", "pk:409", "--quantity", "1"), "BUILDORDER_ENABLED",
     "build orders"),
])
def test_an_order_type_that_is_turned_off(argv, key, what):
    data = server(**{f"settings/global/{key}/": {"key": key, "value": "False"}})
    assert refusal(*argv, data=data) == (
        f"{what} are turned off on this server ({key}); one created now would not show in "
        "the web UI")


PART = {"pk": 409, "name": "WIDGET-B", "active": True, "trackable": True}
ADD = ("to", "add-line", "pk:75", "--part", "pk:409", "--quantity")


def test_adding_a_line():
    assert sent(*ADD, "2", data=server(**{"part/409/": PART}))[3] == {
        "order": 75, "part": 409, "quantity": 2.0, "notes": ""}


def test_an_applied_line_is_logged_with_the_order_either_side(monkeypatch, capsys):
    before = {**ORDER, "line_items": 1}
    after = {**before, "line_items": 2}
    c = applied(monkeypatch, *ADD, "2", data=server(order=before, **{"part/409/": PART}),
                answer={"pk": 88}, after={"order/transfer-order/75/": after})
    assert c.sent == [("POST", "order/transfer-order-line/",
                       {"order": 75, "part": 409, "quantity": 2.0, "notes": ""}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(before, after)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 88"


def test_an_applied_creation_reports_the_new_record(monkeypatch, capsys):
    c = applied(monkeypatch, *CREATE, data=server(), answer={"pk": 76})
    assert c.sent == [("POST", "order/transfer-order/", {
        "reference": "TO-0009", "description": "", "consume": False, "responsible": 1,
        "take_from": 204, "destination": 205}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(None, None)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 76"


@pytest.mark.parametrize("part, quantity, message", [
    ({"virtual": True}, "1", "part WIDGET-B is virtual; it has no stock to transfer"),
    ({"active": False}, "1",
     "part WIDGET-B is inactive; if it is to be used again, make it active first (`part set "
     "pk:409 --active`). Its stock can be moved with `stock move` as it is"),
    ({}, "1.5", "part WIDGET-B is trackable; quantity must be a whole number"),
])
def test_lines_that_are_refused(part, quantity, message):
    data = server(**{"part/409/": {**PART, **part}})
    assert refusal(*ADD, quantity, data=data) == message


def test_an_inactive_part_is_sent_to_the_verb_that_takes_its_stock():
    assert err(v.check_to_add_line, {**ORDER, "consume": True}, {**PART, "active": False}, 1,
               []) == (
        "part WIDGET-B is inactive; if it is to be used again, make it active first (`part set "
        "pk:409 --active`). Its stock can be removed with `stock remove` as it is")


@pytest.mark.parametrize("quantity, note", [
    ("1", "line 87 for this part (4)"),
    ("4", "line 87 for this part (4), identical"),
])
def test_a_further_line_for_a_part_is_added_and_noted(quantity, note, capsys):
    data = server(line={"part": 409}, **{"part/409/": PART})
    assert sent(*ADD, quantity, data=data)[3] == {
        "order": 75, "part": 409, "quantity": float(quantity), "notes": ""}
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  TO TO-0007 (Issued): {quantity} of WIDGET-B; the order already has {note}")


def test_issue_and_hold():
    pending = server(order={"status": 10})
    assert sent("to", "issue", "pk:75", data=pending)[2] == "order/transfer-order/75/issue/"
    assert sent("to", "hold", "pk:75", data=pending)[2] == "order/transfer-order/75/hold/"
    assert refusal("to", "issue", "pk:75", data={**pending, "order/transfer-order-line/": []}) == \
        "transfer order TO-0007 has no lines; add one first (`to add-line`)"
    again = server(order={"issue_date": "2003-08-01"})
    assert refusal("to", "issue", "pk:75", data=again) == (
        "transfer order TO-0007 is already Issued, issued 2003-08-01; there is nothing to do")


def test_a_sum_of_floats_is_not_over_the_quantity_held():
    parts = [{"item": 630, "quantity": 0.1}] * 10
    data = server(line={"quantity": 1, "allocated": 1},
                  item={"quantity": 1.0, "allocated": 1.0}, allocations=parts)
    assert sent(*COMPLETE, data=data)[2] == "order/transfer-order/75/complete/"


def test_list_shows_where_the_stock_goes(capsys):
    rows = [{**ORDER, "take_from_detail": STORES, "destination_detail": LINE_SIDE,
             "target_date": "2003-08-04", "line_items": 1, "description": "Line kit"},
            {**ORDER, "pk": 74, "reference": "TO-0006", "status_text": "Pending",
             "take_from_detail": None, "destination_detail": None, "consume": True,
             "target_date": None, "line_items": 0, "description": "Scrap"}]
    client = FakeClient(**{"order/transfer-order/": rows})
    run(client, "to", "list")
    assert capsys.readouterr().out.splitlines() == [
        "pk  ref      status   from    to    consume  target      lines  description",
        "75  TO-0007  Issued   Stores  Line  no       2003-08-04  1      Line kit",
        "74  TO-0006  Pending                yes                  0      Scrap"]
    run(client, "to", "list", "--open")
    assert client.lists == [
        ("order/transfer-order/", {"ordering": "-reference"}),
        ("order/transfer-order/", {"ordering": "-reference", "outstanding": "true"})]


def test_create_takes_the_next_reference_from_the_server(monkeypatch, capsys):
    next_reference(monkeypatch, {"order/transfer-order/": "TO-0008"})
    assert sent("to", "create", "--to", "pk:205", data=server()) == (
        "to.create", "POST", "order/transfer-order/",
        {"reference": "TO-0008", "description": "", "consume": False, "responsible": 1,
         "destination": 205})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new TO TO-0008: from anywhere, to Line")
    taken = server(**{"order/transfer-order/": lambda reference: [ORDER]})
    assert refusal("to", "create", "--to", "pk:205", data=taken) == (
        "TO reference TO-0008 already exists")
    next_reference(monkeypatch, {"order/transfer-order/": None})
    assert refusal("to", "create", "--to", "pk:205", data=server()) == (
        "could not determine next TO reference; give --reference")


# -- stock in a state other than OK ---------------------------------------------

def err(check, *args, **kwargs) -> str:
    with pytest.raises(CliError) as e:
        check(*args, **kwargs)
    return str(e.value)


REJECTED = {"in_stock": False, "status": 65, "status_text": "Rejected"}
CONSUME = {"consume": True, "destination": None}


@pytest.mark.parametrize("where, said", [
    ({"customer": 531}, "with a customer"), ({"sales_order": 312}, "on a sales order"),
    ({"belongs_to": 605}, "installed in another item"), ({"is_building": True}, "in production"),
])
def test_stock_that_is_not_held_is_refused_whatever_its_state(where, said):
    item = {**ITEM, "in_stock": False, "status": 10, "status_text": "OK", **where}
    assert err(v.check_to_item, ORDER, item, 4, right_part=True, in_source=True) == (
        f"stock pk 630 is {said}, not in stock")
    assert err(v.check_to_completing_item, ORDER, item, 4) == (
        f"stock pk 630 is {said}, not in stock")


@pytest.mark.parametrize("order", [{}, CONSUME])
def test_held_stock_is_allocated_in_any_state_and_the_state_is_named(order, capsys):
    """Rejects go to scrap and quarantined goods to review on an order of
    this kind, and `stock move` takes them as well."""
    assert sent(*ALLOCATE, data=server(order=order, item=REJECTED))[3] == {
        "items": [{"line_item": 87, "stock_item": 630, "quantity": 4.0}]}
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  TO TO-0007 (Issued): 4 of stock pk 630 (WIDGET-A), Rejected, to line 87")


def test_a_move_takes_stock_in_any_state_and_names_the_state(capsys):
    data = server(**{**FILLED, "item": {**REJECTED, "allocated": 4}})
    assert sent(*COMPLETE, data=data)[2] == "order/transfer-order/75/complete/"
    assert capsys.readouterr().out.splitlines()[:3] == [
        "move 4 of 10 from stock pk 630 (WIDGET-A), Rejected",
        "target:  TO TO-0007 (Issued) -> Complete; 1 stock item(s) moved to Line",
        "warning: a Complete order is not opened again, here or in the web UI"]


@pytest.mark.parametrize("status, text, flag", [
    (60, "Destroyed", "destroyed"), (65, "Rejected", "rejected"), (70, "Lost", "lost"),
    (75, "Quarantined", "quarantined"),
])
def test_stock_is_consumed_in_such_a_state_only_when_that_is_named(status, text, flag, capsys):
    """An item quarantined after it was allocated would otherwise be
    written off by a script that does not read the plan."""
    data = server(**{**FILLED, "order": CONSUME, "item": {
        "allocated": 4, "in_stock": False, "status": status, "status_text": text}})
    message = (f"stock pk 630 is {text}, and TO-0007 consumes it. If it is to be written off in "
               f"that state, give --accept-status {flag}")
    assert refusal(*COMPLETE, data=data) == message
    other = "lost" if flag != "lost" else "rejected"
    assert refusal(*COMPLETE, "--accept-status", other, data=data) == message
    capsys.readouterr()
    assert sent(*COMPLETE, "--accept-status", flag, data=data)[3] == {
        "accept_incomplete_allocation": False}
    assert capsys.readouterr().out.splitlines()[:2] == [
        f"consume 4 of 10 from stock pk 630 (WIDGET-A), {text}",
        "target:  TO TO-0007 (Issued) -> Complete; 1 stock item(s) consumed"]


@pytest.mark.parametrize("status, text", [
    (10, "OK"), (50, "Attention needed"), (55, "Damaged"), (85, "Returned")])
def test_stock_the_server_counts_as_available_is_consumed_without_a_flag(status, text, capsys):
    data = server(**{**FILLED, "order": CONSUME, "item": {
        "allocated": 4, "status": status, "status_text": text}})
    assert sent(*COMPLETE, data=data)[2] == "order/transfer-order/75/complete/"
    assert capsys.readouterr().out.splitlines()[0] == (
        "consume 4 of 10 from stock pk 630 (WIDGET-A)" + ("" if text == "OK" else f", {text}"))


def test_several_states_are_accepted_and_one_not_needed_is_said(capsys):
    lost = {**ITEM, "pk": 631, "allocated": 1, "status": 70, "status_text": "Lost"}
    data = server(order=CONSUME, line={"allocated": 4}, item={**REJECTED, "allocated": 3},
                  allocations=[{"item": 630, "quantity": 3}, {"item": 631, "quantity": 1}],
                  **{"stock/631/": lost})
    sent(*COMPLETE, "--accept-status", "Rejected", "--accept-status", "lost",
         "--accept-status", "destroyed", data=data)
    assert capsys.readouterr().out.splitlines()[:4] == [
        "consume 3 of 10 from stock pk 630 (WIDGET-A), Rejected",
        "consume 1 of 10 from stock pk 631 (WIDGET-A), Lost",
        "note: --accept-status destroyed is not needed here",
        "target:  TO TO-0007 (Issued) -> Complete; 2 stock item(s) consumed"]
    assert refusal(*COMPLETE, "--accept-status", "scrap", data=data) == (
        "unknown stock status 'scrap'; one of ok, attention, damaged, destroyed, rejected, "
        "lost, quarantined, returned")


def test_a_state_of_the_site_is_accepted_by_its_name_or_the_one_it_stands_for(monkeypatch,
                                                                              capsys):
    # a name read from a server is kept for the life of the process
    monkeypatch.setattr(v.common, "STOCK_STATUS", dict(v.common.STOCK_STATUS))
    monkeypatch.setattr(v.common, "STOCK_STATUS_TEXT", dict(v.common.STOCK_STATUS_TEXT))
    monkeypatch.setattr(v, "STOCK_STATUS", v.common.STOCK_STATUS)
    monkeypatch.setattr(v, "STOCK_STATUS_TEXT", v.common.STOCK_STATUS_TEXT)
    scrap = {**REJECTED, "allocated": 4, "status_custom_key": 66}
    data = server(**{**FILLED, "order": CONSUME, "item": scrap},
                  **{"generic/status/": {"StockStatus": {"values": {
                      "SCRAP": {"key": 66, "name": "SCRAP", "custom": True}}}}})
    for name in ("SCRAP", "rejected"):
        assert sent(*COMPLETE, "--accept-status", name, data=data)[0] == "to.complete"
        assert "note:" not in capsys.readouterr().out


@pytest.mark.parametrize("item, note", [
    ({}, ""), ({"status": 10, "status_text": "OK"}, ""), (REJECTED, ", Rejected"),
    ({"status": 70}, ", lost"),
])
def test_a_state_other_than_ok_follows_the_name_of_the_stock(item, note):
    assert v.state_note({**ITEM, **item}) == note


@pytest.mark.parametrize("order, named", [
    ({**ORDER, **CONSUME}, ["lost"]),
    (ORDER, ["rejected", "lost"]),  # a move takes stock in any state
])
def test_a_state_that_releases_nothing_is_not_needed(order, named):
    assert v.states_not_needed(order, [REJECTED], {"rejected": 65, "lost": 70}) == named


def test_a_serialised_item_is_not_offered_a_flag_that_would_not_help():
    item = {**ITEM, **REJECTED, "serial": "Q390", "quantity": 1}
    assert err(v.check_to_completing_item, {**ORDER, **CONSUME}, item, 1) == (
        "stock pk 630 is serialised, and the server fails to consume a serialised item on a "
        "transfer order. Remove it in the web UI")


# -- stock that is where the order sends it ---------------------------------------

def test_an_item_in_the_destination_has_nowhere_to_move():
    there = {**ITEM, "location": 205}
    assert err(v.check_to_item, ORDER, there, 4, right_part=True, in_source=True) == (
        "stock pk 630 is already in the destination of TO-0007")
    # under the destination is still a move, and a consume order has none
    assert v.check_to_item(ORDER, ITEM, 4, right_part=True, in_source=True) is None
    consume = {**ORDER, "destination": None, "consume": True}
    assert v.check_to_item(consume, {**ITEM, "location": None}, 4, right_part=True,
                           in_source=True) is None


# -- sums of floats ---------------------------------------------------------------

def test_consuming_the_last_of_an_item_in_parts_leaves_it_at_zero(capsys):
    """0.1 + 0.7 falls short of 0.8 as floats."""
    data = server(order={"consume": True}, line={"quantity": 0.8, "allocated": 0.8},
                  item={"quantity": 0.8, "allocated": 0.8},
                  allocations=[{"item": 630, "quantity": 0.1}, {"item": 630, "quantity": 0.7}])
    assert sent(*COMPLETE, data=data)[2] == "order/transfer-order/75/complete/"
    assert capsys.readouterr().out.splitlines()[0] == (
        "consume 0.8 of 0.8 from stock pk 630 (WIDGET-A); it stays in stock records at 0")


# -- an order with more lines or allocations than one read -----------------------

class Server(FakeClient):
    """Sends no more rows than a list asks for, as a server does. A list
    read whole asks for all of them."""

    def list(self, url, /, limit=200, **params):
        return super().list(url, limit=limit, **params)[:limit]


def after(count, last, **fields):
    """Lines of the order: `count` that are filled, then `last`."""
    return [*({**LINE, "pk": 1000 + n, "part": 2000 + n, "allocated": 4, **fields}
              for n in range(count)), last]


def test_completing_checks_the_stock_of_every_allocation():
    """The server moves what an allocation names without looking."""
    gone = {**ITEM, "pk": 631, "in_stock": False, "customer": 531}
    data = server(line={"allocated": 4}, item={"allocated": 4}, **{"stock/631/": gone},
                  allocations=[*[{"item": 630, "quantity": 0.004}] * 1000,
                               {"item": 631, "quantity": 1}])
    assert refused(Server(**data), *COMPLETE) == (
        "stock pk 631 is with a customer, not in stock")


def test_completing_looks_at_every_line_of_a_long_order():
    data = server(**FILLED)
    data["order/transfer-order-line/"] = after(200, LINE)
    assert refused(Server(**data), *COMPLETE) == (
        "TO-0007 is short: line 87 405 0 of 4 allocated. Allocate what is missing "
        "(`to allocate`); if the rest will not be transferred, give --accept-short to close the "
        "order without it")


def test_a_part_on_a_long_order_is_seen_to_be_there(capsys):
    data = server(**{"part/409/": PART})
    data["order/transfer-order-line/"] = after(200, {**LINE, "part": 409})
    run(Server(**data), *ADD, "1")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  TO TO-0007 (Issued): 1 of WIDGET-B; the order already has line 87 for this "
        "part (4)")


def test_allocating_reaches_a_line_past_the_first_two_hundred():
    data = server()
    data["order/transfer-order-line/"] = after(200, LINE)
    policy = Recorder()
    run(Server(policy, **data), *ALLOCATE)
    assert [given["line"]["pk"] for _, given in policy.seen] == [87]


@pytest.mark.parametrize("limit, shown", [([], (200, 200)), (["--limit", "300"], (201, 250))])
def test_show_lists_as_many_rows_as_the_limit_allows(limit, shown, capsys):
    data = server(allocations=[{"pk": n, "item": 630, "quantity": 0.004} for n in range(250)])
    data["order/transfer-order-line/"] = after(200, LINE)
    run(Server(**data), "to", "show", "pk:75", "--json", *limit)
    out = json.loads(capsys.readouterr().out)
    assert (len(out["lines"]), len(out["allocations"])) == shown


# -- naming the line and the stock ------------------------------------------------

@pytest.mark.parametrize("line, message", [
    ("pk:abc", "line pk must be numeric, got 'abc'"),
    ("pk:x:87", "line pk must be numeric, got 'x:87'"),
    ("pk:88", "TO-0007 has no line with pk 88"),
    ("88", "TO-0007 has no line with pk 88. A bare number is a line's pk: to name the line "
           "by its part, use ipn:<IPN> or name:<name>"),
])
def test_a_line_that_cannot_be_found_is_refused(line, message):
    assert refusal("to", "allocate", "pk:75", "--line", line, "--stock", "pk:630",
                   "--quantity", "4", data=server()) == message


@pytest.mark.parametrize("flags, message", [
    (["--stock", "pk:630"], "--stock needs --quantity"),
    (["--serials", "Q390", "--quantity", "1"],
     "--quantity goes with --stock; serials are counted"),
    (["--serials", "Q390,Q390"], "give each serial once"),
    (["--serials", " , "], "give each serial once"),
])
def test_stock_is_named_one_way_or_the_other(flags, message):
    data = server(item={"serial": "Q390", "quantity": 1})
    assert refusal("to", "allocate", "pk:75", "--line", "87", *flags, data=data) == message


@pytest.mark.parametrize("place, source, under", [
    ({"pk": 206, "pathstring": "Stores/Shelf"}, STORES, True),
    (STORES, STORES, True),
    ({"pk": 207, "pathstring": "Storeroom"}, STORES, False),
    (None, STORES, False),
    (None, None, True),
    ({"pk": 207, "pathstring": "Storeroom"}, None, True),
])
def test_a_location_is_under_the_source_or_is_it(place, source, under):
    assert v.location_under(place, source) is under


# -- what a policy is told ----------------------------------------------------------

def test_an_upload_tells_the_policy_which_order_it_is_for(tmp_path):
    f = tmp_path / "pick-list.pdf"
    f.write_bytes(b"%PDF")
    policy = Recorder()
    run(FakeClient(policy, **server()), "to", "attach", "pk:75", str(f))
    (event, given), = policy.seen
    assert (event, given["url"], given["to"]) == ("to.attach", "attachment/", ORDER)


def test_a_pdf_says_when_no_copy_is_on_the_order(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(FakeClient, "download", lambda self, url, out: None)
    template = {"pk": 4, "name": "InvenTree Transfer Order", "enabled": True,
                "attach_to_model": False}
    applied(monkeypatch, "to", "pdf", "pk:75", "-o", str(tmp_path / "out.pdf"),
            data=server(**{"report/template/": [template]}),
            answer={"pk": 141, "complete": True, "output": "/media/out.pdf"})
    assert capsys.readouterr().err == (
        "note: no copy is attached to TO-0007; --attach adds one\n")


# -- how the stock and the numbers read ---------------------------------------------

WIDGET_A = {"part_detail": {"IPN": "W-0001", "name": "WIDGET-A"}}


def test_the_target_names_the_stock_as_the_stock_verbs_do(capsys):
    """By its serial and part, so that the item a serial found can be
    checked before --apply."""
    run(FakeClient(**server(item=WIDGET_A)), *ALLOCATE)
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  TO TO-0007 (Issued): 4 of stock pk 630 (W-0001 WIDGET-A) to line 87")
    run(FakeClient(**server(item={**WIDGET_A, "serial": "Q390", "quantity": 1})),
        "to", "allocate", "pk:75", "--line", "87", "--serials", "Q390")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  TO TO-0007 (Issued): 1 of stock Q390 (W-0001 WIDGET-A) to line 87")
    run(FakeClient(**server(**{**FILLED, "item": {**WIDGET_A, "allocated": 4}})), *COMPLETE)
    assert capsys.readouterr().out.splitlines()[:2] == [
        "move 4 of 10 from stock pk 630 (W-0001 WIDGET-A)",
        "target:  TO TO-0007 (Issued) -> Complete; 1 stock item(s) moved to Line"]


def test_a_large_quantity_is_written_out_in_full(capsys):
    bulk = {**ITEM, "quantity": 2234567.5, "allocated": 1000000}
    assert err(v.check_to_item, ORDER, bulk, 1234568, right_part=True, in_source=True) == (
        "stock pk 630 has 1234567.5 free; cannot allocate 1234568")
    assert err(v.check_to_line_room, ORDER, {**LINE, "quantity": 1234567.5}, 1234568) == (
        "line 87 needs 1234567.5 more; cannot allocate 1234568")
    assert err(v.check_to_completing_item, ORDER, bulk, 2234568) == (
        "stock pk 630 holds 2234567.5 with 2234568 allocated; TO-0007 takes 2234568")
    run(FakeClient(**server(**{"part/409/": {**PART, "trackable": False}})), *ADD, "1234567.5")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  TO TO-0007 (Issued): 1234567.5 of WIDGET-B")


@pytest.mark.parametrize("argv", [(*ADD, "nan"), (*ALLOCATE[:-1], "inf")])
def test_a_quantity_that_is_not_finite_is_a_usage_error(argv, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(**server()), *argv)
    assert e.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"inventree-cli to {argv[1]}: error: argument --quantity: invalid finite_number "
        f"value: {argv[-1]!r}")


def test_the_states_have_names():
    assert (v.TO_PENDING, v.TO_ISSUED, v.TO_ON_HOLD) == (10, 20, 25)
    assert [v.TO_STATUS[s] for s in sorted(v.TO_OPEN)] == ["Pending", "Issued", "On Hold"]
    assert [v.TO_STATUS[s] for s in sorted(v.TO_HOLDABLE)] == ["Pending", "Issued"]


def test_an_order_on_hold_or_closed_is_not_put_on_hold(capsys):
    run(FakeClient(policy := Recorder(), **server(order={"status": 25})), "to", "hold", "pk:75")
    assert capsys.readouterr().out == "no change: transfer order TO-0007 is already On Hold\n"
    assert policy.seen == []
    assert refusal("to", "hold", "pk:75", data=server(order={"status": 30})) == (
        "transfer order TO-0007 is Complete; a hold needs Pending or Issued")


def test_a_control_character_in_a_part_name_is_shown_not_sent_to_the_terminal(capsys):
    named = {"part_detail": {"name": "WIDGET\x1b[2J"}, "allocated": 4}
    run(FakeClient(**server(**{**FILLED, "item": named})), *COMPLETE)
    assert capsys.readouterr().out.splitlines()[0] == (
        "move 4 of 10 from stock pk 630 (WIDGET\\x1b[2J)")


# -- what the sales order verbs already refuse ----------------------------------------

@pytest.mark.parametrize("flags, message", [
    (["--stock", ""], "--stock needs --quantity"),
    (["--stock", "", "--quantity", "1"], "stock item reference '' is empty"),
    (["--serials", ""], "give each serial once"),
])
def test_an_empty_stock_reference_is_refused_and_not_a_traceback(flags, message):
    assert refusal("to", "allocate", "pk:75", "--line", "87", *flags, data=server()) == message


def carrying(*items):
    """A server's stock list, which answers the serial and part filters."""
    def answer(serial=None, part=None, **_):
        return [i for i in items if i["serial"] == serial and part in (None, i["part"])]
    return answer


SERIAL = ("to", "allocate", "pk:75", "--line", "87", "--serials", "Q390")
UNIT = {**ITEM, "serial": "Q390", "quantity": 1}


def test_a_serial_is_looked_for_on_the_lines_part():
    """The server keeps serials apart per part, so another part may carry
    the one given."""
    other = {**UNIT, "pk": 631, "part": 477}
    c = FakeClient(Recorder(), **server(**{"stock/": carrying(UNIT, other)}))
    run(c, *SERIAL)
    assert c.policy.seen[0][1]["payload"] == {
        "items": [{"line_item": 87, "stock_item": 630, "quantity": 1}]}
    assert c.lists[1:] == [("stock/", {"serial": "Q390", "part_detail": "true", "part": 405})]


@pytest.mark.parametrize("items, parts, message", [
    ([{**UNIT, "pk": 631, "part": 477}], {"part/477/": {"pk": 477, "variant_of": None}},
     "stock pk 631 is not the line's part or a variant of it"),
    ([], {}, "stock item with serial 'serial:Q390' not found"),
    ([UNIT, {**UNIT, "pk": 632}], {},
     "serial 'Q390' names 2 stock items for line 87 (pk 630, 632); give the one meant as "
     "pk:<n>"),
], ids=["another part's", "nowhere", "two of the part"])
def test_a_serial_that_names_no_one_item_of_the_lines_part_is_refused(items, parts, message):
    data = server(**{"stock/": carrying(*items), **parts})
    assert refusal(*SERIAL, data=data) == message


def test_a_serial_that_a_variant_has_too_is_not_guessed(capsys):
    """Either fills the line, so the line's part does not decide, as on
    `so allocate`. The pk names the one meant."""
    red = {**UNIT, "pk": 633, "part": 436, "part_detail": {"name": "WIDGET-RED"}}
    held = {("405", "Q390"): [UNIT, red], (None, "Q390"): [UNIT, red]}
    data = server(**{
        "stock/": lambda serial=None, part=None, **_: held.get((part and str(part), serial), []),
        "stock/633/": red, "part/436/": {"pk": 436, "variant_of": 405}})
    assert refusal(*SERIAL, data=data) == (
        "serial 'Q390' names 2 stock items for line 87 (pk 630, 633); give the one meant as "
        "pk:<n>")
    assert sent(*SERIAL[:-1], "pk:633", data=data)[3] == {
        "items": [{"line_item": 87, "stock_item": 633, "quantity": 1}]}
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  TO TO-0007 (Issued): 1 of stock Q390 (WIDGET-RED) (pk 633) to line 87")
    bulk = {**red, "serial": None, "quantity": 4}
    assert refusal(*SERIAL[:-1], "pk:633", data={**data, "stock/633/": bulk}) == (
        "stock pk 633 has no serial number; give it with --stock and --quantity")


FINE = "quantity 0.123456 has more than five decimal places, the most the server holds"


def test_a_quantity_finer_than_the_server_holds_is_refused():
    """The server rounds a line's quantity to five places without a word,
    and refuses an allocation that has more only once it is sent."""
    loose = server(**{"part/409/": {**PART, "trackable": False}})
    assert refusal(*ADD, "0.123456", data=loose) == FINE
    assert sent(*ADD, "0.12345", data=loose)[3]["quantity"] == 0.12345
    assert refusal(*ALLOCATE[:-1], "0.123456", data=server()) == FINE
    assert sent(*ALLOCATE[:-1], "0.12345", data=server())[3]["items"][0]["quantity"] == 0.12345
    assert err(v.check_to_add_line, ORDER, {**PART, "trackable": False}, 0.000001, []) == (
        "quantity 0.000001 has more than five decimal places, the most the server holds")
    assert err(v.check_to_item, ORDER, ITEM, 1.0000001, right_part=True, in_source=True) == (
        "quantity 1.0000001 has more than five decimal places, the most the server holds")


def test_an_issue_says_that_it_replaces_the_date_of_an_earlier_one(capsys):
    held = {"status": 25, "status_text": "On Hold", "issue_date": "2003-06-03"}
    sent("to", "issue", "pk:75", data=server(order=held))
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  TO TO-0007 (On Hold) -> Issued; the server replaces its issue date, "
        "2003-06-03, with today's")


def test_an_order_is_shown_with_its_places_by_path(capsys):
    run(FakeClient(**server()), "to", "show", "pk:75")
    assert capsys.readouterr().out.splitlines()[3:5] == [
        "from         Stores", "to           Line"]
    run(FakeClient(**server(order={"take_from": None, "destination": 999})), "to", "show", "pk:75")
    assert capsys.readouterr().out.splitlines()[3:5] == ["from         ", "to           pk 999"]
