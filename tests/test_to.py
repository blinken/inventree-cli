"""Transfer orders. The server checks little of this itself, so most of
what is tested here is a refusal."""

import pytest
from support import Recorder, applied, next_reference, refusal, sent

from inventree_cli.testing import FakeClient, refused, run

ORDER = {"pk": 75, "reference": "TO-0007", "status": 20, "status_text": "Issued",
         "take_from": 204, "destination": 205, "consume": False}
LINE = {"pk": 87, "order": 75, "part": 405, "quantity": 4, "allocated": 0}
ITEM = {"pk": 630, "part": 405, "quantity": 10, "allocated": 0, "in_stock": True,
        "location": 206, "serial": None, "delete_on_deplete": False}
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
    ({"item": {"in_stock": False}}, "stock pk 630 is not in stock"),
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
     "transfer order TO-0007 is Pending; completing it needs Issued"),
    ({}, "line(s) 87 not fully allocated; allocate them, or complete short in the web UI"),
    ({**FILLED, "item": {"quantity": 3, "allocated": 4}},
     "stock pk 630 holds 3 with 4 allocated; TO-0007 takes 4"),
    ({**FILLED, "item": {"quantity": 5, "allocated": 6}},
     "stock pk 630 holds 5 with 6 allocated; TO-0007 takes 4"),
    ({**FILLED, "item": {"quantity": 3, "allocated": 0}},
     "stock pk 630 holds 3 with 4 allocated; TO-0007 takes 4"),
    ({**FILLED, "item": {"in_stock": False}}, "stock pk 630 is no longer in stock"),
    ({**FILLED, "order": {"destination": None}}, "TO-0007 has no destination"),
])
def test_completions_that_are_refused(change, message):
    assert refusal(*COMPLETE, data=server(**change)) == message


def test_consuming_the_last_of_an_item_leaves_it_at_zero(capsys):
    """The server keeps the item while the transfer order holds it."""
    data = server(**{**FILLED, "order": {"consume": True},
                     "item": {"quantity": 4, "allocated": 4, "delete_on_deplete": True}})
    assert sent(*COMPLETE, data=data)[2] == "order/transfer-order/75/complete/"
    assert capsys.readouterr().out.splitlines()[0] == (
        "consume 4 of 4 from stock pk 630; it stays in stock records at 0")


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


@pytest.mark.parametrize("argv, message", [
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
    ({"active": False}, "1", "part WIDGET-B is inactive"),
    ({}, "1.5", "part WIDGET-B is trackable; the quantity must be whole"),
    ({"pk": 405}, "1", "part WIDGET-B is already on TO-0007"),
])
def test_lines_that_are_refused(part, quantity, message):
    data = server(**{"part/409/": {**PART, **part}})
    assert refusal(*ADD, quantity, data=data) == message


def test_issue_and_hold():
    pending = server(order={"status": 10})
    assert sent("to", "issue", "pk:75", data=pending)[2] == "order/transfer-order/75/issue/"
    assert sent("to", "hold", "pk:75", data=pending)[2] == "order/transfer-order/75/hold/"
    assert refusal("to", "issue", "pk:75", data={**pending, "order/transfer-order-line/": []}) == \
        "transfer order TO-0007 has no lines"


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
