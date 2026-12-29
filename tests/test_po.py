"""Purchase orders: what each verb reads, refuses and would send."""

import datetime as dt
import json

import pytest

from inventree_cli import CliError
from inventree_cli import validate as v
from inventree_cli.config import Config
from inventree_cli.testing import FakeClient, run

from support import Recorder, applied, lost, refusal, sent

GLOBEX = {"pk": 512, "name": "Globex", "is_supplier": True, "active": True, "currency": "USD"}
PO = {"pk": 73, "reference": "PO-0014", "status": 20, "status_text": "Placed", "supplier": 512,
      "supplier_name": "Globex", "order_currency": None, "target_date": None,
      "issue_date": None, "description": "", "supplier_reference": ""}
PART = {"pk": 401, "name": "WIDGET", "active": True, "trackable": False, "virtual": False}
SUPPLIER_PART = {"pk": 541, "SKU": "WIDGET-1", "supplier": 512, "part": 401, "active": True,
                 "pack_quantity_native": 1.0}
LINE = {"pk": 85, "order": 73, "sku": "WIDGET-1", "part": 541, "quantity": 12.0,
        "received": 5.0, "purchase_price": 1.5, "purchase_price_currency": "USD",
        "notes": "", "target_date": None}
EXTRA = {"pk": 89, "order": 73, "reference": "Carriage", "quantity": 1.0, "price": 9.0,
         "price_currency": "USD", "notes": ""}
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}


def server(po=None, **more):
    """Canned answers for one order of Globex's with one line and one extra
    line. `po` changes fields of the order."""
    order = {**PO, **(po or {})}

    def orders(reference=None, **_):
        return [order] if reference in (None, order["reference"]) else []
    return {"order/po/": orders, "order/po/73/": order,
            "order/po-line/": [LINE], "order/po-extra-line/": [EXTRA],
            "company/": [GLOBEX], "company/512/": GLOBEX,
            "company/part/": [SUPPLIER_PART], "company/part/541/": SUPPLIER_PART,
            "part/401/": PART, "stock/location/": [SHELF], **more}


def site(**settings):
    return Config(server="https://inventree.example", token="unused", log=None, **settings)


def err(fn, *args, **kw):
    with pytest.raises(CliError) as e:
        fn(*args, **kw)
    return str(e.value)


def target(capsys, *argv, data=None):
    """The line of the plan that says what a command would do."""
    run(FakeClient(**(data or server())), *argv)
    return capsys.readouterr().out.splitlines()[0]


# -- the currency of a price ------------------------------------------------------

ADD_LINE = ("po", "add-line", "PO-0014", "--supplier-part", "WIDGET-1", "--quantity", "2",
            "--price", "1.5")
ADD_EXTRA = ("po", "add-extra", "PO-0014", "--reference", "Carriage", "--quantity", "1",
             "--price", "9")


def test_the_currency_of_a_price_is_the_one_given_then_the_orders_then_the_sites():
    order = {"order_currency": "EUR"}
    assert v.po_price_currency("GBP", "CHF", order, GLOBEX) == "GBP"
    assert v.po_price_currency(None, "CHF", order, GLOBEX) == "EUR"
    assert v.po_price_currency(None, None, order, GLOBEX) == "EUR"
    assert v.po_price_currency(None, "CHF", {"order_currency": None}, GLOBEX) == "USD"
    assert v.po_price_currency(None, "CHF", {"order_currency": ""}, {"currency": ""}) == "CHF"
    assert v.po_price_currency(None, None, {"order_currency": ""}, {"currency": ""}) is None
    assert v.po_price_currency(None, None, {}, None) is None
    assert err(v.po_price_currency, " ", "CHF", order, GLOBEX) == "--currency is empty"


@pytest.mark.parametrize("argv, field", [(ADD_LINE, "purchase_price_currency"),
                                         (ADD_EXTRA, "price_currency")])
def test_a_price_without_a_currency_is_in_the_orders(argv, field):
    assert sent(*argv, data=server({"order_currency": "EUR"}))[3][field] == "EUR"
    # an order without one of its own is in its supplier's
    assert sent(*argv, data=server())[3][field] == "USD"
    assert sent(*argv, data=server(), config=site(currency="CHF"))[3][field] == "USD"
    assert sent(*argv, data=server(**{"company/512/": {**GLOBEX, "currency": ""}}),
                config=site(currency="CHF"))[3][field] == "CHF"
    assert sent(*argv, "--currency", "GBP", data=server(),
                config=site(currency="CHF"))[3][field] == "GBP"
    assert refusal(*argv, "--currency", "", data=server()) == "--currency is empty"


def test_the_supplier_is_read_for_its_currency_only_where_nothing_else_says():
    def reads(data, *more, config=None):
        c = FakeClient(config=config, **data)
        seen = []
        held = c.data["company/512/"]
        c.data["company/512/"] = lambda: seen.append("company/512/") or held
        run(c, *ADD_LINE, *more)
        return seen

    assert reads(server()) == ["company/512/"]
    assert reads(server({"order_currency": "EUR"})) == []
    assert reads(server(), "--currency", "GBP") == []
    assert reads(server(), config=site(currency="CHF")) == ["company/512/"]


# -- a line without a price ---------------------------------------------------------

UNPRICED = {**LINE, "purchase_price": None, "purchase_price_currency": "GBP"}


def test_a_line_may_be_added_before_its_price_is_known(capsys):
    assert sent(*ADD_LINE[:-2], data=server()) == (
        "po.add-line", "POST", "order/po-line/",
        {"order": 73, "part": 541, "quantity": 2.0, "notes": "", "auto_pricing": False,
         "merge_items": False})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  PO PO-0014 (Globex, Placed): line WIDGET-1 x 2 with no price; the order "
        "already has line 85 for this part (12)")
    assert sent(*ADD_EXTRA[:-2], data=server()) == (
        "po.add-extra", "POST", "order/po-extra-line/",
        {"order": 73, "reference": "Carriage", "quantity": 1.0})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  PO PO-0014 (Globex, Placed): extra line 'Carriage' x 1 with no price")


def test_a_currency_without_a_price_is_refused():
    message = ("--currency is given without --price; a line with no price takes no currency")
    assert refusal(*ADD_LINE[:-2], "--currency", "EUR", data=server()) == message
    assert refusal(*ADD_EXTRA[:-2], "--currency", "EUR", data=server()) == message
    assert err(v.check_po_add_line, PO, SUPPLIER_PART, 2, None, "EUR") == message
    assert err(v.check_po_add_extra, PO, "Carriage", 1, None, "EUR") == message
    assert refusal(*ADD_LINE[:-2], "--currency", "", data=server()) == "--currency is empty"


def test_the_first_price_of_a_line_is_in_the_currency_of_the_order():
    """A line made without a price holds the server's default currency,
    which a price sent alone would be taken to be in (1.7.7 source,
    2026-12-26). A price that is replaced keeps its currency."""
    argv = ("po", "set-line", "PO-0014", "--line", "85", "--price", "5")
    sent_back = {"order": 73, "part": 541, "auto_pricing": False, "purchase_price": 5.0}
    assert sent(*argv, data=server(**{"order/po-line/": [UNPRICED]}))[3] == {
        **sent_back, "purchase_price_currency": "USD"}
    assert sent(*argv, "--currency", "EUR", data=server(**{"order/po-line/": [UNPRICED]}))[3] == {
        **sent_back, "purchase_price_currency": "EUR"}
    assert sent(*argv, data=server({"order_currency": "EUR"}))[3] == sent_back
    extra = ("po", "set-extra", "PO-0014", "--line", "89", "--price", "5")
    unpriced = {**EXTRA, "price": None, "price_currency": "GBP"}
    assert sent(*extra, data=server(**{"order/po-extra-line/": [unpriced]}))[3] == {
        "order": 73, "price": 5.0, "price_currency": "USD"}
    assert sent(*extra, data=server({"order_currency": "EUR"}))[3] == {"order": 73, "price": 5.0}
    assert refusal(*extra, "--currency", "", data=server()) == "--currency is empty"


def test_an_issue_says_how_many_lines_have_no_price(capsys):
    pending = {"status": 10, "status_text": "Pending"}
    free = {**EXTRA, "price": 0.0}
    data = server(pending, **{"order/po-line/": [LINE, UNPRICED],
                              "order/po-extra-line/": [free, {**EXTRA, "price": None}]})
    assert target(capsys, "po", "issue", "PO-0014", data=data) == (
        "target:  PO PO-0014 (Globex, Pending) -> Placed; 2 line(s) have no price")
    assert v.unpriced_note([LINE], [free]) == ""
    assert v.unpriced_note([UNPRICED], []) == "; 1 line(s) have no price"


# -- project code -----------------------------------------------------------------

CODES = {"project-code/": [{"pk": 302, "code": "PRJ-A"}, {"pk": 303, "code": "302"}],
         "project-code/302/": {"pk": 302, "code": "PRJ-A"}}
CREATE = ("po", "create", "--supplier", "Globex")


def test_a_new_order_takes_its_project_code_by_code(capsys):
    data = server(**CODES)
    assert sent(*CREATE, "--project-code", "PRJ-A", data=data) == (
        "po.create", "POST", "order/po/",
        {"supplier": 512, "reference": "NEXT-1", "description": "", "supplier_reference": "",
         "responsible": 1, "project_code": 302})
    assert sent(*CREATE, "--project-code", "pk:303", data={
        **data, "project-code/303/": {"pk": 303, "code": "302"}})[3]["project_code"] == 303
    capsys.readouterr()
    assert target(capsys, *CREATE, "--project-code", "PRJ-A", data=data) == (
        "target:  new PO NEXT-1 for Globex (pk 512), project code PRJ-A")


def test_a_project_code_that_is_not_active_is_named_as_such_and_shown_to_the_policy(capsys):
    shed = {"pk": 304, "code": "GLOBEX-SHED", "active": False}
    data = server(**{"project-code/": [shed]})
    assert target(capsys, *CREATE, "--project-code", "GLOBEX-SHED", data=data) == (
        "target:  new PO NEXT-1 for Globex (pk 512), project code GLOBEX-SHED (inactive)")
    assert told(*CREATE, "--project-code", "GLOBEX-SHED", data=data) == {
        "supplier": GLOBEX, "project_code": shed}
    assert told(*CREATE) == {"supplier": GLOBEX}


def test_a_project_code_that_names_none_or_two_is_refused():
    data = server(**CODES)
    assert refusal(*CREATE, "--project-code", "PRJ-Z", data=data) == (
        "project code 'PRJ-Z' not found (tried as code)")
    assert refusal(*CREATE, "--project-code", "999", data=data) == (
        "project code '999' not found (tried as code or pk)")
    assert refusal(*CREATE, "--project-code", "302", data=data) == (
        "project code '302' is ambiguous: code matches pk 303 (302), and pk 302 is "
        "PRJ-A. Use pk:<n>")
    assert refusal(*CREATE, "--project-code", "", data=data) == (
        "project code reference '' is empty")


# -- lines --------------------------------------------------------------------------

class Paged(FakeClient):
    """Cuts a list at the limit it was asked with, as the server's pages do."""

    def list(self, url, /, limit=200, **params):
        return super().list(url, limit=limit, **params)[:limit]


def many_lines():
    lines = [{**LINE, "pk": 5000 + n, "sku": f"WIDGET-{n}"} for n in range(230)]
    lines[10]["sku"] = lines[220]["sku"] = "WIDGET-X"
    return server(**{"order/po-line/": lines})


def test_a_line_past_the_two_hundredth_is_found():
    c = Paged(Recorder(), **many_lines())
    run(c, "po", "set-line", "PO-0014", "--line", "5225", "--notes", "spare")
    assert c.policy.seen[0][1]["url"] == "order/po-line/5225/"


def test_a_sku_on_two_lines_is_refused_however_far_apart_they_are():
    with pytest.raises(CliError) as e:
        run(Paged(**many_lines()), "po", "set-line", "PO-0014", "--line", "WIDGET-X",
            "--notes", "spare")
    assert str(e.value) == ("PO-0014 has 2 lines with SKU 'WIDGET-X' (pk 5010, 5220): give "
                            "the one meant as pk:<n>")


def test_a_line_is_named_by_pk_or_sku_and_a_prefix_says_which():
    other = {**LINE, "pk": 86, "sku": "85"}
    data = server(**{"order/po-line/": [LINE, other]})
    argv = ("po", "set-line", "PO-0014", "--notes", "spare", "--line")
    assert refusal(*argv, "85", data=data) == (
        "PO-0014 has 2 lines with pk or SKU '85' (pk 85, 86): give the one meant as pk:<n>")
    assert sent(*argv, "pk:85", data=data)[2] == "order/po-line/85/"
    assert sent(*argv, "sku:85", data=data)[2] == "order/po-line/86/"
    assert sent(*argv, "WIDGET-1", data=data)[2] == "order/po-line/85/"
    assert refusal(*argv, "pk:87", data=data) == "PO-0014 has no line with pk 87"
    assert refusal(*argv, "pk:x", data=data) == "line pk must be numeric, got 'x'"
    assert refusal(*argv, "ipn:85", data=data) == (
        "line 'ipn:85': the prefix ipn: does not apply to a line. Use pk: or sku:, or no "
        "prefix")


def test_an_extra_line_is_named_by_its_pk():
    argv = ("po", "set-extra", "PO-0014", "--price", "10", "--line")
    change = ("po.set-extra", "PATCH", "order/po-extra-line/89/", {"order": 73, "price": 10.0})
    assert sent(*argv, "89", data=server()) == change
    assert sent(*argv, "pk:89", data=server()) == change
    assert refusal(*argv, "88", data=server()) == "PO-0014 has no extra line with pk 88"
    assert refusal(*argv, "Carriage", data=server()) == (
        "extra line 'Carriage': an extra line is named by its pk alone, as <n> or pk:<n>")


def test_a_line_whose_supplier_part_is_gone_is_refused_by_name():
    data = server(**{"order/po-line/": [{**LINE, "part": None}]})
    message = ("line 85 of PO-0014 has no supplier part: it was deleted after the line was "
               "made. Give the line one in the web UI")
    assert refusal("po", "receive", "PO-0014", "--line", "85", "--quantity", "1",
                   "--location", "Stores/Shelf", data=data) == message
    assert refusal("po", "set-line", "PO-0014", "--line", "85", "--notes", "spare",
                   data=data) == message
    assert err(v.check_po_line_part, PO, {**LINE, "part": None}) == message
    assert v.check_po_line_part(PO, LINE) is None


# -- po list ------------------------------------------------------------------------

def asked(*argv, data=None):
    c = FakeClient(**(data or server()))
    run(c, *argv)
    return c.lists


def test_po_list_asks_the_server_for_what_the_flags_say(capsys):
    assert asked("po", "list", "--open") == [
        ("order/po/", {"ordering": "-reference", "outstanding": "true"})]
    assert asked("po", "list", "--no-target-date") == [
        ("order/po/", {"ordering": "-reference", "has_target_date": "false"})]
    # the server's filter is "after", so the day before is asked for
    assert asked("po", "list", "--since", "2003-03-01") == [
        ("order/po/", {"ordering": "-reference", "created_after": "2003-02-28"})]
    assert asked("po", "list", "--late") == [
        ("order/po/", {"ordering": "-reference", "has_target_date": "true"})]


def test_po_list_filters_the_answer_again(capsys):
    """A server ignores a filter it does not know."""
    rows = [{**PO, "pk": 71, "reference": "PO-0012", "status": 30, "status_text": "Complete",
             "creation_date": "2003-02-27", "target_date": "2003-03-07",
             "complete_date": "2003-03-09"},
            {**PO, "pk": 72, "reference": "PO-0013", "creation_date": "2003-03-01",
             "target_date": "2003-03-14", "overdue": True},
            {**PO, "creation_date": "2003-03-02"}]

    def listed(*flags):
        run(FakeClient(**{"order/po/": rows}), "po", "list", *flags)
        return [line.split()[1] for line in capsys.readouterr().out.splitlines()[1:]]

    assert listed() == ["PO-0012", "PO-0013", "PO-0014"]
    assert listed("--open") == ["PO-0013", "PO-0014"]
    assert listed("--no-target-date") == ["PO-0014"]
    assert listed("--since", "2003-03-01") == ["PO-0013", "PO-0014"]
    assert listed("--late") == ["PO-0012", "PO-0013"]


def test_po_list_since_takes_a_date_and_nothing_else():
    assert refusal("po", "list", "--since", "yesterday") == (
        "--since must be YYYY-MM-DD, got 'yesterday'")
    assert refusal("po", "list", "--since", "2003-3-1") == (
        "--since must be YYYY-MM-DD, got '2003-3-1'")
    assert refusal("po", "list", "--since", "") == "--since must be YYYY-MM-DD, got ''"


def test_late_orders_are_looked_for_among_all_of_them(capsys):
    """--limit cuts what is shown, not what is searched."""
    rows = [{**PO, "pk": n, "reference": f"PO-{n:04d}", "target_date": "2003-03-14",
             "overdue": n < 3} for n in range(250, 0, -1)]
    c = Paged(**{"order/po/": rows})
    run(c, "po", "list", "--late")
    out, errors = capsys.readouterr()
    assert [line.split()[1] for line in out.splitlines()[1:]] == ["PO-0002", "PO-0001"]
    assert errors == ""
    run(c, "po", "list", "--late", "--limit", "1")
    out, errors = capsys.readouterr()
    assert [line.split()[1] for line in out.splitlines()[1:]] == ["PO-0002"]
    assert errors == "warning: 2 results, showing 1 (raise --limit)\n"
    # a script gets all of them, unless it asked for fewer
    rows[:] = [{**row, "overdue": True} for row in rows]
    run(c, "po", "list", "--late", "--json")
    assert len(json.loads(capsys.readouterr().out)) == 250
    run(c, "po", "list", "--late", "--json", "--limit", "2")
    assert [row["reference"] for row in json.loads(capsys.readouterr().out)] == [
        "PO-0250", "PO-0249"]


# -- po set -------------------------------------------------------------------------

LOCK = "settings/global/PURCHASEORDER_EDIT_COMPLETED_ORDERS/"
COMPLETE = {"status": 30, "status_text": "Complete"}


LOCKED = ("PO PO-0014 is Complete, and this server locks a completed order: its setting "
          "PURCHASEORDER_EDIT_COMPLETED_ORDERS is off. If the order is to be corrected, an "
          "administrator turns that on first")
UNKNOWN = ("PO PO-0014 is Complete, and this server may lock a completed order: its setting "
           "PURCHASEORDER_EDIT_COMPLETED_ORDERS cannot be read. Correct the order in the web UI")
FIXED = ("PO PO-0014 is Complete; the quantities of a closed order are fixed, and it takes no "
         "new part line")


def test_a_complete_order_can_be_corrected_only_where_the_server_allows(capsys):
    """The invoice comes after the last receipt has completed the order."""
    corrections = [
        (("po", "set", "PO-0014", "--description", "Invoice INV-0001", "--currency", "EUR"),
         "replace description, order_currency"),
        (("po", "set-line", "PO-0014", "--line", "85", "--price", "2", "--quantity", "12"),
         "line 85 WIDGET-1: replace purchase_price"),
        (ADD_EXTRA, "extra line 'Carriage' x 1 at 9 USD"),
        (("po", "set-extra", "PO-0014", "--line", "89", "--price", "10", "--quantity", "2"),
         "extra line 89 'Carriage': replace quantity, price")]
    for argv, said in corrections:
        for off in (False, "False"):
            assert refusal(*argv, data=server(COMPLETE, **{LOCK: {"value": off}})) == LOCKED
        assert refusal(*argv, data=server(COMPLETE)) == UNKNOWN
        capsys.readouterr()
        run(FakeClient(**server(COMPLETE, **{LOCK: {"value": True}})), *argv)
        assert next(line for line in capsys.readouterr().out.splitlines()
                    if line.startswith("target:")) == (
            f"target:  PO PO-0014 (Globex, Complete): {said}")
        assert refusal(*argv, data=server({"status": 40, "status_text": "Cancelled"},
                                          **{LOCK: {"value": True}})) == (
            "PO PO-0014 is Cancelled; it can only be edited while Pending, Placed or On Hold")


def test_the_quantities_of_a_complete_order_are_fixed():
    data = server(COMPLETE, **{LOCK: {"value": True}})
    assert refusal(*ADD_LINE, data=data) == FIXED
    assert refusal("po", "set-line", "PO-0014", "--line", "85", "--quantity", "13",
                   data=data) == FIXED
    assert err(v.check_po_add_line, {**PO, **COMPLETE}, SUPPLIER_PART, 1) == FIXED


def test_the_description_of_a_complete_order_is_editable_only_where_the_server_allows():
    argv = ("po", "set", "PO-0014", "--description", "Invoice INV-0001")
    change = ("po.set", "PATCH", "order/po/73/", {"description": "Invoice INV-0001"})
    assert refusal(*argv, data=server(COMPLETE, **{LOCK: {"value": False}})) == LOCKED
    assert refusal(*argv, data=server(COMPLETE, **{LOCK: {"value": "False"}})) == LOCKED
    assert sent(*argv, data=server(COMPLETE, **{LOCK: {"value": True}})) == change
    # an order that is still open is not locked, whatever the setting
    assert sent(*argv, data=server(**{LOCK: {"value": False}})) == change
    # the check a site policy may use
    assert err(v.check_po_unlocked, {**PO, **COMPLETE}, "false") == (
        "PO PO-0014 is Complete, and this server locks a completed order (its setting "
        "PURCHASEORDER_EDIT_COMPLETED_ORDERS is off), so nothing on it can be changed")
    assert v.check_po_unlocked({**PO, **COMPLETE}, None) is None
    assert v.check_po_unlocked(PO, False) is None


def test_a_description_that_already_reads_as_given_is_no_change_on_a_locked_order(capsys):
    c = FakeClient(Recorder(), **server({**COMPLETE, "description": "Invoice INV-0001"},
                                        **{LOCK: {"value": False}}))
    run(c, "po", "set", "PO-0014", "--description", "Invoice INV-0001")
    assert capsys.readouterr().out == (
        "no change: PO PO-0014 (Globex, Complete) already reads as given\n")
    assert c.policy.seen == []


def test_a_change_that_changes_nothing_is_reported_as_no_change(capsys):
    data = server({"description": "Pins"})
    for argv, said in [
        (("po", "set", "PO-0014", "--description", "Pins"),
         "no change: PO PO-0014 (Globex, Placed) already reads as given\n"),
        (("po", "set-line", "PO-0014", "--line", "85", "--quantity", "12"),
         "no change: PO PO-0014 (Globex, Placed): line 85 WIDGET-1 already reads as given\n"),
        (("po", "set-extra", "PO-0014", "--line", "89", "--price", "9"),
         "no change: PO PO-0014 (Globex, Placed): extra line 89 already reads as given\n"),
    ]:
        policy = Recorder()
        run(FakeClient(policy, **data), *argv)
        assert capsys.readouterr().out == said
        assert policy.seen == []


def test_a_change_is_shown_as_old_and_new_and_the_target_names_the_fields(capsys):
    data = server({"description": "Pins"})
    for argv, lines in [
        (("po", "set", "PO-0014", "--description", "Pins and clips", "--currency", "EUR"),
         ["description: 'Pins' -> 'Pins and clips'", "order_currency: None -> 'EUR'",
          "target:  PO PO-0014 (Globex, Placed): replace description, order_currency"]),
        (("po", "set-line", "PO-0014", "--line", "85", "--quantity", "13", "--notes", "spare"),
         ["notes: '' -> 'spare'", "quantity: 12.0 -> 13.0",
          "target:  PO PO-0014 (Globex, Placed): line 85 WIDGET-1: replace notes, quantity"]),
        (("po", "set-extra", "PO-0014", "--line", "89", "--price", "10"),
         ["price: 9.0 -> 10.0",
          "target:  PO PO-0014 (Globex, Placed): extra line 89 'Carriage': replace price"]),
    ]:
        run(FakeClient(**data), *argv)
        assert capsys.readouterr().out.splitlines()[:len(lines)] == lines


def test_a_target_date_in_the_past_is_taken_and_said(capsys):
    """An order is often entered after it was due."""
    past = "; target date 2003-03-07 is in the past"
    on = ("--target", "2003-03-07")
    assert sent(*CREATE, *on, data=server())[3]["target_date"] == "2003-03-07"
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  new PO NEXT-1 for Globex (pk 512){past}")
    for argv, named in [
        (("po", "set", "PO-0014", *on), "PO PO-0014 (Globex, Placed)"),
        (("po", "set-line", "PO-0014", "--line", "85", *on),
         "PO PO-0014 (Globex, Placed): line 85 WIDGET-1")]:
        assert sent(*argv, data=server())[3]["target_date"] == "2003-03-07"
        assert capsys.readouterr().out.splitlines()[:2] == [
            "target_date: None -> '2003-03-07'",
            f"target:  {named}: replace target_date{past}"]
        dated = {**LINE, "target_date": "2003-03-07"}
        run(FakeClient(**server({"target_date": "2003-03-07"}, **{"order/po-line/": [dated]})),
            *argv)
        assert capsys.readouterr().out == f"no change: {named} already reads as given\n"
    # said only where the date is what changes
    assert target(capsys, "po", "set", "PO-0014", *on, "--description", "Pins",
                  data=server({"target_date": "2003-03-07"})) == "description: '' -> 'Pins'"
    assert refusal("po", "set", "PO-0014", "--target", "7/3/2003", data=server()) == (
        "target date must be YYYY-MM-DD, got '7/3/2003'")


def test_text_the_server_would_alter_is_not_sent():
    assert refusal("po", "set-line", "PO-0014", "--line", "85", "--notes", "Lot A\nLot B",
                   data=server()) == (
        "notes holds a line break. The server removes line breaks, tabs and control "
        "characters from text and still reports success, so this is not sent: put the text "
        "on one line")


@pytest.mark.parametrize("argv, message", [
    (("po", "set", "PO-0014", "--description", "x", "--responsible", ""),
     "owner group '' not found; groups: none"),
    ((*CREATE, "--target", ""), "target date must be YYYY-MM-DD, got ''"),
    ((*CREATE, "--currency", ""), "--currency is empty"),
    ((*CREATE, "--reference", " "), "--reference is empty"),
    ((*CREATE, "--responsible", ""), "--responsible is empty"),
    (("po", "add-extra", "PO-0014", "--reference", "", "--quantity", "1", "--price", "9"),
     "--reference is empty"),
    (("po", "receive", "PO-0014", "--line", "85", "--quantity", "1", "--location",
      "Stores/Shelf", "--serials", ""), "no serials given"),
    (("po", "list", "--supplier", ""), "company reference '' is empty"),
])
def test_an_empty_value_is_refused_and_not_dropped(argv, message):
    assert refusal(*argv, data=server()) == message


# -- po receive ---------------------------------------------------------------------

RECEIVE = ("po", "receive", "PO-0014", "--line", "85", "--location", "Stores/Shelf",
           "--quantity")
AUTO = "settings/global/PURCHASEORDER_AUTO_COMPLETE/"
RECEIPT = "target:  PO PO-0014 (Globex, Placed): line 85 WIDGET-1, {} of 12 ({} pieces of " \
          "WIDGET), 5 received before, batch '', status ok, to Stores/Shelf"
COMPLETES = ("; no line is then left to receive, so the server completes the order "
             "(its setting PURCHASEORDER_AUTO_COMPLETE)")


def test_a_receipt_completes_the_order_when_it_leaves_no_line_short():
    other = {**LINE, "pk": 86, "quantity": 3.0, "received": 3.0}
    assert v.receipt_completes([LINE, other], LINE, 7, True) is True
    assert v.receipt_completes([LINE, other], LINE, 7, None) is True
    assert v.receipt_completes([LINE, other], LINE, 6.5, True) is False
    assert v.receipt_completes([LINE, {**other, "received": 2.0}], LINE, 7, True) is False
    assert v.receipt_completes([LINE, other], LINE, 7, False) is False
    assert v.receipt_completes([LINE, other], LINE, 7, "False") is False
    # 0.1 + 0.2 is the 0.3 ordered, as the server's decimals have it
    part = {**LINE, "quantity": 0.3, "received": 0.1}
    assert v.receipt_completes([part], part, 0.2, True) is True


def test_the_receipt_that_fills_the_last_line_says_that_it_completes_the_order(capsys):
    assert target(capsys, *RECEIVE, "7") == RECEIPT.format(7, 7) + COMPLETES
    assert target(capsys, *RECEIVE, "6") == RECEIPT.format(6, 6)
    open_line = {**LINE, "pk": 86, "sku": "WIDGET-2", "received": 0.0}
    assert target(capsys, *RECEIVE, "7", data=server(**{
        "order/po-line/": [LINE, open_line]})) == RECEIPT.format(7, 7)
    assert target(capsys, *RECEIVE, "7", data=server(**{AUTO: {"value": False}})) == \
        RECEIPT.format(7, 7)


def test_an_applied_receipt_logs_the_line_and_the_order_and_says_how_the_order_stands(
        monkeypatch, capsys):
    full = {**LINE, "received": 12.0}
    done = {**PO, "status": 30, "status_text": "Complete"}
    c = applied(monkeypatch, *RECEIVE, "7", data=server(**{"order/po-line/85/": LINE}),
                answer=[{"pk": 611}], after={"order/po-line/85/": full, "order/po/73/": done})
    assert c.sent == [("POST", "order/po/73/receive/", {"location": 203, "items": [
        {"line_item": 85, "quantity": 7.0, "location": 203, "batch_code": "", "status": 10}]},
        {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [([LINE, PO], [full, done])]
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "applied: pk 611", "PO-0014 is now Complete"]


def test_a_receipt_whose_order_cannot_be_read_again_is_no_failure(monkeypatch, capsys):
    """In a script an error reads as "not received", and the next try
    receives the goods twice."""
    applied(monkeypatch, *RECEIVE, "7", data=server(**{"order/po-line/85/": LINE}),
            answer=[{"pk": 611}], after={"order/po/73/": lost("order/po/73/")})
    out, err_ = capsys.readouterr()
    assert (out.splitlines()[-1], err_) == (
        "applied: pk 611", "note: PO-0014 could not be read again (GET order/po/73/: HTTP 502: "
        "Bad Gateway); what was sent stands\n")


def test_a_receipt_shows_large_and_fractional_quantities_in_full(capsys):
    big = {**LINE, "quantity": 2000000.0, "received": 0.0}
    packs = {**SUPPLIER_PART, "pack_quantity_native": 0.1}
    data = server(**{"order/po-line/": [big], "company/part/541/": packs})
    assert target(capsys, *RECEIVE, "1234567", data=data) == (
        "target:  PO PO-0014 (Globex, Placed): line 85 WIDGET-1, 1234567 of 2000000 "
        "(123456.7 pieces of WIDGET), batch '', status ok, to Stores/Shelf")
    assert refusal(*RECEIVE, "2000001", data=data) == (
        "line 85 WIDGET-1: 0 of 2000000 received; 2000001 more would over-receive; if the "
        "supplier delivered more than was ordered, give --allow-over")


TRACKED = {**PART, "trackable": True}
TRAY = {**SUPPLIER_PART, "pack_quantity_native": 10.0}


def test_serials_are_counted_against_the_pieces_in_the_packs(capsys):
    """As the server counts them (1.7.7 source, 2026-12-26)."""
    ten = [f"Q{n}" for n in range(301, 311)]
    assert v.check_po_receive(PO, LINE, TRACKED, 1, ten, pack=10) is None
    assert v.check_po_receive(PO, LINE, TRACKED, 0.5, ten[:5], pack=10) is None
    assert v.check_po_receive(PO, LINE, TRACKED, 2, ten[:2], pack=1) is None
    assert err(v.check_po_receive, PO, LINE, TRACKED, 1, ten[:9], pack=10) == (
        "1 pack(s) of 10 is 10 pieces; 9 serials given")
    data = server(**{"part/401/": TRACKED, "company/part/541/": TRAY})
    item = sent(*RECEIVE, "1", "--serials", ", ".join(ten), data=data)[3]["items"][0]
    assert (item["quantity"], item["serial_numbers"]) == (1.0, ",".join(ten))
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  PO PO-0014 (Globex, Placed): line 85 WIDGET-1, 1 of 12 (10 pieces of "
        f"WIDGET), 5 received before, 10 serial(s) {', '.join(ten)}, batch '', status ok, to "
        "Stores/Shelf")
    assert refusal(*RECEIVE, "2", "--serials", "Q301,Q302", data=data) == (
        "2 pack(s) of 10 is 20 pieces; 2 serials given")


def test_a_trackable_part_is_received_as_one_item_where_no_serials_are_given(capsys):
    data = server(**{"part/401/": TRACKED, "company/part/541/": TRAY})
    assert "serial_numbers" not in sent(*RECEIVE, "2", data=data)[3]["items"][0]
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  PO PO-0014 (Globex, Placed): line 85 WIDGET-1, 2 of 12 (20 pieces of "
        "WIDGET), 5 received before, one item of 20 pieces, without serials (`stock "
        "serialise` gives them later), batch '', status ok, to Stores/Shelf")
    assert v.check_po_receive(PO, LINE, TRACKED, 0.5, pack=10) is None
    assert refusal(*RECEIVE, "0.25", data=data) == (
        "part WIDGET is trackable and is received in whole pieces; 0.25 pack(s) of 10 is 2.5")


def test_a_delivery_of_more_than_was_ordered_is_taken_only_when_it_is_said_to_be(capsys):
    full = {**LINE, "quantity": 5.0}
    data = server(**{"order/po-line/": [full]})
    assert refusal(*RECEIVE, "1", data=data) == (
        "line 85 WIDGET-1: 5 of 5 received; 1 more would over-receive; if the supplier "
        "delivered more than was ordered, give --allow-over")
    assert v.check_po_receive(PO, full, PART, 1, allow_over=True) is None
    assert target(capsys, *RECEIVE, "1", "--allow-over", data=data) == (
        "target:  PO PO-0014 (Globex, Placed): line 85 WIDGET-1, 1 of 5 (1 pieces of WIDGET), "
        "5 received before, line then 6 of 5 received, batch '', status ok, to Stores/Shelf"
        + COMPLETES)
    # said only of a receipt that does go over
    assert target(capsys, *RECEIVE, "1", "--allow-over") == RECEIPT.format(1, 1)


def test_what_a_line_has_received_before_is_part_of_the_target():
    assert v.receipt_text({**LINE, "quantity": 100.0, "received": 50.0}, {"name": "Box"}, 50) == (
        "50 of 100 (50 pieces of Box), 50 received before")
    assert v.receipt_text({**LINE, "received": 0.0}, PART, 2, 10) == "2 of 12 (20 pieces of WIDGET)"


def test_an_inactive_part_is_received_and_a_template_is_not(capsys):
    assert target(capsys, *RECEIVE, "6", data=server(**{
        "part/401/": {**PART, "active": False}})) == (
        RECEIPT.format(6, 6) + "; the part is inactive")
    assert refusal(*RECEIVE, "1", data=server(**{
        "part/401/": {**PART, "is_template": True}})) == (
        "part WIDGET is a template; add a line for the variant that was delivered "
        "(`po add-line`) and receive that")


def test_a_virtual_part_is_received_on_the_line_alone(monkeypatch, capsys):
    licence = {**PART, "virtual": True}
    data = server(**{"part/401/": licence, "order/po-line/85/": LINE})
    assert target(capsys, *RECEIVE, "7", data=data) == (
        "target:  PO PO-0014 (Globex, Placed): line 85 WIDGET-1, 7 of 12 (7 pieces of WIDGET), "
        "5 received before; WIDGET is virtual: the received quantity of the line rises and no "
        "stock is made" + COMPLETES)
    assert refusal(*RECEIVE, "1", "--batch", "B7", data=data) == (
        "part WIDGET is virtual, so its receipt makes no stock item; leave out --batch")
    assert refusal(*RECEIVE, "1", "--serials", "Q301", "--lot", "L1", "--status", "attention",
                   data=data) == (
        "part WIDGET is virtual, so its receipt makes no stock item; leave out --serials and "
        "--lot and --status")
    assert v.check_po_receive(PO, LINE, {**licence, "trackable": True}, 0.5) is None
    # the server answers with the stock items it made, which are none
    full = {**LINE, "received": 6.0}
    c = applied(monkeypatch, *RECEIVE, "1", data=data, answer=[],
                after={"order/po-line/85/": full})
    assert [(e["before"], e["after"]) for e in c.logged] == [([LINE, PO], [full, PO])]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 85, 73"


# -- po issue and complete ----------------------------------------------------------

def test_issuing_an_order_again_says_that_its_issue_date_is_replaced(capsys):
    held = {"status": 25, "status_text": "On Hold"}
    assert target(capsys, "po", "issue", "PO-0014", data=server(held)) == (
        "target:  PO PO-0014 (Globex, On Hold) -> Placed")
    assert target(capsys, "po", "issue", "PO-0014",
                  data=server({**held, "issue_date": "2003-04-01"})) == (
        "target:  PO PO-0014 (Globex, On Hold) -> Placed; the server replaces its issue "
        "date, 2003-04-01, with today's")


def test_a_step_already_taken_is_refused_and_says_when_it_was():
    """It is no "no change", which would let `po issue X --apply && mail`
    send the order twice."""
    assert refusal("po", "issue", "PO-0014", data=server({"issue_date": "2003-04-01"})) == (
        "PO PO-0014 is already Placed, issued 2003-04-01; there is nothing to do")
    assert refusal("po", "issue", "PO-0014", data=server(COMPLETE)) == (
        "PO PO-0014 is Complete; only a Pending or On Hold order can be issued")
    assert refusal("po", "complete", "PO-0014", data=server(
        {**COMPLETE, "complete_date": "2003-05-02"})) == (
        "PO PO-0014 is already Complete, completed 2003-05-02; there is nothing to do")


def test_holding_an_order_that_is_on_hold_is_no_change(capsys):
    policy = Recorder()
    run(FakeClient(policy, **server({"status": 25, "status_text": "On Hold"})),
        "po", "hold", "PO-0014")
    assert capsys.readouterr().out == "no change: PO PO-0014 is already On Hold\n"
    assert policy.seen == []


def test_an_order_that_is_not_placed_is_refused_with_the_step_that_places_it():
    pending = {"status": 10, "status_text": "Pending"}
    held = {"status": 25, "status_text": "On Hold"}
    first = "; issue it first (`po issue`)"
    off = "; it was stopped on purpose. Once that is settled, `po issue` takes it off hold"
    for argv, said in [
            ((*RECEIVE, "1"), "stock is received only against a Placed order"),
            (("po", "complete", "PO-0014"), "only a Placed order can be completed")]:
        assert refusal(*argv, data=server(pending)) == f"PO PO-0014 is Pending; {said}{first}"
        assert refusal(*argv, data=server(held)) == f"PO PO-0014 is On Hold; {said}{off}"
        assert refusal(*argv, data=server({"status": 40})) == f"PO PO-0014 is Cancelled; {said}"


def test_completing_an_order_says_that_it_is_final(capsys):
    run(FakeClient(**server(**{"order/po-line/": [{**LINE, "received": 12.0}]})),
        "po", "complete", "PO-0014")
    assert capsys.readouterr().out.splitlines()[:3] == [
        "target:  PO PO-0014 (Globex, Placed) -> Complete",
        "warning: a Complete order is not opened again, here or in the web UI",
        "request: POST order/po/73/complete/"]


# -- closing an order short ----------------------------------------------------------

CLOSE = ("po", "complete", "PO-0014", "--accept-short")


def test_an_order_is_closed_short_by_the_flag_and_lists_every_short_line(capsys):
    lines = [{**LINE, "received": 12.0},
             {**LINE, "pk": 86, "sku": "TRAY-10", "quantity": 5.0, "received": 3.0},
             # its supplier part was deleted: it can never be received
             {**LINE, "pk": 87, "sku": None, "part": None, "quantity": 0.5, "received": 0.0}]
    assert sent(*CLOSE, data=server(**{"order/po-line/": lines})) == (
        "po.complete", "POST", "order/po/73/complete/", {"accept_incomplete": True})
    assert capsys.readouterr().out.splitlines()[:3] == [
        "target:  PO PO-0014 (Globex, Placed) -> Complete, short: line 86 TRAY-10 3 of 5 "
        "received; line 87 (no part) 0 of 0.5 received",
        "warning: a Complete order is not opened again, here or in the web UI",
        "request: POST order/po/73/complete/"]


def test_an_order_with_nothing_received_is_not_closed_short():
    """That would be a cancel."""
    data = server(**{"order/po-line/": [{**LINE, "received": 0.0}]})
    assert refusal(*CLOSE, data=data) == (
        "nothing has been received on PO-0014; cancel it in the web UI")


def test_the_flag_is_not_needed_where_no_line_is_short(capsys):
    # more was received than ordered on the one line
    data = server(**{"order/po-line/": [{**LINE, "received": 13.0}]})
    assert sent(*CLOSE, data=data)[3] == {"accept_incomplete": False}
    assert capsys.readouterr().out.splitlines()[:2] == [
        "note: --accept-short is not needed here",
        "target:  PO PO-0014 (Globex, Placed) -> Complete"]


def test_the_flag_changes_nothing_about_the_state_an_order_is_completed_from():
    assert refusal(*CLOSE, data=server({"status": 25, "status_text": "On Hold"})) == (
        "PO PO-0014 is On Hold; only a Placed order can be completed; it was stopped on "
        "purpose. Once that is settled, `po issue` takes it off hold")


def test_numbers_in_a_refusal_are_written_in_full():
    lines = [{**LINE, "quantity": 2000000.0, "received": 1234567.5}]
    assert err(v.check_po_complete, PO, lines) == (
        "PO-0014 is short: line 85 WIDGET-1 1234567.5 of 2000000 received. Receive what is "
        "missing (`po receive`); if the rest will not come, give --accept-short to close the "
        "order without it")
    assert err(v.check_po_set_line, PO, lines[0], None, None, None, 1234567.0) == (
        "line 85 has 1234567.5 received; its quantity cannot be 1234567")


def test_po_show_prints_prices_in_full(capsys):
    line = {**LINE, "internal_part_name": "WIDGET", "purchase_price": 12345.678,
            "quantity": 1234567.0}
    free = {**LINE, "pk": 86, "sku": "WIDGET-2", "internal_part_name": "WIDGET",
            "purchase_price": None, "purchase_price_currency": "USD"}
    data = server({"total_price": 123456.78, "order_currency": "USD"},
                  **{"order/po-line/": [line, free], "order/po-extra-line/": []})
    run(FakeClient(**data), "po", "show", "PO-0014")
    out = capsys.readouterr().out.splitlines()
    assert out[10] == "total         123456.78"
    assert out[13:] == [
        "lines:",
        "pk  sku       part    qty      received  price          target  notes",
        "85  WIDGET-1  WIDGET  1234567  5         12345.678 USD",
        "86  WIDGET-2  WIDGET  12       5"]


# -- po pdf -------------------------------------------------------------------------

RENDERED = {"pk": 142, "complete": True, "output": "/media/data_output/a.pdf", "errors": None}


def template(attaches):
    return {"report/template/": [{"pk": 1, "name": "InvenTree Purchase Order", "enabled": True,
                                  "attach_to_model": attaches}]}


def today():
    return dt.date.today().isoformat()


def test_a_pdf_is_attached_only_when_asked(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    policy = Recorder()
    run(FakeClient(policy, **server(**template(False))), "po", "pdf", "PO-0014")
    assert [given["url"] for _, given in policy.seen] == ["report/print/"]
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  PO PO-0014 (Globex, Placed): PDF on template 'InvenTree Purchase Order'; not "
        "attached to the order; saved as PurchaseOrder-PO-0014.pdf")
    saves(monkeypatch)
    c = applied(monkeypatch, "po", "pdf", "PO-0014", data=server(**template(False)),
                answer=RENDERED)
    assert c.sent == [("POST", "report/print/", {"template": 1, "items": [73]}, {})]
    assert capsys.readouterr().err == (
        "note: no copy is attached to PO-0014; --attach adds one\n")


def test_the_plan_for_a_pdf_shows_the_copy_it_would_attach(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    policy = Recorder()
    run(FakeClient(policy, **server(**template(False))), "po", "pdf", "PO-0014", "--attach")
    assert [(event, given["url"], given["payload"], given["po"]["pk"])
            for event, given in policy.seen] == [
        ("po.pdf", "report/print/", {"template": 1, "items": [73]}, 73),
        ("po.pdf", "attachment/", {"model_type": "purchaseorder", "model_id": 73,
                                   "comment": f"Order as rendered {today()}"}, 73)]
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if line.startswith(("target:", "file:"))] == [
        "target:  PO PO-0014 (Globex, Placed): PDF on template 'InvenTree Purchase Order'; "
        "saved as PurchaseOrder-PO-0014.pdf",
        "target:  PO PO-0014 (Globex, Placed): attach the PDF as "
        f"PurchaseOrder-PO-0014_{today()}.pdf, unless the server has attached a copy itself",
        f"file:    attachment = PurchaseOrder-PO-0014_{today()}.pdf"]

    policy = Recorder()
    run(FakeClient(policy, **server(**template(True))), "po", "pdf", "PO-0014", "--attach")
    assert [given["url"] for _, given in policy.seen] == ["report/print/"]


def saves(monkeypatch):
    monkeypatch.setattr(FakeClient, "download",
                        lambda self, url, destination: destination.write_bytes(b"%PDF"))


def test_a_pdf_is_saved_and_attached_under_a_name_without_the_slash_of_the_reference(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    saves(monkeypatch)
    slashed = {"reference": "PO/0014"}
    c = applied(monkeypatch, "po", "pdf", "pk:73", "--attach",
                data=server(slashed, **template(False)),
                answer=lambda payload: RENDERED if "template" in payload else {"pk": 164})
    name = f"PurchaseOrder-PO-0014_{today()}.pdf"
    assert c.sent == [
        ("POST", "report/print/", {"template": 1, "items": [73]}, {}),
        ("POST", "attachment/", {"model_type": "purchaseorder", "model_id": 73,
                                 "comment": f"Order as rendered {today()}"},
         {"attachment": (name, b"%PDF")})]
    assert (tmp_path / "PurchaseOrder-PO-0014.pdf").read_bytes() == b"%PDF"
    assert [line for line in capsys.readouterr().out.splitlines()
            if not line.startswith(("request:", "payload:", "{", "}", " "))] == [
        "target:  PO PO/0014 (Globex, Placed): PDF on template 'InvenTree Purchase Order'; "
        "saved as PurchaseOrder-PO-0014.pdf",
        "applied: pk 142", "wrote PurchaseOrder-PO-0014.pdf",
        f"target:  PO PO/0014 (Globex, Placed): attach the PDF as {name}",
        f"file:    attachment = {name}", "applied: pk 164"]


def test_a_copy_the_server_attached_is_not_attached_again(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    saves(monkeypatch)
    copy = {"pk": 163, "filename": "PurchaseOrder-PO-0014.pdf"}
    c = applied(monkeypatch, "po", "pdf", "PO-0014", "--attach",
                data=server(**template(True), **{"attachment/": [{"pk": 159}]}),
                answer=RENDERED, after={"attachment/": [{"pk": 159}, copy]})
    assert c.sent == [("POST", "report/print/", {"template": 1, "items": [73]}, {})]
    assert c.logged[-1]["created"] == [copy]
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "applied: pk 142; new pk 163", "wrote PurchaseOrder-PO-0014.pdf",
        "attached to PO-0014 by the server: attachment 163"]


def test_where_a_pdf_is_to_be_saved_is_checked_before_the_server_renders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert refusal("po", "pdf", "PO-0014", "-o", "missing/x.pdf",
                   data=server(**template(True))) == (
        "missing/x.pdf cannot be written: missing is not a directory")


# -- what a policy is told ----------------------------------------------------------

def told(*argv, data=None):
    policy = Recorder()
    run(FakeClient(policy, **(data or server())), *argv)
    (event, given), = policy.seen
    return {k: v for k, v in given.items()
            if k not in ("client", "args", "method", "url", "payload", "lifted")}


def test_each_write_tells_the_policy_the_records_it_holds(tmp_path):
    quote = tmp_path / "quote.pdf"
    quote.write_bytes(b"%PDF")
    order = server()["order/po/73/"]
    address = {"pk": 216, "company": 512}
    assert told(*ADD_LINE) == {"po": order, "supplier_part": SUPPLIER_PART}
    assert told(*ADD_EXTRA) == {"po": order}
    assert told("po", "complete", "PO-0014", data=server(**{
        "order/po-line/": [{**LINE, "received": 12.0}]})) == {"po": order}
    assert told("po", "set-extra", "PO-0014", "--line", "89", "--price", "10") == {
        "po": order, "line": EXTRA}
    assert told("po", "attach", "PO-0014", str(quote)) == {"po": order}
    assert told("po", "set", "PO-0014", "--description", "Pins") == {"po": order}
    assert told("po", "set", "PO-0014", "--address", "216",
                data=server(**{"company/address/216/": address})) == {
        "po": order, "address": address}
    assert told(*RECEIVE, "1") == {"po": order, "line": LINE, "part": PART, "serials": None,
                                   "supplier_part": SUPPLIER_PART, "location": SHELF}


# -- the command line ---------------------------------------------------------------

@pytest.mark.parametrize("argv, flag", [
    ((*ADD_LINE[:-3], "nan", "--price", "1"), "--quantity"),
    ((*ADD_LINE[:-1], "inf"), "--price"),
    ((*ADD_EXTRA[:-3], "Infinity", "--price", "1"), "--quantity"),
    ((*ADD_EXTRA[:-1], "nan"), "--price"),
    (("po", "set-line", "PO-0014", "--line", "85", "--price", "nan"), "--price"),
    (("po", "set-line", "PO-0014", "--line", "85", "--quantity", "inf"), "--quantity"),
    ((*RECEIVE, "nan"), "--quantity"),
    (("po", "set-extra", "PO-0014", "--line", "89", "--quantity", "nan"), "--quantity"),
    (("po", "set-extra", "PO-0014", "--line", "89", "--price", "1e999"), "--price"),
])
def test_a_quantity_or_price_that_is_no_number_is_a_usage_error(argv, flag, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(**server()), *argv)
    assert e.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"inventree-cli po {argv[1]}: error: argument {flag}: invalid finite_number value: "
        f"{argv[argv.index(flag) + 1]!r}")


def test_the_help_says_what_each_verb_does(capsys):
    with pytest.raises(SystemExit):
        run(FakeClient(), "po", "--help")
    out = " ".join(capsys.readouterr().out.split())
    assert "issue Pending or On Hold -> Placed (write)" in out
    assert "set-line change a line's quantity, price, target date or notes (write)" in out


# -- po create ----------------------------------------------------------------------

def test_a_new_order_is_refused_under_a_reference_that_is_taken():
    c = FakeClient(**server())
    with pytest.raises(CliError) as e:
        run(c, *CREATE, "--reference", "PO-0014")
    assert str(e.value) == "PO reference PO-0014 already exists"
    assert c.lists[-1] == ("order/po/", {"reference": "PO-0014"})


def test_a_new_order_takes_its_supplier_by_the_whole_name_only():
    message = ("company 'Glob' is not the whole name of a company; it is part of: pk 512: "
               "Globex. Give the whole name or pk:<n>")
    assert refusal("po", "create", "--supplier", "Glob", data=server()) == message
    for ref in ("globex", "name:GLOBEX", "pk:512"):
        assert sent("po", "create", "--supplier", ref, data=server())[3]["supplier"] == 512
    assert asked("po", "list", "--supplier", "Glob")[-1] == (
        "order/po/", {"ordering": "-reference", "supplier": 512})


def test_an_inactive_supplier_or_supplier_part_is_refused_with_the_way_back():
    off = {**GLOBEX, "active": False}
    assert refusal(*CREATE, data=server(**{"company/": [off]})) == (
        "supplier Globex is inactive; if it is to be used again, make it active first "
        "(`company set pk:512 --active`)")
    assert refusal(*ADD_LINE, data=server(**{
        "company/part/": [{**SUPPLIER_PART, "active": False}]})) == (
        "supplier part 'WIDGET-1' is inactive; if it is to be used again, make it active first "
        "(`company supplier-part-set pk:512 --supplier-part pk:541 --active`)")


def test_a_new_order_is_sent_the_date_that_was_checked():
    assert sent(*CREATE, "--target", "2999-01-31", "--currency", "EUR", data=server()) == (
        "po.create", "POST", "order/po/",
        {"supplier": 512, "reference": "NEXT-1", "target_date": "2999-01-31",
         "description": "", "supplier_reference": "", "responsible": 1,
         "order_currency": "EUR"})
    assert refusal(*CREATE, "--target", "29990131", data=server()) == (
        "target date must be YYYY-MM-DD, got '29990131'")


def test_the_flags_of_a_new_order_are_not_empty():
    today = dt.date(2003, 5, 14)
    assert v.check_po_create(GLOBEX, None, today, currency="EUR", reference="PO-0015",
                             responsible="Purchasing") is None
    assert err(v.check_po_create, GLOBEX, None, today, reference="") == "--reference is empty"
    assert err(v.check_po_create, GLOBEX, None, today, currency=" ") == "--currency is empty"
    assert err(v.check_po_create, GLOBEX, None, today, responsible="") == (
        "--responsible is empty")
    assert err(v.check_po_create, GLOBEX, "", today) == "target date must be YYYY-MM-DD, got ''"


# -- lines added and changed --------------------------------------------------------

def test_a_new_line_has_a_price_that_is_not_negative():
    assert v.check_po_add_line(PO, SUPPLIER_PART, 2, 0) is None
    assert err(v.check_po_add_line, PO, SUPPLIER_PART, 2, -1) == "price must not be negative"
    assert err(v.check_po_add_line, PO, SUPPLIER_PART, 0, -1) == "quantity must be positive"
    assert refusal(*ADD_LINE[:-1], "-1", data=server()) == "price must not be negative"


def test_a_new_extra_line_has_a_reference_and_a_price_that_is_not_negative():
    assert v.check_po_add_extra(PO, "Carriage", 1, 9) is None
    assert err(v.check_po_add_extra, PO, " ", 1, 9) == "--reference is empty"
    assert v.check_po_add_extra(PO, "Discount", 1, -9) is None
    assert err(v.check_po_add_extra, PO, "Carriage", 1, float("nan")) == (
        "price must be a finite number, got nan")
    assert err(v.check_po_add_extra, PO, "Carriage", 0, 9) == "quantity must be positive"
    assert err(v.check_po_add_extra, {**PO, "status": 40}, "Carriage", 1, 9) == (
        "PO PO-0014 is Cancelled; it can only be edited while Pending, Placed or On Hold")


BELOW_ZERO = ("; the order's total is then below zero, and the server takes no change to the "
              "order itself until a line is altered")


def test_an_extra_line_below_zero_is_a_credit(capsys):
    discount = ("po", "add-extra", "PO-0014", "--reference", "Discount", "--quantity", "1",
                "--price", "-50")
    named = "target:  PO PO-0014 (Globex, Placed): extra line 'Discount' x 1 at -50 EUR, a credit"
    assert sent(*discount, "--currency", "EUR", data=server())[3] == {
        "order": 73, "reference": "Discount", "quantity": 1.0, "price": -50.0,
        "price_currency": "EUR"}
    assert capsys.readouterr().out.splitlines()[0] == named
    euros = {"order_currency": "EUR", "total_price": 50.0}
    assert target(capsys, *discount, data=server(euros)) == named
    assert target(capsys, *discount, data=server({**euros, "total_price": 49.0})) == (
        named + BELOW_ZERO)
    # an order without a currency of its own is in its supplier's
    assert target(capsys, *discount, data=server({"total_price": 49.0})) == (
        named.replace("EUR", "USD") + BELOW_ZERO)


def test_an_extra_line_changed_to_below_zero_is_a_credit(capsys):
    def said(*argv, line=EXTRA, **order):
        run(FakeClient(**server(order, **{"order/po-extra-line/": [line]})),
            "po", "set-extra", "PO-0014", "--line", "89", *argv)
        return next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("target"))
    named = "target:  PO PO-0014 (Globex, Placed): extra line 89 'Carriage': replace "
    # the total of 59 holds the 9 that the line comes to now
    assert said("--price", "-50", total_price=59.0) == f"{named}price, a credit"
    assert said("--price", "-51", total_price=59.0) == f"{named}price, a credit{BELOW_ZERO}"
    credit = {**EXTRA, "price": -9.0}
    assert said("--quantity", "2", line=credit, total_price=8.0) == (
        f"{named}quantity, a credit{BELOW_ZERO}")
    assert said("--notes", "agreed", line=credit, total_price=8.0) == f"{named}notes"


def test_a_quantity_the_server_would_round_is_refused():
    """It keeps five decimal places, and stores a line of 0.000001 as 0."""
    message = ("quantity 0.000001 has more than five decimal places, the most the server holds")
    for argv in ((*ADD_LINE[:-3], "0.000001"), (*ADD_EXTRA[:-3], "0.000001"),
                 (*RECEIVE, "0.000001"),
                 ("po", "set-line", "PO-0014", "--line", "85", "--quantity", "0.000001"),
                 ("po", "set-extra", "PO-0014", "--line", "89", "--quantity", "0.000001")):
        assert refusal(*argv, data=server()) == message


def test_a_further_line_for_a_part_is_added_and_said(capsys):
    named = "target:  PO PO-0014 (Globex, Placed): line WIDGET-1 x {} at {} USD"
    already = "; the order already has line 85 for this part (12)"
    assert target(capsys, *ADD_LINE) == named.format(2, "1.5") + already
    assert target(capsys, *ADD_LINE[:-3], "12", "--price", "1.5") == (
        named.format(12, "1.5") + already + ", identical")
    other = {**LINE, "part": 542}
    assert target(capsys, *ADD_LINE, data=server(**{"order/po-line/": [other]})) == (
        named.format(2, "1.5"))


def test_an_extra_line_is_changed_by_the_same_rules():
    assert v.check_po_set_extra(PO, EXTRA, price=10) == {"price": 10}
    assert v.check_po_set_extra(PO, EXTRA, "Carriage", 1, 9, "USD") is None
    assert err(v.check_po_set_extra, PO, EXTRA) == "nothing to set"
    assert err(v.check_po_set_extra, PO, EXTRA, quantity=0) == "quantity must be positive"
    assert v.check_po_set_extra(PO, EXTRA, price=-1) == {"price": -1}
    assert err(v.check_po_set_extra, PO, EXTRA, reference=" ") == (
        "reference is empty; this field is not emptied by this tool")
    assert err(v.check_po_set_extra, {**PO, "status": 40}, EXTRA, price=10) == (
        "PO PO-0014 is Cancelled; it can only be edited while Pending, Placed or On Hold")
    assert err(v.check_po_set_extra, PO, {**EXTRA, "order": 74}, price=10) == (
        "extra line 89 is not on PO PO-0014")


def test_the_states_of_an_order_have_names():
    assert (v.PO_PENDING, v.PO_PLACED, v.PO_ON_HOLD, v.PO_COMPLETE) == (10, 20, 25, 30)
    assert {10, 20} == v.PO_HOLDABLE
    assert {v.PO_STATUS[code] for code in v.PO_HOLDABLE} == {"Pending", "Placed"}


def test_a_description_longer_than_the_server_takes_is_refused_on_a_new_order_too():
    assert refusal(*CREATE, "--description", "x" * 251, data=server()) == (
        "description is 251 characters; InvenTree allows 250")
    assert sent(*CREATE, "--description", "x" * 250, data=server())[3]["description"] == \
        "x" * 250
    assert err(v.check_po_create, GLOBEX, None, description="x" * 251) == (
        "description is 251 characters; InvenTree allows 250")


def test_a_receipt_that_fills_a_large_line_exactly_is_not_an_over_receipt():
    """8912802 + 8797146.07207 as floats is past the sum by more than a
    billionth, which the server's five decimal places do not see."""
    line = {**LINE, "quantity": 17709948.07207, "received": 8912802.0}
    assert v.check_po_receive(PO, line, PART, 8797146.07207) is None
    assert err(v.check_po_receive, PO, line, PART, 8797146.07208) == (
        "line 85 WIDGET-1: 8912802 of 17709948.07207 received; 8797146.07208 more would "
        "over-receive; if the supplier delivered more than was ordered, give --allow-over")


def test_the_report_templates_are_read_once_for_a_pdf(tmp_path, monkeypatch):
    """The copy to attach depends on the template, which the render has
    already picked."""
    monkeypatch.chdir(tmp_path)
    c = FakeClient(**server(**template(False)))
    run(c, "po", "pdf", "PO-0014", "--attach")
    assert [params for url, params in c.lists if url == "report/template/"] == [
        {"model_type": "purchaseorder", "items": "73"}]


def test_a_target_before_the_start_date_of_the_order_is_refused():
    data = server({"start_date": "2027-02-01"})
    argv = ("po", "set", "PO-0014", "--target")
    assert refusal(*argv, "2025-03-01", data=data) == (
        "target date 2025-03-01 is before the start date 2027-02-01 of PO-0014; change the start "
        "date in the web UI first")
    assert sent(*argv, "2027-02-01", data=data)[3] == {"target_date": "2027-02-01"}
