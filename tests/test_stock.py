"""Stock quantity and field verbs."""

import argparse
import json

import pytest

from inventree_cli import common, resolve
from inventree_cli import validate as v
from inventree_cli.testing import FakeClient, run

from support import Recorder, applied, refusal, sent

BULK = {"pk": 605, "serial": None, "part": 401, "quantity": 10.0, "allocated": 2.0,
        "status": 10, "location": 203, "delete_on_deplete": False, "installed_items": 0,
        "part_detail": {"name": "WIDGET", "IPN": "W-1", "trackable": True}}
LABEL = "stock pk 605 (W-1 WIDGET)"
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}
PART = {"pk": 401, "name": "WIDGET", "active": True, "trackable": True}

DELETION = (
    "stock pk 605 has delete_on_deplete set: taking it to zero makes the server delete "
    "it, and its notes, test results and attachments are removed with it. Its history "
    "can then no longer be read from the item. Either:\n"
    "  1. re-run with --allow-delete, to delete the item and lose those; or\n"
    "  2. first run `stock set pk:605 --keep-when-empty --apply`, then re-run: the item "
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
    assert sent("stock", "add", "605", "--quantity", "3") == (
        "stock.add", "POST", "stock/add/", {"items": [{"pk": 605, "quantity": 3.0}],
                                            "notes": ""})


def test_remove_keeps_to_what_is_free(item):
    assert sent("stock", "remove", "605", "--quantity", "8", "--notes", "scrap") == (
        "stock.remove", "POST", "stock/remove/",
        {"items": [{"pk": 605, "quantity": 8.0}], "notes": "scrap"})
    assert refusal("stock", "remove", "605", "--quantity", "9", "--notes", "scrap") == (
        "stock pk 605 has 8 free (10 less 2 allocated); cannot remove 9")


@pytest.mark.parametrize("changes, message", [
    ({"serial": "Q361"}, "stock pk 605 is serialised; its quantity cannot be changed"),
    ({"customer": 531}, "stock pk 605 is with a customer, not in stock"),
    ({"is_building": True}, "stock pk 605 is in production, not in stock"),
])
def test_quantity_is_only_changed_on_bulk_stock_we_hold(item, changes, message):
    item(**changes)
    assert refusal("stock", "add", "605", "--quantity", "1") == message


def test_a_trackable_part_moves_in_whole_units(item):
    assert refusal("stock", "add", "605", "--quantity", "1.5") == (
        "stock pk 605 is a trackable part; quantity must be a whole number")


def test_an_unchanged_count_is_only_sent_with_a_location(item, capsys):
    """The server records no stocktake date for a count that changes nothing."""
    policy = Recorder()
    run(FakeClient(policy), "stock", "count", "605", "--quantity", "10")
    assert capsys.readouterr().out == (
        "no change: stock pk 605 (W-1 WIDGET) already holds 10; the server records no "
        "stocktake date for an unchanged count\n")
    assert policy.seen == []
    item(location=201)
    assert sent("stock", "count", "605", "--quantity", "10", "--location", "Shelf") == (
        "stock.count", "POST", "stock/count/",
        {"items": [{"pk": 605, "quantity": 10.0}], "notes": "", "location": 203})
    assert refusal("stock", "count", "605", "--quantity", "1") == (
        "stock pk 605 has 2 allocated; a count of 1 is below that")


@pytest.mark.parametrize("argv", [
    ["remove", "605", "--quantity", "10", "--notes", "used"],
    ["count", "605", "--quantity", "0"],
])
def test_emptying_an_item_the_server_would_delete_needs_the_flag(item, argv, capsys):
    item(allocated=0, delete_on_deplete=True)
    assert refusal("stock", *argv) == DELETION
    run(FakeClient(), "stock", *argv, "--allow-delete")
    assert capsys.readouterr().out.splitlines()[0] == (
        "warning: this deletes stock pk 605; its notes, test results and "
        "attachments are removed, and `stock history` can no longer read it")


@pytest.mark.parametrize("changes", [{"delete_on_deplete": False},
                                     {"sales_order": 78}, {"installed_items": 1}])
def test_no_flag_is_needed_where_the_server_keeps_the_item(changes):
    record = {**BULK, "delete_on_deplete": True, **changes}
    assert v.would_delete(record, 0) is False


def test_a_record_that_does_not_say_is_treated_as_deletable():
    assert v.would_delete({"pk": 601}, 0) is True
    assert v.would_delete({"pk": 601}, 1) is False


def test_an_applied_deletion_logs_what_goes_with_the_item(item):
    record = item(allocated=0, delete_on_deplete=True)
    client = FakeClient(**{"audit/": [{"pk": 101}], "stock/test/": [{"pk": 102}],
                           "attachment/": [{"pk": 103}], "note/": [{"pk": 104}]})
    client.apply = True
    args = argparse.Namespace(allow_delete=True)
    assert common.deletion(client, args, record, 0) == {
        "snapshot": {"history": [{"pk": 101}], "notes": [{"pk": 104}],
                     "tests": [{"pk": 102}], "attachments": [{"pk": 103}]}}


def test_serialise(item):
    item(allocated=0)
    data = {"part/401/": PART}
    assert sent("stock", "serialise", "605", "--serials", "Q361,Q362", "--location", "Shelf",
                data=data) == (
        "stock.serialise", "POST", "stock/605/serialize/",
        {"quantity": 2, "serial_numbers": "Q361,Q362", "destination": 203, "notes": ""})
    item(quantity=2.0, allocated=0, delete_on_deplete=True)
    assert refusal("stock", "serialise", "605", "--serials", "Q361,Q362",
                   "--location", "Shelf", data=data) == DELETION


def test_set_sends_only_what_differs(item):
    item(packaging="reel", delete_on_deplete=True, expiry_date=None)
    assert sent("stock", "set", "605", "--packaging", "reel", "--expiry", "2004-03-29",
                "--keep-when-empty") == (
        "stock.set", "PATCH", "stock/605/",
        {"expiry_date": "2004-03-29", "delete_on_deplete": False})
    assert refusal("stock", "set", "605", "--packaging", " ") == (
        "packaging is empty; a field is replaced, never cleared, by this tool")
    assert refusal("stock", "set", "605") == "nothing to set"


def test_list_filters_are_the_servers(monkeypatch):
    client = FakeClient()
    run(client, "stock", "list", "--allocated", "--expired", "--expiry-before",
        "2004-03-01", "--serial-from", "10", "--serial-to", "20", "--search", "x")
    assert client.lists[-1] == ("stock/", {
        "part_detail": "true", "location_detail": "true", "ordering": "-creation_date",
        "search": "x", "allocated": "true", "expired": "true",
        "expiry_before": "2004-03-01", "serial_gte": "10", "serial_lte": "20",
        "in_stock": "true"})


def test_history_and_serial_numbers(item, monkeypatch, capsys):
    client = FakeClient(**{"audit/": [
        {"pk": 111, "timestamp": "2003-07-02T09:30:00Z", "action_label": "update",
         "event_label": "Stock counted", "actor_detail": {"username": "alice"},
         "deltas": {"quantity": 4, "location": {"model_type": "stock.stocklocation",
                                                "pk": 203, "str": "Shelf"}}},
        {"pk": 112, "timestamp": "2003-07-05T09:30:00Z", "action_label": "update",
         "event_label": None, "actor_detail": None, "actor_username": "bob",
         "deltas": None}]})
    run(client, "stock", "history", "605")
    assert [line.split() for line in capsys.readouterr().out.splitlines()[-2:]] == [
        ["111", "2003-07-02T09:30", "Stock", "counted", "alice", "quantity=4,",
         "location=Shelf"],
        ["112", "2003-07-05T09:30", "update", "bob"]]
    assert client.lists == [("audit/", {
        "model_type": "stock.stockitem", "model_id": 605, "include_children": "false"})]
    monkeypatch.setattr(resolve, "part", lambda c, ref: PART)
    run(FakeClient(**{"part/401/serial-numbers/": {"latest": "Q7", "next": "Q8"}}),
        "stock", "serials", "WIDGET")
    assert capsys.readouterr().out == "part 401 WIDGET\nlatest  Q7\nnext    Q8\n"


def test_moving_several_items_sends_one_transfer(monkeypatch):
    items = {"605": {**BULK, "location": 201}, "606": {**BULK, "pk": 606, "location": 203},
             "607": {**BULK, "pk": 607, "location": 201, "quantity": 1.0}}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    assert sent("stock", "move", "605", "606", "607", "--location", "Shelf") == (
        "stock.move", "POST", "stock/transfer/",
        {"items": [{"pk": 605, "quantity": 10.0}, {"pk": 607, "quantity": 1.0}],
         "location": 203, "notes": ""})


def test_install_needs_the_part_on_the_bom(monkeypatch):
    items = {"601": {**BULK, "pk": 601, "part": 428}, "605": BULK}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    data = {"bom/": [{"sub_part": 401}]}
    assert sent("stock", "install", "601", "--item", "605", "--quantity", "2", data=data) == (
        "stock.install", "POST", "stock/601/install/",
        {"stock_item": 605, "quantity": 2, "note": ""})
    assert refusal("stock", "install", "601", "--item", "605", "--quantity", "9",
                   data=data) == "stock pk 605 has 8 free; cannot install 9"
    assert refusal("stock", "install", "601", "--item", "605") == (
        "part 401 is not on the BOM of part 428")


def test_uninstall(item):
    assert refusal("stock", "uninstall", "605", "--location", "Shelf") == (
        "stock pk 605 is not installed in anything")
    item(belongs_to=601)
    assert sent("stock", "uninstall", "605", "--location", "Shelf") == (
        "stock.uninstall", "POST", "stock/605/uninstall/", {"location": 203, "note": ""})


def test_return_never_merges(item):
    item(customer=531)
    assert sent("stock", "return", "605", "--location", "Shelf", "--quantity", "4",
                "--notes", "unused") == (
        "stock.return", "POST", "stock/return/",
        {"items": [{"pk": 605, "quantity": 4.0}], "location": 203, "notes": "unused",
         "merge": False})
    item()
    assert refusal("stock", "return", "605", "--location", "Shelf", "--notes", "x") == (
        "stock pk 605 is not with a customer or consumed by a build")


def test_convert_only_to_a_variant(item, monkeypatch):
    monkeypatch.setattr(resolve, "part", lambda c, ref: {"pk": 402, "name": "WIDGET-B"})
    assert refusal("stock", "convert", "605", "--part", "WIDGET-B") == (
        "part WIDGET-B is not a variant this item can be converted to")
    assert sent("stock", "convert", "605", "--part", "WIDGET-B",
                data={"part/": [{"pk": 402}]}) == (
        "stock.convert", "POST", "stock/605/convert/", {"part": 402})


def test_location_set_stays_out_of_its_own_subtree(monkeypatch):
    found = {"Stores": {"pk": 201, "name": "Stores", "pathstring": "Stores", "parent": None},
             "Shelf": {**SHELF, "parent": 201}}
    monkeypatch.setattr(resolve, "location", lambda c, ref: found[ref])
    assert refusal("location", "set", "Stores", "--parent", "Shelf") == (
        "location Stores cannot be moved into itself")
    assert sent("location", "set", "Shelf", "--name", "Cupboard") == (
        "location.set", "PATCH", "stock/location/203/", {"name": "Cupboard"})


def test_new_stock_is_looked_up_by_parent_and_checked_again():
    client = FakeClient(**{"stock/": [{"pk": 609, "parent": 605}, {"pk": 610, "parent": 604}]})
    assert common.split_from(client, 605) == [{"pk": 609, "parent": 605}]
    assert client.lists == [("stock/", {"parent": 605})]


def test_a_split_keeps_to_what_is_not_allocated(item):
    assert refusal("stock", "split", "605", "--quantity", "9", "--location", "Shelf") == (
        "stock pk 605 has 8 free (2 allocated); cannot split off 9")


def test_history_notes_are_limited(item):
    assert refusal("stock", "add", "605", "--quantity", "1", "--notes", "x" * 513) == (
        "notes are longer than 512 characters, the most the server records in history")
    assert sent("stock", "add", "605", "--quantity", "1", "--notes", "x" * 512)[2] == \
        "stock/add/"


def test_a_remainder_of_floats_counts_as_empty():
    assert v.would_delete({"pk": 601}, 1.0 - sum([0.1] * 10)) is True


def test_a_serialised_item_is_counted_though_nothing_changes(item):
    item(serial="Q361", quantity=1.0, allocated=0)
    assert sent("stock", "count", "605", "--quantity", "1")[2] == "stock/count/"


def test_counting_bulk_stock_where_it_already_is_changes_nothing(item, capsys):
    item(location=SHELF["pk"])
    policy = Recorder()
    run(FakeClient(policy), "stock", "count", "605", "--quantity", "10", "--location", "Shelf")
    assert policy.seen == []


def test_splitting_off_exactly_what_is_free(item):
    item(quantity=0.3, allocated=0.1)
    v.check_stock_split({**BULK, "quantity": 0.3, "allocated": 0.1}, 0.2)


def test_expired_stock_is_not_listed_with_expiry_turned_off():
    data = {"settings/global/STOCK_ENABLE_EXPIRY/": {"value": "False"}}
    assert refusal("stock", "list", "--expired", data=data) == (
        "stock expiry is turned off on this server (STOCK_ENABLE_EXPIRY), so it cannot "
        "list expired stock")


def test_a_move_says_where_the_item_comes_from(monkeypatch, capsys):
    monkeypatch.setattr(resolve, "stock", lambda c, ref: {**BULK, "location": 201})
    monkeypatch.setattr(resolve, "location",
                        lambda c, ref: {"pk": 201, "pathstring": "Stores/Rack"}
                        if ref == "pk:201" else SHELF)
    run(FakeClient(), "stock", "move", "605", "--location", "Shelf")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock pk 605 (W-1 WIDGET): 10 from Stores/Rack to Stores/Shelf")


def test_history_shows_what_changed(item, capsys):
    client = FakeClient(**{"audit/": [
        {"pk": 111, "timestamp": "2003-07-02T09:30:00Z", "action": 1, "action_label": "update",
         "event_label": None, "changes": {"quantity": ["10", "4"], "batch": ["None", "B7"]},
         "deltas": {"removed": 6}},
        {"pk": 112, "timestamp": "2003-07-02T09:00:00Z", "action": 0, "action_label": "create",
         "event_label": None, "changes": {"quantity": ["None", "10"]}, "deltas": None}]})
    run(client, "stock", "history", "605")
    assert [line.split() for line in capsys.readouterr().out.splitlines()[-2:]] == [
        ["111", "2003-07-02T09:30", "update", "quantity", "10->4,", "batch", "-->B7,",
         "removed=6"],
        ["112", "2003-07-02T09:00", "create"]]


STORED = {"stock/605/": BULK, "stock/location/203/": SHELF}
SUPPLIER_PART = {"pk": 536, "SKU": "ACME-W1", "part": 401, "supplier": 531}
SOURCED = {"stock/605/": BULK, "company/part/536/": SUPPLIER_PART}
LINK = ("stock", "set-supplier-part", "pk:605", "--supplier-part", "pk:536")


def test_an_item_is_linked_to_its_supplier_part(capsys):
    assert sent(*LINK, data=SOURCED) == (
        "stock.set-supplier-part", "PATCH", "stock/605/", {"supplier_part": 536})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock pk 605 (W-1 WIDGET): supplier part -> 'ACME-W1' (pk 536, "
        "supplier 531)")


def test_a_sku_is_looked_up_at_the_supplier_named():
    c = FakeClient(**{"stock/605/": BULK, "company/531/": {"pk": 531, "name": "Acme"},
                      "company/part/": [SUPPLIER_PART]})
    run(c, "stock", "set-supplier-part", "pk:605", "--supplier-part", "sku:ACME-W1",
        "--supplier", "pk:531")
    assert c.lists == [("company/part/", {"SKU": "ACME-W1", "supplier": 531})]


def test_a_supplier_part_already_linked_is_not_sent(capsys):
    policy = Recorder()
    run(FakeClient(policy, **{**SOURCED, "stock/605/": {**BULK, "supplier_part": 536}}), *LINK)
    assert capsys.readouterr().out == (
        "no change: stock pk 605 (W-1 WIDGET) already links supplier part 'ACME-W1'\n")
    assert policy.seen == []


def test_an_applied_supplier_part_link_logs_the_item_either_side(monkeypatch, capsys):
    linked = {**BULK, "supplier_part": 536}
    c = applied(monkeypatch, *LINK, data=SOURCED, answer=linked, after={"stock/605/": linked})
    assert c.sent == [("PATCH", "stock/605/", {"supplier_part": 536}, {})]
    assert c.logged == [{
        "event": "stock.set-supplier-part", "method": "PATCH", "url": "stock/605/",
        "payload": {"supplier_part": 536}, "files": [], "before": BULK, "after": linked,
        "response": linked, "result_pks": [605]}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 605"


SPLIT = ("stock", "split", "pk:605", "--quantity", "3")
TRANSFER = {"items": [{"pk": 605, "quantity": 3.0}], "location": 203,
            "notes": "Split into packaging units"}


def test_a_split_stays_where_the_item_is_unless_told(capsys):
    assert sent(*SPLIT, data=STORED) == ("stock.split", "POST", "stock/transfer/", TRANSFER)
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock pk 605 (W-1 WIDGET): 3 of 10 into a new item at Stores/Shelf")
    assert refusal(*SPLIT, data={**STORED, "stock/location/203/": {
        **SHELF, "structural": True}}) == (
        "location Stores/Shelf is structural; stock cannot be placed in it")


def test_an_applied_split_logs_the_item_and_the_one_made(monkeypatch, capsys):
    left, new = {**BULK, "quantity": 7.0}, {"pk": 609, "parent": 605, "quantity": 3.0}
    c = applied(monkeypatch, *SPLIT, data=STORED, answer=TRANSFER,
                after={"stock/605/": left, "stock/": [new]})
    assert c.sent == [("POST", "stock/transfer/", TRANSFER, {})]
    assert c.logged == [{
        "event": "stock.split", "method": "POST", "url": "stock/transfer/",
        "payload": TRANSFER, "files": [], "before": BULK, "after": left,
        "response": TRANSFER, "result_pks": [605], "created": [new]}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 605; new pk 609"


TEMPLATE = {"pk": 57, "part": 401, "key": "leaktest", "test_name": "Leak test",
            "enabled": True}
TESTED = {"stock/605/": BULK, "part/test-template/": [TEMPLATE]}
RESULT = {"stock_item": 605, "template": 57, "result": True, "value": "", "notes": ""}


def result(pk, key, name, date, **over):
    return {"pk": pk, "template_detail": {"key": key, "test_name": name}, "date": date,
            "result": True, "value": "", "notes": "", "attachment": None, **over}


def test_results_are_listed_by_test_then_date(capsys):
    c = FakeClient(**{"stock/605/": BULK, "stock/test/": [
        result(133, "leaktest", "Leak test", "2003-07-05T10:00:00Z", value="0.2", notes="ok"),
        result(132, "leaktest", "Leak test", "2003-07-02T10:00:00Z", result=False),
        result(131, "burnin", "Burn in", "2003-07-09T10:00:00Z",
               attachment="/media/stock/605/trace.pdf")]})
    run(c, "stock", "tests", "pk:605")
    assert c.lists == [("stock/test/", {"stock_item": 605, "template_detail": "true"})]
    assert [line.rstrip() for line in capsys.readouterr().out.splitlines()] == [
        LABEL,
        "pk   date        key       name       result  value  attachment  notes",
        "131  2003-07-09  burnin    Burn in    pass           yes",
        "132  2003-07-02  leaktest  Leak test  FAIL           no",
        "133  2003-07-05  leaktest  Leak test  pass    0.2    no          ok"]


def test_a_result_is_recorded_against_the_template(capsys):
    c = FakeClient(policy := Recorder(), **TESTED)
    run(c, "test", "add", "pk:605", "leaktest", "--fail", "--value", "0.2", "--notes", "drips",
        "--date", "2003-07-05")
    event, given = policy.seen[0]
    assert (event, given["method"], given["url"], given["payload"]) == (
        "test.add", "POST", "stock/test/",
        {**RESULT, "result": False, "value": "0.2", "notes": "drips",
         "finished_datetime": "2003-07-05T12:00:00"})
    assert c.lists == [("part/test-template/", {"part": 401}),
                       ("stock/test/", {"stock_item": 605})]
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}, template 57 Leak test")


def test_a_second_result_for_a_template_is_asked_for():
    data = {**TESTED, "stock/test/": [{"pk": 132, "template": 57}]}
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", data=data) == (
        "template 'Leak test' already has 1 result(s) on this item (pk 132); use --again "
        "to add another")
    assert sent("test", "add", "pk:605", "pk:57", "--pass", "--again", data=data) == (
        "test.add", "POST", "stock/test/", RESULT)


def test_an_applied_result_is_printed_when_asked_for(monkeypatch, capsys):
    stored = {"pk": 134, **RESULT}
    c = applied(monkeypatch, "test", "add", "pk:605", "pk:57", "--pass", "--json", data=TESTED,
                answer=stored)
    assert c.sent == [("POST", "stock/test/", RESULT, {})]
    assert c.logged == [{
        "event": "test.add", "method": "POST", "url": "stock/test/", "payload": RESULT,
        "files": [], "before": None, "after": None, "response": stored, "result_pks": [134]}]
    out = capsys.readouterr().out
    assert out.partition("applied: pk 134\n")[2] == json.dumps(stored, indent=2) + "\n"


def test_a_result_names_its_item_as_the_stock_verbs_do(capsys):
    bare = {**BULK, "serial": "Q361", "part_detail": {"name": "WIDGET", "IPN": None}}
    run(FakeClient(**{**TESTED, "stock/605/": bare}), "test", "add", "pk:605", "pk:57", "--pass")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock Q361 (WIDGET), template 57 Leak test")
