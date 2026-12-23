"""Offline tests for the validation rules."""

import datetime as dt

import pytest

from inventree_cli import CliError
from inventree_cli import validate as v

TODAY = dt.date(2003, 5, 14)


def err(fn, *args, **kw):
    with pytest.raises(CliError) as e:
        fn(*args, **kw)
    return str(e.value)


# -- serials and batch codes ----------------------------------------------

RANGES = "serials must be an explicit comma-separated list; ranges are not accepted"


def test_parse_serials_refuses_ranges_and_dupes():
    assert err(v.parse_serials, "20-22") == RANGES
    assert err(v.parse_serials, "5+2") == RANGES
    assert err(v.parse_serials, "5+") == RANGES
    assert err(v.parse_serials, "~") == RANGES
    assert err(v.parse_serials, "Q301,Q301") == \
        "duplicate serials in list: Q301"
    assert err(v.parse_serials, "AB 1") == \
        "serial 'AB 1' contains a space; the server would read it as more than one"
    assert err(v.parse_serials, " , ") == "no serials given"
    assert v.parse_serials("Q301, Q302") == ["Q301", "Q302"]


def test_parse_serials_takes_a_hyphen_that_is_not_a_range():
    assert v.parse_serials("AB-7,AB-9") == ["AB-7", "AB-9"]


def test_batch_text():
    assert v.batch_text(" LOT-AB ", None) == "LOT-AB"
    assert v.batch_text(None, "  LOT  CD ") == "LOT CD"
    assert v.batch_text(None, None) == ""
    assert err(v.batch_text, "LOT-AB", "LOT CD") == "give --batch or --lot, not both"
    assert err(v.batch_text, "x" * 101, None) == "batch code is longer than 100 characters"


def test_serials_free():
    taken = {"Q301": [{"pk": 604, "part": 412,
                           "part_detail": {"name": "GADGET"}}]}
    assert err(v.check_serials_free, ["Q301", "Q302"], taken) == \
        "serial already in use: Q301 (stock pk 604, part GADGET)"
    v.check_serials_free(["Q302"], taken)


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

TPL = {"pk": 306, "part": 412, "test_name": "Flow check", "enabled": True,
       "requires_value": True, "requires_attachment": False, "choices": "pass,fail"}
ITEM = {"pk": 604, "part": 412}


def test_test_add_rules():
    assert err(v.check_test_add, TPL, {"pk": 601, "part": 407}, "pass", None, [], False) == \
        "template 'Flow check' belongs to part 412, stock item is part 407"
    assert err(v.check_test_add, TPL, ITEM, None, None, [], False) == \
        "template 'Flow check' requires --value"
    assert err(v.check_test_add, TPL, ITEM, "maybe", None, [], False) == \
        "value 'maybe' is not one of pass, fail"
    assert err(v.check_test_add, {**TPL, "requires_attachment": True}, ITEM,
               "pass", None, [], False) == "template 'Flow check' requires --attach"
    prior = [{"pk": 117, "template": 306}]
    assert err(v.check_test_add, TPL, ITEM, "pass", None, prior, False) == \
        "template 'Flow check' already has 1 result(s) on this item (pk 117); use --again to add another"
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
    existing = [{"pk": 512, "name": "Fabrikam Electronics"}]
    assert v.check_company_create("  Tailspin  Ltd ", existing) == "Tailspin Ltd"
    assert err(v.check_company_create, "fabrikam electronics", existing) == \
        "company 'Fabrikam Electronics' already exists (pk 512)"
    assert err(v.check_company_create, "   ", existing) == "company name is required"


def test_address_add():
    co = {"pk": 517, "name": "Northwind Ltd"}
    held = [{"pk": 213, "title": "Main Depot", "line1": "12 Example Row",
             "postal_code": "AB1 2CD", "primary": True}]
    assert v.check_address_add(co, [], "  Main  Depot ", "12 Example Row", "AB1 2CD",
                               "Anytown", True) == "Main Depot"
    assert err(v.check_address_add, co, [], "Main Depot", "12 Example Row", " ",
               "Anytown", True) == "address postcode is required"
    assert err(v.check_address_add, co, held, "main depot", "34 Example Row", "AB1 2CD",
               "Anytown", False) == \
        ("'Northwind Ltd' already has an address titled "
         "'Main Depot' (pk 213)")
    assert err(v.check_address_add, co, held, "Works", "12 example row", "AB12CD",
               "Anytown", False) == \
        "'Northwind Ltd' already has this address (pk 213)"
    assert err(v.check_address_add, co, held, "Works", "34 Example Row", "AB1 2CD",
               "Anytown", True) == \
        ("'Northwind Ltd' already has a primary address "
         "(pk 213); change it in the web UI")


# -- purchase orders -------------------------------------------------------

SUP = {"name": "Contoso", "is_supplier": True, "active": True}


def test_po_create():
    assert v.check_po_create(SUP, "2003-07-02", TODAY) == dt.date(2003, 7, 2)
    assert v.check_po_create(SUP, None, TODAY) is None
    assert err(v.check_po_create, SUP, "2003-05-09", TODAY) == \
        "target date 2003-05-09 is in the past"
    assert err(v.check_po_create, {**SUP, "is_supplier": False}, "2003-07-02", TODAY) == \
        "company 'Contoso' is not flagged as a supplier"
    assert err(v.check_po_create, {**SUP, "active": False}, "2003-07-02", TODAY) == \
        "supplier 'Contoso' is inactive"


def test_po_add_line():
    po = {"reference": "PO-0009", "status": 20, "supplier": 512}
    v.check_po_add_line(po, {"SKU": "x", "supplier": 512, "active": True}, 1)
    assert err(v.check_po_add_line, po, {"SKU": "x", "supplier": 523}, 1) == \
        "supplier part 'x' belongs to company 523, PO supplier is 512"
    assert err(v.check_po_add_line, {**po, "status": 30}, None, 1) == \
        "PO PO-0009 is Complete; lines can only be added while Pending, Placed or On Hold"
    assert err(v.check_po_add_line, po, None, 0) == "quantity must be positive"


def test_po_set():
    po = {"pk": 74, "reference": "PO-0011", "status": 20, "description": "",
          "supplier_reference": "REF-A", "order_currency": None}
    assert v.check_po_set(po, "Keep upright.", "REF-A", "USD") == \
        {"description": "Keep upright.", "order_currency": "USD"}
    assert v.check_po_set(po, None, " REF-A ", None) is None
    assert err(v.check_po_set, po, None, None, None) == "nothing to set"
    assert err(v.check_po_set, po, " ", None, None) == \
        "description is empty; a field is replaced, never cleared, by this tool"
    assert err(v.check_po_set, po, "x" * 251, None, None) == \
        "description is 251 characters; InvenTree allows 250"
    assert v.check_po_set({**po, "status": 30}, "x", None, None) == {"description": "x"}
    assert err(v.check_po_set, {**po, "status": 30}, "x", "REF-B", None) == \
        "PO PO-0011 is Complete; it can only be edited while Pending, Placed or On Hold"
    assert err(v.check_po_set, {**po, "status": 40}, "x", None, None) == \
        "PO PO-0011 is Cancelled; it can only be edited while Pending, Placed or On Hold"


def test_po_responsible():
    owners = [{"pk": 61, "owner_model": "user", "name": "Jane Doe"},
              {"pk": 62, "owner_model": "group", "name": "Purchasing"}]
    assert v.pick_group_owner(owners, " purchasing ") == owners[1]
    assert err(v.pick_group_owner, owners, "Jane Doe") == \
        "owner group 'Jane Doe' not found; groups: 'Purchasing'"
    po = {"pk": 75, "reference": "PO-0016", "status": 20, "responsible": 61}
    assert v.check_po_set(po, None, None, None, 62) == {"responsible": 62}
    assert v.check_po_set({**po, "responsible": 62}, None, None, None, 62) is None
    assert err(v.check_po_set, {**po, "status": 30}, "x", None, None, 62) == \
        "PO PO-0016 is Complete; it can only be edited while Pending, Placed or On Hold"


def test_po_address():
    po = {"pk": 76, "reference": "PO-0019", "status": 10, "supplier": 517,
          "address": None}
    addr = {"pk": 214, "company": 517}
    assert v.check_po_set(po, None, None, None, None, addr) == {"address": 214}
    assert v.check_po_set({**po, "address": 214}, None, None, None, None, addr) is None
    assert err(v.check_po_set, po, None, None, None, None, {"pk": 213, "company": 529}) == \
        "address 213 is not an address of this order's supplier"


def test_po_set_line():
    po = {"pk": 74, "reference": "PO-0011", "status": 20}
    line = {"pk": 83, "order": 74, "purchase_price": None,
            "purchase_price_currency": "GBP", "notes": ""}
    assert v.check_po_set_line(po, line, 7.5, "USD", "Keep upright.") == \
        {"purchase_price": 7.5, "purchase_price_currency": "USD", "notes": "Keep upright."}
    assert v.check_po_set_line(po, {**line, "purchase_price": "7.500000"},
                               7.5, "GBP", None) is None
    assert err(v.check_po_set_line, po, line, -1, None, None) == \
        "purchase_price must not be negative"
    assert err(v.check_po_set_line, po, {**line, "order": 77}, 1, None, None) == \
        "line 83 is not on PO PO-0011"


def test_po_issue():
    po = {"reference": "PO-0011", "status": 10, "target_date": "2003-07-02"}
    v.check_po_issue(po, [{"pk": 1}], [])
    v.check_po_issue({**po, "target_date": None}, [{"pk": 1}], [])
    assert err(v.check_po_issue, po, [], []) == "PO PO-0011 has no lines"
    assert err(v.check_po_issue, {**po, "status": 20}, [{"pk": 1}], []) == \
        "PO PO-0011 is Placed; only a Pending or On Hold order can be issued"


def test_po_complete():
    po = {"reference": "PO-0009", "status": 20}
    lines = [{"pk": 84, "sku": "TRAY-A", "quantity": 6.0, "received": 0.0}]
    assert err(v.check_po_complete, po, lines) == (
        "PO has unreceived lines; receive them, or complete in the web UI if the "
        "shortfall is intended:\n  line 84 TRAY-A: 0 of 6 received")
    v.check_po_complete(po, [{**lines[0], "received": 6.0}])
    assert err(v.check_po_complete, {**po, "status": 10}, []) == \
        "PO PO-0009 is Pending; only a Placed order can be completed"


def test_po_receive():
    po = {"pk": 73, "reference": "PO-0014", "status": 20}
    line = {"pk": 85, "order": 73, "sku": "TRAY-A", "quantity": 12.0, "received": 5.0}
    part = {"pk": 414, "name": "KNOB", "active": True, "trackable": False}
    args = (po, line, part)
    v.check_po_receive(*args, 7)
    assert err(v.check_po_receive, *args, 8) == \
        "line 85 TRAY-A: 5 of 12 received; 8 more would over-receive"
    assert err(v.check_po_receive, *args, 0) == "quantity must be positive"
    assert err(v.check_po_receive, {**po, "status": 30}, line, part, 1) == \
        "PO PO-0014 is Complete; stock is received only against a Placed order"
    assert err(v.check_po_receive, po, {**line, "order": 74}, part, 1) == \
        "line 85 is not on PO PO-0014"
    tracked = {**part, "trackable": True}
    two = ["Q301", "Q302"]
    v.check_po_receive(po, line, tracked, 2, two)
    assert err(v.check_po_receive, po, line, tracked, 2) == \
        "part KNOB is trackable; give --serials, one per unit"
    assert err(v.check_po_receive, po, line, tracked, 3, two) == \
        "quantity 3 does not match 2 serials"
    assert err(v.check_po_receive, *args, 2, two) == \
        "part KNOB is not trackable; serialised stock needs a trackable part"
    assert err(v.check_po_receive, po, line, {**part, "active": False}, 1) == \
        "part KNOB is inactive"


def test_a_site_can_add_a_stock_status(monkeypatch):
    monkeypatch.setattr(v.common, "STOCK_STATUS", dict(v.STOCK_STATUS))
    monkeypatch.setattr(v.common, "STOCK_STATUS_TEXT", dict(v.STOCK_STATUS_TEXT))
    assert err(v.stock_status_code, "inspect") == (
        "unknown stock status 'inspect'; one of ok, attention, damaged, "
        "destroyed, rejected, lost, quarantined, returned")
    v.add_stock_status({"Inspect": 12})
    assert v.stock_status_code(" Inspect ") == 12
    assert v.common.STOCK_STATUS_TEXT[12] == "inspect"


# -- write log -------------------------------------------------------------

def test_append_log_keeps_before_and_after(tmp_path):
    import json
    from inventree_cli.api import append_log
    log = tmp_path / "state" / "w.log"  # the folder is made on first use
    append_log(log, {"method": "PATCH", "url": "company/519/",
                     "payload": {"description": "new"},
                     "before": {"pk": 519, "description": "old"},
                     "after": {"pk": 519, "description": "new"}})
    append_log(log, {"method": "POST", "url": "stock/", "payload": {"part": 412},
                     "before": None, "after": [{"pk": 641}]})
    lines = [json.loads(l) for l in log.read_text().splitlines()]
    assert lines[0]["before"] == {"pk": 519, "description": "old"}
    assert lines[0]["after"] == {"pk": 519, "description": "new"}
    assert lines[1]["before"] is None and lines[1]["after"] == [{"pk": 641}]
    assert oct(log.stat().st_mode & 0o777) == "0o600"


# -- test templates --------------------------------------------------------

PART = {"pk": 401, "name": "PROBE", "testable": True}
EXISTING = [{"pk": 309, "test_name": "Wobble (gentle shake)", "key": "wobblegentleshake",
             "description": "Shake it.", "enabled": True, "required": True,
             "requires_value": False, "requires_attachment": False,
             "choices": "pass,fail", "results": 2}]


def test_template_key():
    assert v.template_key("Wobble (gentle shake)") == "wobblegentleshake"
    # a key that would start with a digit is prefixed, as the server does
    assert v.template_key("7 Turns at -3 C") == "_7turnsat3c"


def test_template_add():
    assert v.check_template_add(PART, " Knob travel ", "see sketch A", {"requires_value": True},
                                "pass,fail", EXISTING) == {
        "part": 401, "test_name": "Knob travel", "description": "see sketch A",
        "enabled": True, "required": True, "requires_value": True,
        "requires_attachment": False, "choices": "pass,fail"}
    assert err(v.check_template_add, PART, "wobble (gentle SHAKE)", "", {}, None, EXISTING) == \
        "part already has template 'Wobble (gentle shake)' (pk 309, key wobblegentleshake)"
    assert err(v.check_template_add, PART, "Wobble, gentle shake", "", {}, None, EXISTING) == \
        "part already has template 'Wobble (gentle shake)' (pk 309, key wobblegentleshake)"
    assert err(v.check_template_add, {**PART, "testable": False}, "x", "", {}, None, []) == \
        "part PROBE is not flagged testable"
    assert err(v.check_template_add, PART, "x", "", {}, "pass,,fail", []) == \
        "choices must be a comma-separated list without empty entries"
    assert err(v.check_template_add, PART, "x", "", {}, "pass,pass", []) == \
        "choices contains duplicates"


def test_template_set():
    assert v.check_template_set(EXISTING[0], "see sketch B", {"requires_attachment": True,
                                "required": True}, None) == {
        "description": "see sketch B", "requires_attachment": True}
    assert v.check_template_set(EXISTING[0], "Shake it.", {}, "pass, fail") == {}
    assert v.check_template_set(EXISTING[0], None, {}, "") == {"choices": ""}
    assert err(v.check_template_set, EXISTING[0], None, {}, None) == \
        "nothing to change; give --description, a flag or --choices"


# -- build allocation --------------------------------------------------------

BUILD = {"pk": 72, "reference": "BO-0004", "status": 20}
LINE = {"pk": 86, "build": 72, "part": 421, "quantity": 24.0, "allocated": 0.0,
        "consumed": 0.0, "trackable": False, "consumable": False,
        "allow_variants": False, "part_detail": {"name": "PEG-RED"}}
PEGS = {"pk": 612, "part": 421, "quantity": 65.0, "allocated": 0.0, "in_stock": True,
         "status": 10, "status_text": "OK", "part_detail": {"name": "PEG-RED"}}
BOM = {"pk": 455, "quantity": 2.0}


def test_build_allocate_defaults_to_remaining():
    assert v.check_build_allocate(BUILD, LINE, PEGS, None, None, BOM) == 24.0
    assert v.check_build_allocate(BUILD, {**LINE, "allocated": 19.0}, PEGS, None, None, BOM) == 5.0
    assert v.check_build_allocate(BUILD, LINE, {**PEGS, "quantity": 15.0}, None, None, BOM) == 15.0


def test_build_allocate_refusals():
    assert err(v.check_build_allocate, {**BUILD, "status": 40}, LINE, PEGS, None, None, BOM) == \
        "build BO-0004 is Complete; allocation needs Pending or Production"
    assert err(v.check_build_allocate, BUILD, {**LINE, "build": 79}, PEGS, None, None, BOM) == \
        "build line 86 is not on build BO-0004"
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "part": 423,
               "part_detail": {"name": "CLIP"}}, None, None, BOM) == \
        "stock item 612 is part CLIP, line 86 needs PEG-RED"
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "in_stock": False}, None, None, BOM) == \
        "stock item 612 is not in stock"
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "status": 75,
               "status_text": "Quarantined"}, None, None, BOM) == \
        "stock item 612 is Quarantined; only OK stock can be allocated"
    assert err(v.check_build_allocate, BUILD, LINE, PEGS, 30.0, None, BOM) == \
        "line 86 PEG-RED needs 24 more (0 of 24 allocated); cannot allocate 30"
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "allocated": 58.0}, 20.0, None, BOM) == \
        "stock item 612 has 7 free (65 less 58 allocated); cannot allocate 20"
    assert err(v.check_build_allocate, BUILD, {**LINE, "allocated": 24.0}, PEGS, None, None, BOM) == \
        "line 86 PEG-RED is fully allocated (24 of 24)"
    assert err(v.check_build_allocate, BUILD, {**LINE, "consumable": True}, PEGS, None, None, BOM) == \
        "line 86 is consumable; InvenTree does not track allocations for it"
    assert err(v.check_build_allocate, BUILD, LINE, PEGS, None, {"pk": 633, "build": 72,
               "is_building": True, "quantity": 1}, BOM) == \
        "line 86 PEG-RED is not trackable; allocate without --output"


def test_a_variant_fills_a_line_that_allows_them():
    item = {**PEGS, "part": 423, "part_detail": {"name": "PEG-BLUE"}}
    line = {**LINE, "allow_variants": True}
    assert v.check_build_allocate(BUILD, line, item, None, None, BOM, variant=True) == 24.0
    for given in ({"variant": False}, {}):
        assert err(v.check_build_allocate, BUILD, line, item, None, None, BOM, **given) == \
            "stock item 612 is part PEG-BLUE, line 86 needs PEG-RED"
    assert err(v.check_build_allocate, BUILD, LINE, item, None, None, BOM, variant=True) == \
        "stock item 612 is part PEG-BLUE, line 86 needs PEG-RED"


def test_build_allocate_trackable():
    line = {**LINE, "trackable": True}
    out = {"pk": 633, "serial": "Q311", "build": 72, "is_building": True, "quantity": 1.0}
    assert err(v.check_build_allocate, BUILD, line, PEGS, None, None, BOM) == \
        "line 86 PEG-RED is trackable; give --output (the build output the item goes into)"
    assert v.check_build_allocate(BUILD, line, PEGS, None, out, BOM) == 2.0
    assert err(v.check_build_allocate, BUILD, line, PEGS, 3.0, out, BOM) == \
        "trackable line: quantity must be 2 for this output (BOM 2.0 per unit)"
    assert err(v.check_build_allocate, BUILD, line, PEGS, None, {**out, "build": 79}, BOM) == \
        "stock Q311 is not an incomplete output of build BO-0004"
    assert err(v.check_build_allocate, BUILD, line, PEGS, None, {**out, "is_building": False}, BOM) == \
        "stock Q311 is not an incomplete output of build BO-0004"


def test_a_bom_line_of_several_pieces_needs_the_quantity_for_each():
    line = {**LINE, "trackable": True}
    out = {"pk": 633, "serial": "Q311", "build": 72, "is_building": True, "quantity": 1.0}
    bom = {**BOM, "quantity": 0.7, "piece_count": 3}
    assert v.check_build_allocate(BUILD, line, PEGS, None, out, bom) == 2.1
    assert v.check_build_allocate(BUILD, line, PEGS, 2.1, out, bom) == 2.1
    assert err(v.check_build_allocate, BUILD, line, PEGS, 0.7, out, bom) == \
        "trackable line: quantity must be 2.1 for this output (BOM 3 x 0.7 per unit)"


def test_template_description_limits():
    assert err(v.check_template_set, EXISTING[0], "x" * 101, {}, None) == \
        "description is 101 characters; the server limit is 100"
    assert err(v.check_template_set, EXISTING[0], "attach <serial>-1.jpg", {}, None) == \
        "description must not contain <…>; the server rejects it as an HTML tag"
    assert err(v.check_template_add, PART, "x", "y" * 101, {}, None, []) == \
        "description is 101 characters; the server limit is 100"


# -- batch code on an existing item ---------------------------------------

RECEIVED = {"pk": 615, "part": 431, "purchase_order": 244,
            "purchase_order_reference": "PO-0006", "batch": ""}


def test_batch_assign():
    assert v.check_batch_assign(RECEIVED, " LOT-AB ") == "LOT-AB"
    assert v.check_batch_assign({**RECEIVED, "batch": "LOT-AB"}, "LOT-AB") is None
    assert err(v.check_batch_assign, {**RECEIVED, "batch": "LOT-XY"}, "LOT-AB") == \
        "stock pk 615 already carries batch 'LOT-XY'; an existing batch code is not overwritten"
    assert err(v.check_batch_assign, RECEIVED, "  ") == "batch code is empty"


# -- stock notes ------------------------------------------------------------

def test_notes_replace():
    assert v.check_notes("<p>old</p>", " new text ") == "<p>new text</p>"


def test_notes_unchanged():
    assert v.check_notes("<p>same</p>", "same ") is None


def test_notes_empty():
    assert err(v.check_notes, "old", "  ") == \
        "notes are empty; a note is replaced, never cleared, by this tool"


def test_notes_are_stored_as_escaped_paragraphs():
    text = "a < b & c\n\n  indented"
    stored = "<p>a &lt; b &amp; c</p><p></p><p>  indented</p>"
    assert v.check_notes(None, text.replace("\n", "\r\n")) == stored
    assert v.note_text(stored) == text
    assert v.check_notes(stored, text) is None


@pytest.mark.parametrize("content, text", [
    ("<h2>Head</h2>\n<ul>\n<li><p>one</p></li>\n<li><p>two</p></li>\n</ul>",
     "Head\none\ntwo"),
    ("<p>a<br>b <strong>c</strong>&nbsp;d</p>", "a\nb c d"),
    (None, ""),
])
def test_notes_read_as_plain_text(content, text):
    assert v.note_text(content) == text


def test_a_note_with_an_image_is_left_alone():
    stored = '<p>see</p><img src="/media/notes/a.png">'
    assert err(v.check_notes, stored, "new") == (
        "the note holds an image, which the server deletes once the note no longer "
        "shows it; edit the note in the web UI")
    assert v.check_notes(stored, "see") is None


def test_a_note_too_long_once_stored():
    assert err(v.check_notes, None, "x" * 49994) == \
        "the note is longer than 50000 characters as stored"
    assert len(v.check_notes(None, "x" * 49993)) == 50000


def test_stock_split():
    item = {"pk": 618, "quantity": 8.0, "in_stock": True, "serial": None, "location": 203}
    v.check_stock_split(item, 3)
    assert err(v.check_stock_split, item, 8) == \
        "stock pk 618 holds 8; a split moves less than the whole quantity"
    assert err(v.check_stock_split, item, 0) == "quantity must be positive"
    v.check_stock_split({**item, "in_stock": False, "status": 75}, 3)  # a held lot
    assert err(v.check_stock_split, {**item, "customer": 531}, 3) == \
        "stock pk 618 is not in stock"
    assert err(v.check_stock_split, {**item, "is_building": True}, 3) == \
        "stock pk 618 is not in stock"
    assert err(v.check_stock_split, {**item, "serial": "Q311"}, 3) == \
        "stock pk 618 is serialised; a serialised item cannot be split"
    assert err(v.check_stock_split, {**item, "location": None}, 3) == \
        "stock pk 618 has no location"


def test_build_create():
    part = {"pk": 435, "name": "GADGET-A", "active": True, "assembly": True, "trackable": True}
    assert v.check_build_create(part, 7, "2003-07-02", " keep upright ", TODAY) == "keep upright"
    assert v.check_build_create(part, 7, None, "keep upright", TODAY) == "keep upright"
    assert err(v.check_build_create, {**part, "assembly": False}, 7, None, "n", TODAY) == \
        "part GADGET-A is not an assembly; a build order needs one"
    assert err(v.check_build_create, {**part, "active": False}, 7, None, "n", TODAY) == \
        "part GADGET-A is inactive"
    assert err(v.check_build_create, part, 0, None, "n", TODAY) == "quantity must be positive"
    assert err(v.check_build_create, part, 1.5, None, "n", TODAY) == \
        "part GADGET-A is trackable; quantity must be a whole number"
    assert err(v.check_build_create, part, 7, "2003-04-28", "n", TODAY) == \
        "target date 2003-04-28 is in the past"
    assert v.check_build_create(part, 7, None, "  ", TODAY) == ""
    assert v.check_build_create(part, 7, None, None, TODAY) == ""


def test_bom_add():
    asm = {"pk": 441, "name": "GADGET", "active": True, "assembly": True,
           "locked": False}
    sub = {"pk": 442, "name": "SPROCKET", "active": True, "component": True}
    assert v.check_bom_add(asm, sub, 6, " Keep  upright ", []) == \
        {"part": 441, "sub_part": 442, "quantity": 6, "note": "Keep upright"}
    assert v.check_bom_add(asm, sub, 6, "", []) == \
        {"part": 441, "sub_part": 442, "quantity": 6}
    assert err(v.check_bom_add, {**asm, "assembly": False}, sub, 6, "", []) == \
        "part GADGET is not an assembly"
    assert err(v.check_bom_add, {**asm, "locked": True}, sub, 6, "", []) == \
        "part GADGET is locked; its BOM cannot be changed"
    assert err(v.check_bom_add, asm, {**sub, "component": False}, 6, "", []) == \
        "part SPROCKET is not flagged as a component"
    assert err(v.check_bom_add, asm, {**sub, "pk": 441}, 6, "", []) == \
        "an assembly cannot be on its own BOM"
    assert err(v.check_bom_add, asm, sub, 0, "", []) == "quantity must be positive"
    assert err(v.check_bom_add, asm, {**sub, "trackable": True}, 6, "", []) == (
        "SPROCKET: trackable, so the server would make GADGET trackable too, and "
        "every assembly using it. Run `part set pk:441 --trackable --apply` first")
    assert err(v.check_bom_add, asm, sub, 6, "",
               [{"pk": 452, "sub_part": 442, "quantity": 6.0}]) == \
        "SPROCKET is already on the BOM of GADGET (line 452, quantity 6.0)"


def test_part_create():
    like = {"pk": 443, "name": "WIDGET-A", "active": True, "category": 244,
            "component": True, "purchaseable": True, "salable": True,
            "trackable": False, "testable": True, "assembly": False, "consumable": False,
            "units": ""}
    assert v.check_part_create(" WIDGET-B ", "Widget  painted blue", like, []) == {
        "name": "WIDGET-B", "description": "Widget painted blue",
        "category": 244, "component": True, "purchaseable": True, "salable": True,
        "trackable": False, "testable": True, "assembly": False, "consumable": False,
        "units": ""}
    assert v.check_part_create("SPROCKET", "A sprocket", {**like, "testable": False}, [],
                               testable=True)["testable"] is True
    assert v.check_part_create("SPROCKET", "A sprocket", {**like, "testable": False},
                               [])["testable"] is False
    assert err(v.check_part_create, "WIDGET-A", "d", like, [{"pk": 443}]) == \
        "part 'WIDGET-A' already exists (pk 443)"
    assert err(v.check_part_create, " ", "d", like, []) == "part name is empty"
    assert err(v.check_part_create, "WIDGET-B", " ", like, []) == \
        "part description is empty"
    assert err(v.check_part_create, "WIDGET-B", "d", {**like, "active": False}, []) == \
        "pattern part WIDGET-A is inactive"
    assert err(v.check_part_create, "WIDGET-B", "d", {**like, "category": None}, []) == \
        "pattern part WIDGET-A has no category"


def test_supplier_part_add():
    co = {"pk": 534, "name": "Wingtip", "is_supplier": True, "is_manufacturer": True, "active": True}
    part = {"pk": 444, "name": "WIDGET-B", "active": True, "purchaseable": True}
    assert v.check_supplier_part_add(co, part, None, [], True) == "WIDGET-B"
    assert v.check_supplier_part_add(co, part, " GDG-7 ", []) == "GDG-7"
    assert err(v.check_supplier_part_add, {**co, "is_supplier": False}, part, None, []) == \
        "Wingtip is not flagged as a supplier"
    assert err(v.check_supplier_part_add, {**co, "is_manufacturer": False}, part, None, [], True) == \
        "Wingtip is not flagged as a manufacturer"
    assert err(v.check_supplier_part_add, co, {**part, "purchaseable": False}, None, []) == \
        "part WIDGET-B is not purchaseable"
    assert err(v.check_supplier_part_add, co, part, None,
               [{"pk": 536, "part": 444, "SKU": "X"}]) == \
        "Wingtip already supplies WIDGET-B (supplier part 536, 'X')"
    assert err(v.check_supplier_part_add, co, part, None,
               [{"pk": 536, "part": 443, "SKU": "widget-b"}]) == \
        "Wingtip already has a supplier part 'WIDGET-B' (pk 536, part 443)"


def test_location_create():
    like = {"pk": 207, "name": "Shelf East", "pathstring": "Annexe/Shelf East",
            "parent": 201, "structural": False, "external": False, "location_type": None,
            "description": "Open shelves"}
    sib = [like]
    assert v.check_location_create(" Shelf West ", None, like, sib) == {
        "name": "Shelf West", "description": "Open shelves", "parent": 201,
        "structural": False, "external": False, "location_type": None}
    assert v.check_location_create("Shelf West", "Top shelf", like, sib)["description"] == "Top shelf"
    assert err(v.check_location_create, "shelf east", None, like, sib) == \
        "location Annexe/Shelf East already exists (pk 207)"
    assert err(v.check_location_create, " ", None, like, sib) == "location name is empty"
    assert err(v.check_location_create, "Shelf/West", None, like, sib) == \
        "location name must not contain '/'; it separates the path"


def test_supplier_part_assign():
    item = {"pk": 621, "part": 446, "supplier_part": None, "purchase_order": None}
    sp = {"pk": 538, "part": 446, "SKU": "GDG-7"}
    assert v.check_supplier_part_assign(item, sp) == 538
    assert v.check_supplier_part_assign({**item, "supplier_part": 538}, sp) is None
    assert err(v.check_supplier_part_assign, {**item, "supplier_part": 449}, sp) == \
        "stock pk 621 already links supplier part 449; an existing link is not overwritten"
    assert err(v.check_supplier_part_assign, item, {**sp, "part": 447}) == \
        "supplier part 'GDG-7' is for part 447, not 446"
    assert err(v.check_supplier_part_assign, {**item, "purchase_order": 73}, sp) == \
        "stock pk 621 was received on a purchase order; its supplier part comes from the order line"


def test_stock_move():
    item = {"pk": 624, "quantity": 9.0, "location": 211}
    assert v.check_stock_move(item, {"pk": 212}) is True
    assert v.check_stock_move(item, {"pk": 211}) is False
    assert err(v.check_stock_move, {**item, "sales_order": 78}, {"pk": 212}) == \
        "stock pk 624 is not in stock"
    assert err(v.check_stock_move, {**item, "quantity": 0}, {"pk": 212}) == \
        "stock pk 624 holds nothing to move"


def test_label_template_and_printer():
    tpls = [{"pk": 131, "name": "Shelf tag", "enabled": True},
            {"pk": 132, "name": "Shelf tag red", "enabled": True},
            {"pk": 133, "name": "Retired", "enabled": False}]
    assert v.pick_label_template(tpls, " shelf TAG ") == tpls[0]
    assert v.pick_label_template(tpls, "132") == tpls[1]
    assert err(v.pick_label_template, tpls, "tag") == \
        "label template 'tag' not found; enabled: 'Shelf tag', 'Shelf tag red'"
    assert err(v.pick_label_template, tpls, "Retired") == \
        "label template 'Retired' not found; enabled: 'Shelf tag', 'Shelf tag red'"
    assert err(v.pick_label_template, tpls, "Order form", "report") == \
        "report template 'Order form' not found; enabled: 'Shelf tag', 'Shelf tag red'"
    assert v.check_printer(None, []) is None
    assert v.check_printer("LABEL-1", ["OFFICE-1", "LABEL-1"]) is None
    assert err(v.check_printer, "LABEL", ["OFFICE-1", "LABEL-1"]) == \
        "printer 'LABEL' is not a CUPS queue; available: OFFICE-1, LABEL-1"
    assert v.unique_pks([627, 628]) == [627, 628]
    assert err(v.unique_pks, [627, 628, 627]) == "stock pk 627 given more than once"


def test_pack_quantity():
    assert v.check_pack_quantity(" 25 ") == "25"
    assert v.check_pack_quantity("5m") == "5 m"
    assert v.check_pack_quantity("4.5  m") == "4.5 m"
    for bad in ("", "0", "m", "-1 m", "5 m per box"):
        assert err(v.check_pack_quantity, bad) == (
            f"pack quantity {bad!r} is not a positive number with an optional unit, "
            "e.g. '100' or '1 m'")


# -- part flags, sales orders, build life cycle ---------------------------

def test_set_testable():
    assert v.check_set_testable({"name": "P", "active": True, "testable": False}) is True
    assert v.check_set_testable({"name": "P", "active": True, "testable": True}) is False
    assert err(v.check_set_testable, {"name": "P", "active": False}) == \
        "part P is inactive"


SO = {"reference": "SO-0003", "status": 10, "description": "", "target_date": None,
      "customer_reference": ""}


def test_so_set():
    assert v.check_so_set(SO, " Globex order ", "2003-07-18", None, TODAY) == \
        {"description": "Globex order", "target_date": "2003-07-18"}
    assert v.check_so_set({**SO, "description": "Globex order"}, "Globex order", None,
                          None, TODAY) is None


def test_so_set_refusals():
    assert err(v.check_so_set, {**SO, "status": 20}, "x", None, None, TODAY) == \
        "SO SO-0003 is Shipped; it can only be edited while Pending, In Progress or On Hold"
    assert err(v.check_so_set, SO, None, "2003-05-09", None, TODAY) == \
        "target date 2003-05-09 is in the past"
    assert err(v.check_so_set, SO, " ", None, None, TODAY) == \
        "description is empty; a field is replaced, never cleared, by this tool"
    assert err(v.check_so_set, SO, None, None, None, TODAY) == "nothing to set"


BO7 = {"pk": 73, "reference": "BO-0007", "status": 10, "quantity": 3,
       "completed": 0, "notes": "Keep upright."}


def test_build_issue():
    v.check_build_issue(BO7)
    assert err(v.check_build_issue, {**BO7, "status": 20}) == \
        "build BO-0007 is Production; only a Pending or On Hold build can be issued"
    v.check_build_issue({**BO7, "notes": " "})


def test_build_add_outputs():
    b = {**BO7, "status": 20}
    part = {"name": "GADGET-B", "trackable": True}
    assert v.check_build_add_outputs(b, part, ["Q322", "Q323"],
                                     [{"serial": "Q321"}]) == 2
    assert err(v.check_build_add_outputs, BO7, part, ["Q322"], []) == \
        "build BO-0007 is Pending; outputs are created on an issued (Production) build"
    assert err(v.check_build_add_outputs, b, part, ["Q321"],
               [{"serial": "Q321"}]) == "already an output of BO-0007: Q321"
    assert err(v.check_build_add_outputs, b, part, ["Q322", "Q323", "Q324"],
               [{"serial": "Q321"}]) == \
        "3 serials given; BO-0007 has room for 2 more output(s)"
    assert err(v.check_build_add_outputs, b, {"name": "X", "trackable": False},
               ["Q322"], []) == \
        "part X is not trackable; this verb creates serialised outputs only"


TPLS = [{"pk": 1, "test_name": "Look over", "enabled": True, "required": True},
        {"pk": 2, "test_name": "Shake", "enabled": True, "required": True},
        {"pk": 3, "test_name": "Optional", "enabled": True, "required": False}]
OUT = {"pk": 641, "serial": "Q322", "build": 73, "is_building": True}


def test_build_complete_outputs():
    b = {**BO7, "status": 20}
    ok = {641: [{"pk": 1, "template": 1, "result": True, "date": "2003-07-10"},
                {"pk": 2, "template": 2, "result": True, "date": "2003-07-10"}]}
    v.check_build_complete_outputs(b, [OUT], TPLS, ok)
    missing = {641: [{"pk": 1, "template": 1, "result": True, "date": "2003-07-10"}]}
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS, missing) == \
        "outputs not tested: Q322: no pass for Shake"
    retest = {641: ok[641] + [{"pk": 9, "template": 1, "result": False,
                               "date": "2003-07-12"}]}
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS, retest) == \
        "outputs not tested: Q322: no pass for Look over"
    assert err(v.check_build_complete_outputs, b, [{**OUT, "is_building": False}],
               TPLS, ok) == "stock Q322 is not an incomplete output of build BO-0007"
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS[2:], ok) == \
        "the part has no required test templates; outputs are completed on recorded test results"


def test_build_finish():
    b = {**BO7, "status": 20, "completed": 3}
    lines = [{"pk": 87, "part_detail": {"name": "Peg"}, "quantity": 4,
              "allocated": 4, "consumed": 0}]
    v.check_build_finish(b, lines, [])
    assert err(v.check_build_finish, b, lines, [OUT]) == \
        "1 output(s) still in production: Q322"
    assert err(v.check_build_finish, {**b, "completed": 2}, lines, []) == \
        "2 of 3 completed; finishing short is a web-UI decision"
    short = [{**lines[0], "allocated": 3}]
    assert err(v.check_build_finish, b, short, []) == \
        "lines not fully allocated: line 87 Peg 3/4"


# -- certificate inputs ----------------------------------------------------

def test_part_ipn():
    part = {"pk": 448, "name": "GADGET-B", "IPN": ""}
    assert v.check_part_ipn(part, " GADGET-B ", [part]) == "GADGET-B"
    assert v.check_part_ipn({**part, "IPN": "GADGET-B"}, "GADGET-B", []) is None
    assert err(v.check_part_ipn, {**part, "IPN": "X1"}, "GADGET-B", []) == \
        "part GADGET-B already has IPN 'X1'; an IPN is not overwritten by this tool"
    assert err(v.check_part_ipn, part, "gadget-a", [{"pk": 435, "name": "GADGET-A",
                                                   "IPN": "GADGET-A"}]) == \
        "IPN 'gadget-a' is already used by part 435 GADGET-A"


TEMPLATES = [{"pk": 311, "name": "Drawing"}, {"pk": 312, "name": "Finish"}]


def test_param_set():
    assert v.check_param_set("Drawing", "sketch A", TEMPLATES, [])[0] == "POST"
    have = [{"pk": 319, "template": 311, "data": "sketch A"}]
    assert v.check_param_set("Drawing", "sketch A", TEMPLATES, have)[0] == ""
    assert v.check_param_set("Drawing", "sketch B", TEMPLATES, have)[0] == "PATCH"
    assert err(v.check_param_set, "Colour", "red", TEMPLATES, []) == \
        "parameter template 'Colour' found 0 times"
    assert err(v.check_param_set, "Drawing", " ", TEMPLATES, []) == \
        "value is empty; a parameter is replaced, never cleared, by this tool"


def test_shipment_notes():
    so = {"pk": 76, "reference": "SO-0003", "status": 15}
    sh = {"pk": 93, "reference": "1", "order": 76, "shipment_date": None}
    assert v.check_shipment_notes(so, sh, None, " Keep upright. ") == \
        "<p>Keep upright.</p>"
    assert err(v.check_shipment_notes, {**so, "status": 30}, sh, None, "x") == \
        "SO-0003 is Complete; its shipment notes are fixed"
    assert err(v.check_shipment_notes, so, {**sh, "order": 77}, None, "x") == \
        "shipment 1 is not on SO-0003"


# -- reference resolution ----------------------------------------------------

CONTOSO_SP = {"pk": 541, "SKU": "1234567", "name": "KNOB-B"}
OTHER = {"pk": 1234567, "name": "something else"}


def test_resolve_bare_natural_key_wins():
    assert v.resolve_bare([CONTOSO_SP], None, "supplier part", "1234567", "SKU") \
        == CONTOSO_SP


def test_resolve_bare_same_record_by_key_and_pk():
    assert v.resolve_bare([CONTOSO_SP], CONTOSO_SP, "supplier part", "541",
                          "SKU") == CONTOSO_SP


def test_resolve_bare_pk_fallback():
    assert v.resolve_bare([], OTHER, "part", "1234567", "IPN or name") == OTHER


def test_resolve_bare_key_and_different_pk_is_ambiguous():
    assert err(v.resolve_bare, [CONTOSO_SP], OTHER, "supplier part", "1234567",
               "SKU") == ("supplier part '1234567' is ambiguous: SKU matches pk 541 "
                          "(KNOB-B), and pk 1234567 is something else. Use pk:<n> "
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
    v.check_so_create(cust, "2003-05-20", TODAY)
    assert err(v.check_so_create, {**cust, "is_customer": False}, "2003-05-20", TODAY) == \
        "company Acme Ltd is not flagged as a customer"
    v.check_so_create(cust, None, TODAY)
    assert err(v.check_so_create, cust, "2003-05-09", TODAY) == "target date 2003-05-09 is in the past"


def test_so_add_line():
    so = {"reference": "SO-0008", "status": 10}
    part = {"name": "GADGET-C", "active": True, "salable": True, "trackable": True}
    v.check_so_add_line(so, part, 3)
    assert err(v.check_so_add_line, so, part, 2.5) == \
        "part GADGET-C is trackable; quantity must be a whole number"
    assert err(v.check_so_add_line, so, {**part, "salable": False}, 3) == \
        "part GADGET-C is not salable"
    assert err(v.check_so_add_line, {**so, "status": 30}, part, 3) == \
        "SO SO-0008 is Complete; lines are added while Pending, In Progress or On Hold"


def test_so_issue():
    v.check_so_issue({"reference": "SO-0008", "status": 10}, [{"pk": 1}])
    assert err(v.check_so_issue, {"reference": "SO-0008", "status": 10}, []) == \
        "SO SO-0008 has no lines"


def test_so_allocate():
    so = {"pk": 79, "reference": "SO-0008", "status": 15}
    line = {"pk": 88, "order": 79, "part": 449, "quantity": 3, "allocated": 0, "shipped": 0}
    sh = {"pk": 94, "reference": "1", "order": 79, "shipment_date": None}
    item = {"pk": 631, "serial": "Q331", "part": 449, "in_stock": True, "status": 10,
            "allocated": 0}
    v.check_so_allocate(so, line, sh, [item])
    assert err(v.check_so_allocate, so, line, sh, [{**item, "status": 75}]) == \
        "cannot allocate: Q331 is quarantined, not OK"
    assert err(v.check_so_allocate, so, {**line, "allocated": 3}, sh, [item]) == \
        "1 item(s) given; line 88 needs 0 more"
    assert err(v.check_so_allocate, so, line, {**sh, "shipment_date": "2003-07-18"}, [item]) == \
        "shipment 1 has already been sent"


def test_part_description():
    p = {"description": "Acme widget, painted blue"}
    assert v.check_part_description(p, " New text ") == "New text"
    assert v.check_part_description(p, p["description"]) is None
    assert err(v.check_part_description, p, "  ") == \
        "description is empty; it is replaced, never cleared, by this tool"


def test_project_create():
    existing = [{"pk": 321, "code": "globex-garden-shed"}]
    assert v.check_project_create(" globex-garden-shed-again ",
                                  "Globex  shed, painted blue", existing) == {
        "code": "globex-garden-shed-again",
        "description": "Globex shed, painted blue"}
    assert err(v.check_project_create, "Globex-Garden-Shed", "x", existing) == \
        "project code globex-garden-shed already exists (pk 321)"
    assert err(v.check_project_create, "  ", "x", existing) == "project code is empty"
    assert err(v.check_project_create, "a" * 51, "x", existing) == \
        "project code is 51 characters; InvenTree allows 50"
    assert err(v.check_project_create, "new", "  ", existing) == \
        "description is empty"
    assert err(v.check_project_create, "new", "d" * 201, existing) == \
        "description is 201 characters; InvenTree allows 200"
