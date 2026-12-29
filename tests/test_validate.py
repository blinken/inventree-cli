"""Offline tests for the validation rules."""

import argparse
import datetime as dt

import pytest

from inventree_cli import CliError
from inventree_cli import validate as v
from inventree_cli.testing import FakeClient, refused

TODAY = dt.date(2003, 5, 14)


def err(fn, *args, **kw):
    with pytest.raises(CliError) as e:
        fn(*args, **kw)
    return str(e.value)


# -- serials and batch codes ----------------------------------------------

RANGES = ("{0!r} reads as a range, and ranges are not accepted: list each serial, or, if {0!r} "
          "is one serial, enter it in the web UI")


def test_parse_serials_refuses_ranges_and_dupes():
    assert err(v.parse_serials, "20-22") == RANGES.format("20-22")
    assert err(v.parse_serials, "5+2") == RANGES.format("5+2")
    assert err(v.parse_serials, "5+") == RANGES.format("5+")
    assert err(v.parse_serials, "~") == (
        "serial '~': the server puts the next serial in sequence in place of '~'; list each "
        "serial")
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
    base = {"pk": 401, "full_name": "X", "active": True, "trackable": False}
    assert err(v.check_part_for_stock, base, True) == \
        ("part X is not trackable, so its stock carries no serials; if it is to have them, set "
         "that flag first (`part set pk:401 --trackable`)")
    v.check_part_for_stock({**base, "active": False}, False)  # what is found of it is there
    v.check_part_for_stock(base, False)
    assert err(v.check_part_for_stock, {**base, "is_template": True}, False) == \
        "part X is a template; create stock on a variant"
    assert err(v.check_part_for_stock, {**base, "virtual": True}, False) == "part X is virtual"


def test_quantity():
    assert err(v.check_quantity, 3, ["a", "b"]) == \
        "quantity 3 does not match 2 serials"
    assert err(v.check_quantity, 0, None) == "quantity must be positive"


@pytest.mark.parametrize("text, shown", [
    ("nan", "nan"), ("inf", "inf"), ("-inf", "-inf"), ("Infinity", "inf"), ("1e999", "inf"),
])
def test_a_number_that_is_not_finite_is_refused(text, shown):
    """No comparison refuses nan, and inf passes every lower bound."""
    assert err(v.check_quantity, float(text), None) == \
        f"quantity must be a finite number, got {shown}"
    assert err(v.check_price, float(text)) == f"price must be a finite number, got {shown}"
    with pytest.raises(ValueError) as raised:
        v.finite_number(text)
    assert str(raised.value) == f"not a finite number: {text!r}"


def test_a_finite_number_is_read_as_float_reads_it():
    assert [v.finite_number(s) for s in ("2", "2.50", "-0.001", "1e3", " 7 ")] == [
        2.0, 2.5, -0.001, 1000.0, 7.0]
    assert v.check_price(0) is None and v.check_price(None) is None
    assert v.check_quantity(0.00001, None) is None
    with pytest.raises(ValueError) as raised:
        v.finite_number("two")
    assert str(raised.value) == "could not convert string to float: 'two'"


def test_finite_number_is_an_argparse_type(capsys):
    """In place of type=float: a usage error, as for text that is no number."""
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--quantity", type=v.finite_number)
    assert parser.parse_args(["--quantity", "2.5"]).quantity == 2.5
    for text in ("nan", "inf", "two"):
        with pytest.raises(SystemExit) as stopped:
            parser.parse_args(["--quantity", text])
        assert stopped.value.code == 2
        assert capsys.readouterr().err.splitlines()[-1] == (
            f"tool: error: argument --quantity: invalid finite_number value: {text!r}")


@pytest.mark.parametrize("item, free", [
    ({"quantity": 5, "allocated": 2}, 3.0),
    ({"quantity": 0.3, "allocated": 0.1}, 0.2),    # 0.19999999999999998 as floats
    ({"quantity": 0.1 + 0.2, "allocated": 0.3}, 0.0),
    ({"quantity": "2.50000", "allocated": None}, 2.5),
    ({"quantity": 4}, 4.0),
    ({"quantity": 1, "allocated": 3}, -2.0),       # over-allocated: not hidden
    # each figure as the server holds it, to five places, before they are taken apart
    ({"quantity": 1.000004, "allocated": 0.000006}, 0.99999),
])
def test_the_free_quantity_of_a_stock_item(item, free):
    assert v.free(item) == free


@pytest.mark.parametrize("text", ["20270101", "2027-W01-5", "2027-1-1", " 2027-01-01",
                                  "2027-01-01T00:00", "01/02/2027", ""])
def test_a_date_is_year_month_day_and_nothing_else(text):
    """date.fromisoformat also reads the compact and the week forms."""
    assert err(v.parse_date, text) == f"date must be YYYY-MM-DD, got {text!r}"
    assert err(v.check_not_past, text, "target date", TODAY) == \
        f"target date must be YYYY-MM-DD, got {text!r}"


def test_a_date_as_documented_is_read():
    assert v.parse_date("2027-01-08") == dt.date(2027, 1, 8)
    assert v.check_not_past("2003-05-14", "target date", TODAY) == "2003-05-14"


def test_a_field_holding_a_tab_is_refused_at_the_write():
    """The server deletes a tab or a line break from a field. The check
    leaves the text as given, and write() refuses it for every verb."""
    part = {"pk": 401, "name": "Widget", "keywords": "resistor"}
    assert v.check_field_changes(part, {"keywords": " resistor\t10k "}) == {
        "keywords": "resistor\t10k"}
    assert refused(FakeClient(**{"part/401/": part}), "part", "set", "pk:401",
                   "--keywords", "resistor\t10k") == (
        "keywords holds a tab. The server removes line breaks, tabs and control characters "
        "from text and still reports success, so this is not sent: put the text on one line")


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
        ("template 'Flow check' already has 1 result(s) on this item, the latest a FAIL (pk "
         "117); it would no longer count. Use --again for a repeat of the test")
    assert v.check_test_add(TPL, ITEM, "pass", None, prior, True) == (
        ", after 1 earlier result(s), the latest a FAIL")
    assert v.check_test_add(TPL, ITEM, "pass", None, [], False) == ""


# -- attachments ----------------------------------------------------------

def test_attachment():
    assert v.check_attachment(True, 10, "a.pdf", ["b.pdf"]) is True
    assert v.check_attachment(True, 10, "a.pdf", ["a.pdf"]) is False
    assert err(v.check_attachment, False, 0, "a.pdf", []) == "attachment file does not exist"
    assert err(v.check_attachment, True, 0, "a.pdf", []) == "attachment file is empty"
    # the tool has no limit of its own: a size the server takes is sent, and said
    assert v.check_attachment(True, 60_000_000, "a.pdf", []) is True
    assert err(v.check_attachment, True, 60_000_000, "a.pdf", [], limit_mb=10) == (
        "attachment is 60000000 bytes; the server takes at most 10 MB (10485760 bytes, its "
        "setting INVENTREE_UPLOAD_MAX_SIZE)")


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
    assert v.check_address_add(co, [], "Main Depot", "12 Example Row", " ",
                               None, True) == "Main Depot"
    assert err(v.check_address_add, co, [], " ", "12 Example Row", "AB1 2CD",
               "Anytown", True) == "address title is required"
    assert err(v.check_address_add, co, held, "main depot", "34 Example Row", "AB1 2CD",
               "Anytown", False) == \
        ("'Northwind Ltd' already has an address titled 'Main Depot' (pk 213); change it with "
         "`company address-set`, or give this one another title")
    assert err(v.check_address_add, co, held, "Works", "12 example row", "AB12CD",
               "", False) == \
        "'Northwind Ltd' already has this address (pk 213)"
    assert v.check_address_add(co, held, "Works", "12 example row", "AB12CD",
                               "Anytown", False) == "Works"
    assert v.check_address_add(co, held, "Works", "34 Example Row", "AB1 2CD",
                               "Anytown", True) == "Works"


# -- purchase orders -------------------------------------------------------

SUP = {"pk": 512, "name": "Contoso", "is_supplier": True, "active": True}


def test_po_create():
    assert v.check_po_create(SUP, "2003-07-02", TODAY) == dt.date(2003, 7, 2)
    assert v.check_po_create(SUP, None, TODAY) is None
    assert v.check_po_create(SUP, "2003-05-09", TODAY) == dt.date(2003, 5, 9)
    assert err(v.check_po_create, {**SUP, "is_supplier": False}, "2003-07-02", TODAY) == \
        ("company Contoso is not flagged as a supplier; if it is to be one, set that flag "
         "first (`company set pk:512 --supplier`)")
    assert err(v.check_po_create, {**SUP, "active": False}, "2003-07-02", TODAY) == \
        ("supplier Contoso is inactive; if it is to be used again, make it active first "
         "(`company set pk:512 --active`)")


def test_po_add_line():
    po = {"reference": "PO-0009", "status": 20, "supplier": 512}
    v.check_po_add_line(po, {"SKU": "x", "supplier": 512, "active": True}, 1)
    assert err(v.check_po_add_line, po, {"SKU": "x", "supplier": 523}, 1) == \
        "supplier part 'x' belongs to company 523, PO supplier is 512"
    assert err(v.check_po_add_line, {**po, "status": 30}, None, 1) == \
        ("PO PO-0009 is Complete; the quantities of a closed order are fixed, and it takes no "
         "new part line")
    assert err(v.check_po_add_line, po, None, 0) == "quantity must be positive"


def test_po_set():
    po = {"pk": 74, "reference": "PO-0011", "status": 20, "description": "",
          "supplier_reference": "REF-A", "order_currency": None}
    assert v.check_po_set(po, "Keep upright.", "REF-A", "USD") == \
        {"description": "Keep upright.", "order_currency": "USD"}
    assert v.check_po_set(po, None, " REF-A ", None) is None
    assert err(v.check_po_set, po, None, None, None) == "nothing to set"
    assert err(v.check_po_set, po, " ", None, None) == \
        "description is empty; this field is not emptied by this tool"
    assert err(v.check_po_set, po, "x" * 251, None, None) == \
        "description is 251 characters; InvenTree allows 250"
    # whether the server leaves a Complete order unlocked: check_correctable
    assert v.check_po_set({**po, "status": 30}, "x", None, None) == {"description": "x"}
    assert v.check_po_set({**po, "status": 30}, "x", "REF-B", None) == {
        "description": "x", "supplier_reference": "REF-B"}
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
    assert err(v.check_po_set, {**po, "status": 50}, "x", None, None, 62) == \
        "PO PO-0016 is Lost; it can only be edited while Pending, Placed or On Hold"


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
    assert err(v.check_po_issue, po, [], []) == \
        ("PO PO-0011 has no lines; add one first (`po add-line`, or `po add-extra` for what is "
         "not stock)")
    assert err(v.check_po_issue, {**po, "status": 20}, [{"pk": 1}], []) == \
        "PO PO-0011 is already Placed; there is nothing to do"
    assert err(v.check_po_issue, {**po, "status": 40}, [{"pk": 1}], []) == \
        "PO PO-0011 is Cancelled; only a Pending or On Hold order can be issued"


def test_po_complete():
    po = {"reference": "PO-0009", "status": 20}
    lines = [{"pk": 84, "sku": "TRAY-A", "quantity": 6.0, "received": 0.0}]
    assert err(v.check_po_complete, po, lines) == (
        "PO-0009 is short: line 84 TRAY-A 0 of 6 received. Receive what is missing "
        "(`po receive`); if none of it will come, cancel PO-0009 in the web UI")
    assert v.check_po_complete(po, [{**lines[0], "received": 6.0}]) == []
    assert err(v.check_po_complete, {**po, "status": 10}, []) == \
        ("PO PO-0009 is Pending; only a Placed order can be completed; issue it first "
         "(`po issue`)")


def test_what_is_short_is_worded_one_way():
    """An order, or a build, that has less than it asks for: refused, let
    through by the flag, or past letting through."""
    given = {"word": "received", "rest": "come", "cure": "Receive it"}
    short = [v.short_line({"pk": 12, "sku": "TRAY-10", "quantity": 5.0}, 3.0, "received",
                          "TRAY-10"),
             v.short_line({"pk": 13, "quantity": 0.5, "part_detail": {"name": "Wire"}}, None,
                          "received"),
             v.short_line({"pk": 14, "quantity": 1.0, "part": None}, 0.0, "received")]
    listed = ("line 12 TRAY-10 3 of 5 received; line 13 Wire 0 of 0.5 received; line 14 (no part) "
              "0 of 1 received")
    assert v.short_note(short) == f", short: {listed}"
    assert v.short_note([]) == ""
    assert v.check_short("PO-0007", [], False, done=True, **given) == []
    assert v.check_short("PO-0007", [], True, done=False, **given) == []
    assert v.check_short("PO-0007", short, True, done=True, **given) == short
    assert err(v.check_short, "PO-0007", short, False, done=True, **given) == (
        f"PO-0007 is short: {listed}. Receive it; if the rest will not come, give "
        "--accept-short to close the order without it")
    # the flag is not named where it would be refused
    assert err(v.check_short, "PO-0007", short, False, done=False, **given) == (
        f"PO-0007 is short: {listed}. Receive it; if none of it will come, cancel PO-0007 in "
        "the web UI")
    assert err(v.check_short, "PO-0007", short, True, done=False, **given) == (
        "nothing has been received on PO-0007; cancel it in the web UI")
    # nothing can be done about it, and a build is finished
    assert err(v.check_short, "BO-0007", ["4 of 5 completed"], False, done=True,
               word="completed", rest="be made", close="finish the build") == (
        "BO-0007 is short: 4 of 5 completed; if the rest will not be made, give --accept-short "
        "to finish the build without it")


def test_po_receive():
    po = {"pk": 73, "reference": "PO-0014", "status": 20}
    line = {"pk": 85, "order": 73, "sku": "TRAY-A", "quantity": 12.0, "received": 5.0}
    part = {"pk": 414, "name": "KNOB", "active": True, "trackable": False}
    args = (po, line, part)
    v.check_po_receive(*args, 7)
    assert err(v.check_po_receive, *args, 8) == \
        ("line 85 TRAY-A: 5 of 12 received; 8 more would over-receive; if the supplier "
         "delivered more than was ordered, give --allow-over")
    assert err(v.check_po_receive, *args, 0) == "quantity must be positive"
    assert err(v.check_po_receive, {**po, "status": 30}, line, part, 1) == \
        "PO PO-0014 is Complete; stock is received only against a Placed order"
    assert err(v.check_po_receive, po, {**line, "order": 74}, part, 1) == \
        "line 85 is not on PO PO-0014"
    tracked = {**part, "trackable": True}
    two = ["Q301", "Q302"]
    v.check_po_receive(po, line, tracked, 2, two)
    v.check_po_receive(po, line, tracked, 2)
    assert err(v.check_po_receive, po, line, tracked, 3, two) == \
        "quantity 3 does not match 2 serials"
    assert err(v.check_po_receive, *args, 2, two) == \
        ("part KNOB is not trackable, so its stock carries no serials; if it is to have them, "
         "set that flag first (`part set pk:414 --trackable`)")
    v.check_po_receive(po, line, {**part, "active": False}, 1)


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
    lines = [json.loads(line) for line in log.read_text().splitlines()]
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
        ("part PROBE is not flagged testable; if it is to be tested, set that flag first "
         f"(`part set pk:{PART['pk']} --testable`)")
    assert err(v.check_template_add, PART, "x", "", {}, "pass,,fail", []) == \
        "choices must be a comma-separated list without empty entries"
    assert err(v.check_template_add, PART, "x", "", {}, "pass,pass", []) == \
        "choices contains duplicates"


def test_template_set():
    assert v.check_template_set(EXISTING[0], "see sketch B", {"requires_attachment": True,
                                "required": True}, None) == {
        "description": "see sketch B", "requires_attachment": True}
    assert v.check_template_set(EXISTING[0], "Shake it.", {}, "pass, fail") == {}
    assert err(v.check_template_set, EXISTING[0], None, {}, "") == \
        "choices is empty"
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
        "build BO-0004 is Complete; allocation needs Pending or Production or On Hold"
    assert err(v.check_build_allocate, BUILD, {**LINE, "build": 79}, PEGS, None, None, BOM) == \
        "build line 86 is not on build BO-0004"
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "part": 423,
               "part_detail": {"name": "CLIP"}}, None, None, BOM) == \
        "stock item 612 is part CLIP, line 86 needs PEG-RED, and CLIP is not a substitute for it"
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "in_stock": False}, None, None, BOM) == \
        "stock item 612 is not in stock"
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "status": 75,
               "status_text": "Quarantined"}, None, None, BOM) == \
        "stock item 612 is quarantined, not OK"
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
            "stock item 612 is part PEG-BLUE, line 86 needs PEG-RED, and PEG-BLUE is not a " \
            "substitute for it"
    assert err(v.check_build_allocate, BUILD, LINE, item, None, None, BOM, variant=True) == \
        "stock item 612 is part PEG-BLUE, line 86 needs PEG-RED, and PEG-BLUE is not a " \
        "substitute for it"


def test_build_allocate_trackable():
    line = {**LINE, "trackable": True}
    out = {"pk": 633, "serial": "Q311", "build": 72, "is_building": True, "quantity": 1.0}
    assert err(v.check_build_allocate, BUILD, line, PEGS, None, None, BOM) == \
        "line 86 PEG-RED is trackable; give --output (the build output the item goes into)"
    assert v.check_build_allocate(BUILD, line, PEGS, None, out, BOM) == 2.0
    assert err(v.check_build_allocate, BUILD, line, PEGS, 3.0, out, BOM) == \
        ("output Q311 takes 2 more on line 86 PEG-RED (0 of 2 allocated, BOM 2 per unit); "
         "cannot allocate 3")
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
    assert v.check_build_allocate(BUILD, line, PEGS, 0.7, out, bom) == 0.7
    assert err(v.check_build_allocate, BUILD, line, PEGS, 2.8, out, bom) == \
        ("output Q311 takes 2.1 more on line 86 PEG-RED (0 of 2.1 allocated, BOM 3 x 0.7 per "
         "unit); cannot allocate 2.8")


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
        "stock pk 615 already carries batch 'LOT-XY'; --replace puts the new one in its place"
    assert v.check_batch_assign({**RECEIVED, "batch": "LOT-XY"}, "LOT-AB", True) == "LOT-AB"
    assert v.check_batch_assign({**RECEIVED, "batch": "LOT-AB"}, "LOT-AB", True) is None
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
        "shows it; add to it with --append, or edit it in the web UI")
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
        "stock pk 618 is with a customer, not in stock"
    assert err(v.check_stock_split, {**item, "is_building": True}, 3) == \
        "stock pk 618 is in production, not in stock"
    assert err(v.check_stock_split, {**item, "serial": "Q311"}, 3) == \
        "stock pk 618 is serialised; a serialised item cannot be split"
    assert err(v.check_stock_split, {**item, "location": None}, 3) == \
        "stock pk 618 has no location; give --location for the new item"
    v.check_stock_split({**item, "location": None}, 3, located=True)


def test_build_create():
    part = {"pk": 435, "name": "GADGET-A", "active": True, "assembly": True, "trackable": True}
    assert v.check_build_create(part, 7, "2003-07-02", " keep upright ", TODAY) == "keep upright"
    assert v.check_build_create(part, 7, None, "keep upright", TODAY) == "keep upright"
    assert err(v.check_build_create, {**part, "assembly": False}, 7, None, "n", TODAY) == \
        "part GADGET-A is not an assembly, which a build order needs; if it is to be built from " \
        "other parts, set that flag first (`part set pk:435 --assembly`)"
    assert err(v.check_build_create, {**part, "active": False}, 7, None, "n", TODAY) == \
        "part GADGET-A is inactive; if it is to be used again, make it active first " \
        "(`part set pk:435 --active`)"
    assert err(v.check_build_create, part, 0, None, "n", TODAY) == "quantity must be positive"
    assert err(v.check_build_create, part, 1.5, None, "n", TODAY) == \
        "part GADGET-A is trackable; quantity must be a whole number"
    assert v.check_build_create(part, 7, "2003-04-28", "n", TODAY) == "n"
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
        ("part GADGET is not an assembly; if it is to have a BOM, set that flag first (`part "
         "set pk:441 --assembly`)")
    assert err(v.check_bom_add, {**asm, "locked": True}, sub, 6, "", []) == \
        ("part GADGET is locked, which marks a design that is not to change; its BOM cannot be "
         "changed. If it is to change, `part set pk:441 --unlocked` lifts the lock and --locked "
         "puts it back")
    assert err(v.check_bom_add, asm, {**sub, "component": False}, 6, "", []) == \
        ("part SPROCKET is not flagged as a component; if it is to go into other parts, set "
         "that flag first (`part set pk:442 --component`)")
    assert err(v.check_bom_add, asm, {**sub, "pk": 441}, 6, "", []) == \
        "an assembly cannot be on its own BOM"
    assert err(v.check_bom_add, asm, sub, 0, "", []) == "quantity must be positive"
    assert err(v.check_bom_add, asm, {**sub, "trackable": True}, 6, "", []) == (
        "SPROCKET: trackable, so the server would make GADGET trackable too, and "
        "every assembly using it. If that is meant, set that flag first (`part set pk:441 "
        "--trackable`)")
    assert err(v.check_bom_add, asm, sub, 6, "",
               [{"pk": 452, "sub_part": 442, "quantity": 6.0}]) == \
        ("SPROCKET is already on the BOM of GADGET (line 452, quantity 6); if a second "
         "line is meant, give --again")


def test_part_create():
    like = {"pk": 443, "name": "WIDGET-A", "active": True, "category": 244,
            "component": True, "purchaseable": True, "salable": True,
            "trackable": False, "testable": True, "assembly": False, "consumable": False,
            "units": ""}
    assert v.check_part_create(" WIDGET-B ", "Widget  painted blue", like, []) == {
        "name": "WIDGET-B", "description": "Widget painted blue",
        "category": 244, "component": True, "purchaseable": True, "salable": True,
        "trackable": False, "testable": True, "assembly": False, "consumable": False,
        "units": "", "is_template": False, "virtual": False}
    assert v.check_part_create("SPROCKET", "A sprocket", {**like, "testable": False}, [],
                               testable=True)["testable"] is True
    assert v.check_part_create("SPROCKET", "A sprocket", {**like, "testable": False},
                               [])["testable"] is False
    assert err(v.check_part_create, "WIDGET-A", "d", like, [{"pk": 443}]) == \
        ("part 'WIDGET-A' already exists (pk 443); a part that shares a name needs an IPN of "
         "its own: give --ipn")
    assert err(v.check_part_create, " ", "d", like, []) == "part name is empty"
    assert err(v.check_part_create, "WIDGET-B", " ", like, []) == \
        "part description is empty"
    # one that is retired, or in no category, is still a pattern
    assert "active" not in v.check_part_create("WIDGET-B", "d", {**like, "active": False}, [])
    assert v.check_part_create("WIDGET-B", "d", {**like, "category": None},
                               [])["category"] is None
    assert err(v.check_part_create, "WIDGET-B", "d", {**like, "is_template": True}, []) == \
        ("pattern part WIDGET-A is a template; use --variant-of to make a variant of it")


def test_supplier_part_add():
    co = {"pk": 534, "name": "Wingtip", "is_supplier": True, "is_manufacturer": True, "active": True}
    part = {"pk": 444, "name": "WIDGET-B", "active": True, "purchaseable": True}
    assert v.check_supplier_part_add(co, part, None, [], True) == "WIDGET-B"
    assert v.check_supplier_part_add(co, part, " GDG-7 ", []) == "GDG-7"
    assert err(v.check_supplier_part_add, {**co, "is_supplier": False}, part, None, []) == \
        ("company Wingtip is not flagged as a supplier; if it is to be one, set that flag first "
         "(`company set pk:534 --supplier`)")
    assert err(v.check_supplier_part_add, {**co, "is_manufacturer": False}, part, None, [], True) == \
        ("company Wingtip is not flagged as a manufacturer; if it is to be one, set that flag first "
         "(`company set pk:534 --manufacturer`)")
    assert err(v.check_supplier_part_add, co, {**part, "purchaseable": False}, None, []) == \
        ("part WIDGET-B is not purchaseable; if it is to be bought, set that flag first "
         "(`part set pk:444 --purchaseable`)")
    held = [{"pk": 536, "part": 444, "SKU": "X"}]
    assert err(v.check_supplier_part_add, co, part, None, held) == \
        ("Wingtip already supplies WIDGET-B (supplier part 536, 'X'); give --sku to record "
         "another number")
    assert v.check_supplier_part_add(co, part, "Y", held) == "Y"
    assert err(v.check_supplier_part_add, co, part, "x", held) == \
        "Wingtip already has a supplier part 'x' (pk 536, part 444)"
    assert err(v.check_supplier_part_add, co, part, None,
               [{"pk": 536, "part": 443, "SKU": "widget-b"}]) == \
        "Wingtip already has a supplier part 'WIDGET-B' (pk 536, part 443)"


def test_location_create():
    like = {"pk": 207, "name": "Shelf East", "pathstring": "Annexe/Shelf East",
            "parent": 201, "structural": False, "external": False, "location_type": None,
            "description": "Open shelves"}
    sib = [like]
    # a neighbour's description is its own: it is not copied
    assert v.check_location_create(" Shelf West ", None, like, sib) == {
        "name": "Shelf West", "description": "", "parent": 201,
        "structural": False, "external": False, "location_type": None}
    assert v.check_location_create("Shelf West", "Top shelf", like, sib)["description"] == "Top shelf"
    assert err(v.check_location_create, "shelf east", None, like, sib) == \
        "location Annexe/Shelf East already exists (pk 207)"
    assert err(v.check_location_create, " ", None, like, sib) == "location name is empty"
    assert err(v.check_location_create, "Shelf/West", None, like, sib) == \
        "location name must not contain '/'; it separates the path"
    # what is given goes before what is copied
    assert v.check_location_create("Shelf West", None, like, sib, settings={
        "structural": True, "external": None, "location_type": 21}) == {
        "name": "Shelf West", "description": "", "parent": 201,
        "structural": True, "external": False, "location_type": 21}
    # under a place that is named, or at the top, the server's defaults hold
    assert v.check_location_create("Shelf West", None, None, [], parent=207) == {
        "name": "Shelf West", "description": "", "parent": 207}
    assert v.check_location_create("Yard", "Outside", None, [], settings={
        "structural": None, "external": True, "location_type": None}) == {
        "name": "Yard", "description": "Outside", "parent": None, "external": True}


def test_a_new_location_that_is_there_as_asked_is_told_from_a_clash():
    held = {"pk": 208, "name": "Shelf West", "pathstring": "Annexe/Shelf West", "parent": 201,
            "description": "Bolts", "structural": False, "external": False,
            "location_type": None}
    assert err(v.check_location_create, "Shelf West", "Bolts", None, [held], parent=201) == \
        "location Annexe/Shelf West is already there as asked (pk 208)"
    assert err(v.check_location_create, "Shelf West", "Nuts", None, [held], parent=201) == \
        "location Annexe/Shelf West already exists (pk 208)"
    assert err(v.check_location_create, "Shelf West", "Bolts", None, [held], parent=201,
               settings={"structural": True}) == \
        "location Annexe/Shelf West already exists (pk 208)"


def test_moving_a_place_out_to_the_top_level():
    held = {"pk": 208, "name": "Shelf West", "parent": 201}
    asked = {"name": None, "parent": None}
    assert v.check_tree_changes(held, asked, top_level=True) == {"parent": None}
    assert v.check_tree_changes(held, {"name": "Bay"}, top_level=True) == {
        "name": "Bay", "parent": None}
    # there already: no change
    assert v.check_tree_changes({**held, "parent": None}, asked, top_level=True) is None
    assert v.check_tree_changes(held, {"name": "Shelf West", "parent": 202}) == {"parent": 202}
    assert err(v.check_tree_changes, held, asked) == "nothing to set"


def test_a_move_says_what_goes_with_it():
    held = {"pk": 208, "sublocations": 40, "items": 1200}
    assert v.move_text(held, None, "Stores") == (
        "; it moves from the top level to under Stores with 40 sub-location(s) and 1200 "
        "stock item(s)")
    assert v.move_text(held, "Stores", None) == (
        "; it moves from under Stores to the top level with 40 sub-location(s) and 1200 "
        "stock item(s)")
    category = {"pk": 242, "subcategories": 0, "part_count": 12}
    assert v.move_text(category, "Boards", "Old boards", v.CATEGORY_HOLDS) == (
        "; it moves from under Boards to under Old boards with 0 sub-category(ies) and 12 "
        "part(s)")
    # a record that does not say how many it holds is not said to hold none
    assert v.move_text({"pk": 208}, "Stores", None) == (
        "; it moves from under Stores to the top level")


def test_supplier_part_assign():
    item = {"pk": 621, "part": 446, "supplier_part": None, "purchase_order": None}
    sp = {"pk": 538, "part": 446, "SKU": "GDG-7"}
    assert v.check_supplier_part_assign(item, sp) == 538
    assert v.check_supplier_part_assign({**item, "supplier_part": 538}, sp) is None
    assert err(v.check_supplier_part_assign, {**item, "supplier_part": 449}, sp) == \
        "stock pk 621 already links supplier part 449; --replace puts the new one in its place"
    assert v.check_supplier_part_assign({**item, "supplier_part": 449}, sp, replace=True) == 538
    assert err(v.check_supplier_part_assign, item, {**sp, "part": 447}) == \
        "supplier part 'GDG-7' is for part 447, not 446"
    assert err(v.check_supplier_part_assign, {**item, "purchase_order": 73}, sp) == \
        "stock pk 621 was received on a purchase order; its supplier part comes from the order line"
    # and that is not lifted by replacing, so it is said before --replace is
    assert err(v.check_supplier_part_assign, {**item, "purchase_order": 73, "supplier_part": 449},
               sp) == \
        "stock pk 621 was received on a purchase order; its supplier part comes from the order line"


def test_stock_move():
    item = {"pk": 624, "quantity": 9.0, "location": 211}
    assert v.check_stock_move(item, {"pk": 212}) is True
    assert v.check_stock_move(item, {"pk": 211}) is False
    assert err(v.check_stock_move, {**item, "sales_order": 78}, {"pk": 212}) == \
        "stock pk 624 is on a sales order, not in stock"
    assert v.check_stock_move({**item, "is_building": True}, {"pk": 212}) is True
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
    # sent with the space: the server reads 1m2 as 1.2 m
    for given, as_sent in (("2 m\u00b2", "2 m\u00b2"), ("2 m^2", "2 m^2"), ("1m2", "1 m2"),
                           ("1 mm^3", "1 mm^3"), ("5\u00b5m", "5 \u00b5m"), ("25'", "25 '"),
                           ('3"', '3 "'), ("10%", "10 %"), ("90 \u00b0", "90 \u00b0")):
        assert v.check_pack_quantity(given) == as_sent
    assert v.check_pack_quantity("1" * 25) == "1" * 25
    assert err(v.check_pack_quantity, "1" * 26) == (
        "pack quantity is 26 characters; InvenTree allows 25")
    for bad in ("", "0", "m", "-1 m", "5 m per box", "2 500", "1,000", "10/5", "1e3", "2*m",
                "1 m/s", "1 m^4", "1 m 2", "3 m2 5"):
        assert err(v.check_pack_quantity, bad) == (
            f"pack quantity {bad!r} is not a positive number with an optional unit, "
            "e.g. '100' or '1 m'")


# -- part flags, sales orders, build life cycle ---------------------------

def test_set_testable():
    assert v.check_set_testable({"name": "P", "active": True, "testable": False}) is True
    assert v.check_set_testable({"name": "P", "active": True, "testable": True}) is False
    assert err(v.check_set_testable, {"pk": 448, "name": "P", "active": False}) == \
        ("part P is inactive; if it is to be used again, make it active first (`part set "
         "pk:448 --active`)")


SO = {"reference": "SO-0003", "status": 10, "description": "", "target_date": None,
      "customer_reference": ""}


def test_so_set():
    assert v.check_so_set(SO, " Globex order ", "2003-07-18", None, TODAY) == \
        {"description": "Globex order", "target_date": "2003-07-18"}
    assert v.check_so_set({**SO, "description": "Globex order"}, "Globex order", None,
                          None, TODAY) is None


def test_so_set_refusals():
    # its state is check_correctable's to judge, and a past date is taken
    assert v.check_so_set({**SO, "status": 20}, "x", None, None, TODAY) == {"description": "x"}
    assert v.check_so_set(SO, None, "2003-05-09", None, TODAY) == {"target_date": "2003-05-09"}
    assert err(v.check_so_set, SO, " ", None, None, TODAY) == \
        "description is empty; this field is not emptied by this tool"
    assert err(v.check_so_set, SO, None, None, None, TODAY) == "nothing to set"


BO7 = {"pk": 73, "reference": "BO-0007", "status": 10, "quantity": 3,
       "completed": 0, "notes": "Keep upright."}


def test_build_issue():
    v.check_build_issue(BO7)
    assert err(v.check_build_issue, {**BO7, "status": 20}) == \
        "build BO-0007 is already Production; there is nothing to do"
    v.check_build_issue({**BO7, "notes": " "})


def test_build_add_outputs():
    b = {**BO7, "status": 20}
    part = {"name": "GADGET-B", "trackable": True}
    assert v.check_build_add_outputs(b, part, ["Q322", "Q323"],
                                     [{"serial": "Q321"}]) == 2
    assert err(v.check_build_add_outputs, BO7, part, ["Q322"], []) == \
        "build BO-0007 is Pending; outputs are created on an issued (Production) build; issue " \
        "it first (`build issue`)"
    assert err(v.check_build_add_outputs, b, part, ["Q321"],
               [{"serial": "Q321"}]) == "already an output of BO-0007: Q321"
    assert err(v.check_build_add_outputs, b, part, ["Q322", "Q323", "Q324"],
               [{"serial": "Q321"}]) == \
        "3 serials given; BO-0007 has room for 2 more output(s)"
    assert err(v.check_build_add_outputs, b, {"pk": 436, "name": "X", "trackable": False},
               ["Q322"], []) == \
        "part X is not trackable, so its outputs carry no serials; give --quantity in place of " \
        "--serials, or if each unit is to have a serial, set that flag first (`part set pk:436 " \
        "--trackable`)"


TPLS = [{"pk": 1, "test_name": "Look over", "enabled": True, "required": True},
        {"pk": 2, "test_name": "Shake", "enabled": True, "required": True},
        {"pk": 3, "test_name": "Optional", "enabled": True, "required": False}]
OUT = {"pk": 641, "serial": "Q322", "build": 73, "is_building": True}


def test_build_complete_outputs():
    b = {**BO7, "status": 20}
    ok = {641: [{"pk": 1, "template": 1, "result": True, "date": "2003-07-10"},
                {"pk": 2, "template": 2, "result": True, "date": "2003-07-10"}]}
    assert v.check_build_complete_outputs(b, [OUT], TPLS, ok) == ""
    missing = {641: [{"pk": 1, "template": 1, "result": True, "date": "2003-07-10"}]}
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS, missing) == \
        "outputs not tested: Q322: no pass for Shake. `test add` records the result of a test " \
        "once it has been made"
    retest = {641: ok[641] + [{"pk": 9, "template": 1, "result": False,
                               "date": "2003-07-12"}]}
    assert err(v.check_build_complete_outputs, b, [OUT], TPLS, retest) == \
        "outputs not tested: Q322: no pass for Look over. `test add` records the result of a " \
        "test once it has been made"
    assert err(v.check_build_complete_outputs, b, [{**OUT, "is_building": False}],
               TPLS, ok) == "stock Q322 is not an incomplete output of build BO-0007"
    assert v.check_build_complete_outputs(b, [OUT], TPLS[2:], ok) == \
        "the part has no required tests; 1 template(s) are optional or disabled"


def test_build_finish():
    b = {**BO7, "status": 20, "completed": 3}
    lines = [{"pk": 87, "part_detail": {"name": "Peg"}, "quantity": 4,
              "allocated": 4, "consumed": 0}]
    v.check_build_finish(b, lines, [])
    assert err(v.check_build_finish, b, lines, [OUT]) == \
        "BO-0007 has 1 output(s) still in production: Q322. One that is made is completed " \
        "(`build complete-outputs`), one that failed is scrapped (`build scrap-outputs`), and " \
        "one that was never made is deleted in the web UI"
    assert err(v.check_build_finish, {**b, "completed": 2}, lines, []) == \
        "BO-0007 is short: 2 of 3 completed. Make what is missing (`build add-outputs`); if " \
        "the rest will not be made, give --accept-short to finish the build without it"
    short = [{**lines[0], "allocated": 3}]
    assert err(v.check_build_finish, b, short, []) == \
        "lines not fully allocated: line 87 Peg 3/4. Allocate the rest with `build allocate`"


# -- certificate inputs ----------------------------------------------------

def test_part_ipn():
    part = {"pk": 448, "name": "GADGET-B", "IPN": ""}
    assert v.check_part_ipn(part, " GADGET-B ", [part]) == "GADGET-B"
    assert v.check_part_ipn({**part, "IPN": "GADGET-B"}, "GADGET-B", []) is None
    assert err(v.check_part_ipn, {**part, "IPN": "X1"}, "GADGET-B", []) == \
        "part GADGET-B already has IPN 'X1'; --replace puts the new one in its place"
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
    assert v.check_shipment_notes({**so, "status": 30}, sh, None, "x") == "<p>x</p>"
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
    """The way out is given in the prefixes the kind takes, as they are typed."""
    said = ("supplier part '1234567' is ambiguous: SKU matches pk 541 (KNOB-B), and pk "
            "1234567 is something else. Use ")
    args = ([CONTOSO_SP], OTHER, "supplier part", "1234567", "SKU")
    assert err(v.resolve_bare, *args) == said + "pk:<n>"
    assert err(v.resolve_bare, *args, prefixes=("sku:<SKU>",)) == said + "pk:<n> or sku:<SKU>"
    assert err(v.resolve_bare, *args, prefixes=("ipn:<IPN>", "name:<name>")) == (
        said + "pk:<n>, ipn:<IPN> or name:<name>")


def test_resolve_bare_not_found_names_what_was_tried():
    assert err(v.resolve_bare, [], None, "supplier part", "1234567", "SKU") == \
        "supplier part '1234567' not found (tried as SKU or pk)"
    assert err(v.resolve_bare, [], None, "location", "Shelf 9", "name or path") == \
        "location 'Shelf 9' not found (tried as name or path)"
    # a number with a zero in front is not written as a pk is, and is not tried as one
    assert err(v.resolve_bare, [], None, "stock item", "000123", "serial") == \
        "stock item '000123' not found (tried as serial)"


@pytest.mark.parametrize("text, pk", [
    ("12", 12), ("0", 0), ("1234567", 1234567),
    ("012", None), ("00", None), ("", None), ("12a", None), ("-12", None), ("+12", None),
    ("1_2", None), (" 12", None), ("1.0", None), ("²", None), ("١٢", None), ("１２", None),  # noqa: RUF001
])
def test_a_pk_is_written_in_plain_digits_with_no_zero_in_front(text, pk):
    """int() also reads 012, 1_2 and the digits of other scripts as 12."""
    assert v.as_pk(text) == pk


def test_resolve_bare_several_natural_matches():
    a, b = {"pk": 1, "name": "X"}, {"pk": 2, "name": "X"}
    assert err(v.resolve_bare, [a, b], None, "part", "X", "IPN or name") == \
        "part 'X' is ambiguous (2 matches): pk 1: X; pk 2: X. Use pk:<n>"


# -- sales order create, lines, allocation --------------------------------

def test_so_create():
    cust = {"pk": 531, "name": "Acme Ltd", "is_customer": True, "active": True}
    v.check_so_create(cust, "2003-05-20", TODAY)
    assert err(v.check_so_create, {**cust, "is_customer": False}, "2003-05-20", TODAY) == \
        "company Acme Ltd is not flagged as a customer; if it is to be one, set that " \
        "flag first (`company set pk:531 --customer`)"
    v.check_so_create(cust, None, TODAY)
    v.check_so_create(cust, "2003-05-09", TODAY)


def test_so_add_line():
    so = {"reference": "SO-0008", "status": 10}
    part = {"pk": 449, "name": "GADGET-C", "active": True, "salable": True, "trackable": True}
    v.check_so_add_line(so, part, 3)
    assert err(v.check_so_add_line, so, part, 2.5) == \
        "part GADGET-C is trackable; quantity must be a whole number"
    assert err(v.check_so_add_line, so, {**part, "salable": False}, 3) == \
        "part GADGET-C is not salable; if it is to be sold, set that flag " \
        "first (`part set pk:449 --salable`)"
    assert err(v.check_so_add_line, {**so, "status": 30}, part, 3) == \
        ("SO SO-0008 is Complete; the quantities of a closed order are fixed, and it takes no "
         "new part line")
    assert err(v.check_so_add_line, {**so, "status": 40}, part, 3) == \
        "SO SO-0008 is Cancelled; it can only be edited while Pending, In Progress or On Hold"


def test_so_issue():
    v.check_so_issue({"reference": "SO-0008", "status": 10}, [{"pk": 1}])
    assert err(v.check_so_issue, {"reference": "SO-0008", "status": 10}, []) == \
        "SO SO-0008 has no lines; add one first (`so add-line`, or `so add-extra` for what is " \
        "not stock)"
    v.check_so_issue({"reference": "SO-0008", "status": 10}, [], [{"pk": 89}])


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
        "description is empty; this field is not emptied by this tool"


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
    assert v.check_project_create("new", None, existing) == {"code": "new"}
    held = [{"pk": 322, "code": "ACME-ANVIL", "description": "Anvils"}]
    assert err(v.check_project_create, "ACME-ANVIL", "Anvils", held) == \
        "project code ACME-ANVIL is already there as asked (pk 322)"
    assert err(v.check_project_create, "ACME-ANVIL", None, held) == \
        "project code ACME-ANVIL is already there as asked (pk 322)"
    assert err(v.check_project_create, "ACME-ANVIL", "Hammers", held) == \
        "project code ACME-ANVIL already exists (pk 322)"


def test_an_inactive_project_code_is_said_to_be():
    assert v.project_code_text({"code": "GLOBEX-SHED", "active": False}) == \
        ", project code GLOBEX-SHED (inactive)"
    assert v.project_code_text({"code": "GLOBEX-SHED", "active": True}) == \
        ", project code GLOBEX-SHED"
    # a server that does not say
    assert v.project_code_text({"code": "GLOBEX-SHED"}) == ", project code GLOBEX-SHED"


# -- one situation worded one way on every noun ----------------------------

def test_a_date_that_is_past_is_noted_and_not_refused():
    assert v.iso_date(None, "target date") is None
    assert v.iso_date("2003-05-09", "target date") == "2003-05-09"
    assert err(v.iso_date, "9 May 2003", "target date") == \
        "target date must be YYYY-MM-DD, got '9 May 2003'"
    assert v.past_note("2003-05-09", today=TODAY) == "; target date 2003-05-09 is in the past"
    assert v.past_note("2003-05-14", today=TODAY) == ""
    assert v.past_note(None, today=TODAY) == ""


def test_a_price_below_zero_is_a_credit_and_only_where_the_server_takes_one():
    assert err(v.check_price, -1.0) == "price must not be negative"
    v.check_price(-1.0, credit=True)
    assert err(v.check_price, float("nan"), credit=True) == \
        "price must be a finite number, got nan"
    assert err(v.check_price, float("-inf"), credit=True) == \
        "price must be a finite number, got -inf"


BELOW_ZERO = ("; the order's total is then below zero, and the server takes no change to the "
              "order itself until a line is altered")


def test_a_credit_is_called_one_and_said_where_it_turns_the_total():
    order = {"pk": 40, "total_price": 100.0, "order_currency": "EUR"}
    assert v.credit_note(order, 50.0, 1, "EUR") == ""
    assert v.credit_note(order, None, 1, "EUR") == ""
    assert v.credit_note(order, -50.0, 2, "EUR") == ", a credit"
    assert v.credit_note(order, -50.0, 3, "EUR") == ", a credit" + BELOW_ZERO
    # the total is not known, or is in some other currency, or the order names none
    assert v.credit_note({**order, "total_price": None}, -500.0, 1, "EUR") == ", a credit"
    assert v.credit_note(order, -500.0, 1, "USD") == ", a credit"
    assert v.credit_note({**order, "order_currency": None}, -500.0, 1, "EUR",
                         company={"currency": "EUR"}) == ", a credit" + BELOW_ZERO
    assert v.credit_note({**order, "order_currency": None}, -500.0, 1, "EUR") == ", a credit"
    # a line that is changed is in the total already, with its discount
    line = {"quantity": 1, "price": -90.0, "price_currency": "EUR"}
    assert v.credit_note(order, -150.0, 1, "EUR", line=line) == ", a credit"
    assert v.credit_note(order, -200.0, 1, "EUR", line=line) == ", a credit" + BELOW_ZERO
    assert v.credit_note(order, -200.0, 1, "EUR", line={**line, "price_currency": "USD"}) == \
        ", a credit"
    halved = {"quantity": 1, "price": 100.0, "price_currency": "EUR", "discount": 50}
    assert v.credit_note(order, -100.0, 1, "EUR", line=halved) == ", a credit"
    assert v.credit_note(order, -101.0, 1, "EUR", line={**halved, "discount": 0}) == \
        ", a credit" + BELOW_ZERO


def test_a_price_is_in_the_currency_of_its_own_record_before_the_configured_one():
    order, supplier = {"order_currency": "USD"}, {"currency": "SEK"}
    assert v.price_currency("CHF", "GBP", order, supplier) == "CHF"
    assert v.price_currency(None, "GBP", order, supplier) == "USD"
    assert v.price_currency(None, "GBP", {"order_currency": ""}, supplier) == "SEK"
    assert v.price_currency(None, "GBP", None, supplier) == "SEK"
    assert v.price_currency(None, "GBP", {}, None) == "GBP"
    assert v.price_currency(None, None, {}, {}) is None
    assert err(v.price_currency, " ", "GBP", order, supplier) == "--currency is empty"


def test_a_price_is_shown_with_its_currency():
    assert v.price_text(5.0, "USD") == "5 USD"
    assert v.price_text(-0.000001, "EUR") == "-0.000001 EUR"
    assert v.price_text(5.0, None) == "5 in the default currency of the server"


OPEN = {10, 15, 25}
CORRECTING = {"names": v.SO_STATUS, "what": "SO", "open_statuses": OPEN,
              "setting": "SALESORDER_EDIT_COMPLETED_ORDERS", "also": (20,)}


def order_in(status):
    return {"pk": 79, "reference": "SO-0008", "status": status}


def test_a_closed_order_is_corrected_where_the_server_allows_it():
    assert v.check_correctable(order_in(15), **CORRECTING) == ""
    assert v.check_correctable(order_in(20), **CORRECTING) == " (Shipped)"
    assert v.check_correctable(order_in(30), unlocked="True", **CORRECTING) == " (Complete)"
    assert v.check_correctable(order_in(30), unlocked=True, **CORRECTING) == " (Complete)"
    assert err(v.check_correctable, order_in(30), unlocked="False", **CORRECTING) == (
        "SO SO-0008 is Complete, and this server locks a completed order: its setting "
        "SALESORDER_EDIT_COMPLETED_ORDERS is off. If the order is to be corrected, an "
        "administrator turns that on first")
    assert err(v.check_correctable, order_in(30), **CORRECTING) == (
        "SO SO-0008 is Complete, and this server may lock a completed order: its setting "
        "SALESORDER_EDIT_COMPLETED_ORDERS cannot be read. Correct the order in the web UI")
    assert err(v.check_correctable, order_in(40), unlocked="True", **CORRECTING) == (
        "SO SO-0008 is Cancelled; it can only be edited while Pending, In Progress, Shipped "
        "or On Hold")
    po = {**CORRECTING, "names": v.PO_STATUS, "what": "PO", "open_statuses": v.PO_OPEN,
          "also": ()}
    assert err(v.check_correctable, order_in(50), **po) == (
        "PO SO-0008 is Lost; it can only be edited while Pending, Placed or On Hold")


def test_a_closed_order_takes_no_new_quantity():
    fixed = "; the quantities of a closed order are fixed, and it takes no new part line"
    assert v.check_correctable(order_in(10), quantities=True, **CORRECTING) == ""
    assert err(v.check_correctable, order_in(20), quantities=True, **CORRECTING) == \
        "SO SO-0008 is Shipped" + fixed
    assert err(v.check_correctable, order_in(30), quantities=True, unlocked="True",
               **CORRECTING) == "SO SO-0008 is Complete" + fixed


def test_a_further_line_for_a_part_says_which_line_is_there():
    lines = [{"pk": 31, "part": 541, "quantity": 5.0, "purchase_price": 2.5,
              "purchase_price_currency": "USD"},
             {"pk": 32, "part": 542, "quantity": 9.0}]
    assert v.further_line_note(lines, 543, 5) == ""
    assert v.further_line_note(lines, 541, 3) == (
        "; the order already has line 31 for this part (5)")
    priced = {"price_field": "purchase_price"}
    assert v.further_line_note(lines, 541, 5, 2.5, "USD", **priced) == (
        "; the order already has line 31 for this part (5), identical")
    assert v.further_line_note(lines, 541, 5, 2.5, "EUR", **priced) == (
        "; the order already has line 31 for this part (5)")
    # left to the server, the currency cannot be compared and is not held against it
    assert v.further_line_note(lines, 541, 5, 2.5, None, **priced) == (
        "; the order already has line 31 for this part (5), identical")
    assert v.further_line_note(lines, 541, 5, 3, "USD", **priced) == (
        "; the order already has line 31 for this part (5)")
    assert v.further_line_note(lines, 542, 9, **priced) == (
        "; the order already has line 32 for this part (9), identical")
    # a line that carries no price, as on a transfer order
    assert v.further_line_note(lines, 542, 9) == (
        "; the order already has line 32 for this part (9), identical")
    several = [*lines, {"pk": 33, "part": 541, "quantity": 3.0}]
    assert v.further_line_note(several, 541, 3) == (
        "; the order already has lines 31, 33 for this part (5, 3), line 33 identical")


ATTENTION, DAMAGED, RETURNED, QUARANTINED = (
    {"pk": pk, "status": status} for pk, status in ((1, 50), (2, 55), (3, 85), (4, 75)))


def test_stock_is_released_under_a_concession_in_three_states():
    check = v.common.check_concession
    assert check(None, None) is None
    assert [check(s, "MRB-7") for s in ("attention", "Damaged", " returned ")] == [50, 55, 85]
    together = ("--accept-status and --concession go together: the status accepted and the "
                "reference of the record that says why")
    assert [err(check, *given) for given in (("damaged", None), (None, "MRB-7"),
                                             ("damaged", " "))] == [together] * 3
    assert err(check, "quarantined", "MRB-7") == (
        "status 'quarantined' cannot be accepted under concession; only attention, damaged "
        "or returned stock can be")
    used = v.common.concession_used
    assert used([ATTENTION], 50) is True
    assert used([ATTENTION], 55) is False
    assert used([ATTENTION], None) is False


def test_stock_that_a_concession_could_release_is_refused_with_the_way_on():
    assert v.not_ok("stock pk 3", RETURNED) == (
        "stock pk 3 is returned, not OK; if a recorded decision releases it, give "
        "--accept-status returned --concession <its reference>")
    assert v.not_ok("stock pk 4", QUARANTINED) == "stock pk 4 is quarantined, not OK"
    assert v.not_ok("stock pk 3", RETURNED, 55) == (
        "stock pk 3 is returned; only OK or damaged stock is accepted here")
    assert v.not_ok("stock pk 3", {**RETURNED, "status": 10}) is None
    assert v.not_ok("stock pk 3", RETURNED, 85) is None


def test_what_is_retired_is_named_with_the_way_back_as_a_condition():
    assert v.inactive("supplier Acme", "company set pk:512 --active") == (
        "supplier Acme is inactive; if it is to be used again, make it active first "
        "(`company set pk:512 --active`)")
    assert v.inactive_note({"active": False}) == "; the part is inactive"
    assert v.inactive_note({"active": True}) == v.inactive_note({}) == ""


def test_an_order_that_is_not_running_says_how_it_is_started():
    assert v.issue_first({"status": 10}, "so") == "; issue it first (`so issue`)"
    assert v.issue_first({"status": 25}, "build") == (
        "; it was stopped on purpose. Once that is settled, `build issue` takes it off hold")
    assert v.issue_first({"status": 15}, "so") == v.issue_first({"status": 40}, "so") == ""
    assert err(v.check_status, order_in(25), {15}, v.SO_STATUS, "SO", "completing it",
               noun="so") == (
        "SO SO-0008 is On Hold; completing it needs In Progress; it was stopped on purpose. "
        "Once that is settled, `so issue` takes it off hold")
    assert err(v.check_status, order_in(25), {15}, v.SO_STATUS, "SO", "completing it") == (
        "SO SO-0008 is On Hold; completing it needs In Progress")


def test_a_step_already_taken_is_refused_and_said_to_be_taken():
    order = {"reference": "PO-0014", "status": 20, "issue_date": "2003-05-20"}
    assert v.already_done("PO", order, v.PO_STATUS, "issued", "issue_date") == (
        "PO PO-0014 is already Placed, issued 2003-05-20; there is nothing to do")
    assert v.already_done("PO", {**order, "issue_date": None}, v.PO_STATUS, "issued",
                          "issue_date") == (
        "PO PO-0014 is already Placed; there is nothing to do")
    assert v.already_done("build", {"reference": "BO-0018", "status": 40},
                          v.BUILD_STATUS) == (
        "build BO-0018 is already Complete; there is nothing to do")


def test_a_part_is_a_substitute_on_the_rule_the_server_uses():
    line = {"sub_part": 401, "allow_variants": False, "substitutes": [{"pk": 7, "part": 402}],
            "sub_part_detail": {"trackable": False}}
    assert v.is_substitute(line, {"pk": 402}) is True
    assert v.is_substitute(line, {"pk": 403}) is False
    assert v.is_substitute({**line, "substitutes": None}, {"pk": 402}) is False
    # one that differs in being trackable does not count
    assert v.is_substitute(line, {"pk": 402, "trackable": True}) is False
    # a variant of a substitute, only where the line allows variants
    assert v.is_substitute(line, {"pk": 404}, variant_of={402}) is False
    assert v.is_substitute({**line, "allow_variants": True}, {"pk": 404},
                           variant_of={402}) is True
    assert v.substitute_note(401, "CHIP") == ", a substitute for part 401 CHIP"


def test_a_quantity_the_server_would_round_is_refused():
    v.check_line_quantity(0.00001)
    assert err(v.check_line_quantity, 0.000001) == (
        "quantity 0.000001 has more than five decimal places, the most the server holds")
    assert err(v.check_line_quantity, 0) == "quantity must be positive"
    assert err(v.check_line_quantity, float("nan")) == \
        "quantity must be a finite number, got nan"


@pytest.mark.parametrize("text", ["2026-0015", "2026-15", "10-10", "0010-20", "10-020", "A1-5"])
def test_a_serial_with_a_hyphen_that_cannot_be_a_range_is_a_serial(text):
    assert v.common.parse_serials(f"{text}, Q301") == [text, "Q301"]


@pytest.mark.parametrize("text", ["1-10", "0-5", "2025-2026", "10 - 20", "5+3", "5+"])
def test_what_reads_as_a_range_is_refused_with_a_way_to_enter_it(text):
    assert err(v.common.parse_serials, text) == (
        f"{text!r} reads as a range, and ranges are not accepted: list each serial, or, if "
        f"{text!r} is one serial, enter it in the web UI")


def test_the_sign_for_the_next_serial_is_refused():
    assert err(v.common.parse_serials, "Q30~") == (
        "serial 'Q30~': the server puts the next serial in sequence in place of '~'; list "
        "each serial")


def test_serials_are_stated_with_their_count():
    assert v.serials_text(["2026-0015"]) == "1 serial(s) 2026-0015"
    assert v.serials_text(["Q301", "Q302"]) == "2 serial(s) Q301, Q302"


OWNERS = [{"pk": 61, "owner_model": "group", "name": "Purchasing"},
          {"pk": 62, "owner_model": "group", "name": "alice"},
          {"pk": 63, "owner_model": "user", "name": "alice"},
          {"pk": 64, "owner_model": "user", "name": "bob"}]


@pytest.mark.parametrize("ref, pk", [
    ("purchasing", 61), ("group:Purchasing", 61), ("alice", 62), ("user:Alice", 63),
    (" user: bob ", 64)])
def test_an_owner_is_a_group_unless_it_is_said_to_be_a_user(ref, pk):
    assert v.pick_owner(OWNERS, ref)["pk"] == pk


@pytest.mark.parametrize("ref, message", [
    ("Purch", "owner group 'Purch' not found; groups: 'Purchasing', 'alice'"),
    ("Bob", "owner group 'Bob' not found; groups: 'Purchasing', 'alice'; a user is given as "
            "user:bob"),
    ("group:bob", "owner group 'bob' not found; groups: 'Purchasing', 'alice'"),
    ("user:carol", "owner user 'carol' not found; users: 'alice', 'bob'"),
    ("user:", "owner 'user:' is empty"),
    (" ", "owner group '' not found; groups: 'Purchasing', 'alice'"),
])
def test_an_owner_that_is_not_there_is_refused(ref, message):
    assert err(v.pick_owner, OWNERS, ref) == message


def test_an_owner_refusal_does_not_list_a_whole_staff():
    users = [{"pk": n, "owner_model": "user", "name": f"user{n}"} for n in range(12)]
    assert err(v.pick_owner, users, "user:carol") == (
        "owner user 'carol' not found; users: 'user0', 'user1', 'user2', 'user3', 'user4', "
        "'user5', 'user6', 'user7', 'user8', 'user9' and 2 more")
    twice = [{"pk": n, "owner_model": "user", "name": "Alice Smith"} for n in (1, 2)]
    assert err(v.pick_owner, twice, "user:alice smith") == (
        "owner user 'alice smith' is ambiguous; users: 'Alice Smith', 'Alice Smith'")
    assert err(v.pick_owner, [], "Stores") == "owner group 'Stores' not found; groups: none"


def test_a_record_is_as_asked_when_every_value_given_is_its_own():
    held = {"pk": 9, "name": " Bay ", "quantity": "5.00000", "price": 2.5, "note": None,
            "active": True}
    assert v.same_values(held, {"name": "Bay", "quantity": 5, "price": "2.500000"}) is True
    assert v.same_values(held, {"note": "", "link": None}) is True
    assert v.same_values(held, {"active": True}) is True
    assert v.same_values(held, {"active": 1}) is False
    assert v.same_values(held, {"name": "bay"}) is False
    assert v.same_values(held, {"quantity": 5.1}) is False
    assert v.same_values(held, {"link": "https://inventree.example"}) is False
    # a number is a number only where one side holds it as one
    assert v.same_values({"SKU": "7"}, {"SKU": "007"}) is False
    assert v.same_values({"SKU": "1_0"}, {"SKU": "10"}) is False


def test_text_added_to_a_note_leaves_the_rest_as_it_is():
    held = '<h2>Plan</h2><p>cut</p><img src="/media/notes/a.png">'
    assert v.add_to_note(held, " Unit 3 reworked \n a < b") == (
        held + "<p>Unit 3 reworked </p><p> a &lt; b</p>")
    assert v.add_to_note(None, "first") == "<p>first</p>"
    # the end of the note is that text already
    assert v.add_to_note("<p>cut</p><p>Unit 3 reworked</p>", "Unit 3 reworked") is None
    assert v.add_to_note("Unit 3 reworked", "Unit 3 reworked") is None
    assert v.add_to_note("cut<p>glued</p>", "glued") is None
    # and here only the end of its last line is
    assert v.add_to_note("<p>not reworked</p>", "reworked") == (
        "<p>not reworked</p><p>reworked</p>")
    assert err(v.add_to_note, held, "  ") == "--append is empty; say what to add"
    assert err(v.add_to_note, held, "expression (x)") == \
        "the server removes 'expression(' from a note; reword it"
    assert err(v.add_to_note, "<p>" + "x" * 49990 + "</p>", "y") == \
        "the note is longer than 50000 characters as stored"


@pytest.mark.parametrize("content, more", [
    (None, False), ("<p>a</p>\n<p>b<br>c</p>", False), ("a &lt;b&gt; c", False),
    ("<p>a <strong>b</strong></p>", True), ("<h2>a</h2>", True),
    ('<p style="text-align:center">a</p>', True), ("<ul><li>a</li></ul>", True),
])
def test_a_note_that_is_more_than_paragraphs(content, more):
    assert v.has_formatting(content) is more


def held_file(**over):
    return {"pk": 159, "filename": "drawing.pdf", "file_size": 27, **over}


def test_a_file_of_the_same_name_is_the_same_file_or_a_clash():
    says = "drawing.pdf is already attached to WIDGET-A (attachment 159, same name"
    unknown = says + "; the size could not be compared)"
    assert v.check_same_file([held_file()], 27, "drawing.pdf", "WIDGET-A") == (
        says + " and size; the content was not compared)")
    assert v.check_same_file([held_file(file_size=0)], 27, "drawing.pdf", "WIDGET-A") == unknown
    assert v.check_same_file([{"pk": 159, "filename": "drawing.pdf"}], 27, "drawing.pdf",
                             "WIDGET-A") == unknown
    # the server cleans an SVG as it stores it
    assert v.check_same_file([held_file(filename="Plan.SVG")], 30, "Plan.SVG", "WIDGET-A") == (
        "Plan.SVG is already attached to WIDGET-A (attachment 159, same name; the size could "
        "not be compared)")
    assert err(v.check_same_file, [held_file(file_size=4)], 27, "drawing.pdf", "WIDGET-A") == (
        "drawing.pdf is already attached to WIDGET-A with other content (attachment 159 is 4 "
        "bytes, this file 27). Nothing is replaced: give this one another name with --as")
    # stored under a cleaned name, and one of two that is the same
    assert v.check_same_file([held_file(file_size=4, filename="a_b.pdf"),
                              held_file(pk=160, filename="a_b.pdf")], 27, "a b.pdf",
                             "WIDGET-A") == (
        "a b.pdf is already attached to WIDGET-A as a_b.pdf (attachment 160, same name and "
        "size; the content was not compared)")


def test_a_large_file_is_said_to_be_one():
    assert v.size_note(50 * 1024 * 1024) == ""
    assert v.size_note(61_200_000) == ", file of 61.2 MB"


def test_an_attachment_saved_before_is_known_by_its_name_and_size():
    at = {"pk": 159, "attachment": "/media/drawing.pdf", "filename": "drawing.pdf",
          "file_size": 27}
    assert v.already_saved(at, 27) is True
    assert v.already_saved(at, 26) is False
    assert v.already_saved({**at, "file_size": 0}, 0) is False
    assert v.already_saved({**at, "file_size": None}, 27) is False


@pytest.mark.parametrize("model", ["stock.stockitem", "order.purchaseorder", "part.bomitem",
                                   "build.build", "company.address", "pricing.partpricing"])
def test_the_history_of_a_record_can_be_read(model):
    v.check_read_history("audit/", {"model_type": model})
    v.check_read_history("audit/12/", {"model_type": model})
    v.check_read_history("part/", {})


@pytest.mark.parametrize("params", [
    {}, {"model_type": "auth.user"}, {"model_type": "users.ruleset"},
    {"model_type": "common.inventreesetting"}, {"model_type": "plugin.pluginsetting"},
    # the server also takes a bare name or a number here, which could be any of those
    {"model_type": "stockitem"}, {"model_type": "4"}, {"model_type": "part"},
    {"model_type": "stock.stockitem.x"}, {"model_type": "stock."},
])
def test_the_history_of_anything_else_is_not(params):
    assert err(v.check_read_history, "audit/", params) == (
        "audit/ is read for one type of record: give --param model_type=<app>.<model>, with "
        "part, stock, order, build, company or pricing as the app, e.g. stock.stockitem")


SOLD = [{"pk": 91, "item": 605, "quantity": 10.0, "order": 72,
         "order_detail": {"reference": "SO-0012"}, "shipment_detail": {"reference": "1"}},
        {"pk": 92, "item": 605, "quantity": 5.0, "order": 73,
         "order_detail": {"reference": "SO-0013"}, "shipment_detail": {"reference": "2"}}]


def test_a_return_says_which_shipments_lose_their_record_of_the_item():
    assert v.lost_allocations([]) is None
    assert v.lost_allocations(SOLD[:1]) == (
        "warning: the server removes this item from the record of the sales order shipment it "
        "went out on (SO-0012 shipment 1; 1 allocation(s)); the write log keeps them")
    assert v.lost_allocations([*SOLD, SOLD[0]]) == (
        "warning: the server removes this item from the record of the sales order shipment it "
        "went out on (SO-0012 shipment 1, SO-0013 shipment 2; 3 allocation(s)); the write log "
        "keeps them")
    bare = [{"pk": 93, "item": 605, "order": 72, "shipment": None}]
    assert v.lost_allocations(bare) == (
        "warning: the server removes this item from the record of the sales order shipment it "
        "went out on (sales order pk 72; 1 allocation(s)); the write log keeps them")
    assert v.consumed_note({"consumed_by": 405}) == \
        "; the build's consumed quantity is not reduced"
    assert v.consumed_note({"consumed_by": None}) == ""


# -- one wording for one situation -------------------------------------------

def test_a_flag_that_is_missing_is_named_with_the_command_that_sets_it():
    """As a condition, and without --apply: the flag says what a site uses
    the record for."""
    assert v.flag_first({"pk": 401}, "be sold", "salable") == (
        "; if it is to be sold, set that flag first (`part set pk:401 --salable`)")
    maker = {"pk": 512, "name": "Contoso", "is_manufacturer": False}
    said = "company Contoso is not flagged as a manufacturer"
    assert err(v.check_company_role, maker, "manufacturer") == (
        f"{said}; if it is to be one, set that flag first (`company set pk:512 --manufacturer`)")
    assert err(v.check_company_role, maker, "manufacturer", write=False) == said
    v.check_company_role({**maker, "is_manufacturer": True}, "manufacturer")
    assert v.not_trackable({"pk": 401, "name": "WIDGET", "full_name": "W-1 | WIDGET"}) == (
        "part W-1 | WIDGET is not trackable, so its stock carries no serials; if it is to have "
        "them, set that flag first (`part set pk:401 --trackable`)")


def test_a_new_line_has_a_price_or_says_that_it_has_none():
    v.check_new_price(None, None)
    v.check_new_price(5, "EUR")
    v.check_new_price(-5, "EUR", credit=True)
    assert err(v.check_new_price, -5, "EUR") == "price must not be negative"
    assert err(v.check_new_price, 5, " ") == "--currency is empty"
    assert err(v.check_new_price, None, "EUR") == (
        "--currency is given without --price; a line with no price takes no currency")
    assert v.cost_text(None, None) == "with no price"
    assert v.cost_text(5.0, "EUR") == "at 5 EUR"
    assert v.cost_text(5.0, None) == "at 5 in the default currency of the server"


def test_the_quantities_of_a_closed_order_stay_and_a_cancelled_one_is_not_edited():
    order = {"reference": "SO-0012", "status": 20}
    fixed = ("the quantities of a closed order are fixed, and it takes no new part line")
    assert v.check_correctable(order, **v.SO_CORRECTABLE) == " (Shipped)"
    assert err(v.check_correctable, order, **v.SO_CORRECTABLE, quantities=True) == (
        f"SO SO-0012 is Shipped; {fixed}")
    gone = {**order, "status": 40}
    assert err(v.check_correctable, gone, **v.SO_CORRECTABLE) == (
        "SO SO-0012 is Cancelled; it can only be edited while Pending, In Progress, Shipped or "
        "On Hold")
    # Shipped is not named to someone who wants another line
    assert err(v.check_correctable, gone, **v.SO_CORRECTABLE, quantities=True) == (
        "SO SO-0012 is Cancelled; it can only be edited while Pending, In Progress or On Hold")


def test_the_latest_result_of_a_test_is_the_last_of_them():
    """The server writes a time in its own zone, so times are compared and
    not text."""
    early = {"pk": 7, "template": 1, "date": "2003-10-26T02:30:00+02:00"}
    late = {"pk": 6, "template": 1, "date": "2003-10-26T02:10:00+01:00"}
    undated = {"pk": 9, "template": 1, "date": None}
    other = {"pk": 8, "template": 2, "date": "2004-01-01"}
    assert v.results_of({"pk": 1}, [late, other, early, undated]) == [undated, early, late]
