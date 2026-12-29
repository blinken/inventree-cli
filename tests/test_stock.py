"""Stock quantity and field verbs."""

import argparse
import json
import os

import pytest

from inventree_cli import ApiError, CliError, common, resolve
from inventree_cli import validate as v
from inventree_cli.api import Client
from inventree_cli.testing import FakeClient, refused, run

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
    "  1. first run `stock set pk:605 --keep-when-empty --apply`, then re-run: the item "
    "stays at zero with its history; or\n"
    "  2. re-run with --allow-delete, which deletes the item and those records for good.")


def err(check, *args, **kw) -> str:
    """The message a check refuses with."""
    with pytest.raises(CliError) as refused:
        check(*args, **kw)
    return str(refused.value)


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
        "stock pk 605 has 8 free (10 less 2 allocated); cannot remove 9. Take the allocation "
        "off first, or record what is there with `stock count`")
    item(allocated=0)
    assert refusal("stock", "remove", "605", "--quantity", "11", "--notes", "scrap") == (
        "stock pk 605 has 10 free (10 less 0 allocated); cannot remove 11. Record what is "
        "there with `stock count`")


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


CONFIRMED = ("note: the count and its note go into the item's history; the server does not "
             "move the stocktake date of a bulk item that counts the same")


def test_an_unchanged_count_is_sent(item, capsys):
    """That the figure was right is what a stocktake puts on record. The
    server records every count, and no stocktake date for one that changes
    nothing."""
    assert sent("stock", "count", "605", "--quantity", "10", "--notes", "annual") == (
        "stock.count", "POST", "stock/count/",
        {"items": [{"pk": 605, "quantity": 10.0}], "notes": "annual"})
    out = capsys.readouterr().out.splitlines()
    assert (out[0], out[-1]) == (f"target:  {LABEL}: counted 10, as recorded", CONFIRMED)
    item(location=201)
    assert sent("stock", "count", "605", "--quantity", "10", "--location", "Shelf") == (
        "stock.count", "POST", "stock/count/",
        {"items": [{"pk": 605, "quantity": 10.0}], "notes": "", "location": 203})
    out = capsys.readouterr().out.splitlines()
    assert (out[0], out[-1]) == (
        f"target:  {LABEL}: counted 10, recorded 10, at Stores/Shelf",
        "dry run; re-run with --apply to send")


def test_a_count_below_what_is_allocated_is_recorded_and_says_so(item, capsys):
    """The stock is not there, and refusing the count kept the book wrong."""
    assert sent("stock", "count", "605", "--quantity", "1")[3] == {
        "items": [{"pk": 605, "quantity": 1.0}], "notes": ""}
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: counted 1, which is 1 below the 2 allocated: the orders or builds "
        "that hold it are short; recorded 10")
    item(allocated=12.0)
    assert target(capsys, "stock", "count", "605", "--quantity", "10") == (
        f"target:  {LABEL}: counted 10, which is 2 below the 12 allocated: the orders or "
        "builds that hold it are short; as recorded")
    assert v.below_allocated(BULK, 2) == ""
    assert v.below_allocated({"quantity": 1}, 0) == ""
    assert v.below_allocated({**BULK, "allocated": 0.3}, 0.1) == (
        ", which is 0.2 below the 0.3 allocated: the orders or builds that hold it are short")


def test_an_item_counted_short_has_nothing_free():
    """After such a count more is allocated than there is."""
    short = {**BULK, "quantity": 3.0, "allocated": 5.0}
    assert err(v.check_stock_remove, short, 1) == (
        "stock pk 605 has 0 free (3 less 5 allocated); cannot remove 1. Take the allocation "
        "off first, or record what is there with `stock count`")
    assert err(v.check_stock_split, short, 1) == (
        "stock pk 605 has 0 free (5 allocated); cannot split off 1")
    assert err(v.check_serialise, short, PART, ["Q1"]) == (
        "stock pk 605 has 0 free; 1 serials given")
    assert err(v.check_install, {"pk": 601, "part": 428}, short, 1, [{"sub_part": 401}]) == (
        "stock pk 605 has 0 free; cannot install 1")


def test_a_count_of_nothing_deletes_no_item_that_is_allocated(item, capsys):
    """The server keeps it, at 0, for the order or build that holds it."""
    item(delete_on_deplete=True)
    assert sent("stock", "count", "605", "--quantity", "0")[2] == "stock/count/"
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock pk 605 (W-1 WIDGET): counted 0, which is 2 below the 2 allocated: the "
        "orders or builds that hold it are short; recorded 10")
    item(delete_on_deplete=True, allocated=0)
    assert refusal("stock", "count", "605", "--quantity", "0") == DELETION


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
        "packaging is empty; to empty the field use --clear packaging")
    assert refusal("stock", "set", "605") == "nothing to set"


def test_whether_an_item_is_kept_when_empty_is_set_either_way(item, capsys):
    item(delete_on_deplete=False)
    assert sent("stock", "set", "605", "--no-keep-when-empty") == (
        "stock.set", "PATCH", "stock/605/", {"delete_on_deplete": True})
    assert capsys.readouterr().out.splitlines()[0] == "delete_on_deplete: False -> True"
    policy = Recorder()
    run(FakeClient(policy), "stock", "set", "605", "--keep-when-empty")
    assert capsys.readouterr().out == f"no change: {LABEL} already reads as given\n"
    assert policy.seen == []


def test_an_item_is_owned_by_a_group_or_a_named_user(item):
    owners = {"user/owner/": [{"pk": 62, "owner_model": "group", "name": "Purchasing"},
                              {"pk": 63, "owner_model": "user", "name": "alice"}]}
    assert sent("stock", "set", "605", "--owner", "purchasing", data=owners)[3] == {"owner": 62}
    assert sent("stock", "set", "605", "--owner", "user:alice", data=owners)[3] == {"owner": 63}
    assert refusal("stock", "set", "605", "--owner", "alice", data=owners) == (
        "owner group 'alice' not found; groups: 'Purchasing'; a user is given as user:alice")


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


def test_moving_several_items_sends_one_transfer(monkeypatch, capsys):
    rack = {"location": 201, "location_detail": {"pathstring": "Stores/Rack"}}
    items = {"605": {**BULK, **rack}, "606": {**BULK, "pk": 606, "location": 203},
             "607": {**BULK, **rack, "pk": 607, "quantity": 1.0}}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    assert sent("stock", "move", "605", "606", "607", "--location", "Shelf") == (
        "stock.move", "POST", "stock/transfer/",
        {"items": [{"pk": 605, "quantity": 10.0}, {"pk": 607, "quantity": 1.0}],
         "location": 203, "notes": ""})
    assert capsys.readouterr().out.splitlines()[:2] == [
        "no change: stock pk 606 (W-1 WIDGET) is already at Stores/Shelf",
        "target:  2 items: stock pk 605 (W-1 WIDGET): 10 from Stores/Rack to Stores/Shelf; "
        "stock pk 607 (W-1 WIDGET): 1 from Stores/Rack to Stores/Shelf"]


def test_work_in_progress_moves_between_benches(item, capsys):
    """The server lets it, and nothing but the location changes."""
    item(serial="Q361", quantity=1.0, is_building=True, location=201,
         location_detail={"pathstring": "Bench 1"})
    assert sent("stock", "move", "Q361", "--location", "Shelf")[3] == {
        "items": [{"pk": 605, "quantity": 1.0}], "location": 203, "notes": ""}
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock Q361 (W-1 WIDGET): 1 from Bench 1 to Stores/Shelf (in production)")


OFF_BOM = ("part {} is not on the BOM of part 428, as a line, a variant that a line allows or "
           "a substitute, and the server's setting STOCK_ENFORCE_BOM_INSTALLATION holds an "
           "installation to the BOM. If the part belongs there, add it first (`part bom-add` "
           "or `part substitute-add`)")


def test_install_needs_the_part_on_the_bom(monkeypatch):
    items = {"601": {**BULK, "pk": 601, "part": 428}, "605": BULK}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    data = {"bom/": [{"sub_part": 401}]}
    assert sent("stock", "install", "601", "--item", "605", "--quantity", "2", data=data) == (
        "stock.install", "POST", "stock/601/install/",
        {"stock_item": 605, "quantity": 2, "note": ""})
    assert refusal("stock", "install", "601", "--item", "605", "--quantity", "9",
                   data=data) == "stock pk 605 has 8 free; cannot install 9"
    assert refusal("stock", "install", "601", "--item", "605") == OFF_BOM.format(401)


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


def test_a_return_says_in_what_state_the_item_comes_back(item, capsys):
    item(customer=531, status_text="OK")
    back = ("stock", "return", "605", "--location", "Shelf")
    assert sent(*back, "--status", "quarantined", "--notes", "faulty") == (
        "stock.return", "POST", "stock/return/",
        {"items": [{"pk": 605, "quantity": 10.0, "status": 75}], "location": 203,
         "notes": "faulty", "merge": False})
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: 10 returned to Stores/Shelf as quarantined")
    assert target(capsys, *back, "--status", "ok", "--notes", "unused") == (
        f"target:  {LABEL}: 10 returned to Stores/Shelf as OK")
    assert refusal(*back, "--status", "") == (
        "unknown stock status ''; one of ok, attention, damaged, destroyed, rejected, lost, "
        "quarantined, returned")


def test_a_reason_is_optional_and_its_absence_is_said(item, capsys):
    """Whether one is needed is for the site's policy, which sees the payload."""
    item(status_text="OK")
    assert sent("stock", "remove", "605", "--quantity", "3")[3] == {
        "items": [{"pk": 605, "quantity": 3.0}], "notes": ""}
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: 10 - 3 = 7, no reason given")
    item(status_text="OK", customer=531)
    assert sent("stock", "return", "605", "--location", "Shelf")[3]["notes"] == ""
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: 10 returned to Stores/Shelf as OK, no reason given")
    assert v.reason_note("scrap") == ""
    assert v.reason_note(None) == v.reason_note(" ") == ", no reason given"


SOLD = {"pk": 91, "item": 605, "quantity": 10.0, "order": 72,
        "order_detail": {"reference": "SO-0012"}, "shipment_detail": {"reference": "1"}}


def test_a_return_says_and_logs_what_the_server_deletes_with_it(monkeypatch, capsys):
    """For a shipped item its allocations are the shipment's list of what
    was sent, and they go without a word from the server."""
    gone = {**BULK, "customer": 531, "status_text": "OK"}
    other = {**SOLD, "pk": 92, "item": 606}
    back = ("stock", "return", "pk:605", "--location", "pk:203", "--notes", "unused")
    c = applied(monkeypatch, *back, answer={}, after={"order/so-allocation/": []},
                data={**STORED, "stock/605/": gone, "order/so-allocation/": [SOLD, other]})
    assert c.logged[0]["snapshot"] == {"allocations": [SOLD]}
    assert capsys.readouterr().out.splitlines()[:2] == [
        "warning: the server removes this item from the record of the sales order shipment it "
        "went out on (SO-0012 shipment 1; 1 allocation(s)); the write log keeps them",
        f"target:  {LABEL}: 10 returned to Stores/Shelf as OK"]
    # the item split off for a part of it has none
    c = FakeClient(**{**STORED, "stock/605/": gone, "order/so-allocation/": [SOLD]})
    run(c, *back, "--quantity", "4")
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: 4 returned to Stores/Shelf as OK")


def test_a_return_from_a_build_says_that_the_build_goes_on_counting_it(item, capsys):
    item(consumed_by=74, status_text="OK")
    back = ("stock", "return", "605", "--location", "Shelf")
    assert target(capsys, *back, "--notes", "not used") == (
        f"target:  {LABEL}: 10 returned to Stores/Shelf as OK; the build's consumed quantity "
        "is not reduced")
    assert target(capsys, *back) == (
        f"target:  {LABEL}: 10 returned to Stores/Shelf as OK, no reason given; the build's "
        "consumed quantity is not reduced")


def test_convert_only_to_a_variant(item, monkeypatch):
    monkeypatch.setattr(resolve, "part", lambda c, ref: {"pk": 402, "name": "WIDGET-B"})
    assert refusal("stock", "convert", "605", "--part", "WIDGET-B") == (
        "part WIDGET-B is not a variant this item can be converted to")
    item(allocated=0)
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


def test_every_item_split_from_one_is_read(monkeypatch):
    """The log names what a split made by what was not there before, so a
    list cut short would name an old item, or none."""
    asked = []
    monkeypatch.setattr(FakeClient, "list_all", lambda self, url, **params: (
        asked.append((url, params)) or [{"pk": n, "parent": 605} for n in range(1, 1502)]))
    assert len(common.split_from(FakeClient(), 605)) == 1501
    assert asked == [("stock/", {"parent": 605})]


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


def test_counting_bulk_stock_where_it_already_is_confirms_it(item, capsys):
    item(location=SHELF["pk"])
    assert sent("stock", "count", "605", "--quantity", "10", "--location", "Shelf")[3] == {
        "items": [{"pk": 605, "quantity": 10.0}], "notes": "", "location": 203}
    out = capsys.readouterr().out.splitlines()
    assert (out[0], out[-1]) == (
        f"target:  {LABEL}: counted 10, as recorded, at Stores/Shelf", CONFIRMED)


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


def test_a_link_to_a_supplier_part_is_replaced_only_when_asked(capsys):
    held = {**SOURCED, "stock/605/": {**BULK, "supplier_part": 449, "SKU": "ACME-W0"}}
    assert refusal(*LINK, data=held) == (
        "stock pk 605 already links supplier part 449; --replace puts the new one in its place")
    assert sent(*LINK, "--replace", data=held)[3] == {"supplier_part": 536}
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: supplier part 'ACME-W0' (pk 449) -> 'ACME-W1' (pk 536, supplier "
        "531)")
    # stock received on an order is told the reason that --replace does not lift
    received = {**held, "stock/605/": {**held["stock/605/"], "purchase_order": 73}}
    for argv in (LINK, (*LINK, "--replace")):
        assert refusal(*argv, data=received) == (
            "stock pk 605 was received on a purchase order; its supplier part comes from the "
            "order line")


def test_a_supplier_is_named_in_full_for_a_write():
    named = {"company/": [{"pk": 531, "name": "Acme Holdings"}], **SOURCED}
    assert refusal(*LINK, "--supplier", "Acme", data=named) == (
        "company 'Acme' is not the whole name of a company; it is part of: pk 531: Acme "
        "Holdings. Give the whole name or pk:<n>")


def test_a_batch_code_is_replaced_only_when_asked(item, capsys):
    give = ("stock", "set-batch", "605", "--batch", "LOT-B")
    assert sent(*give)[3] == {"batch": "LOT-B"}
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}, no PO: batch '' -> 'LOT-B'")
    item(batch="LOT-A")
    assert refusal(*give) == (
        "stock pk 605 already carries batch 'LOT-A'; --replace puts the new one in its place")
    assert sent(*give, "--replace")[3] == {"batch": "LOT-B"}
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}, no PO: batch 'LOT-A' -> 'LOT-B'")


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
TRANSFER = {"items": [{"pk": 605, "quantity": 3.0}], "location": 203, "notes": ""}


def test_a_split_stays_where_the_item_is_unless_told(capsys):
    assert sent(*SPLIT, data=STORED) == ("stock.split", "POST", "stock/transfer/", TRANSFER)
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock pk 605 (W-1 WIDGET): 3 of 10 into a new item at Stores/Shelf")
    assert refusal(*SPLIT, data={**STORED, "stock/location/203/": {
        **SHELF, "structural": True}}) == (
        "location Stores/Shelf is structural; stock cannot be placed in it")


def test_a_split_of_an_item_with_no_location_needs_one_for_the_new_item(capsys):
    """Imported or found stock often has none."""
    data = {**STORED, "stock/605/": {**BULK, "location": None}}
    assert refusal(*SPLIT, data=data) == (
        "stock pk 605 has no location; give --location for the new item")
    assert sent(*SPLIT, "--location", "pk:203", data=data)[3] == TRANSFER
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: 3 of 10 into a new item at Stores/Shelf")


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
            "finished_datetime": None, "result": True, "value": "", "notes": "",
            "attachment": None, **over}


def test_results_are_listed_by_test_then_date(capsys):
    c = FakeClient(**{"stock/605/": BULK, "stock/test/": [
        result(133, "leaktest", "Leak test", "2003-07-05T10:00:00Z", value="0.2", notes="ok",
               finished_datetime="2003-06-30T12:00:00Z"),
        result(132, "leaktest", "Leak test", "2003-07-02T10:00:00Z", result=False),
        result(131, "burnin", "Burn in", "2003-07-09T10:00:00Z",
               attachment="/media/stock/605/trace.pdf")]})
    run(c, "stock", "tests", "pk:605")
    assert c.lists == [("stock/test/", {"stock_item": 605, "template_detail": "true"})]
    assert [line.rstrip() for line in capsys.readouterr().out.splitlines()] == [
        LABEL,
        "pk   entered     finished    key       name       result  value  attachment  notes",
        "131  2003-07-09              burnin    Burn in    pass           yes",
        "132  2003-07-02              leaktest  Leak test  FAIL           no",
        "133  2003-07-05  2003-06-30  leaktest  Leak test  pass    0.2    no          ok"]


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
                       ("stock/test/", {"stock_item": 605, "template": 57})]
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: FAIL on template 57 Leak test")


FAILED = {"pk": 132, "template": 57, "result": False, "date": "2003-07-05T10:00:00+01:00"}


def test_a_second_result_for_a_template_is_asked_for(capsys):
    """A build counts the latest result, so a pass put on record after a
    failure releases the item."""
    data = {**TESTED, "stock/test/": [FAILED]}
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", data=data) == (
        "template 'Leak test' already has 1 result(s) on this item, the latest a FAIL of "
        "2003-07-05 (pk 132); it would no longer count. Use --again for a repeat of the test")
    capsys.readouterr()
    assert sent("test", "add", "pk:605", "pk:57", "--pass", "--again", data=data) == (
        "test.add", "POST", "stock/test/", RESULT)
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: PASS on template 57 Leak test, after 1 earlier result(s), the "
        "latest a FAIL of 2003-07-05")


def test_the_latest_result_is_the_one_a_build_counts():
    """The server writes a time in its own zone, so the text does not sort;
    of two at one time the later record counts."""
    passed = {**FAILED, "pk": 133, "result": True, "date": "2003-07-05T09:30:00Z"}
    assert v.check_test_again(TEMPLATE, [passed, FAILED], True) == (
        ", after 2 earlier result(s), the latest a PASS of 2003-07-05")
    assert v.check_test_again(TEMPLATE, [{**passed, "date": FAILED["date"]}, FAILED], True) == (
        ", after 2 earlier result(s), the latest a PASS of 2003-07-05")
    assert err(v.check_test_again, TEMPLATE, [{"pk": 7, "template": 57, "result": True}],
               False) == (
        "template 'Leak test' already has 1 result(s) on this item, the latest a PASS (pk 7); "
        "it would no longer count. Use --again for a repeat of the test")
    assert v.check_test_again(TEMPLATE, [], False) == ""
    assert v.check_test_again(TEMPLATE, [{**FAILED, "template": 58}], False) == ""


def test_an_applied_result_ends_in_what_was_applied(monkeypatch, capsys):
    """Under --json main() prints the one object there is for a write."""
    stored = {"pk": 134, **RESULT}
    c = applied(monkeypatch, "test", "add", "pk:605", "pk:57", "--pass", "--json", data=TESTED,
                answer=stored)
    assert c.sent == [("POST", "stock/test/", RESULT, {})]
    assert c.logged == [{
        "event": "test.add", "method": "POST", "url": "stock/test/", "payload": RESULT,
        "files": [], "before": None, "after": None, "response": stored, "result_pks": [134]}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 134"


def test_a_result_names_its_item_as_the_stock_verbs_do(capsys):
    bare = {**BULK, "serial": "Q361", "part_detail": {"name": "WIDGET", "IPN": None}}
    run(FakeClient(**{**TESTED, "stock/605/": bare}), "test", "add", "pk:605", "pk:57", "--pass")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock Q361 (WIDGET): PASS on template 57 Leak test")


HELD = {"sent_to_customer": "false", "installed": "false", "consumed": "false",
        "is_building": "false", "depleted": "false"}
LISTED = {"part_detail": "true", "location_detail": "true", "ordering": "-creation_date"}


@pytest.mark.parametrize("name, code", [("quarantined", 75), ("rejected", 65),
                                        ("lost", 70), ("destroyed", 60), ("ok", 10)])
def test_a_list_by_status_asks_for_what_is_held_in_it(name, code):
    """The server's in_stock filter leaves out every state but OK, Attention,
    Damaged and Returned, so with it a held lot in another state lists as none."""
    client = FakeClient()
    run(client, "stock", "list", "--status", name)
    assert client.lists == [("stock/", {**LISTED, "status": code, **HELD})]


def test_a_list_by_status_of_everything_or_at_a_customer_is_not_narrowed(monkeypatch):
    monkeypatch.setattr(resolve, "company", lambda c, ref: {"pk": 531, "is_supplier": True})
    client = FakeClient()
    run(client, "stock", "list", "--status", "lost", "--all")
    run(client, "stock", "list", "--status", "ok", "--customer", "Globex")
    assert client.lists == [("stock/", {**LISTED, "status": 70}),
                            ("stock/", {**LISTED, "status": 10, "customer": 531})]


ONE_LINE = ("The server removes line breaks, tabs and control characters from text and "
            "still reports success, so this is not sent: put the text on one line")


def test_a_history_note_is_held_to_one_line(item):
    """The server deletes a line break or tab from the note of a stock action,
    and a history entry cannot be edited afterwards."""
    item(status_text="OK")
    assert refusal("stock", "remove", "605", "--quantity", "1", "--notes",
                   "Scrapped: failed test.\nRef NCR-12") == f"notes holds a line break. {ONE_LINE}"
    assert refusal("stock", "add", "605", "--quantity", "1", "--notes", "see\tlog") == (
        f"notes holds a tab. {ONE_LINE}")
    assert refusal("stock", "status", "605", "--status", "quarantined", "--notes",
                   "held\r") == f"note holds a carriage return. {ONE_LINE}"


def test_a_test_result_is_held_to_one_line():
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", "--value", "1.5\t2.5",
                   data=TESTED) == f"value holds a tab. {ONE_LINE}"
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", "--notes", "a\nb",
                   data=TESTED) == f"notes holds a line break. {ONE_LINE}"


def test_what_a_count_changes():
    held = {"pk": 605, "serial": None, "quantity": 10.0, "location": 203}
    assert v.count_changes(held, 10, None) is False
    assert v.count_changes(held, 10.000001, {"pk": 203}) is False
    assert v.count_changes(held, 9, None) is True
    assert v.count_changes(held, 10, {"pk": 201}) is True
    assert v.count_changes({**held, "serial": "Q361", "quantity": 1.0}, 1, None) is True


def test_a_serial_prefix_is_looked_for_by_the_server_and_matched_here(capsys):
    """Filtered only here, the prefix was applied to the newest --limit items
    of all stock, so a match beyond them was lost."""
    rows = [{"pk": 611, "serial": "SN001", "quantity": 1.0},
            {"pk": 612, "serial": "XSN002", "quantity": 1.0},
            {"pk": 613, "serial": None, "batch": "SN00", "quantity": 5.0}]
    client = FakeClient(**{"stock/": lambda in_stock, **q: rows if in_stock == "true" else []})
    run(client, "stock", "list", "--serial-prefix", "SN00")
    asked = {"search": "SN00", "serialized": "true"}
    assert client.lists == [("stock/", {**LISTED, **asked, "in_stock": "true"}),
                            ("stock/", {**asked, **HELD, "in_stock": "false"})]
    shown = capsys.readouterr()
    assert shown.out.splitlines() == [
        "pk   serial  batch  part  IPN  qty  status  location",
        "611  SN001                     1"]
    assert shown.err == ""
    run(client, "stock", "list", "--serial-prefix", "SN00", "--search", "widget")
    assert client.lists[-1][1]["search"] == "widget SN00"


def left_out(many):
    """How the list says that it leaves out so many held items."""
    return (f"note: {many} more item(s) are held but not counted as in stock because of their "
            "status, such as Quarantined or Lost; --all lists everything, --status NAME lists "
            "one status\n")


def test_a_list_says_how_much_held_stock_it_leaves_out(monkeypatch, capsys):
    """A lot in quarantine listed as "(none)", and was booked in again."""
    monkeypatch.setattr(resolve, "part", lambda c, ref: PART)
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    monkeypatch.setattr(resolve, "company", lambda c, ref: {"pk": 531, "is_supplier": True})
    asked = []

    def stock(**params):
        asked.append(params)
        return [] if params.get("in_stock") != "false" else {"count": 3, "results": [BULK]}
    client = FakeClient(**{"stock/": stock})
    run(client, "stock", "list", "--batch", "LOT-7")
    shown = capsys.readouterr()
    assert (shown.out, shown.err) == ("(none)\n", left_out(3))
    assert asked == [{**LISTED, "batch": "LOT-7", "in_stock": "true"},
                     {"batch": "LOT-7", **HELD, "in_stock": "false"}]
    for flag in ("--part", "--location", "--search", "--supplier", "--serial-from",
                 "--serial-to"):
        run(client, "stock", "list", flag, "7")
        assert capsys.readouterr().err == left_out(3), flag
    run(client, "stock", "list", "--batch", "LOT-7", "--json")
    shown = capsys.readouterr()
    assert (shown.out, shown.err) == ("[]\n", left_out(3))


@pytest.mark.parametrize("argv", [
    [], ["--allocated"], ["--expiry-before", "2004-03-01"], ["--batch", "LOT-7", "--all"],
    ["--batch", "LOT-7", "--customer", "Globex"], ["--batch", "LOT-7", "--status", "lost"]])
def test_a_list_that_names_nothing_or_leaves_nothing_out_says_nothing(argv, monkeypatch, capsys):
    monkeypatch.setattr(resolve, "company", lambda c, ref: {"pk": 531})
    run(FakeClient(**{"stock/": lambda **q: [BULK]}), "stock", "list", *argv)
    assert capsys.readouterr().err == ""


def test_a_count_that_cannot_be_had_does_not_spoil_the_list(capsys):
    def stock(in_stock, **params):
        if in_stock == "false":
            raise ApiError("GET stock/: HTTP 500")
        return [BULK]
    run(FakeClient(**{"stock/": stock}), "stock", "list", "--batch", "LOT-7")
    shown = capsys.readouterr()
    assert (shown.out.splitlines()[1].split()[0], shown.err) == ("605", "")


def test_a_serial_prefix_counts_only_the_serials_that_begin_with_it(capsys):
    held = [{"pk": 614, "serial": "SN003"}, {"pk": 615, "serial": "XSN004"}]
    run(FakeClient(**{"stock/": lambda in_stock, **q: held if in_stock == "false" else []}),
        "stock", "list", "--serial-prefix", "SN00")
    assert capsys.readouterr().err == left_out(1)


LOOSE = {"name": "WIDGET", "IPN": "W-1", "trackable": False}


def target(capsys, *argv, data=None):
    run(FakeClient(**(data or {})), *argv)
    return capsys.readouterr().out.splitlines()[0]


def test_a_quantity_is_written_in_full(item, capsys):
    """Six significant digits, as %g gives, turned 1234567 into 1.23457e+06 and
    made a target state a sum that is not the one sent."""
    item(quantity=1234567.0, allocated=0, part_detail=LOOSE)
    assert target(capsys, "stock", "add", "605", "--quantity", "0.5") == (
        f"target:  {LABEL}: 1234567 + 0.5 = 1234567.5")
    assert target(capsys, "stock", "remove", "605", "--quantity", "0.5", "--notes", "n") == (
        f"target:  {LABEL}: 1234567 - 0.5 = 1234566.5")
    assert target(capsys, "stock", "count", "605", "--quantity", "1234566.25") == (
        f"target:  {LABEL}: counted 1234566.25, recorded 1234567")
    assert target(capsys, "stock", "split", "605", "--quantity", "1000000",
                  "--location", "Shelf") == (
        f"target:  {LABEL}: 1000000 of 1234567 into a new item at Stores/Shelf")
    item(quantity=12345.678, allocated=0.001, part_detail=LOOSE)
    assert refusal("stock", "remove", "605", "--quantity", "12345.678", "--notes", "n") == (
        "stock pk 605 has 12345.677 free (12345.678 less 0.001 allocated); cannot remove "
        "12345.678. Take the allocation off first, or record what is there with `stock count`")
    assert refusal("stock", "split", "605", "--quantity", "12345.6775",
                   "--location", "Shelf") == (
        "stock pk 605 has 12345.677 free (0.001 allocated); cannot split off 12345.6775")
    assert refusal("stock", "split", "605", "--quantity", "12345.679",
                   "--location", "Shelf") == (
        "stock pk 605 holds 12345.678; a split moves less than the whole quantity")
    item(quantity=1234567.0, allocated=1000000.5, part_detail=LOOSE)
    assert target(capsys, "stock", "count", "605", "--quantity", "1000000.25") == (
        f"target:  {LABEL}: counted 1000000.25, which is 0.25 below the 1000000.5 allocated: "
        "the orders or builds that hold it are short; recorded 1234567")


def test_a_quantity_is_written_in_full_where_stock_goes(monkeypatch, capsys):
    big = {**BULK, "quantity": 1234567.0, "allocated": 0, "location": 201, "status_text": "OK",
           "location_detail": {"pathstring": "Stores/Rack"}, "part_detail": LOOSE}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: big)
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    assert target(capsys, "stock", "move", "605", "--location", "Shelf") == (
        f"target:  {LABEL}: 1234567 from Stores/Rack to Stores/Shelf")
    big["customer"] = 531
    assert target(capsys, "stock", "return", "605", "--location", "Shelf", "--notes",
                  "n") == f"target:  {LABEL}: 1234567 returned to Stores/Shelf as OK"
    assert refusal("stock", "return", "605", "--location", "Shelf", "--notes", "n",
                   "--quantity", "1234567.5") == (
        "stock pk 605 holds 1234567; cannot return 1234567.5")


def test_a_quantity_is_written_in_full_in_the_other_checks():
    held = {"pk": 605, "part": 401, "status": 10, "quantity": 1234567.0, "allocated": 0.5}
    assert err(v.check_install, {"pk": 601, "part": 428}, held, 1234567, [{"sub_part": 401}]
               ) == "stock pk 605 has 1234566.5 free; cannot install 1234567"
    assert err(v.check_serialise, {**held, "quantity": 2.0}, PART, ["Q1", "Q2"]) == (
        "stock pk 605 has 1.5 free; 2 serials given")


def test_show_and_list_write_a_quantity_in_full(monkeypatch, capsys):
    big = {**BULK, "quantity": 1234567.0, "status_text": "OK"}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: big)
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    run(FakeClient(), "stock", "show", "605")
    assert "quantity        1234567" in capsys.readouterr().out.splitlines()
    run(FakeClient(**{"stock/": [big, {**big, "pk": 606, "quantity": 12345.678}]}),
        "stock", "list")
    assert [line.split() for line in capsys.readouterr().out.splitlines()[1:]] == [
        ["605", "WIDGET", "W-1", "1234567", "OK", "Stores/Shelf"],
        ["606", "WIDGET", "W-1", "12345.678", "OK", "Stores/Shelf"]]


def test_installing_exactly_what_is_free_of_a_fractional_item(monkeypatch):
    """2.3 less 0.3 is 1.9999999999999998 as floats."""
    part = {"pk": 401, "status": 10, "part": 401, "quantity": 2.3, "allocated": 0.3}
    v.check_install({"pk": 601, "part": 428}, {**part, "pk": 605}, 2, [{"sub_part": 401}])
    items = {"601": {**BULK, "pk": 601, "part": 428},
             "605": {**BULK, "quantity": 2.3, "allocated": 0.3}}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    assert sent("stock", "install", "601", "--item", "605", "--quantity", "2",
                data={"bom/": [{"sub_part": 401}]})[3] == {
        "stock_item": 605, "quantity": 2, "note": ""}
    assert err(v.check_install, {"pk": 601, "part": 428}, {**part, "pk": 605}, 3,
               [{"sub_part": 401}]) == "stock pk 605 has 2 free; cannot install 3"


INSTALL = ("stock", "install", "601", "--item", "605")
NOT_A_LINE = OFF_BOM.format(402)
WHOLE_BOM = {"part": 428, "substitutes": "true", "sub_part_detail": "true"}


def test_a_variant_is_installed_where_the_bom_line_allows_one(monkeypatch):
    """The server installs what its BOM check accepts: the line's part, a
    variant where the line allows variants, or a substitute."""
    items = {"601": {**BULK, "pk": 601, "part": 428}, "605": {**BULK, "part": 402}}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    parts = {"part/402/": {"pk": 402, "variant_of": 409},
             "part/409/": {"pk": 409, "variant_of": 401},
             "part/401/": {"pk": 401, "variant_of": None}}
    c = FakeClient(policy := Recorder(), **parts,
                   **{"bom/": [{"pk": 311, "sub_part": 401, "allow_variants": True}]})
    run(c, *INSTALL)
    assert c.lists[0] == ("bom/", WHOLE_BOM)
    assert policy.seen[0][1]["payload"] == {"stock_item": 605, "quantity": 1, "note": ""}
    assert refusal(*INSTALL, data={**parts, "bom/": [
        {"pk": 311, "sub_part": 401, "allow_variants": False}]}) == NOT_A_LINE
    assert refusal(*INSTALL, data={**parts, "bom/": [
        {"pk": 312, "sub_part": 477, "allow_variants": True}]}) == NOT_A_LINE


CHIP_LINE = {"pk": 312, "sub_part": 477, "allow_variants": False,
             "sub_part_detail": {"name": "CHIP", "trackable": True},
             "substitutes": [{"pk": 7, "part": 402}]}


def installing(monkeypatch, child=None, **changes):
    items = {"601": {**BULK, "pk": 601, "part": 428, "part_detail": {"name": "GADGET"}},
             "605": {**BULK, "part": 402, **(child or {}), **changes}}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])


def test_a_substitute_on_the_bom_is_installed(monkeypatch, capsys):
    installing(monkeypatch)
    c = FakeClient(policy := Recorder(), **{"bom/": [CHIP_LINE]})
    run(c, *INSTALL)
    assert policy.seen[0][1]["payload"] == {"stock_item": 605, "quantity": 1, "note": ""}
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  stock pk 601 (GADGET): install 1 of {LABEL}, a substitute for part 477 CHIP")
    # a variant of a substitute, only where the line allows variants
    installing(monkeypatch, part=403)
    family = {"part/403/": {"pk": 403, "variant_of": 402},
              "part/402/": {"pk": 402, "variant_of": None}}
    assert target(capsys, *INSTALL, data={**family, "bom/": [
        {**CHIP_LINE, "allow_variants": True}]}).endswith(", a substitute for part 477 CHIP")
    assert refusal(*INSTALL, data={**family, "bom/": [CHIP_LINE]}) == OFF_BOM.format(403)
    # the server takes no substitute that differs from the line in being trackable
    installing(monkeypatch, part_detail={"name": "WIDGET", "trackable": False})
    assert refusal(*INSTALL, data={"bom/": [CHIP_LINE]}) == NOT_A_LINE


ENFORCED = "settings/global/STOCK_ENFORCE_BOM_INSTALLATION/"


@pytest.mark.parametrize("value, refuses", [
    ("False", False), (False, False), ("True", True), (None, True)])
def test_a_part_off_the_bom_goes_in_where_the_server_does_not_ask_for_it(
        value, refuses, monkeypatch, capsys):
    installing(monkeypatch)
    data = {"bom/": [{"sub_part": 477}], ENFORCED: {"value": value}}
    if refuses:
        assert refusal(*INSTALL, data=data) == NOT_A_LINE
    else:
        assert target(capsys, *INSTALL, data=data) == (
            f"target:  stock pk 601 (GADGET): install 1 of {LABEL}; not on the BOM of GADGET, "
            "which this server does not require")


def test_the_setting_is_read_only_for_a_part_off_the_bom(monkeypatch):
    asked = []

    def setting():
        asked.append(ENFORCED)
        raise ApiError(f"GET {ENFORCED}: HTTP 403")
    installing(monkeypatch)
    assert sent(*INSTALL, data={"bom/": [CHIP_LINE], ENFORCED: setting})[0] == "stock.install"
    assert asked == []
    # one that cannot be read counts as on
    assert refusal(*INSTALL, data={"bom/": [], ENFORCED: setting}) == NOT_A_LINE
    assert asked == [ENFORCED]


def test_stock_that_is_not_ok_is_installed_under_a_concession(monkeypatch, capsys):
    data = {"bom/": [{"sub_part": 402}]}
    installing(monkeypatch, status=50)
    assert refusal(*INSTALL, data=data) == (
        "stock pk 605 is attention, not OK; if a recorded decision releases it, give "
        "--accept-status attention --concession <its reference>")
    conceded = (*INSTALL, "--accept-status", "attention", "--concession", "MRB-7")
    assert sent(*conceded, data=data)[3] == {"stock_item": 605, "quantity": 1,
                                             "note": "concession MRB-7"}
    assert capsys.readouterr().out.splitlines()[:2] == [
        "concession: MRB-7; attention stock is installed as if OK",
        f"target:  stock pk 601 (GADGET): install 1 of {LABEL}"]
    assert refusal(*INSTALL, "--accept-status", "attention", data=data) == (
        "--accept-status and --concession go together: the status accepted and the reference "
        "of the record that says why")
    installing(monkeypatch, status=75)
    assert refusal(*conceded, data=data) == (
        "stock pk 605 is quarantined; only OK or attention stock is accepted here")
    assert refusal(*INSTALL, data=data) == "stock pk 605 is quarantined, not OK"
    installing(monkeypatch)
    assert target(capsys, *conceded, data=data) == (
        "concession: MRB-7 is not needed: none of this stock is attention")


def test_the_history_of_both_items_says_what_released_the_stock(monkeypatch):
    """The one place on the server where the assembly's reader finds it."""
    data = {"bom/": [{"sub_part": 402}]}
    conceded = (*INSTALL, "--accept-status", "attention", "--concession", " MRB-7 ", "--notes",
                "bench 2")
    installing(monkeypatch, status=50)
    assert sent(*conceded, data=data)[3]["note"] == "concession MRB-7 bench 2"
    # one that released nothing is not put on record as if it had
    installing(monkeypatch)
    assert sent(*conceded, data=data)[3]["note"] == "bench 2"


def test_the_placeholder_of_the_refusal_is_not_a_reference(monkeypatch):
    installing(monkeypatch, status=50)
    assert refusal(*INSTALL, "--accept-status", "attention", "--concession",
                   " <its reference> ", data={"bom/": [{"sub_part": 402}]}) == (
        "--concession is still the placeholder; give the reference of the record")


def test_the_parts_an_installed_item_may_be():
    parent, child = {"pk": 601, "part": 428}, {"pk": 605, "part": 402, "status": 10,
                                               "quantity": 1.0}
    line = {"pk": 311, "sub_part": 401, "allow_variants": True}
    assert v.check_install(parent, child, 1, [line], variant_of={401}) == ""
    assert err(v.check_install, parent, child, 1, [line]) == NOT_A_LINE
    assert err(v.check_install, parent, child, 1, [{**line, "allow_variants": False}],
               variant_of={401}) == NOT_A_LINE
    assert err(v.check_install, parent, child, 1, []) == NOT_A_LINE
    assert v.check_install(parent, child, 1, [CHIP_LINE]) == (
        ", a substitute for part 477 CHIP")
    # a line of its own comes before one that has it as a substitute
    assert v.check_install(parent, child, 1, [CHIP_LINE, {"sub_part": 402}]) == ""
    assert v.check_install(parent, child, 1, [], enforced="False") == (
        "; not on the BOM of part 428, which this server does not require")
    assert v.bom_place(child, [line]) is None


def test_install_does_not_decide_on_part_of_a_bom(monkeypatch):
    items = {"601": {**BULK, "pk": 601, "part": 428}, "605": BULK}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: items[ref])
    assert refusal(*INSTALL, data={"bom/": [{"sub_part": 477}] * 5001}) == (
        "GET bom/: the server holds 5001 records and this command reads at most 5000 before "
        "it decides. Refused, because it would decide on part of them")


def test_allocated_stock_is_not_converted(item, monkeypatch):
    """The server changes the item's part and leaves the allocation, which was
    made against a line for the old part, pointing at it."""
    monkeypatch.setattr(resolve, "part", lambda c, ref: {"pk": 402, "name": "WIDGET-B"})
    item(allocated=4.0)
    assert refusal("stock", "convert", "605", "--part", "WIDGET-B",
                   data={"part/": [{"pk": 402}]}) == (
        "stock pk 605 has 4 allocated to a build or an order for its present part; "
        "remove the allocation before it is converted")
    options = [{"pk": 402}]
    assert err(v.check_convert, {**BULK, "allocated": 0.5}, {"pk": 402}, options) == (
        "stock pk 605 has 0.5 allocated to a build or an order for its present part; "
        "remove the allocation before it is converted")
    v.check_convert({**BULK, "allocated": 0}, {"pk": 402}, options)


def test_a_supplier_part_of_another_supplier_than_the_one_named_is_not_linked():
    """A supplier part given as pk: is read without the supplier, so a
    --supplier that contradicts it went unnoticed."""
    globex = {"pk": 532, "name": "Globex"}
    assert refusal(*LINK, "--supplier", "pk:532", data={**SOURCED, "company/532/": globex}) == (
        "supplier part 'ACME-W1' (pk 536) belongs to supplier 531, not to Globex (pk 532) "
        "as --supplier says")
    assert sent(*LINK, "--supplier", "pk:531",
                data={**SOURCED, "company/531/": {"pk": 531, "name": "Acme"}})[3] == {
        "supplier_part": 536}
    assert err(v.check_supplier_part_assign, BULK, SUPPLIER_PART, globex) == (
        "supplier part 'ACME-W1' (pk 536) belongs to supplier 531, not to Globex (pk 532) "
        "as --supplier says")
    assert v.check_supplier_part_assign(BULK, SUPPLIER_PART, {"pk": 531}) == 536


def test_a_result_needs_a_testable_part():
    """The server answers the template lookup for any other part with HTTP 400
    and "Select a valid choice", which names neither the part nor the cure."""
    plain = {**BULK, "part_detail": {**BULK["part_detail"], "testable": False}}
    c = FakeClient(**{**TESTED, "stock/605/": plain})
    assert refused(c, "test", "add", "pk:605", "leaktest", "--pass") == (
        "part WIDGET is not flagged testable, so stock pk 605 can hold no test result; if it is "
        "to be tested, set that flag first (`part set pk:401 --testable`)")
    assert c.lists == []
    assert err(v.check_item_testable, plain) == (
        "part WIDGET is not flagged testable, so stock pk 605 can hold no test result; if it is "
        "to be tested, set that flag first (`part set pk:401 --testable`)")
    v.check_item_testable(BULK)  # a record that does not say is left to the server
    v.check_item_testable({**plain, "part_detail": {"testable": True}})


def test_stock_is_listed_by_supplier_only_for_a_supplier(monkeypatch):
    """The server's filter takes only a company flagged supplier, and answers
    HTTP 400 for another."""
    monkeypatch.setattr(resolve, "company",
                        lambda c, ref: {"pk": 531, "name": "Globex", "is_supplier": False})
    c = FakeClient()
    assert refused(c, "stock", "list", "--supplier", "Globex") == (
        "company Globex is not flagged as a supplier")
    assert c.lists == []
    monkeypatch.setattr(resolve, "company",
                        lambda c, ref: {"pk": 512, "name": "Contoso", "is_supplier": True})
    run(c, "stock", "list", "--supplier", "Contoso")
    assert c.lists == [("stock/", {**LISTED, "supplier": 512, "in_stock": "true"})]


def test_a_result_is_not_added_on_part_of_the_results_there_are():
    data = {**TESTED, "stock/test/": [{"pk": 140, "template": 58}] * 5001}
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", data=data) == (
        "GET stock/test/: the server holds 5001 records and this command reads at most 5000 "
        "before it decides. Refused, because it would decide on part of them")


def test_the_date_of_a_result_is_when_the_test_finished():
    """The server keeps the time a result was entered apart, and leaves the
    finish empty when none is given."""
    from inventree_cli.__main__ import build_parser
    verb = build_parser()._subparsers._group_actions[0].choices["test"] \
        ._subparsers._group_actions[0].choices["add"]
    assert next(x.help for x in verb._actions if x.dest == "date") == (
        "date the test finished, YYYY-MM-DD; the server records separately when the "
        "result was entered")
    assert "finished_datetime" not in sent("test", "add", "pk:605", "pk:57", "--pass",
                                           data=TESTED)[3]


def test_a_folder_is_not_taken_for_a_file_to_attach(tmp_path, monkeypatch):
    """A folder exists and has a size, so it passed the dry run and failed
    with a traceback when --apply opened it."""
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", "--attach", str(tmp_path),
                   data=TESTED) == f"attachment {tmp_path} is not a file"
    assert refusal("stock", "attach", "pk:605", str(tmp_path), data=TESTED) == (
        f"attachment {tmp_path} is not a file")
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", "--attach",
                   str(tmp_path / "trace.csv"), data=TESTED) == (
        f"attachment file {tmp_path / 'trace.csv'} does not exist")


def test_a_file_that_will_not_open_is_a_refusal(tmp_path, monkeypatch):
    trace = tmp_path / "trace.csv"
    trace.write_text("1,2\n")

    def denied(self, *args, **kw):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(type(trace), "open", denied)
    with pytest.raises(CliError) as stopped:
        applied(monkeypatch, "test", "add", "pk:605", "pk:57", "--pass", "--attach",
                str(trace), data=TESTED)
    assert str(stopped.value) == f"cannot read {trace}: Permission denied; nothing was sent"


def test_an_applied_result_carries_its_file(tmp_path, monkeypatch):
    trace = tmp_path / "trace.csv"
    trace.write_text("1,2\n")
    c = applied(monkeypatch, "test", "add", "pk:605", "pk:57", "--pass", "--attach",
                str(trace), data=TESTED, answer={"pk": 135})
    assert c.sent == [("POST", "stock/test/", RESULT, {"attachment": ("trace.csv", b"1,2\n")})]
    assert c.logged[0]["files"] == ["trace.csv"]


def test_what_a_policy_is_told_of_a_result_and_of_the_field_verbs(monkeypatch):
    def told(*argv, data):
        policy = Recorder()
        run(FakeClient(policy, **data), *argv)
        (event, given), = policy.seen
        return event, {k: given[k] for k in given
                       if k not in ("client", "args", "method", "url", "payload", "lifted")}

    assert told("test", "add", "pk:605", "pk:57", "--pass", data=TESTED) == (
        "test.add", {"item": BULK, "template": TEMPLATE, "results": []})
    assert told("test", "add", "pk:605", "pk:57", "--pass", "--again",
                data={**TESTED, "stock/test/": [FAILED]}) == (
        "test.add", {"item": BULK, "template": TEMPLATE, "results": [FAILED]})
    assert told(*LINK, data=SOURCED) == (
        "stock.set-supplier-part", {"item": BULK, "supplier_part": SUPPLIER_PART})
    assert told(*SPLIT, data=STORED) == ("stock.split", {"item": BULK, "location": SHELF})
    held = {**BULK, "status_text": "OK"}
    assert told("stock", "status", "pk:605", "--status", "quarantined",
                data={"stock/605/": held}) == ("stock.status", {"item": held})


def test_what_a_policy_is_told_of_an_upload_and_a_label(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "trace.csv").write_text("1,2\n")
    policy = Recorder()
    c = FakeClient(policy, **STORED, **{"stock/606/": {**BULK, "pk": 606}, "label/template/": [
        {"pk": 1, "name": "Small", "enabled": True}]})
    run(c, "stock", "attach", "pk:605", "trace.csv")
    run(c, "stock", "label", "pk:605", "pk:606", "--template", "Small")
    assert [(event, {k: given[k] for k in given
                     if k not in ("client", "args", "method", "url", "payload", "lifted")})
            for event, given in policy.seen] == [
        ("stock.attach", {"item": BULK}),
        ("stock.label", {"items": [BULK, {**BULK, "pk": 606}]})]


CREATE = ("stock", "create", "--part", "WIDGET", "--location", "Shelf")


@pytest.fixture
def widget(monkeypatch):
    monkeypatch.setattr(resolve, "part", lambda c, ref: {**PART, "IPN": "W-1", "revision": "B"})
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)


def test_an_empty_list_of_serials_is_refused_and_not_a_crash(widget):
    """An empty shell variable gives --serials ''."""
    assert refusal(*CREATE, "--serials", "") == "no serials given"


def test_new_stock_is_described_by_how_much_and_what(widget, capsys):
    assert target(capsys, *CREATE, "--quantity", "5", "--batch", "LOT 7", "--status",
                  "quarantined") == (
        "target:  5 of part 401 W-1 WIDGET rev B -> Stores/Shelf, batch LOT 7, status "
        "quarantined")
    assert target(capsys, *CREATE, "--serials", "A1,A2") == (
        "target:  2 serial(s) A1, A2 of part 401 W-1 WIDGET rev B -> Stores/Shelf")
    # a year and a number, which is one serial and not a range
    assert target(capsys, *CREATE, "--serials", "2026-0015") == (
        "target:  1 serial(s) 2026-0015 of part 401 W-1 WIDGET rev B -> Stores/Shelf")


def test_stock_of_a_part_that_is_retired_is_booked_in(monkeypatch, item, capsys):
    """Inactive means discontinued: the goods that turn up are there."""
    retired = {**PART, "active": False, "revision": "B"}
    monkeypatch.setattr(resolve, "part", lambda c, ref: retired)
    assert target(capsys, *CREATE, "--quantity", "12", "--batch", "LOT-7") == (
        "target:  12 of part 401 WIDGET rev B -> Stores/Shelf, batch LOT-7; the part is "
        "inactive")
    item(allocated=0)
    assert target(capsys, "stock", "serialise", "605", "--serials", "Q361,Q362", "--location",
                  "Shelf", data={"part/401/": retired}) == (
        f"target:  {LABEL}: 2 of 10 become 2 serial(s) Q361, Q362 at Stores/Shelf; the part is "
        "inactive")


def test_new_stock_of_a_part_with_no_ipn_or_revision(monkeypatch, capsys):
    monkeypatch.setattr(resolve, "part", lambda c, ref: {**PART, "IPN": None, "revision": ""})
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    sku = {"pk": 536, "SKU": "ACME-W1", "part": 401, "supplier": 531}
    monkeypatch.setattr(resolve, "supplier_part", lambda c, ref: sku)
    assert target(capsys, *CREATE, "--quantity", "0.5", "--supplier-part", "ACME-W1") == (
        "target:  0.5 of part 401 WIDGET rev - -> Stores/Shelf, supplier part 'ACME-W1'")


@pytest.mark.parametrize("argv", [
    [*CREATE], ["stock", "split", "605"], ["stock", "add", "605"],
    ["stock", "remove", "605", "--notes", "n"], ["stock", "count", "605"],
    ["stock", "install", "601", "--item", "605"],
    ["stock", "return", "605", "--location", "Shelf", "--notes", "n"],
], ids=lambda argv: argv[1])
@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e999"])
def test_a_quantity_is_a_finite_number(argv, value, item, capsys):
    """nan passes every comparison made of it, and cannot be sent as JSON."""
    with pytest.raises(SystemExit) as stopped:
        run(FakeClient(), *argv, f"--quantity={value}")
    assert stopped.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"inventree-cli {argv[0]} {argv[1]}: error: argument --quantity: invalid "
        f"finite_number value: '{value}'")


def test_a_split_records_the_note_given(capsys):
    assert sent(*SPLIT, "--notes", "for the bench", data=STORED)[3] == {
        **TRANSFER, "notes": "for the bench"}
    assert refusal(*SPLIT, "--notes", "x" * 513, data=STORED) == (
        "notes are longer than 512 characters, the most the server records in history")


def test_stock_is_not_removed_or_returned_without_a_reason(item):
    assert refusal("stock", "remove", "605", "--quantity", "1", "--notes", "  ") == (
        "--notes is empty; say why the stock is removed")
    item(customer=531)
    assert refusal("stock", "return", "605", "--location", "Shelf", "--notes", "") == (
        "--notes is empty; say why the stock is returned")
    assert v.check_reason("  scrap ", "removed") == "scrap"
    assert err(v.check_reason, " ", "removed") == (
        "--notes is empty; say why the stock is removed")


def test_new_stock_takes_a_supplier_part_of_its_own_part(widget, monkeypatch):
    other = {"pk": 537, "SKU": "ACME-G1", "part": 447, "supplier": 531}
    monkeypatch.setattr(resolve, "supplier_part", lambda c, ref: other)
    assert refusal(*CREATE, "--quantity", "1", "--supplier-part", "ACME-G1") == (
        "supplier part 'ACME-G1' is for part 447, not 401")
    assert err(v.check_supplier_part_is_for, other, 401) == (
        "supplier part 'ACME-G1' is for part 447, not 401")
    v.check_supplier_part_is_for(other, 447)


def test_show_leaves_out_what_a_part_does_not_have(monkeypatch, capsys):
    bare = {**BULK, "part_detail": {"name": "WIDGET", "IPN": None, "full_name": "WIDGET"}}
    monkeypatch.setattr(resolve, "stock", lambda c, ref: bare)
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    run(FakeClient(), "stock", "show", "605")
    assert capsys.readouterr().out.splitlines()[3] == "part            401 WIDGET"
    bare["part_detail"] = {"name": "WIDGET", "IPN": "W-1", "full_name": "W-1 | WIDGET | B"}
    run(FakeClient(), "stock", "show", "605")
    assert capsys.readouterr().out.splitlines()[3] == "part            401 W-1 W-1 | WIDGET | B"
    bare["part_detail"] = {"name": "WIDGET", "IPN": "W-1"}
    run(FakeClient(), "stock", "show", "605")
    assert capsys.readouterr().out.splitlines()[3] == "part            401 W-1 WIDGET"


def test_convert_does_not_decide_on_part_of_the_options(item, monkeypatch):
    monkeypatch.setattr(resolve, "part", lambda c, ref: {"pk": 402, "name": "WIDGET-B"})
    item(allocated=0)
    assert refusal("stock", "convert", "605", "--part", "WIDGET-B",
                   data={"part/": [{"pk": 477}] * 5001}) == (
        "GET part/: the server holds 5001 records and this command reads at most 5000 before "
        "it decides. Refused, because it would decide on part of them")


def test_a_control_character_in_a_name_is_shown_and_not_acted_on(monkeypatch, capsys):
    odd = {**BULK, "batch": "B\x1b[2K7", "location": 203, "status_text": "OK",
           "part_detail": {"name": "WID\x1b[2KGET", "IPN": "W-1", "trackable": True}}
    label = "stock pk 605 (W-1 WID\\x1b[2KGET)"
    monkeypatch.setattr(resolve, "stock", lambda c, ref: odd)
    monkeypatch.setattr(resolve, "location", lambda c, ref: SHELF)
    monkeypatch.setattr(resolve, "part", lambda c, ref: {"pk": 401, "name": "WID\x1b[2KGET"})
    c = FakeClient(**{"attachment/": [{"pk": 103, "filename": "a\x1b.pdf", "comment": "c\x9b"}],
                      "part/401/serial-numbers/": {"latest": "Q7", "next": "Q8"}})
    run(c, "stock", "tests", "605")
    assert capsys.readouterr().out.splitlines()[0] == label
    run(c, "stock", "history", "605")
    assert capsys.readouterr().out.splitlines()[0] == label
    run(c, "stock", "serials", "WIDGET")
    assert capsys.readouterr().out.splitlines()[0] == "part 401 WID\\x1b[2KGET"
    run(c, "stock", "show", "605")
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "attachments (1):", "  103  a\\x1b.pdf  c\\x9b"]
    run(c, "stock", "move", "605", "--location", "Shelf")
    run(c, "stock", "status", "605", "--status", "ok")
    run(c, "stock", "set-batch", "605", "--batch", "B\x1b[2K7")
    assert capsys.readouterr().out.splitlines() == [
        f"no change: {label} is already at Stores/Shelf",
        f"no change: {label} already OK",
        f"no change: {label} already carries B\\x1b[2K7"]
    run(c, "stock", "count", "605", "--quantity", "10")
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {label}: counted 10, as recorded")


def test_set_notes_reads_in_help_as_it_does_for_the_other_nouns():
    from inventree_cli.__main__ import build_parser
    nouns = build_parser()._subparsers._group_actions[0].choices
    helps = {noun: next(x.help for x in nouns[noun]._subparsers._group_actions[0]._choices_actions
                        if x.dest == "set-notes") for noun in ("stock", "part", "po")}
    assert helps == dict.fromkeys(("stock", "part", "po"),
                                  "replace the notes, or add to them (write)")


def test_whether_an_item_is_in_a_state():
    """An instance's own state is held beside the standard one it stands for."""
    assert v.status_is({"status": 10, "status_custom_key": None}, 10) is True
    assert v.status_is({"status": 10, "status_custom_key": 110}, 110) is True
    assert v.status_is({"status": 10, "status_custom_key": 110}, 10) is False
    assert v.status_is({"status": 75}, 10) is False


def test_a_status_already_held_is_not_sent(item, capsys):
    item(status_text="OK")
    policy = Recorder()
    run(FakeClient(policy), "stock", "status", "605", "--status", "ok", "--notes", "checked")
    assert capsys.readouterr().out == (
        f"no change: {LABEL} already OK; the note is not recorded without a status change\n")
    assert policy.seen == []
    assert sent("stock", "status", "605", "--status", "quarantined", "--notes", "checked") == (
        "stock.status", "POST", "stock/change_status/",
        {"items": [605], "status": 75, "note": "checked"})


def test_the_list_help_says_what_a_plain_list_leaves_out():
    from inventree_cli.__main__ import build_parser
    verb = build_parser()._subparsers._group_actions[0].choices["stock"] \
        ._subparsers._group_actions[0].choices["list"]
    helps = {x.dest: x.help for x in verb._actions}
    assert helps["all"] == (
        "include items no longer in stock. Without it a list holds what is in stock, which "
        "for the server leaves out held stock that is not OK, Attention, Damaged or "
        "Returned: name such a status with --status")
    assert helps["status"] == (
        "status name, e.g. ok or quarantined; lists the items held in that status")


def test_a_file_of_a_result_is_not_held_to_the_limit_on_attachments(tmp_path, capsys):
    """The server applies its upload limit to attachment/ alone."""
    trace = tmp_path / "trace.bin"
    with trace.open("wb") as fo:
        fo.truncate(11 * 1024 * 1024)
    c = FakeClient(policy := Recorder(), **TESTED, **{
        "settings/global/INVENTREE_UPLOAD_MAX_SIZE/": {"value": "10"}})
    run(c, "test", "add", "pk:605", "pk:57", "--pass", "--attach", str(trace))
    assert [event for event, _ in policy.seen] == ["test.add"]
    with trace.open("wb") as fo:
        fo.truncate(61_200_000)
    capsys.readouterr()
    run(c, "test", "add", "pk:605", "pk:57", "--pass", "--attach", str(trace))
    assert [event for event, _ in policy.seen] == ["test.add"] * 2
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABEL}: PASS on template 57 Leak test, file of 61.2 MB")
    trace.write_bytes(b"")
    assert refused(c, "test", "add", "pk:605", "pk:57", "--pass", "--attach", str(trace)) == (
        "attachment file is empty")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_file_that_may_not_be_read_is_refused_on_the_dry_run(tmp_path):
    trace = tmp_path / "trace.csv"
    trace.write_text("1,2\n")
    trace.chmod(0)
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", "--attach", str(trace),
                   data=TESTED) == f"attachment file {trace} cannot be read"


@pytest.mark.parametrize("given", ["", "yesterday", "20040301", "2004-3-1"])
def test_an_expiry_date_to_list_by_is_a_date(given):
    """An empty one, as an unset shell variable gives, was dropped and all stock listed."""
    assert refusal("stock", "list", "--expiry-before", given) == (
        f"--expiry-before must be YYYY-MM-DD, got {given!r}")


@pytest.mark.parametrize("gone, where", [
    ({"customer": 531}, "with a customer"), ({"sales_order": 78}, "on a sales order"),
    ({"belongs_to": 601}, "installed in another item"),
    ({"consumed_by": 74}, "consumed by a build"),
])
def test_a_split_or_a_move_says_where_stock_that_is_not_held_has_gone(gone, where):
    held = {"pk": 605, "quantity": 8.0, "serial": None, "location": 203}
    assert err(v.check_stock_split, {**held, **gone}, 3) == (
        f"stock pk 605 is {where}, not in stock")
    assert err(v.check_stock_move, {**held, **gone}, {"pk": 201}) == (
        f"stock pk 605 is {where}, not in stock")


@pytest.mark.parametrize("argv", [
    ["add", "--quantity", "1"], ["remove", "--quantity", "1"], ["count", "--quantity", "1"],
    ["split", "--quantity", "1"], ["serialise", "--serials", "Q1", "--location", "Shelf"],
    ["install", "--item", "605"], ["convert", "--part", "WIDGET"]], ids=lambda argv: argv[0])
def test_only_a_move_takes_an_item_in_production(argv, item, monkeypatch):
    monkeypatch.setattr(resolve, "part", lambda c, ref: PART)
    item(is_building=True)
    assert refusal("stock", argv[0], "605", *argv[1:], data={"part/401/": PART}) == (
        "stock pk 605 is in production, not in stock")
    assert v.check_stock_move({**BULK, "is_building": True}, {"pk": 201}) is True


def test_an_empty_supplier_is_not_taken_for_none_given():
    assert refusal(*LINK, "--supplier", "", data=SOURCED) == "company reference '' is empty"


def test_an_applied_serialise_logs_the_items_made(item, monkeypatch):
    item(allocated=0)
    made = [{"pk": 631, "serial": "Q361", "part": 401}]
    c = applied(monkeypatch, "stock", "serialise", "605", "--serials", "Q361", "--location",
                "Shelf", data={"part/401/": PART, "stock/605/": BULK}, answer={},
                after={"stock/": lambda serial=None, **q: made if serial == "Q361" else []})
    assert c.lists[-1] == ("stock/", {"serial": "Q361", "part": 401})
    assert c.logged[0]["created"] == made


# -- a template of a part above the item's --------------------------------------

ABOVE = {"pk": 58, "part": 409, "key": "burnin", "test_name": "Burn in", "enabled": True}
FAMILY = {"part/401/": {"pk": 401, "variant_of": 409},
          "part/409/": {"pk": 409, "variant_of": None}}


def test_a_result_cites_a_template_inherited_from_a_part_above():
    """The server lists a part's templates with those of the parts above
    it, and the result of a variant is recorded against the one template."""
    data = {**TESTED, **FAMILY, "part/test-template/": [TEMPLATE, ABOVE]}
    assert sent("test", "add", "pk:605", "burnin", "--pass", data=data) == (
        "test.add", "POST", "stock/test/", {**RESULT, "template": 58})


def test_a_result_does_not_cite_the_template_of_an_unrelated_part():
    """The server takes a result against any template at all."""
    stray = {**ABOVE, "part": 477}
    data = {**TESTED, **FAMILY, "part/test-template/": [TEMPLATE, stray]}
    assert refusal("test", "add", "pk:605", "burnin", "--pass", data=data) == (
        "template 'Burn in' belongs to part 477, stock item is part 401")
    # a template that names no part is not looked for above the item's
    assert refusal("test", "add", "pk:605", "burnin", "--pass", data={
        **TESTED, "part/test-template/": [{**ABOVE, "part": None}]}) == (
        "template 'Burn in' belongs to part None, stock item is part 401")


# -- how an item is named ---------------------------------------------------------

@pytest.mark.parametrize("record, named", [
    ({"pk": 630}, "stock pk 630"),
    ({"pk": 630, "serial": "Q361", "part_detail": {}}, "stock Q361"),
    ({"pk": 630, "part_detail": {"IPN": None, "name": ""}}, "stock pk 630"),
    ({"pk": 630, "part_detail": {"name": "WIDGET"}}, "stock pk 630 (WIDGET)"),
    ({"pk": 630, "serial": "Q361", "part_detail": {"IPN": "W-1", "name": "WIDGET"}},
     "stock Q361 (W-1 WIDGET)"),
])
def test_an_item_whose_part_is_not_known_is_named_without_empty_brackets(record, named):
    from inventree_cli.cmd_stock.shared import label_of
    assert label_of(record) == named


# -- what goes with a deleted item ---------------------------------------------------

class Paged(FakeClient):
    """Answers a list a page at a time, as a server does, so that the real
    client's list() and list_all() decide what is read."""

    list, list_all = Client.list, Client.list_all

    def get(self, url, /, **params):
        limit, offset = params.pop("limit", None), params.pop("offset", 0)
        rows = super().get(url, **params) or []
        return rows if limit is None else {"count": len(rows),
                                           "results": rows[offset:offset + limit]}


def test_show_reads_every_attachment_for_a_script(capsys):
    """It read 100 at most, and --json passed for the whole."""
    files = [{"pk": n, "filename": f"{n}.pdf"} for n in range(203)]
    c = Paged(**{**STORED, "attachment/": files})
    run(c, "stock", "show", "pk:605", "--json")
    assert len(json.loads(capsys.readouterr().out)["attachments"]) == 203
    run(c, "stock", "show", "pk:605", "--limit", "2")
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "attachments (2):", "  0  0.pdf  ", "  1  1.pdf  "]


def test_what_goes_with_a_deleted_item_is_logged_whole(item, capsys):
    """Read with fixed limits, the copy in the log was cut at them with
    only a warning, and the rest was gone with the item."""
    record = item(allocated=0, delete_on_deplete=True)
    held = {"audit/": 1001, "note/": 201, "stock/test/": 1001, "attachment/": 201}
    client = Paged(**{url: [{"pk": n} for n in range(many)] for url, many in held.items()})
    client.apply = True
    args = argparse.Namespace(allow_delete=True, limit=200)
    snapshot = common.deletion(client, args, record, 0)["snapshot"]
    assert {kind: len(rows) for kind, rows in snapshot.items()} == {
        "history": 1001, "notes": 201, "tests": 1001, "attachments": 201}
    assert capsys.readouterr().err == ""


def test_an_item_with_more_than_can_be_logged_is_not_deleted(item):
    record = item(allocated=0, delete_on_deplete=True)
    client = FakeClient(**{"stock/test/": [{"pk": n} for n in range(5001)]})
    client.apply = True
    assert err(common.deletion, client, argparse.Namespace(allow_delete=True), record, 0) == (
        "GET stock/test/: the server holds 5001 records and this command reads at most 5000 "
        "before it decides. Refused, because it would decide on part of them")


# -- a result as the server stores it ---------------------------------------------

def test_a_value_or_note_longer_than_the_server_stores_is_refused():
    """Both are fields of 500 characters."""
    add = ("test", "add", "pk:605", "pk:57", "--pass")
    assert sent(*add, "--value", "v" * 500, "--notes", "n" * 500, data=TESTED)[3] == {
        **RESULT, "value": "v" * 500, "notes": "n" * 500}
    assert refusal(*add, "--value", "v" * 501, data=TESTED) == (
        "value is 501 characters; InvenTree allows 500")
    assert refusal(*add, "--notes", "n" * 501, data=TESTED) == (
        "notes are 501 characters; InvenTree allows 500")
    assert err(v.check_test_add, TEMPLATE, BULK, "v" * 501, None, [], False) == (
        "value is 501 characters; InvenTree allows 500")
    assert err(v.check_test_add, TEMPLATE, BULK, None, None, [], False, notes="n" * 501) == (
        "notes are 501 characters; InvenTree allows 500")


# -- what the plan says is what is sent, and what is stored ----------------------

FINE = " has more than five decimal places, the most the server holds"


def test_a_quantity_finer_than_the_server_holds_is_refused(item):
    """The plan rounded it, and the payload did not."""
    wire = {"allocated": 0, "part_detail": {"name": "WIRE", "trackable": False}}
    item(**wire)
    for verb in ("add", "remove", "count", "split"):
        assert refusal("stock", verb, "605", "--quantity", "0.000001") == f"quantity 0.000001{FINE}"
    item(**wire, customer=531)
    assert refusal("stock", "return", "605", "--location", "Shelf", "--quantity",
                   "0.333333") == f"quantity 0.333333{FINE}"
    assert refusal("stock", "create", "--part", "pk:401", "--location", "Shelf", "--quantity",
                   "0.333333", data={"part/401/": PART}) == f"quantity 0.333333{FINE}"


def test_a_count_is_nothing_or_more(item):
    item(allocated=0)
    assert refusal("stock", "count", "605", "--quantity", "-3") == (
        "quantity must not be negative")
    assert sent("stock", "count", "605", "--quantity", "0")[3]["items"] == [
        {"pk": 605, "quantity": 0.0}]


def test_a_serialised_item_is_kept_whatever_is_asked(item):
    """The server puts the field back each time it saves such an item."""
    item(serial="SN1", quantity=1.0, delete_on_deplete=False)
    assert refusal("stock", "set", "605", "--no-keep-when-empty") == (
        "stock SN1 is serialised; the server always keeps such an item when it is empty")
    run(FakeClient(), "stock", "set", "605", "--keep-when-empty")
    item(delete_on_deplete=False)
    assert sent("stock", "set", "605", "--no-keep-when-empty")[3] == {"delete_on_deplete": True}


@pytest.mark.parametrize("own, variant, message", [
    (False, True, "part WIRE-RED is trackable and WIRE, of which it is a variant, is not; the "
                  "server takes a variant only where the two agree"),
    (True, False, "part WIRE-RED is not trackable and WIRE, of which it is a variant, is; the "
                  "server takes a variant only where the two agree"),
])
def test_a_variant_that_is_tracked_otherwise_is_not_installed(monkeypatch, own, variant, message):
    installing(monkeypatch, part_detail={"name": "WIRE-RED", "trackable": variant})
    line = {"pk": 311, "sub_part": 401, "allow_variants": True,
            "sub_part_detail": {"name": "WIRE", "trackable": own}}
    data = {"bom/": [line], "part/402/": {"pk": 402, "variant_of": 401},
            "part/401/": {"pk": 401, "variant_of": None}}
    assert refusal(*INSTALL, data=data) == message
    # nor is it the line's part where the server holds nothing to the BOM
    free = {f"settings/global/{v.ENFORCE_BOM}/": {"value": "False"}}
    assert sent(*INSTALL, data={**data, **free})[0] == "stock.install"
    line["sub_part_detail"]["trackable"] = variant
    assert sent(*INSTALL, data=data)[0] == "stock.install"


def test_the_serials_of_a_prefix_that_a_list_leaves_out_are_counted_whole(capsys):
    """That count reads the items themselves, and more than one page."""
    held = [{"pk": 1000 + n, "serial": f"SN00{n}"} for n in range(250)]
    run(Paged(**{"stock/": lambda in_stock, **q: held if in_stock == "false" else []}),
        "stock", "list", "--serial-prefix", "SN00")
    assert capsys.readouterr().err == left_out(250)
