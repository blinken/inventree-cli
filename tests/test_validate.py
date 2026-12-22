"""Offline tests for the validation rules."""

import datetime as dt

import pytest

from inventree_cli import CliError
from inventree_cli import validate as v

TODAY = dt.date(2026, 11, 7)  # ISO week 2026W45


def err(fn, *args, **kw):
    with pytest.raises(CliError) as e:
        fn(*args, **kw)
    return str(e.value)


# -- serials and batch codes ----------------------------------------------

RANGES = "serials must be an explicit comma-separated list; ranges are not accepted"


def test_parse_serials_refuses_ranges_and_dupes():
    assert err(v.parse_serials, "1001-1003") == RANGES
    assert err(v.parse_serials, "7+3") == RANGES
    assert err(v.parse_serials, "7+") == RANGES
    assert err(v.parse_serials, "~") == RANGES
    assert err(v.parse_serials, "1001,1001") == \
        "duplicate serials in list: 1001"
    assert err(v.parse_serials, "SN 1") == \
        "serial 'SN 1' contains a space; the server would read it as more than one"
    assert err(v.parse_serials, " , ") == "no serials given"
    assert v.parse_serials("1001, 1002") == ["1001", "1002"]


def test_parse_serials_takes_a_hyphen_that_is_not_a_range():
    assert v.parse_serials("SN-001,SN-002") == ["SN-001", "SN-002"]


def test_batch_text():
    assert v.batch_text(" LOT-1001 ", None) == "LOT-1001"
    assert v.batch_text(None, "  LOT  0002 ") == "LOT 0002"
    assert v.batch_text(None, None) == ""
    assert err(v.batch_text, "LOT-1001", "LOT 0002") == "give --batch or --lot, not both"
    assert err(v.batch_text, "x" * 101, None) == "batch code is longer than 100 characters"


def test_serials_free():
    taken = {"1001": [{"pk": 655, "part": 240,
                           "part_detail": {"name": "ASSY-0001"}}]}
    assert err(v.check_serials_free, ["1001", "1002"], taken) == \
        "serial already in use: 1001 (stock pk 655, part ASSY-0001)"
    v.check_serials_free(["1002"], taken)


def test_part_for_stock():
    base = {"full_name": "X", "active": True, "trackable": False}
    assert err(v.check_part_for_stock, base, True) == \
        "part X is not trackable; serialised stock needs a trackable part"
    assert err(v.check_part_for_stock, {**base, "active": False}, False) == \
        "part X is inactive"
    v.check_part_for_stock(base, False)


def test_quantity():
    assert err(v.check_quantity, 3, ["a", "b"]) == \
        "quantity 3 does not match 2 serials"
    assert err(v.check_quantity, 0, None) == "quantity must be positive"


def test_status_code():
    assert v.stock_status_code("Quarantined") == 75
    assert err(v.stock_status_code, "bogus").startswith("unknown stock status 'bogus'")


# -- test results ---------------------------------------------------------

TPL = {"pk": 22, "part": 240, "test_name": "02 Flow rate", "enabled": True,
       "requires_value": True, "requires_attachment": False, "choices": "pass,fail"}
ITEM = {"pk": 655, "part": 240}


def test_test_add_rules():
    assert err(v.check_test_add, TPL, {"pk": 1, "part": 9}, "pass", None, [], False) == \
        "template '02 Flow rate' belongs to part 240, stock item is part 9"
    assert err(v.check_test_add, TPL, ITEM, None, None, [], False) == \
        "template '02 Flow rate' requires --value"
    assert err(v.check_test_add, TPL, ITEM, "maybe", None, [], False) == \
        "value 'maybe' is not one of pass, fail"
    assert err(v.check_test_add, {**TPL, "requires_attachment": True}, ITEM,
               "pass", None, [], False) == "template '02 Flow rate' requires --attach"
    prior = [{"pk": 93, "template": 22}]
    assert err(v.check_test_add, TPL, ITEM, "pass", None, prior, False) == \
        "template '02 Flow rate' already has 1 result(s) on this item (pk 93); use --again to add another"
    v.check_test_add(TPL, ITEM, "pass", None, prior, True)


# -- attachments ----------------------------------------------------------

def test_attachment():
    assert v.check_attachment(True, 10, "a.pdf", ["b.pdf"]) is True
    assert v.check_attachment(True, 10, "a.pdf", ["a.pdf"]) is False
    assert err(v.check_attachment, False, 0, "a.pdf", []) == "attachment file does not exist"
    assert err(v.check_attachment, True, 0, "a.pdf", []) == "attachment file is empty"
    assert err(v.check_attachment, True, 60_000_000, "a.pdf", []) == \
        "attachment is 60.0 MB; limit is 50 MB"


# -- companies -------------------------------------------------------------

def test_company_create():
    existing = [{"pk": 86, "name": "Fabrikam Electronics"}]
    assert v.check_company_create("  Tailspin  Ltd ", existing) == "Tailspin Ltd"
    assert err(v.check_company_create, "fabrikam electronics", existing) == \
        "company 'Fabrikam Electronics' already exists (pk 86)"
    assert err(v.check_company_create, "   ", existing) == "company name is required"


def test_address_add():
    co = {"pk": 122, "name": "Northwind Ltd"}
    held = [{"pk": 6, "title": "Head Office", "line1": "Unit 7",
             "postal_code": "AB1 2CD", "primary": True}]
    assert v.check_address_add(co, [], "  Head  Office ", "Unit 7", "AB1 2CD",
                               "Anytown", True) == "Head Office"
    assert err(v.check_address_add, co, [], "Head Office", "Unit 7", " ",
               "Anytown", True) == "address postcode is required"
    assert err(v.check_address_add, co, held, "head office", "Unit 9", "AB1 2CD",
               "Anytown", False) == \
        ("'Northwind Ltd' already has an address titled "
         "'Head Office' (pk 6)")
    assert err(v.check_address_add, co, held, "Works", "unit 7", "AB12CD",
               "Anytown", False) == \
        "'Northwind Ltd' already has this address (pk 6)"
    assert err(v.check_address_add, co, held, "Works", "Unit 9", "AB1 2CD",
               "Anytown", True) == \
        ("'Northwind Ltd' already has a primary address "
         "(pk 6); change it in the web UI")


# -- purchase orders -------------------------------------------------------

SUP = {"name": "Contoso", "is_supplier": True, "active": True}


def test_po_create():
    assert v.check_po_create(SUP, "2026-12-01", TODAY) == dt.date(2026, 12, 1)
    assert v.check_po_create(SUP, None, TODAY) is None
    assert err(v.check_po_create, SUP, "2026-11-06", TODAY) == \
        "target date 2026-11-06 is in the past"
    assert err(v.check_po_create, {**SUP, "is_supplier": False}, "2026-12-01", TODAY) == \
        "company 'Contoso' is not flagged as a supplier"
    assert err(v.check_po_create, {**SUP, "active": False}, "2026-12-01", TODAY) == \
        "supplier 'Contoso' is inactive"


def test_po_add_line():
    po = {"reference": "PO-0049", "status": 20, "supplier": 86}
    v.check_po_add_line(po, {"SKU": "x", "supplier": 86, "active": True}, 1)
    assert err(v.check_po_add_line, po, {"SKU": "x", "supplier": 31}, 1) == \
        "supplier part 'x' belongs to company 31, PO supplier is 86"
    assert err(v.check_po_add_line, {**po, "status": 30}, None, 1) == \
        "PO PO-0049 is Complete; lines can only be added while Pending, Placed or On Hold"
    assert err(v.check_po_add_line, po, None, 0) == "quantity must be positive"


def test_po_set():
    po = {"pk": 50, "reference": "PO-0050", "status": 20, "description": "",
          "supplier_reference": "W1", "order_currency": None}
    assert v.check_po_set(po, "Fifty boards", "W1", "USD") == \
        {"description": "Fifty boards", "order_currency": "USD"}
    assert v.check_po_set(po, None, " W1 ", None) is None
    assert err(v.check_po_set, po, None, None, None) == "nothing to set"
    assert err(v.check_po_set, po, " ", None, None) == \
        "description is empty; a field is replaced, never cleared, by this tool"
    assert err(v.check_po_set, po, "x" * 251, None, None) == \
        "description is 251 characters; InvenTree allows 250"
    assert v.check_po_set({**po, "status": 30}, "x", None, None) == {"description": "x"}
    assert err(v.check_po_set, {**po, "status": 30}, "x", "W2", None) == \
        "PO PO-0050 is Complete; it can only be edited while Pending, Placed or On Hold"
    assert err(v.check_po_set, {**po, "status": 40}, "x", None, None) == \
        "PO PO-0050 is Cancelled; it can only be edited while Pending, Placed or On Hold"


def test_po_responsible():
    owners = [{"pk": 2, "owner_model": "user", "name": "Jane Doe"},
              {"pk": 3, "owner_model": "group", "name": "Purchasing"}]
    assert v.pick_group_owner(owners, " purchasing ") == owners[1]
    assert err(v.pick_group_owner, owners, "Jane Doe") == \
        "owner group 'Jane Doe' not found; groups: 'Purchasing'"
    po = {"pk": 56, "reference": "PO-0056", "status": 20, "responsible": 2}
    assert v.check_po_set(po, None, None, None, 3) == {"responsible": 3}
    assert v.check_po_set({**po, "responsible": 3}, None, None, None, 3) is None
    assert err(v.check_po_set, {**po, "status": 30}, "x", None, None, 3) == \
        "PO PO-0056 is Complete; it can only be edited while Pending, Placed or On Hold"


def test_po_address():
    po = {"pk": 59, "reference": "PO-0059", "status": 10, "supplier": 122,
          "address": None}
    addr = {"pk": 11, "company": 122}
    assert v.check_po_set(po, None, None, None, None, addr) == {"address": 11}
    assert v.check_po_set({**po, "address": 11}, None, None, None, None, addr) is None
    assert err(v.check_po_set, po, None, None, None, None, {"pk": 6, "company": 93}) == \
        "address 6 is not an address of this order's supplier"


def test_po_set_line():
    po = {"pk": 50, "reference": "PO-0050", "status": 20}
    line = {"pk": 64, "order": 50, "purchase_price": None,
            "purchase_price_currency": "GBP", "notes": ""}
    assert v.check_po_set_line(po, line, 12.5, "USD", "Tag v1.3") == \
        {"purchase_price": 12.5, "purchase_price_currency": "USD", "notes": "Tag v1.3"}
    assert v.check_po_set_line(po, {**line, "purchase_price": "12.500000"},
                               12.5, "GBP", None) is None
    assert err(v.check_po_set_line, po, line, -1, None, None) == \
        "purchase_price must not be negative"
    assert err(v.check_po_set_line, po, {**line, "order": 49}, 1, None, None) == \
        "line 64 is not on PO PO-0050"


def test_po_issue():
    po = {"reference": "PO-0050", "status": 10, "target_date": "2026-12-01"}
    v.check_po_issue(po, [{"pk": 1}], [])
    v.check_po_issue({**po, "target_date": None}, [{"pk": 1}], [])
    assert err(v.check_po_issue, po, [], []) == "PO PO-0050 has no lines"
    assert err(v.check_po_issue, {**po, "status": 20}, [{"pk": 1}], []) == \
        "PO PO-0050 is Placed; only a Pending or On Hold order can be issued"


def test_po_complete():
    po = {"reference": "PO-0049", "status": 20}
    lines = [{"pk": 63, "sku": "board-rev-c", "quantity": 3.0, "received": 0.0}]
    assert err(v.check_po_complete, po, lines) == (
        "PO has unreceived lines; receive them, or complete in the web UI if the "
        "shortfall is intended:\n  line 63 board-rev-c: 0 of 3 received")
    v.check_po_complete(po, [{**lines[0], "received": 3.0}])
    assert err(v.check_po_complete, {**po, "status": 10}, []) == \
        "PO PO-0049 is Pending; only a Placed order can be completed"


def test_po_receive():
    po = {"pk": 51, "reference": "PO-0051", "status": 20}
    line = {"pk": 65, "order": 51, "sku": "SKU-20415", "quantity": 10.0, "received": 4.0}
    part = {"pk": 316, "name": "CONN-N", "active": True, "trackable": False}
    args = (po, line, part)
    v.check_po_receive(*args, 6)
    assert err(v.check_po_receive, *args, 7) == \
        "line 65 SKU-20415: 4 of 10 received; 7 more would over-receive"
    assert err(v.check_po_receive, *args, 0) == "quantity must be positive"
    assert err(v.check_po_receive, {**po, "status": 30}, line, part, 1) == \
        "PO PO-0051 is Complete; stock is received only against a Placed order"
    assert err(v.check_po_receive, po, {**line, "order": 50}, part, 1) == \
        "line 65 is not on PO PO-0051"
    tracked = {**part, "trackable": True}
    two = ["1001", "1002"]
    v.check_po_receive(po, line, tracked, 2, two)
    assert err(v.check_po_receive, po, line, tracked, 2) == \
        "part CONN-N is trackable; give --serials, one per unit"
    assert err(v.check_po_receive, po, line, tracked, 3, two) == \
        "quantity 3 does not match 2 serials"
    assert err(v.check_po_receive, *args, 2, two) == \
        "part CONN-N is not trackable; serialised stock needs a trackable part"
    assert err(v.check_po_receive, po, line, {**part, "active": False}, 1) == \
        "part CONN-N is inactive"


def test_a_site_can_add_a_stock_status(monkeypatch):
    monkeypatch.setattr(v.common, "STOCK_STATUS", dict(v.STOCK_STATUS))
    monkeypatch.setattr(v.common, "STOCK_STATUS_TEXT", dict(v.STOCK_STATUS_TEXT))
    assert err(v.stock_status_code, "inspect") == (
        "unknown stock status 'inspect'; one of ok, attention, damaged, "
        "destroyed, rejected, lost, quarantined, returned")
    v.add_stock_status({"Inspect": 21})
    assert v.stock_status_code(" Inspect ") == 21
    assert v.common.STOCK_STATUS_TEXT[21] == "inspect"


# -- write log -------------------------------------------------------------

def test_append_log_keeps_before_and_after(tmp_path):
    import json
    from inventree_cli.api import append_log
    log = tmp_path / "state" / "w.log"  # the folder is made on first use
    append_log(log, {"method": "PATCH", "url": "company/19/",
                     "payload": {"description": "new"},
                     "before": {"pk": 19, "description": "old"},
                     "after": {"pk": 19, "description": "new"}})
    append_log(log, {"method": "POST", "url": "stock/", "payload": {"part": 240},
                     "before": None, "after": [{"pk": 900}]})
    lines = [json.loads(l) for l in log.read_text().splitlines()]
    assert lines[0]["before"] == {"pk": 19, "description": "old"}
    assert lines[0]["after"] == {"pk": 19, "description": "new"}
    assert lines[1]["before"] is None and lines[1]["after"] == [{"pk": 900}]
    assert oct(log.stat().st_mode & 0o777) == "0o600"


# -- test templates --------------------------------------------------------

PART = {"pk": 248, "name": "PROBE", "testable": True}
EXISTING = [{"pk": 12, "test_name": "Leak Test - Pressure results", "key": "leaktestpressureresults",
             "description": "Check pressure.", "enabled": True, "required": True,
             "requires_value": False, "requires_attachment": False,
             "choices": "pass,fail", "results": 4}]


def test_template_key():
    assert v.template_key("Leak Test - Pressure results") == "leaktestpressureresults"
    assert v.template_key("02 Flow rate at -12 C") == "02flowrateat12c"


def test_template_add():
    assert v.check_template_add(PART, " 04 Current draw ", "DRW-2 §5", {"requires_value": True},
                                "pass,fail", EXISTING) == {
        "part": 248, "test_name": "04 Current draw", "description": "DRW-2 §5",
        "enabled": True, "required": True, "requires_value": True,
        "requires_attachment": False, "choices": "pass,fail"}
    assert err(v.check_template_add, PART, "leak test - pressure RESULTS", "", {}, None, EXISTING) == \
        "part already has template 'Leak Test - Pressure results' (pk 12, key leaktestpressureresults)"
    assert err(v.check_template_add, PART, "Leak-Test Pressure results", "", {}, None, EXISTING) == \
        "part already has template 'Leak Test - Pressure results' (pk 12, key leaktestpressureresults)"
    assert err(v.check_template_add, {**PART, "testable": False}, "x", "", {}, None, []) == \
        "part PROBE is not flagged testable"
    assert err(v.check_template_add, PART, "x", "", {}, "pass,,fail", []) == \
        "choices must be a comma-separated list without empty entries"
    assert err(v.check_template_add, PART, "x", "", {}, "pass,pass", []) == \
        "choices contains duplicates"


def test_template_set():
    assert v.check_template_set(EXISTING[0], "to DRW-2 §4", {"requires_attachment": True,
                                "required": True}, None) == {
        "description": "to DRW-2 §4", "requires_attachment": True}
    assert v.check_template_set(EXISTING[0], "Check pressure.", {}, "pass, fail") == {}
    assert v.check_template_set(EXISTING[0], None, {}, "") == {"choices": ""}
    assert err(v.check_template_set, EXISTING[0], None, {}, None) == \
        "nothing to change; give --description, a flag or --choices"


# -- build allocation --------------------------------------------------------

BUILD = {"pk": 46, "reference": "BO-0046", "status": 20}
LINE = {"pk": 246, "build": 46, "part": 178, "quantity": 78.0, "allocated": 0.0,
        "consumed": 0.0, "trackable": False, "consumable": False,
        "allow_variants": False, "part_detail": {"name": "FUSE-1A"}}
FUSES = {"pk": 877, "part": 178, "quantity": 160.0, "allocated": 0.0, "in_stock": True,
         "status": 10, "status_text": "OK", "part_detail": {"name": "FUSE-1A"}}
BOM = {"pk": 192, "quantity": 2.0}


def test_build_allocate_defaults_to_remaining():
    assert v.check_build_allocate(BUILD, LINE, FUSES, None, None, BOM) == 78.0
    assert v.check_build_allocate(BUILD, {**LINE, "allocated": 70.0}, FUSES, None, None, BOM) == 8.0
    assert v.check_build_allocate(BUILD, LINE, {**FUSES, "quantity": 50.0}, None, None, BOM) == 50.0


def test_build_allocate_refusals():
    assert err(v.check_build_allocate, {**BUILD, "status": 40}, LINE, FUSES, None, None, BOM) == \
        "build BO-0046 is Complete; allocation needs Pending or Production"
    assert err(v.check_build_allocate, BUILD, {**LINE, "build": 45}, FUSES, None, None, BOM) == \
        "build line 246 is not on build BO-0046"
    assert err(v.check_build_allocate, BUILD, LINE, {**FUSES, "part": 161,
               "part_detail": {"name": "CELL-AA"}}, None, None, BOM) == \
        "stock item 877 is part CELL-AA, line 246 needs FUSE-1A"
    assert err(v.check_build_allocate, BUILD, LINE, {**FUSES, "in_stock": False}, None, None, BOM) == \
        "stock item 877 is not in stock"
    assert err(v.check_build_allocate, BUILD, LINE, {**FUSES, "status": 75,
               "status_text": "Quarantined"}, None, None, BOM) == \
        "stock item 877 is Quarantined; only OK stock can be allocated"
    assert err(v.check_build_allocate, BUILD, LINE, FUSES, 100.0, None, BOM) == \
        "line 246 FUSE-1A needs 78 more (0 of 78 allocated); cannot allocate 100"
    assert err(v.check_build_allocate, BUILD, LINE, {**FUSES, "allocated": 150.0}, 20.0, None, BOM) == \
        "stock item 877 has 10 free (160 less 150 allocated); cannot allocate 20"
    assert err(v.check_build_allocate, BUILD, {**LINE, "allocated": 78.0}, FUSES, None, None, BOM) == \
        "line 246 FUSE-1A is fully allocated (78 of 78)"
    assert err(v.check_build_allocate, BUILD, {**LINE, "consumable": True}, FUSES, None, None, BOM) == \
        "line 246 is consumable; InvenTree does not track allocations for it"
    assert err(v.check_build_allocate, BUILD, LINE, FUSES, None, {"pk": 905, "build": 46,
               "is_building": True, "quantity": 1}, BOM) == \
        "line 246 FUSE-1A is not trackable; allocate without --output"


def test_build_allocate_trackable():
    line = {**LINE, "trackable": True}
    out = {"pk": 905, "serial": "1101", "build": 46, "is_building": True, "quantity": 1.0}
    assert err(v.check_build_allocate, BUILD, line, FUSES, None, None, BOM) == \
        "line 246 FUSE-1A is trackable; give --output (the build output the item goes into)"
    assert v.check_build_allocate(BUILD, line, FUSES, None, out, BOM) == 2.0
    assert err(v.check_build_allocate, BUILD, line, FUSES, 3.0, out, BOM) == \
        "trackable line: quantity must be 2 for this output (BOM 2.0 per unit)"
    assert err(v.check_build_allocate, BUILD, line, FUSES, None, {**out, "build": 45}, BOM) == \
        "stock 1101 is not an incomplete output of build BO-0046"
    assert err(v.check_build_allocate, BUILD, line, FUSES, None, {**out, "is_building": False}, BOM) == \
        "stock 1101 is not an incomplete output of build BO-0046"


def test_template_description_limits():
    assert err(v.check_template_set, EXISTING[0], "x" * 101, {}, None) == \
        "description is 101 characters; the server limit is 100"
    assert err(v.check_template_set, EXISTING[0], "attach <serial>-1.jpg", {}, None) == \
        "description must not contain <…>; the server rejects it as an HTML tag"
    assert err(v.check_template_add, PART, "x", "y" * 101, {}, None, []) == \
        "description is 101 characters; the server limit is 100"


# -- batch code on an existing item ---------------------------------------

RECEIVED = {"pk": 879, "part": 300, "purchase_order": 48,
            "purchase_order_reference": "PO-0048", "batch": ""}


def test_batch_assign():
    assert v.check_batch_assign(RECEIVED, " LOT-1001 ") == "LOT-1001"
    assert v.check_batch_assign({**RECEIVED, "batch": "LOT-1001"}, "LOT-1001") is None
    assert err(v.check_batch_assign, {**RECEIVED, "batch": "LOT-0900"}, "LOT-1001") == \
        "stock pk 879 already carries batch 'LOT-0900'; an existing batch code is not overwritten"
    assert err(v.check_batch_assign, RECEIVED, "  ") == "batch code is empty"


# -- stock notes ------------------------------------------------------------

def test_notes_replace():
    assert v.check_notes("old", " new text ") == "new text"


def test_notes_unchanged():
    assert v.check_notes("same", "same ") is None


def test_notes_empty():
    assert err(v.check_notes, "old", "  ") == \
        "notes are empty; a note is replaced, never cleared, by this tool"


def test_stock_split():
    item = {"pk": 972, "quantity": 10.0, "in_stock": True, "serial": None, "location": 3}
    v.check_stock_split(item, 5)
    assert err(v.check_stock_split, item, 10) == \
        "stock pk 972 holds 10; a split moves less than the whole quantity"
    assert err(v.check_stock_split, item, 0) == "quantity must be positive"
    v.check_stock_split({**item, "in_stock": False, "status": 75}, 5)  # a held lot
    assert err(v.check_stock_split, {**item, "customer": 97}, 5) == \
        "stock pk 972 is not in stock"
    assert err(v.check_stock_split, {**item, "is_building": True}, 5) == \
        "stock pk 972 is not in stock"
    assert err(v.check_stock_split, {**item, "serial": "1101"}, 5) == \
        "stock pk 972 is serialised; a serialised item cannot be split"
    assert err(v.check_stock_split, {**item, "location": None}, 5) == \
        "stock pk 972 has no location"


def test_build_create():
    part = {"pk": 266, "name": "GX-100", "active": True, "assembly": True, "trackable": True}
    assert v.check_build_create(part, 39, "2026-12-01", " to tag v1.1 ", TODAY) == "to tag v1.1"
    assert v.check_build_create(part, 39, None, "to tag v1.1", TODAY) == "to tag v1.1"
    assert err(v.check_build_create, {**part, "assembly": False}, 39, None, "n", TODAY) == \
        "part GX-100 is not an assembly; a build order needs one"
    assert err(v.check_build_create, {**part, "active": False}, 39, None, "n", TODAY) == \
        "part GX-100 is inactive"
    assert err(v.check_build_create, part, 0, None, "n", TODAY) == "quantity must be positive"
    assert err(v.check_build_create, part, 1.5, None, "n", TODAY) == \
        "part GX-100 is trackable; quantity must be a whole number"
    assert err(v.check_build_create, part, 39, "2026-11-01", "n", TODAY) == \
        "target date 2026-11-01 is in the past"
    assert v.check_build_create(part, 39, None, "  ", TODAY) == ""
    assert v.check_build_create(part, 39, None, None, TODAY) == ""


def test_bom_add():
    asm = {"pk": 317, "name": "FILTER-1", "active": True, "assembly": True,
           "locked": False}
    sub = {"pk": 356, "name": "SPACER-4", "active": True, "component": True}
    assert v.check_bom_add(asm, sub, 20, " Inner  spacer ", []) == \
        {"part": 317, "sub_part": 356, "quantity": 20, "note": "Inner spacer"}
    assert v.check_bom_add(asm, sub, 20, "", []) == \
        {"part": 317, "sub_part": 356, "quantity": 20}
    assert err(v.check_bom_add, {**asm, "assembly": False}, sub, 20, "", []) == \
        "part FILTER-1 is not an assembly"
    assert err(v.check_bom_add, {**asm, "locked": True}, sub, 20, "", []) == \
        "part FILTER-1 is locked; its BOM cannot be changed"
    assert err(v.check_bom_add, asm, {**sub, "component": False}, 20, "", []) == \
        "part SPACER-4 is not flagged as a component"
    assert err(v.check_bom_add, asm, {**sub, "pk": 317}, 20, "", []) == \
        "an assembly cannot be on its own BOM"
    assert err(v.check_bom_add, asm, sub, 0, "", []) == "quantity must be positive"
    assert err(v.check_bom_add, asm, {**sub, "trackable": True}, 20, "", []) == (
        "SPACER-4: trackable, so the server would make FILTER-1 trackable too, and "
        "every assembly using it. Run `part set pk:317 --trackable --apply` first")
    assert err(v.check_bom_add, asm, sub, 20, "",
               [{"pk": 9, "sub_part": 356, "quantity": 20.0}]) == \
        "SPACER-4 is already on the BOM of FILTER-1 (line 9, quantity 20.0)"


def test_part_create():
    like = {"pk": 261, "name": "WIDGET-100", "active": True, "category": 48,
            "component": True, "purchaseable": True, "salable": True,
            "trackable": False, "testable": True, "assembly": False, "units": ""}
    assert v.check_part_create(" WIDGET-200 ", "Widget  for outdoor use", like, []) == {
        "name": "WIDGET-200", "description": "Widget for outdoor use",
        "category": 48, "component": True, "purchaseable": True, "salable": True,
        "trackable": False, "testable": True, "assembly": False, "units": ""}
    assert v.check_part_create("SPACER-4", "Spacer", {**like, "testable": False}, [],
                               testable=True)["testable"] is True
    assert v.check_part_create("SPACER-4", "Spacer", {**like, "testable": False},
                               [])["testable"] is False
    assert err(v.check_part_create, "WIDGET-100", "d", like, [{"pk": 261}]) == \
        "part 'WIDGET-100' already exists (pk 261)"
    assert err(v.check_part_create, " ", "d", like, []) == "part name is empty"
    assert err(v.check_part_create, "WIDGET-200", " ", like, []) == \
        "part description is empty"
    assert err(v.check_part_create, "WIDGET-200", "d", {**like, "active": False}, []) == \
        "pattern part WIDGET-100 is inactive"
    assert err(v.check_part_create, "WIDGET-200", "d", {**like, "category": None}, []) == \
        "pattern part WIDGET-100 has no category"


def test_supplier_part_add():
    co = {"pk": 80, "name": "Wingtip", "is_supplier": True, "is_manufacturer": True, "active": True}
    part = {"pk": 327, "name": "WIDGET-200", "active": True, "purchaseable": True}
    assert v.check_supplier_part_add(co, part, None, [], True) == "WIDGET-200"
    assert v.check_supplier_part_add(co, part, " FLT-1 ", []) == "FLT-1"
    assert err(v.check_supplier_part_add, {**co, "is_supplier": False}, part, None, []) == \
        "Wingtip is not flagged as a supplier"
    assert err(v.check_supplier_part_add, {**co, "is_manufacturer": False}, part, None, [], True) == \
        "Wingtip is not flagged as a manufacturer"
    assert err(v.check_supplier_part_add, co, {**part, "purchaseable": False}, None, []) == \
        "part WIDGET-200 is not purchaseable"
    assert err(v.check_supplier_part_add, co, part, None,
               [{"pk": 9, "part": 327, "SKU": "X"}]) == \
        "Wingtip already supplies WIDGET-200 (supplier part 9, 'X')"
    assert err(v.check_supplier_part_add, co, part, None,
               [{"pk": 9, "part": 261, "SKU": "widget-200"}]) == \
        "Wingtip already has a supplier part 'WIDGET-200' (pk 9, part 261)"


def test_location_create():
    like = {"pk": 40, "name": "Bay 4A", "pathstring": "Warehouse/Bay 4A",
            "parent": 1, "structural": False, "external": False, "location_type": None,
            "description": "Shelving"}
    sib = [like]
    assert v.check_location_create(" Bay 5A ", None, like, sib) == {
        "name": "Bay 5A", "description": "Shelving", "parent": 1,
        "structural": False, "external": False, "location_type": None}
    assert v.check_location_create("Bay 5A", "Top shelf", like, sib)["description"] == "Top shelf"
    assert err(v.check_location_create, "bay 4a", None, like, sib) == \
        "location Warehouse/Bay 4A already exists (pk 40)"
    assert err(v.check_location_create, " ", None, like, sib) == "location name is empty"
    assert err(v.check_location_create, "Bay 5/A", None, like, sib) == \
        "location name must not contain '/'; it separates the path"


def test_supplier_part_assign():
    item = {"pk": 1027, "part": 340, "supplier_part": None, "purchase_order": None}
    sp = {"pk": 284, "part": 340, "SKU": "SKU-2236"}
    assert v.check_supplier_part_assign(item, sp) == 284
    assert v.check_supplier_part_assign({**item, "supplier_part": 284}, sp) is None
    assert err(v.check_supplier_part_assign, {**item, "supplier_part": 287}, sp) == \
        "stock pk 1027 already links supplier part 287; an existing link is not overwritten"
    assert err(v.check_supplier_part_assign, item, {**sp, "part": 341}) == \
        "supplier part 'SKU-2236' is for part 341, not 340"
    assert err(v.check_supplier_part_assign, {**item, "purchase_order": 51}, sp) == \
        "stock pk 1027 was received on a purchase order; its supplier part comes from the order line"


def test_stock_move():
    item = {"pk": 791, "quantity": 50.0, "location": 120}
    assert v.check_stock_move(item, {"pk": 114}) is True
    assert v.check_stock_move(item, {"pk": 120}) is False
    assert err(v.check_stock_move, {**item, "sales_order": 12}, {"pk": 114}) == \
        "stock pk 791 is not in stock"
    assert err(v.check_stock_move, {**item, "quantity": 0}, {"pk": 114}) == \
        "stock pk 791 holds nothing to move"


def test_label_template_and_printer():
    tpls = [{"pk": 3, "name": "Stock 4x3", "enabled": True},
            {"pk": 4, "name": "Stock 4x3 held", "enabled": True},
            {"pk": 5, "name": "Old QR", "enabled": False}]
    assert v.pick_label_template(tpls, " stock 4X3 ") == tpls[0]
    assert v.pick_label_template(tpls, "4") == tpls[1]
    assert err(v.pick_label_template, tpls, "4x3") == \
        "label template '4x3' not found; enabled: 'Stock 4x3', 'Stock 4x3 held'"
    assert err(v.pick_label_template, tpls, "Old QR") == \
        "label template 'Old QR' not found; enabled: 'Stock 4x3', 'Stock 4x3 held'"
    assert err(v.pick_label_template, tpls, "Order form", "report") == \
        "report template 'Order form' not found; enabled: 'Stock 4x3', 'Stock 4x3 held'"
    assert v.check_printer(None, []) is None
    assert v.check_printer("LABEL-1", ["OFFICE-1", "LABEL-1"]) is None
    assert err(v.check_printer, "LABEL", ["OFFICE-1", "LABEL-1"]) == \
        "printer 'LABEL' is not a CUPS queue; available: OFFICE-1, LABEL-1"
    assert v.unique_pks([1030, 1031]) == [1030, 1031]
    assert err(v.unique_pks, [1030, 1031, 1030]) == "stock pk 1030 given more than once"


def test_pack_quantity():
    assert v.check_pack_quantity(" 100 ") == "100"
    assert v.check_pack_quantity("1m") == "1 m"
    assert v.check_pack_quantity("2.5  m") == "2.5 m"
    for bad in ("", "0", "m", "-1 m", "1 m per reel"):
        assert err(v.check_pack_quantity, bad) == (
            f"pack quantity {bad!r} is not a positive number with an optional unit, "
            "e.g. '100' or '1 m'")


# -- part flags, sales orders, build life cycle ---------------------------

def test_set_testable():
    assert v.check_set_testable({"name": "P", "active": True, "testable": False}) is True
    assert v.check_set_testable({"name": "P", "active": True, "testable": True}) is False
    assert err(v.check_set_testable, {"name": "P", "active": False}) == \
        "part P is inactive"


SO = {"reference": "SO-0043", "status": 10, "description": "", "target_date": None,
      "customer_reference": ""}


def test_so_set():
    assert v.check_so_set(SO, " GX order ", "2026-12-08", None, TODAY) == \
        {"description": "GX order", "target_date": "2026-12-08"}
    assert v.check_so_set({**SO, "description": "GX order"}, "GX order", None,
                          None, TODAY) is None


def test_so_set_refusals():
    assert err(v.check_so_set, {**SO, "status": 20}, "x", None, None, TODAY) == \
        "SO SO-0043 is Shipped; it can only be edited while Pending, In Progress or On Hold"
    assert err(v.check_so_set, SO, None, "2026-11-06", None, TODAY) == \
        "target date 2026-11-06 is in the past"
    assert err(v.check_so_set, SO, " ", None, None, TODAY) == \
        "description is empty; a field is replaced, never cleared, by this tool"
    assert err(v.check_so_set, SO, None, None, None, TODAY) == "nothing to set"


BO51 = {"pk": 51, "reference": "BO-0051", "status": 10, "quantity": 3,
         "completed": 0, "notes": "Built to tag x"}


def test_build_issue():
    v.check_build_issue(BO51)
    assert err(v.check_build_issue, {**BO51, "status": 20}) == \
        "build BO-0051 is Production; only a Pending or On Hold build can be issued"
    v.check_build_issue({**BO51, "notes": " "})


def test_build_add_outputs():
    b = {**BO51, "status": 20}
    part = {"name": "GX-200", "trackable": True}
    assert v.check_build_add_outputs(b, part, ["1202", "1203"],
                                     [{"serial": "1201"}]) == 2
    assert err(v.check_build_add_outputs, BO51, part, ["1202"], []) == \
        "build BO-0051 is Pending; outputs are created on an issued (Production) build"
    assert err(v.check_build_add_outputs, b, part, ["1201"],
               [{"serial": "1201"}]) == "already an output of BO-0051: 1201"
    assert err(v.check_build_add_outputs, b, part, ["1202", "1203", "1204"],
               [{"serial": "1201"}]) == \
        "3 serials given; BO-0051 has room for 2 more output(s)"
    assert err(v.check_build_add_outputs, b, {"name": "X", "trackable": False},
               ["1202"], []) == \
        "part X is not trackable; this verb creates serialised outputs only"


TPLS = [{"pk": 1, "test_name": "B1 Visual", "enabled": True, "required": True},
        {"pk": 2, "test_name": "B2 VIN", "enabled": True, "required": True},
        {"pk": 3, "test_name": "Optional", "enabled": True, "required": False}]
OUT = {"pk": 900, "serial": "1202", "build": 51, "is_building": True}


def test_build_complete_outputs():
    b = {**BO51, "status": 20}
    ok = {900: [{"pk": 1, "template": 1, "result": True, "date": "2026-12-04"},
                {"pk": 2, "template": 2, "result": True, "date": "2026-12-04"}]}
    v.check_build_complete_outputs(b, [OUT], TPLS, ok)
    missing = {900: [{"pk": 1, "template": 1, "result": True, "date": "2026-12-04"}]}
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS, missing) == \
        "outputs not tested: 1202: no pass for B2 VIN"
    retest = {900: ok[900] + [{"pk": 9, "template": 1, "result": False,
                               "date": "2026-12-05"}]}
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS, retest) == \
        "outputs not tested: 1202: no pass for B1 Visual"
    assert err(v.check_build_complete_outputs, b, [{**OUT, "is_building": False}],
               TPLS, ok) == "stock 1202 is not an incomplete output of build BO-0051"
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS[2:], ok) == \
        "the part has no required test templates; outputs are completed on recorded test results"


def test_build_finish():
    b = {**BO51, "status": 20, "completed": 3}
    lines = [{"pk": 289, "part_detail": {"name": "Fuse"}, "quantity": 15,
              "allocated": 15, "consumed": 0}]
    v.check_build_finish(b, lines, [])
    assert err(v.check_build_finish, b, lines, [OUT]) == \
        "1 output(s) still in production: 1202"
    assert err(v.check_build_finish, {**b, "completed": 2}, lines, []) == \
        "2 of 3 completed; finishing short is a web-UI decision"
    short = [{**lines[0], "allocated": 10}]
    assert err(v.check_build_finish, b, short, []) == \
        "lines not fully allocated: line 289 Fuse 10/15"


# -- certificate inputs ----------------------------------------------------

def test_part_ipn():
    part = {"pk": 268, "name": "GX-200", "IPN": ""}
    assert v.check_part_ipn(part, " GX-200 ", [part]) == "GX-200"
    assert v.check_part_ipn({**part, "IPN": "GX-200"}, "GX-200", []) is None
    assert err(v.check_part_ipn, {**part, "IPN": "X1"}, "GX-200", []) == \
        "part GX-200 already has IPN 'X1'; an IPN is not overwritten by this tool"
    assert err(v.check_part_ipn, part, "gx-100", [{"pk": 266, "name": "GX-100",
                                                   "IPN": "GX-100"}]) == \
        "IPN 'gx-100' is already used by part 266 GX-100"


TEMPLATES = [{"pk": 7, "name": "Drawing"}, {"pk": 8, "name": "Finish"}]


def test_param_set():
    assert v.check_param_set("Drawing", "DRW-1 rev 1.6", TEMPLATES, [])[0] == "POST"
    have = [{"pk": 166, "template": 7, "data": "DRW-1 rev 1.6"}]
    assert v.check_param_set("Drawing", "DRW-1 rev 1.6", TEMPLATES, have)[0] == ""
    assert v.check_param_set("Drawing", "DRW-1 rev 1.7", TEMPLATES, have)[0] == "PATCH"
    assert err(v.check_param_set, "Colour", "red", TEMPLATES, []) == \
        "parameter template 'Colour' found 0 times"
    assert err(v.check_param_set, "Drawing", " ", TEMPLATES, []) == \
        "value is empty; a parameter is replaced, never cleared, by this tool"


def test_shipment_notes():
    so = {"pk": 18, "reference": "SO-0043", "status": 15}
    sh = {"pk": 25, "reference": "1", "order": 18, "notes": None, "shipment_date": None}
    assert v.check_shipment_notes(so, sh, " Supply rating 12 V. ") == "Supply rating 12 V."
    assert err(v.check_shipment_notes, {**so, "status": 30}, sh, "x") == \
        "SO-0043 is Complete; its shipment notes are fixed"
    assert err(v.check_shipment_notes, so, {**sh, "order": 17}, "x") == \
        "shipment 1 is not on SO-0043"


# -- reference resolution ----------------------------------------------------

CONTOSO_SP = {"pk": 314, "SKU": "1234567", "name": "CAP-2226"}
OTHER = {"pk": 1234567, "name": "something else"}


def test_resolve_bare_natural_key_wins():
    assert v.resolve_bare([CONTOSO_SP], None, "supplier part", "1234567", "SKU") \
        == CONTOSO_SP


def test_resolve_bare_same_record_by_key_and_pk():
    assert v.resolve_bare([CONTOSO_SP], CONTOSO_SP, "supplier part", "314",
                          "SKU") == CONTOSO_SP


def test_resolve_bare_pk_fallback():
    assert v.resolve_bare([], OTHER, "part", "1234567", "IPN or name") == OTHER


def test_resolve_bare_key_and_different_pk_is_ambiguous():
    assert err(v.resolve_bare, [CONTOSO_SP], OTHER, "supplier part", "1234567",
               "SKU") == ("supplier part '1234567' is ambiguous: SKU matches pk 314 "
                          "(CAP-2226), and pk 1234567 is something else. Use pk:<n> "
                          "or a SKU prefix")


def test_resolve_bare_not_found_names_what_was_tried():
    assert err(v.resolve_bare, [], None, "supplier part", "1234567", "SKU") == \
        "supplier part '1234567' not found (tried as SKU or pk)"
    assert err(v.resolve_bare, [], None, "location", "Shelf 9", "name or path") == \
        "location 'Shelf 9' not found (tried as name or path)"


def test_resolve_bare_several_natural_matches():
    a, b = {"pk": 1, "name": "X"}, {"pk": 2, "name": "X"}
    assert err(v.resolve_bare, [a, b], None, "part", "X", "IPN or name") == \
        "part 'X' is ambiguous (2 matches): pk 1: X; pk 2: X. Use pk:<n>"


# -- sales order create, lines, allocation --------------------------------

def test_so_create():
    cust = {"name": "Acme Ltd", "is_customer": True, "active": True}
    v.check_so_create(cust, "2026-11-09", TODAY)
    assert err(v.check_so_create, {**cust, "is_customer": False}, "2026-11-09", TODAY) == \
        "company Acme Ltd is not flagged as a customer"
    v.check_so_create(cust, None, TODAY)
    assert err(v.check_so_create, cust, "2026-11-06", TODAY) == "target date 2026-11-06 is in the past"


def test_so_add_line():
    so = {"reference": "SO-0044", "status": 10}
    part = {"name": "ACME-300", "active": True, "salable": True, "trackable": True}
    v.check_so_add_line(so, part, 3)
    assert err(v.check_so_add_line, so, part, 2.5) == \
        "part ACME-300 is trackable; quantity must be a whole number"
    assert err(v.check_so_add_line, so, {**part, "salable": False}, 3) == \
        "part ACME-300 is not salable"
    assert err(v.check_so_add_line, {**so, "status": 30}, part, 3) == \
        "SO SO-0044 is Complete; lines are added while Pending, In Progress or On Hold"


def test_so_issue():
    v.check_so_issue({"reference": "SO-0044", "status": 10}, [{"pk": 1}])
    assert err(v.check_so_issue, {"reference": "SO-0044", "status": 10}, []) == \
        "SO SO-0044 has no lines"


def test_so_allocate():
    so = {"pk": 19, "reference": "SO-0044", "status": 15}
    line = {"pk": 61, "order": 19, "part": 287, "quantity": 3, "allocated": 0, "shipped": 0}
    sh = {"pk": 26, "reference": "1", "order": 19, "shipment_date": None}
    item = {"pk": 1081, "serial": "1211", "part": 287, "in_stock": True, "status": 10,
            "allocated": 0}
    v.check_so_allocate(so, line, sh, [item])
    assert err(v.check_so_allocate, so, line, sh, [{**item, "status": 75}]) == \
        "cannot allocate: 1211 is quarantined, not OK"
    assert err(v.check_so_allocate, so, {**line, "allocated": 3}, sh, [item]) == \
        "1 item(s) given; line 61 needs 0 more"
    assert err(v.check_so_allocate, so, line, {**sh, "shipment_date": "2026-12-08"}, [item]) == \
        "shipment 1 has already been sent"


def test_part_description():
    p = {"description": "Acme widget, board rev C"}
    assert v.check_part_description(p, " New text ") == "New text"
    assert v.check_part_description(p, p["description"]) is None
    assert err(v.check_part_description, p, "  ") == \
        "description is empty; it is replaced, never cleared, by this tool"


def test_project_create():
    existing = [{"pk": 14, "code": "globex-gx-200-v1.0"}]
    assert v.check_project_create(" globex-gx-200-v1.0-2026-12 ",
                                  "Globex  GX-200, repeat build", existing) == {
        "code": "globex-gx-200-v1.0-2026-12",
        "description": "Globex GX-200, repeat build"}
    assert err(v.check_project_create, "Globex-GX-200-v1.0", "x", existing) == \
        "project code globex-gx-200-v1.0 already exists (pk 14)"
    assert err(v.check_project_create, "  ", "x", existing) == "project code is empty"
    assert err(v.check_project_create, "a" * 51, "x", existing) == \
        "project code is 51 characters; InvenTree allows 50"
    assert err(v.check_project_create, "new", "  ", existing) == \
        "description is empty"
    assert err(v.check_project_create, "new", "d" * 201, existing) == \
        "description is 201 characters; InvenTree allows 200"
