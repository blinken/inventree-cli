"""Hold, line and header edits, shipments and build stock verbs."""

from unittest import mock

import pytest

from inventree_cli import resolve
from inventree_cli import validate as v
from inventree_cli.testing import FakeClient, run

from support import Recorder, applied, refusal, sent

PO = {"pk": 73, "reference": "PO-0014", "status": 20, "supplier": 512,
      "supplier_name": "Contoso", "status_text": "Placed", "target_date": None}
SO = {"pk": 72, "reference": "SO-0012", "status": 15, "customer": 531}
BUILD = {"pk": 73, "reference": "BO-0013", "status": 20, "part": 401,
         "part_name": "WIDGET", "status_text": "Production", "priority": 0,
         "title": "", "destination": None, "target_date": None}
# `allocated` includes the two already shipped, as the server reports it
SO_LINE = {"pk": 81, "order": 72, "part": 401, "quantity": 5.0, "allocated": 3.0,
           "shipped": 2.0, "sale_price": 3.0, "notes": "", "target_date": None}
SHIPMENT = {"pk": 91, "order": 72, "reference": "1", "shipment_date": None,
            "delivery_date": None, "checked_by": None}
BULK = {"pk": 605, "serial": None, "part": 401, "quantity": 10.0, "allocated": 2.0,
        "status": 10, "in_stock": True}
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}


@pytest.fixture(autouse=True)
def records(monkeypatch):
    found = {"po": PO, "so": SO, "build": BUILD, "location": SHELF, "stock": BULK}
    for kind, record in found.items():
        monkeypatch.setattr(resolve, kind,
                            lambda c, ref, *a, record=record, **k: record)

    def put(kind, record):
        monkeypatch.setattr(resolve, kind, lambda c, ref, *a, **k: record)
    return put


@pytest.mark.parametrize("noun, url", [("po", "order/po/73/hold/"),
                                       ("so", "order/so/72/hold/"),
                                       ("build", "build/73/hold/")])
def test_hold(noun, url):
    assert sent(noun, "hold", "1") == (f"{noun}.hold", "POST", url, {})


def test_hold_is_refused_once_it_is_too_late(records):
    records("po", {**PO, "status": 30})
    assert refusal("po", "hold", "1") == (
        "PO PO-0014 is Complete; a hold needs Pending or Placed")


def test_po_line_quantity_not_below_received():
    line = {"pk": 85, "order": 73, "sku": "W-1", "part": 541, "quantity": 12.0,
            "received": 5.0}
    data = {"order/po-line/": [line]}
    assert sent("po", "set-line", "1", "--line", "85", "--quantity", "9", data=data) == (
        "po.set-line", "PATCH", "order/po-line/85/",
        {"order": 73, "part": 541, "auto_pricing": False, "quantity": 9.0})
    assert refusal("po", "set-line", "1", "--line", "85", "--quantity", "4",
                   data=data) == ("line 85 has 5 received; its quantity cannot be 4")


def test_so_line_quantity_covers_what_is_committed():
    data = {"order/so-line/": [SO_LINE]}
    assert sent("so", "set-line", "1", "--line", "81", "--quantity", "4",
                "--price", "3", data=data) == (
        "so.set-line", "PATCH", "order/so-line/81/",
        {"order": 72, "part": 401, "quantity": 4.0})
    assert refusal("so", "set-line", "1", "--line", "81", "--quantity", "2",
                   data=data) == (
        "line 81 has 3 allocated or shipped; its quantity cannot be 2")


def test_so_extra_lines():
    assert sent("so", "add-extra", "1", "--reference", "Packing", "--quantity", "1",
                "--price", "9") == (
        "so.add-extra", "POST", "order/so-extra-line/",
        {"order": 72, "reference": "Packing", "quantity": 1.0, "price": 9.0})
    extra = {"pk": 89, "order": 72, "reference": "Packing", "quantity": 1.0, "price": 9.0}
    assert sent("so", "set-extra", "1", "--line", "89", "--price", "10",
                data={"order/so-extra-line/": [extra]}) == (
        "so.set-extra", "PATCH", "order/so-extra-line/89/", {"order": 72, "price": 10.0})


def test_allocating_a_quantity_keeps_the_gates(records):
    data = {"order/so-line/": [SO_LINE], "order/so/shipment/": [SHIPMENT]}
    argv = ["so", "allocate", "1", "--line", "81", "--stock", "605", "--quantity"]
    assert sent(*argv, "2", data=data) == (
        "so.allocate", "POST", "order/so/72/allocate/",
        {"items": [{"line_item": 81, "stock_item": 605, "quantity": 2.0}], "shipment": 91})
    assert refusal(*argv, "3", data=data) == "line 81 needs 2 more; cannot allocate 3"
    records("stock", {**BULK, "status": 50})
    assert refusal(*argv, "1", data=data) == (
        "cannot allocate: stock pk 605 is attention, not OK; if a recorded decision releases "
        "it, give --accept-status attention --concession <its reference>")


def test_a_new_shipment_takes_the_next_number():
    data = {"order/so/shipment/": [SHIPMENT, {**SHIPMENT, "pk": 92, "reference": "2"}]}
    assert sent("so", "shipment-add", "1", data=data) == (
        "so.shipment-add", "POST", "order/so/shipment/", {"order": 72, "reference": "3"})
    assert refusal("so", "shipment-add", "1", "--shipment", "2", data=data) == (
        "SO-0012 already has shipment '2'")


def test_shipment_address_is_the_customers_and_kept_once_sent():
    data = {"order/so/shipment/": [SHIPMENT], "company/address/216/": {"pk": 216, "company": 531}}
    argv = ["so", "shipment-set", "1", "--shipment", "1", "--invoice", "INV-A",
            "--address", "216"]
    assert sent(*argv, data=data) == (
        "so.shipment-set", "PATCH", "order/so/shipment/91/",
        {"invoice_number": "INV-A", "shipment_address": 216})
    data["order/so/shipment/"] = [{**SHIPMENT, "shipment_date": "2003-07-02"}]
    assert refusal(*argv, data=data) == (
        "shipment 1 has been sent; give --replace to change its address")


def test_build_set_and_consume():
    assert sent("build", "set", "1", "--priority", "5", "--destination", "Shelf") == (
        "build.set", "PATCH", "build/73/", {"priority": 5, "destination": 203})
    line = {"pk": 86, "build": 73, "part": 421, "allocated": 4.0, "trackable": False}
    assert sent("build", "consume", "1", "--line", "86",
                data={"build/line/": [line]}) == (
        "build.consume", "POST", "build/73/consume/",
        {"lines": [{"build_line": 86}], "notes": ""})
    assert refusal("build", "consume", "1", "--line", "86",
                   data={"build/line/": [{**line, "trackable": True}]}) == (
        "line 86 is trackable; it is consumed as outputs are completed")


def test_changing_an_allocation_stays_within_stock_and_need():
    data = {"build/item/96/": {"pk": 96, "build_line": 86, "stock_item": 605, "quantity": 2.0},
            "build/line/86/": {"pk": 86, "build": 73, "quantity": 6.0, "allocated": 2.0,
                              "consumed": 1.0},
            "stock/605/": BULK}
    argv = ["build", "set-allocation", "1", "--allocation", "96", "--quantity"]
    assert sent(*argv, "5", data=data) == (
        "build.set-allocation", "PATCH", "build/item/96/", {"quantity": 5.0})
    assert refusal(*argv, "6", data=data) == (
        "line 86 needs 5 from this allocation; cannot allocate 6")


def test_scrapping_keeps_the_allocations(records, capsys):
    output = {"pk": 642, "serial": "Q362", "build": 73, "is_building": True, "quantity": 1.0}
    records("stock", output)
    argv = ["build", "scrap-outputs", "1", "--outputs", "Q362", "--location", "Shelf",
            "--notes"]
    assert sent(*argv, "cracked") == (
        "build.scrap-outputs", "POST", "build/73/scrap-outputs/",
        {"outputs": [{"output": 642, "quantity": 1.0}], "location": 203,
         "notes": "cracked", "discard_allocations": False})
    assert refusal(*argv, " ") == "--notes is empty; say why the outputs are scrapped"


def test_late_means_after_target():
    rows = [{"pk": 1, "status": 30, "target_date": "2003-02-03",
             "shipment_date": "2003-02-07"},
            {"pk": 2, "status": 15, "target_date": "2003-02-03", "overdue": True},
            {"pk": 3, "status": 15, "target_date": None}]
    assert [v.is_late(r, "shipment_date", {10, 15, 25}) for r in rows] == [True, True, False]
    run(FakeClient(**{"order/so/": rows}), "so", "list", "--late")
    run(FakeClient(), "build", "list", "--late")


def test_a_note_on_a_purchase_line_leaves_its_price_alone():
    line = {"pk": 85, "order": 73, "sku": "W-1", "part": 541, "quantity": 10.0,
            "received": 0.0, "notes": ""}
    assert sent("po", "set-line", "1", "--line", "85", "--notes", "spare",
                data={"order/po-line/": [line]})[3] == {
        "order": 73, "part": 541, "auto_pricing": False, "notes": "spare"}


def test_a_second_purchase_line_is_not_merged_into_the_first(records):
    records("supplier_part", {"pk": 541, "supplier": 512, "SKU": "W-1", "active": True})
    records("po", {**PO, "supplier": 512})
    assert sent("po", "add-line", "1", "--supplier-part", "W-1", "--quantity", "2",
                "--price", "3")[3] == {
        "order": 73, "part": 541, "quantity": 2.0, "purchase_price": 3.0, "notes": "",
        "auto_pricing": False, "merge_items": False}


def build_line(**over):
    return {"pk": 86, "build": 73, "part": 401, "bom_item": 455, "quantity": 8.0, "allocated": 0.0,
            "consumed": 8.0, "trackable": False, **over}


def test_consumed_stock_is_not_allocated_again():
    data = {"build/line/": [build_line()], "bom/455/": {}}
    assert refusal("build", "allocate", "1", "--line", "86", "--stock", "605", data=data) == \
        "line 86 401 is fully allocated (0, 8 consumed of 8)"


PIN = build_line(allocated=4.0, consumed=0.0, part_detail={"name": "WIDGET-PIN"})
OUTPUT = {"pk": 642, "serial": "Q362", "build": 73, "is_building": True, "quantity": 1.0,
          "part_detail": {"name": "WIDGET"}}
UNSERIALISED = {**OUTPUT, "serial": None}


def allocation(pk, quantity, into=None):
    return {"pk": pk, "build_line": 86, "stock_item": 605, "quantity": quantity,
            "install_into": into}


def test_unallocating_a_trackable_line_needs_the_output():
    line = build_line(trackable=True, allocated=2.0, consumed=0.0)
    for held in ([], [allocation(96, 2.0, 642)]):
        data = {"build/line/": [line], "build/item/": held}
        assert refusal("build", "unallocate", "1", "--line", "86", data=data) == (
            "line 86 is trackable; give --output, or nothing is removed")


@pytest.mark.parametrize("line, held, into, output, target", [
    (PIN, [allocation(96, 1.5), allocation(97, 2.5), {**allocation(98, 7.0), "build_line": 87}],
     OUTPUT, [],
     "remove 2 allocation(s) totalling 4 from line 86 WIDGET-PIN"),
    ({**PIN, "trackable": True}, [allocation(96, 1.0, 642), allocation(97, 3.0, 643)],
     OUTPUT, ["--output", "Q362"],
     "remove 1 allocation(s) totalling 1 from line 86 WIDGET-PIN for output "
     "stock Q362 (WIDGET)"),
    ({**PIN, "trackable": True}, [allocation(96, 1.0, 642), allocation(97, 3.0, 643)],
     UNSERIALISED, ["--output", "pk:642"],
     "remove 1 allocation(s) totalling 1 from line 86 WIDGET-PIN for output "
     "stock pk 642 (WIDGET)"),
    ({**PIN, "trackable": True}, [allocation(96, 2.0), allocation(97, 2.0, 642)],
     OUTPUT, [],
     "remove 1 allocation(s) totalling 2 from line 86 WIDGET-PIN"),
], ids=["untracked", "one output", "an output with no serial",
        "allocated before the part was trackable"])
def test_unallocating_names_what_the_server_will_remove(line, held, into, output, target,
                                                        records, capsys):
    records("stock", into)
    c = FakeClient(Recorder(), **{"build/line/": [line], "build/item/": held})
    run(c, "build", "unallocate", "1", "--line", "86", *output)
    payload = {"build_line": 86, **({"output": 642} if output else {})}
    (event, given), = c.policy.seen
    assert (event, given["method"], given["url"], given["payload"]) == (
        "build.unallocate", "POST", "build/73/unallocate/", payload)
    assert c.lists[-1] == ("build/item/", {"build": 73, "build_line": 86,
                                           "output": 642 if output else "null"})
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  build BO-0013 (WIDGET, Production): {target}")


@pytest.mark.parametrize("line, held, into, output, message", [
    (PIN, [allocation(96, 4.0)], OUTPUT, ["--output", "Q362"],
     "line 86 WIDGET-PIN has nothing allocated for output stock Q362 (WIDGET); "
     "`build allocations` shows the 4 it has"),
    ({**PIN, "trackable": True}, [allocation(96, 4.0, 643)], OUTPUT, ["--output", "Q362"],
     "line 86 WIDGET-PIN has nothing allocated for output stock Q362 (WIDGET); "
     "`build allocations` shows the 4 it has"),
    ({**PIN, "trackable": True}, [allocation(96, 4.0, 643)], UNSERIALISED,
     ["--output", "pk:642"],
     "line 86 WIDGET-PIN has nothing allocated for output stock pk 642 (WIDGET); "
     "`build allocations` shows the 4 it has"),
    (PIN, [allocation(96, 4.0, 643)], OUTPUT, [],
     "line 86 WIDGET-PIN has nothing allocated without an output; `build allocations` "
     "shows the 4 it has"),
    ({**PIN, "allocated": 0.0}, [], OUTPUT, [], "line 86 WIDGET-PIN has nothing allocated"),
], ids=["output on an untracked line", "another output's", "an output with no serial",
        "all for outputs", "none"])
def test_unallocating_what_is_not_there_is_no_change(line, held, into, output, message,
                                                     records, capsys):
    records("stock", into)
    c = FakeClient(Recorder(), **{"build/line/": [line], "build/item/": held})
    c.apply, c.api = True, mock.Mock()
    run(c, "build", "unallocate", "1", "--line", "86", *output, "--apply")
    assert capsys.readouterr().out == f"no change: {message}\n"
    assert c.policy.seen == [] and c.api.mock_calls == []


@pytest.mark.parametrize("line, output, doomed, url", [
    (PIN, [], allocation(96, 4.0),
     "build/item/?build=73&build_line=86&output=null&limit=5000"),
    ({**PIN, "trackable": True}, ["--output", "Q362"], allocation(96, 4.0, 642),
     "build/item/?build=73&build_line=86&output=642&limit=5000"),
], ids=["no output", "one output"])
def test_an_applied_unallocation_logs_the_allocations_either_side(line, output, doomed, url,
                                                                  records, monkeypatch, capsys):
    """The build holds other allocations, which the log leaves out."""
    records("stock", OUTPUT)
    others = [{**allocation(98, 7.0), "build_line": 87}, allocation(99, 1.0, 643)]
    held = {"count": 1, "results": [doomed]}
    gone = {"count": 0, "results": []}
    data = {"build/line/": [line], "build/item/": [doomed, *others], url: held,
            "build/item/?build=73&limit=5000": {"count": 3, "results": [doomed, *others]}}
    c = applied(monkeypatch, "build", "unallocate", "1", "--line", "86", *output, data=data,
                answer={}, after={url: gone, "build/item/?build=73&limit=5000":
                                  {"count": 2, "results": others}})
    payload = {"build_line": 86, **({"output": 642} if output else {})}
    assert c.sent == [("POST", "build/73/unallocate/", payload, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(held, gone)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied"


def test_allocations_are_listed_for_the_build(capsys):
    held = {**allocation(96, 4.0, 642), "part_detail": {"name": "WIDGET-PIN"},
            "stock_item_detail": {"serial": None, "batch": "B7"}}
    c = FakeClient(**{"build/item/": [held]})
    run(c, "build", "allocations", "1")
    assert c.lists == [("build/item/", {"build": 73, "stock_detail": "true",
                                        "part_detail": "true"})]
    assert capsys.readouterr().out == (
        "build BO-0013 (WIDGET, Production)\n"
        "pk  line  part        stock  serial  batch  qty  into output\n"
        "96  86    WIDGET-PIN  605            B7     4    642\n")


EXTRA = {"pk": 89, "order": 73, "reference": "Carriage", "quantity": 1.0, "price": 9.0,
         "price_currency": "EUR"}


def test_po_list_asks_the_server_for_one_supplier(records, capsys):
    records("company", {"pk": 512, "name": "Contoso"})
    rows = [{**PO, "creation_date": "2003-04-01", "completed_lines": 1, "line_items": 2,
             "description": "Pins"},
            {**PO, "pk": 74, "reference": "PO-0013", "status": 30}]
    c = FakeClient(**{"order/po/": rows})
    run(c, "po", "list", "--supplier", "Contoso", "--open")
    assert c.lists == [("order/po/", {"ordering": "-reference", "supplier": 512,
                                      "outstanding": "true"})]
    assert capsys.readouterr().out == (
        "pk  ref      supplier  status  created     target  complete  lines  description\n"
        "73  PO-0014  Contoso   Placed  2003-04-01                    1/2    Pins\n")


def test_po_show_lists_lines_attachments_and_extras(capsys):
    line = {"pk": 85, "order": 73, "sku": "W-1", "internal_part_name": "WIDGET-PIN",
            "quantity": 12.0, "received": 5.0, "purchase_price": "0.5",
            "purchase_price_currency": "EUR", "target_date": None, "notes": ""}
    c = FakeClient(**{
        "order/po-line/": [line], "order/po-extra-line/": [EXTRA],
        "attachment/": [{"pk": 159, "filename": "quote.pdf", "comment": "as quoted"}]})
    run(c, "po", "show", "1")
    assert c.lists == [("order/po-line/", {"order": 73}),
                       ("order/po-extra-line/", {"order": 73}),
                       ("attachment/", {"model_type": "purchaseorder", "model_id": 73})]
    assert capsys.readouterr().out == (
        "pk            73\nreference     PO-0014\nsupplier      512 Contoso\n"
        "supplier ref  \nstatus        Placed\ncreated       \nissued        \n"
        "target        \ncomplete      \ncurrency      \ntotal         \n"
        "project       \ndescription   \n"
        "lines:\n"
        "pk  sku  part        qty  received  price    target  notes\n"
        "85  W-1  WIDGET-PIN  12   5         0.5 EUR\n"
        "attachments (1):\n"
        "  159  quote.pdf  as quoted\n"
        "extra lines:\n"
        "pk  reference  qty  price  currency\n"
        "89  Carriage   1    9      EUR\n")


def test_po_extra_lines(monkeypatch):
    argv = ["po", "add-extra", "1", "--reference", "Carriage", "--quantity", "1",
            "--price", "9"]
    new = {"order": 73, "reference": "Carriage", "quantity": 1.0, "price": 9.0}
    assert sent(*argv) == ("po.add-extra", "POST", "order/po-extra-line/", new)
    assert sent(*argv, "--currency", "EUR")[3] == {**new, "price_currency": "EUR"}
    c = applied(monkeypatch, *argv, data={"order/po/73/": PO}, answer={"pk": 89},
                after={"order/po/73/": {**PO, "total_price": "9.00"}})
    assert c.sent == [("POST", "order/po-extra-line/", new, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(PO, {**PO, "total_price": "9.00"})]

    data = {"order/po-extra-line/": [EXTRA], "order/po-extra-line/89/": EXTRA}
    argv = ["po", "set-extra", "1", "--line", "89", "--price", "10", "--quantity", "1"]
    change = {"order": 73, "price": 10.0}
    assert sent(*argv, data=data) == (
        "po.set-extra", "PATCH", "order/po-extra-line/89/", change)
    c = applied(monkeypatch, *argv, data=data, answer={**EXTRA, "price": 10.0},
                after={"order/po-extra-line/89/": {**EXTRA, "price": 10.0}})
    assert c.sent == [("PATCH", "order/po-extra-line/89/", change, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(EXTRA, {**EXTRA, "price": 10.0})]
    assert refusal("po", "set-extra", "1", "--line", "88", "--price", "10",
                   data=data) == "PO-0014 has no extra line with pk 88"


def test_po_address_is_one_of_the_suppliers():
    data = {"company/address/216/": {"pk": 216, "company": 512},
            "company/address/217/": {"pk": 217, "company": 531}}
    assert sent("po", "set", "1", "--address", "216", data=data) == (
        "po.set", "PATCH", "order/po/73/", {"address": 216})
    assert refusal("po", "set", "1", "--address", "217", data=data) == (
        "address 217 is not an address of this order's supplier")
    assert refusal("po", "set", "1", "--address", "218", data=data) == (
        "no company address with pk 218")


def test_po_complete_needs_every_line_received(monkeypatch, capsys):
    line = {"pk": 85, "order": 73, "sku": "W-1", "quantity": 12.0, "received": 12.0}
    data = {"order/po-line/": [line], "order/po/73/": PO}
    assert sent("po", "complete", "1", data=data) == (
        "po.complete", "POST", "order/po/73/complete/", {"accept_incomplete": False})
    done = {**PO, "status": 30, "status_text": "Complete"}
    c = applied(monkeypatch, "po", "complete", "1", data=data, answer={},
                after={"order/po/73/": done})
    assert c.sent == [("POST", "order/po/73/complete/", {"accept_incomplete": False}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(PO, done)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 73"
    data["order/po-line/"] = [{**line, "received": 5.0}]
    assert refusal("po", "complete", "1", data=data) == (
        "PO-0014 is short: line 85 W-1 5 of 12 received. Receive what is missing "
        "(`po receive`); if the rest will not come, give --accept-short to close the order "
        "without it")


OPEN_LINE = build_line(bom_item=455, consumed=0.0, part=401)
OK_STOCK = {"pk": 605, "part": 401, "quantity": 8.0, "allocated": 0.0, "status": 10,
            "status_text": "OK"}
DAMAGED = {**OK_STOCK, "pk": 606, "status": 55, "status_text": "Damaged"}


def auto(lines, stock, subs=()):
    return {"build/line/": lines, "bom/455/": {"allow_variants": False},
            "bom/substitute/": list(subs),
            "stock/": lambda part, **_: stock.get(part, [])}


def test_auto_allocation_is_refused_while_it_could_take_stock_that_is_not_ok():
    data = auto([OPEN_LINE], {401: [OK_STOCK, DAMAGED]})
    assert refusal("build", "auto-allocate", "1", data=data) == (
        "auto-allocation could take stock that is not OK: pk 606 (Damaged). Allocate "
        "those lines with `build allocate` first, give --location where there is none, or leave "
        "out the place it is in with --exclude-location")


@pytest.mark.parametrize("data, events", [
    (auto([OPEN_LINE], {401: [OK_STOCK, {**DAMAGED, "allocated": 8.0}]}),
     ["build.auto-allocate"]),
    (auto([{**OPEN_LINE, "allocated": 8.0}], {401: [DAMAGED]}), []),
    (auto([{**OPEN_LINE, "trackable": True}], {401: [DAMAGED]}), []),
    (auto([OPEN_LINE], {401: [OK_STOCK], 431: [DAMAGED]}, subs=[{"part": 431}]),
     ["build.auto-allocate"]),
], ids=["nothing free", "line met", "trackable line", "substitute not asked for"])
def test_auto_allocation_ignores_stock_the_server_would_not_take(data, events):
    """It is not refused over such stock. Where that leaves nothing to
    allocate it is not sent either, and says no change."""
    c = FakeClient(Recorder(), **data)
    run(c, "build", "auto-allocate", "1")
    assert [event for event, _ in c.policy.seen] == events


def test_auto_allocation_looks_at_substitutes_when_asked():
    data = auto([OPEN_LINE], {431: [DAMAGED]}, subs=[{"part": 431}])
    assert refusal("build", "auto-allocate", "1", "--substitutes", data=data).startswith(
        "auto-allocation could take stock that is not OK: pk 606 (Damaged).")


def test_allocating_a_variant_walks_up_from_its_part(records):
    line = {"pk": 86, "build": 73, "part": 401, "bom_item": 456, "quantity": 2.0,
            "allocated": 0.0, "consumed": 0.0, "allow_variants": True, "trackable": False}
    # the part detail on a stock item does not say what it is a variant of
    records("stock", {"pk": 607, "part": 425, "quantity": 5.0, "allocated": 0,
                      "in_stock": True, "status": 10,
                      "part_detail": {"name": "WIDGET-B"}})
    data = {"build/line/": [line], "bom/456/": {"pk": 456, "quantity": 2.0},
            "part/425/": {"pk": 425, "variant_of": 424},
            "part/424/": {"pk": 424, "variant_of": 401}}
    assert sent("build", "allocate", "1", "--line", "86", "--stock", "pk:607",
                data=data)[3] == {
        "items": [{"build_line": 86, "stock_item": 607, "quantity": 2.0}]}
