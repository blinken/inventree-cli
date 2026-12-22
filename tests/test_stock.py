"""Stock quantity and field verbs."""

import argparse

import pytest

from inventree_cli import cmd_stock, resolve
from inventree_cli import validate as v
from inventree_cli.testing import FakeClient, run

from support import refusal, sent

BULK = {"pk": 5, "serial": None, "part": 248, "quantity": 10.0, "allocated": 2.0,
        "status": 10, "location": 3, "delete_on_deplete": False, "installed_items": 0,
        "part_detail": {"name": "WIDGET", "IPN": "W-1", "trackable": True}}
LABEL = "stock pk 5 (W-1 WIDGET)"
SHELF = {"pk": 3, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}
PART = {"pk": 248, "name": "WIDGET", "active": True, "trackable": True}

DELETION = (
    "stock pk 5 has delete_on_deplete set: taking it to zero makes the server delete "
    "it, and its history, test results and attachments are removed with it. Either:\n"
    "  1. re-run with --allow-delete, to delete the item and its history; or\n"
    "  2. first run `stock set pk:5 --keep-when-empty --apply`, then re-run: the item "
    "stays at zero with its history.")


@pytest.fixture
def item(monkeypatch):
    def put(**changes):
        record = {**BULK, **changes}
        monkeypatch.setattr(resolve, "stock", lambda c, ref: record)
        monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
        return record
    put()
    return put


def test_add(item):
    assert sent("stock", "add", "5", "--quantity", "3") == (
        "stock.add", "POST", "stock/add/", {"items": [{"pk": 5, "quantity": 3.0}],
                                            "notes": ""})


def test_remove_keeps_to_what_is_free(item):
    assert sent("stock", "remove", "5", "--quantity", "8", "--notes", "scrap") == (
        "stock.remove", "POST", "stock/remove/",
        {"items": [{"pk": 5, "quantity": 8.0}], "notes": "scrap"})
    assert refusal("stock", "remove", "5", "--quantity", "9", "--notes", "scrap") == (
        "stock pk 5 has 8 free (10 less 2 allocated); cannot remove 9")


@pytest.mark.parametrize("changes, message", [
    ({"serial": "A-1"}, "stock pk 5 is serialised; its quantity cannot be changed"),
    ({"customer": 97}, "stock pk 5 is with a customer, not in stock"),
    ({"is_building": True}, "stock pk 5 is in production, not in stock"),
])
def test_quantity_is_only_changed_on_bulk_stock_we_hold(item, changes, message):
    item(**changes)
    assert refusal("stock", "add", "5", "--quantity", "1") == message


def test_a_trackable_part_moves_in_whole_units(item):
    assert refusal("stock", "add", "5", "--quantity", "1.5") == (
        "stock pk 5 is a trackable part; quantity must be a whole number")


def test_count_sends_an_unchanged_quantity(item):
    assert sent("stock", "count", "5", "--quantity", "10", "--location", "Shelf") == (
        "stock.count", "POST", "stock/count/",
        {"items": [{"pk": 5, "quantity": 10.0}], "notes": "", "location": 3})
    assert refusal("stock", "count", "5", "--quantity", "1") == (
        "stock pk 5 has 2 allocated; a count of 1 is below that")


@pytest.mark.parametrize("argv", [
    ["remove", "5", "--quantity", "10", "--notes", "used"],
    ["count", "5", "--quantity", "0"],
])
def test_emptying_an_item_the_server_would_delete_needs_the_flag(item, argv, capsys):
    item(allocated=0, delete_on_deplete=True)
    assert refusal("stock", *argv) == DELETION
    run(FakeClient(), "stock", *argv, "--allow-delete")
    assert capsys.readouterr().out.splitlines()[0] == (
        "warning: this deletes stock pk 5; its history, test results and "
        "attachments are removed")


@pytest.mark.parametrize("changes", [{"delete_on_deplete": False},
                                     {"sales_order": 4}, {"installed_items": 1}])
def test_no_flag_is_needed_where_the_server_keeps_the_item(changes):
    record = {**BULK, "delete_on_deplete": True, **changes}
    assert v.would_delete(record, 0) is False


def test_a_record_that_does_not_say_is_treated_as_deletable():
    assert v.would_delete({"pk": 1}, 0) is True
    assert v.would_delete({"pk": 1}, 1) is False


def test_an_applied_deletion_logs_what_goes_with_the_item(item):
    record = item(allocated=0, delete_on_deplete=True)
    client = FakeClient(**{"stock/track/": [{"pk": 70}], "stock/test/": [{"pk": 80}],
                           "attachment/": [{"pk": 90}]})
    client.apply = True
    args = argparse.Namespace(allow_delete=True)
    assert cmd_stock.quantity._deletion(client, args, record, 0) == {
        "snapshot": {"history": [{"pk": 70}], "tests": [{"pk": 80}],
                     "attachments": [{"pk": 90}]}}


def test_serialise(item):
    item(allocated=0)
    data = {"part/248/": PART}
    assert sent("stock", "serialise", "5", "--serials", "A-1,A-2", "--location", "Shelf",
                data=data) == (
        "stock.serialise", "POST", "stock/5/serialize/",
        {"quantity": 2, "serial_numbers": "A-1,A-2", "destination": 3, "notes": ""})
    item(quantity=2.0, allocated=0, delete_on_deplete=True)
    assert refusal("stock", "serialise", "5", "--serials", "A-1,A-2",
                   "--location", "Shelf", data=data) == DELETION


def test_set_sends_only_what_differs(item):
    item(packaging="reel", delete_on_deplete=True, expiry_date=None)
    assert sent("stock", "set", "5", "--packaging", "reel", "--expiry", "2027-01-31",
                "--keep-when-empty") == (
        "stock.set", "PATCH", "stock/5/",
        {"expiry_date": "2027-01-31", "delete_on_deplete": False})
    assert refusal("stock", "set", "5", "--packaging", " ") == (
        "packaging is empty; a field is replaced, never cleared, by this tool")
    assert refusal("stock", "set", "5") == "nothing to set"


def test_list_filters_are_the_servers(monkeypatch):
    client = FakeClient()
    run(client, "stock", "list", "--allocated", "--expired", "--expiry-before",
        "2027-01-01", "--serial-from", "10", "--serial-to", "20", "--search", "x")
    assert client.lists[-1] == ("stock/", {
        "part_detail": "true", "location_detail": "true", "ordering": "-pk",
        "search": "x", "allocated": "true", "expired": "true",
        "expiry_before": "2027-01-01", "serial_gte": "10", "serial_lte": "20",
        "in_stock": "true"})


def test_history_and_serial_numbers(item, monkeypatch, capsys):
    run(FakeClient(**{"stock/track/": [{"pk": 1, "label": "Stock counted",
                                        "deltas": {"quantity": 4}}]}),
        "stock", "history", "5")
    assert "Stock counted  " in capsys.readouterr().out
    monkeypatch.setattr(resolve, "part", lambda c, ref: PART)
    run(FakeClient(**{"part/248/serial-numbers/": {"latest": "9", "next": "10"}}),
        "stock", "serials", "WIDGET")
    assert capsys.readouterr().out == "part 248 WIDGET\nlatest  9\nnext    10\n"


def test_moving_several_items_sends_one_transfer(monkeypatch):
    items = {"5": {**BULK, "location": 1}, "6": {**BULK, "pk": 6, "location": 3},
             "7": {**BULK, "pk": 7, "location": 1, "quantity": 1.0}}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    assert sent("stock", "move", "5", "6", "7", "--location", "Shelf") == (
        "stock.move", "POST", "stock/transfer/",
        {"items": [{"pk": 5, "quantity": 10.0}, {"pk": 7, "quantity": 1.0}],
         "location": 3, "notes": ""})


def test_install_needs_the_part_on_the_bom(monkeypatch):
    items = {"1": {**BULK, "pk": 1, "part": 100}, "5": BULK}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    data = {"bom/": [{"sub_part": 248}]}
    assert sent("stock", "install", "1", "--item", "5", "--quantity", "2", data=data) == (
        "stock.install", "POST", "stock/1/install/",
        {"stock_item": 5, "quantity": 2, "note": ""})
    assert refusal("stock", "install", "1", "--item", "5", "--quantity", "9",
                   data=data) == "stock pk 5 has 8 free; cannot install 9"
    assert refusal("stock", "install", "1", "--item", "5") == (
        "part 248 is not on the BOM of part 100")


def test_uninstall(item):
    assert refusal("stock", "uninstall", "5", "--location", "Shelf") == (
        "stock pk 5 is not installed in anything")
    item(belongs_to=1)
    assert sent("stock", "uninstall", "5", "--location", "Shelf") == (
        "stock.uninstall", "POST", "stock/5/uninstall/", {"location": 3, "note": ""})


def test_return_never_merges(item):
    item(customer=97)
    assert sent("stock", "return", "5", "--location", "Shelf", "--quantity", "4",
                "--notes", "unused") == (
        "stock.return", "POST", "stock/return/",
        {"items": [{"pk": 5, "quantity": 4.0}], "location": 3, "notes": "unused",
         "merge": False})
    item()
    assert refusal("stock", "return", "5", "--location", "Shelf", "--notes", "x") == (
        "stock pk 5 is not with a customer or consumed by a build")


def test_convert_only_to_a_variant(item, monkeypatch):
    monkeypatch.setattr(resolve, "part", lambda c, ref: {"pk": 249, "name": "WIDGET-B"})
    assert refusal("stock", "convert", "5", "--part", "WIDGET-B") == (
        "part WIDGET-B is not a variant this item can be converted to")
    assert sent("stock", "convert", "5", "--part", "WIDGET-B",
                data={"part/": [{"pk": 249}]}) == (
        "stock.convert", "POST", "stock/5/convert/", {"part": 249})


def test_location_set_stays_out_of_its_own_subtree(monkeypatch):
    found = {"Stores": {"pk": 1, "name": "Stores", "pathstring": "Stores", "parent": None},
             "Shelf": {**SHELF, "parent": 1}}
    monkeypatch.setattr(resolve, "location", lambda c, ref: found[ref])
    assert refusal("location", "set", "Stores", "--parent", "Shelf") == (
        "location Stores cannot be moved into itself")
    assert sent("location", "set", "Shelf", "--name", "Bench") == (
        "location.set", "PATCH", "stock/location/3/", {"name": "Bench"})
