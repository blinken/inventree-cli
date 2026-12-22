"""Transfer orders. The server checks little of this itself, so most of
what is tested here is a refusal."""

import pytest
from support import Recorder, refusal, sent

from inventree_cli.testing import FakeClient, run

ORDER = {"pk": 3, "reference": "TO-0003", "status": 20, "status_text": "Issued",
         "take_from": 10, "destination": 20, "consume": False}
LINE = {"pk": 8, "order": 3, "part": 5, "quantity": 4, "allocated": 0}
ITEM = {"pk": 30, "part": 5, "quantity": 10, "allocated": 0, "in_stock": True,
        "location": 11, "serial": None, "delete_on_deplete": False}
STORES = {"pk": 10, "name": "Stores", "pathstring": "Stores", "structural": False}
LINE_SIDE = {"pk": 20, "name": "Line", "pathstring": "Line", "structural": False}


def server(order={}, line={}, item={}, claimed=(), allocations=(), **more):
    order, line, item = {**ORDER, **order}, {**LINE, **line}, {**ITEM, **item}
    return {
        "order/transfer-order/3/": order,
        "order/transfer-order-line/": [line],
        "order/transfer-order-allocation/":
            lambda **q: list(claimed) if "item" in q else list(allocations),
        "stock/30/": item,
        "stock/": [item],
        "stock/location/10/": STORES,
        "stock/location/11/": {"pk": 11, "pathstring": "Stores/Shelf"},
        "stock/location/20/": LINE_SIDE,
        "stock/location/40/": {"pk": 40, "pathstring": "Storeroom"},
        "user/me/": {"pk": 1, "username": "alice"},
        **more,
    }


ALLOCATE = ("to", "allocate", "pk:3", "--line", "8", "--stock", "pk:30", "--quantity", "4")


def test_allocating_from_under_the_source():
    assert sent(*ALLOCATE, data=server()) == (
        "to.allocate", "POST", "order/transfer-order/3/allocate/",
        {"items": [{"line_item": 8, "stock_item": 30, "quantity": 4.0}]})


def test_allocating_a_serial():
    data = server(item={"serial": "A1", "quantity": 1})
    assert sent("to", "allocate", "pk:3", "--line", "8", "--serials", "A1", data=data)[3] == {
        "items": [{"line_item": 8, "stock_item": 30, "quantity": 1}]}


def test_stock_of_a_variant_can_fill_the_line():
    data = server(item={"part": 6}, **{"part/6/": {"pk": 6, "variant_of": 5}})
    assert sent(*ALLOCATE, data=data)[2] == "order/transfer-order/3/allocate/"


@pytest.mark.parametrize("change, message", [
    ({"item": {"part": 6}, "part/6/": {"pk": 6, "variant_of": None}},
     "stock pk 30 is not the line's part or a variant of it"),
    ({"item": {"in_stock": False}}, "stock pk 30 is not in stock"),
    ({"item": {"location": 40}}, "stock pk 30 is not under the source location of TO-0003"),
    ({"item": {"location": None}}, "stock pk 30 is not under the source location of TO-0003"),
    ({"item": {"allocated": 5}, "claimed": [{"quantity": 2}]},
     "stock pk 30 has 3 free; cannot allocate 4"),
    ({"line": {"allocated": 1}}, "line 8 needs 3 more; cannot allocate 4"),
    ({"item": {"serial": "A1"}}, "stock pk 30 is serialised; use --serials"),
    ({"order": {"status": 30}},
     "transfer order TO-0003 is Complete; allocating needs Pending or Issued or On Hold"),
])
def test_allocations_that_are_refused(change, message):
    assert refusal(*ALLOCATE, data=server(**change)) == message


def test_a_serialised_item_cannot_be_consumed():
    data = server(order={"consume": True}, item={"serial": "A1", "quantity": 1})
    assert refusal("to", "allocate", "pk:3", "--line", "8", "--serials", "A1", data=data) == (
        "stock pk 30 is serialised: the server would leave it in stock and still mark it "
        "consumed. Use `stock remove` in the web UI")


FILLED = {"line": {"allocated": 4}, "allocations": [{"item": 30, "quantity": 4}]}
COMPLETE = ("to", "complete", "pk:3")


def test_completing_a_move():
    policy = Recorder()
    run(FakeClient(policy, **server(**FILLED)), *COMPLETE)
    event, given = policy.seen[0]
    assert (event, given["url"], given["payload"]) == (
        "to.complete", "order/transfer-order/3/complete/",
        {"accept_incomplete_allocation": False})
    assert [i["pk"] for i in given["items"]] == [30]


@pytest.mark.parametrize("change, message", [
    ({**FILLED, "order": {"status": 10}},
     "transfer order TO-0003 is Pending; completing it needs Issued"),
    ({}, "line(s) 8 not fully allocated; allocate them, or complete short in the web UI"),
    ({**FILLED, "item": {"quantity": 3}}, "stock pk 30 has 3 free; TO-0003 holds 4"),
    ({**FILLED, "item": {"in_stock": False}}, "stock pk 30 is no longer in stock"),
    ({**FILLED, "order": {"destination": None}}, "TO-0003 has no destination"),
])
def test_completions_that_are_refused(change, message):
    assert refusal(*COMPLETE, data=server(**change)) == message


EMPTIED = {**FILLED, "order": {"consume": True},
           "item": {"quantity": 4, "delete_on_deplete": True}}


def test_consuming_the_last_of_an_item_needs_the_flag(capsys):
    assert refusal(*COMPLETE, data=server(**EMPTIED)).startswith(
        "stock pk 30 has delete_on_deplete set: taking it to zero makes the server delete it")
    assert sent(*COMPLETE, "--allow-delete", data=server(**EMPTIED))[2] == \
        "order/transfer-order/3/complete/"
    assert "warning: this deletes stock pk 30" in capsys.readouterr().out


CREATE = ("to", "create", "--from", "pk:10", "--to", "pk:20", "--reference", "TO-0004")


def test_creating_a_transfer_order():
    assert sent(*CREATE, data=server()) == (
        "to.create", "POST", "order/transfer-order/",
        {"reference": "TO-0004", "description": "", "consume": False, "responsible": 1,
         "take_from": 10, "destination": 20})


@pytest.mark.parametrize("argv, message", [
    (("to", "create"), "give --to, the destination, or --consume to remove the stock"),
    (("to", "create", "--to", "pk:20", "--consume"),
     "--consume removes the stock; it takes no --to"),
    (("to", "create", "--from", "pk:20", "--to", "pk:20"),
     "source and destination are the same location"),
])
def test_orders_that_make_no_sense(argv, message):
    assert refusal(*argv, data=server()) == message


@pytest.mark.parametrize("argv, key, what", [
    (CREATE, "TRANSFERORDER_ENABLED", "transfer orders"),
    (("ro", "create", "--customer", "Acme"), "RETURNORDER_ENABLED", "return orders"),
])
def test_an_order_type_that_is_turned_off(argv, key, what):
    data = server(**{f"settings/global/{key}/": {"key": key, "value": "False"}})
    assert refusal(*argv, data=data) == (
        f"{what} are turned off on this server ({key}); one created now would not show in "
        "the web UI")


PART = {"pk": 9, "name": "WIDGET-B", "active": True, "trackable": True}
ADD = ("to", "add-line", "pk:3", "--part", "pk:9", "--quantity")


def test_adding_a_line():
    assert sent(*ADD, "2", data=server(**{"part/9/": PART}))[3] == {
        "order": 3, "part": 9, "quantity": 2.0, "notes": ""}


@pytest.mark.parametrize("part, quantity, message", [
    ({"virtual": True}, "1", "part WIDGET-B is virtual; it has no stock to transfer"),
    ({"active": False}, "1", "part WIDGET-B is inactive"),
    ({}, "1.5", "part WIDGET-B is trackable; the quantity must be whole"),
    ({"pk": 5}, "1", "part WIDGET-B is already on TO-0003"),
])
def test_lines_that_are_refused(part, quantity, message):
    data = server(**{"part/9/": {**PART, **part}})
    assert refusal(*ADD, quantity, data=data) == message


def test_issue_and_hold():
    pending = server(order={"status": 10})
    assert sent("to", "issue", "pk:3", data=pending)[2] == "order/transfer-order/3/issue/"
    assert sent("to", "hold", "pk:3", data=pending)[2] == "order/transfer-order/3/hold/"
    assert refusal("to", "issue", "pk:3", data={**pending, "order/transfer-order-line/": []}) == \
        "transfer order TO-0003 has no lines"


def test_a_sum_of_floats_still_counts_as_emptying_the_item():
    """Ten of 0.1 add up to a little under 1 as floats; the server's
    decimals reach zero and delete the item."""
    parts = [{"item": 30, "quantity": 0.1}] * 10
    data = server(order={"consume": True}, line={"quantity": 1, "allocated": 1},
                  item={"quantity": 1.0, "delete_on_deplete": True}, allocations=parts)
    assert refusal(*COMPLETE, data=data).startswith("stock pk 30 has delete_on_deplete set")
