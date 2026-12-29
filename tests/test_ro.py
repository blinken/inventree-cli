"""Return orders."""

import json

import pytest

from inventree_cli import CliError, resolve
from inventree_cli import validate as v
from inventree_cli.config import Config
from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, applied, next_reference, refusal, sent

RO = {"pk": 77, "reference": "RMA-0012", "status": 20, "customer": 531,
      "status_text": "In Progress"}
ITEM = {"pk": 607, "serial": "Q367", "part": 401, "quantity": 1.0, "customer": 531}
LINE = {"pk": 89, "order": 77, "item": 607, "quantity": 1.0, "received_date": None,
        "part_detail": {"name": "GADGET-A"}}
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}


@pytest.fixture(autouse=True)
def records(monkeypatch):
    def put(**found):
        for kind, record in found.items():
            monkeypatch.setattr(resolve, kind,
                                lambda c, ref, *a, record=record, **k: record)
    put(ro=RO, stock=ITEM, location=SHELF)
    return put


def test_add_line_takes_only_what_the_customer_holds(records):
    assert sent("ro", "add-line", "4", "--item", "Q367") == (
        "ro.add-line", "POST", "order/ro-line/",
        {"order": 77, "item": 607, "quantity": 1.0, "notes": ""})
    records(stock={**ITEM, "customer": 532})
    assert refusal("ro", "add-line", "4", "--item", "Q367") == (
        "stock pk 607 is not with the customer of RMA-0012")


def test_receive_quarantines_by_default():
    data = {"order/ro-line/": [LINE], "stock/607/": ITEM}
    assert sent("ro", "receive", "4", "--line", "89", "--location", "Shelf",
                data=data) == (
        "ro.receive", "POST", "order/ro/77/receive/",
        {"items": [{"item": 89, "status": 75}], "location": 203, "note": ""})
    data["order/ro-line/"] = [{**LINE, "received_date": "2003-07-02"}]
    assert refusal("ro", "receive", "4", "--line", "89", "--location", "Shelf",
                   data=data) == "line 89 was received on 2003-07-02"


@pytest.mark.parametrize("item, line, message", [
    ({**ITEM, "customer": None}, LINE,
     "stock pk 607 is no longer with the customer of RMA-0012"),
    (ITEM, {**LINE, "quantity": 3.0}, "stock pk 607 holds 1; line 89 returns 3"),
])
def test_receive_takes_only_stock_still_out(item, line, message):
    data = {"order/ro-line/": [line], "stock/607/": item}
    assert refusal("ro", "receive", "4", "--line", "89", "--location", "Shelf",
                   data=data) == message


NONE_BACK = ("RMA-0012 is short: line 89 GADGET-A 0 of 1 received. Receive what is missing "
             "(`ro receive`); if none of it will come, cancel RMA-0012 in the web UI")


def test_complete_needs_every_line_back(records):
    assert refusal("ro", "complete", "4", data={"order/ro-line/": [LINE]}) == NONE_BACK
    assert sent("ro", "complete", "4",
                data={"order/ro-line/": [{**LINE, "received_date": "2003-07-02"}]}) == (
        "ro.complete", "POST", "order/ro/77/complete/", {})


NO_LINES = ("return order RMA-0012 has no lines; add one first (`ro add-line`, or `ro "
            "add-extra` for what is not stock)")


def test_issue_and_hold(records):
    records(ro={**RO, "status": 10})
    assert sent("ro", "issue", "4", data={"order/ro-line/": [LINE]}) == (
        "ro.issue", "POST", "order/ro/77/issue/", {})
    assert sent("ro", "hold", "4") == ("ro.hold", "POST", "order/ro/77/hold/", {})
    assert refusal("ro", "issue", "4") == NO_LINES


def test_an_order_of_extra_lines_alone_is_issued_and_completed(records):
    """A repair fee, or a unit that was never in stock records, has no
    stock item for a part line to name. An order with no line of either
    kind is still refused."""
    fee = {"order/ro-extra-line/": [EXTRA]}
    records(ro={**RO, "status": 10})
    assert sent("ro", "issue", "4", data=fee)[2] == "order/ro/77/issue/"
    records(ro=RO)
    assert sent("ro", "complete", "4", data=fee)[2] == "order/ro/77/complete/"
    assert refusal("ro", "complete", "4") == NO_LINES
    assert refusal("ro", "complete", "4", data={**fee, "order/ro-line/": [LINE]}) == NONE_BACK


def test_the_extra_lines_are_read_only_where_there_is_no_other():
    client = FakeClient(**{"order/ro-line/": [{**LINE, "received_date": "2003-07-02"}]})
    run(client, "ro", "complete", "4")
    assert [url for url, _ in client.lists] == ["order/ro-line/"]


def test_completing_says_that_it_is_for_good(capsys):
    data = {"order/ro-line/": [{**LINE, "received_date": "2003-07-02"}]}
    run(FakeClient(**data), "ro", "complete", "4")
    assert capsys.readouterr().out.splitlines()[:3] == [
        "target:  RO RMA-0012 (In Progress) -> Complete",
        "warning: a Complete order is not opened again, here or in the web UI",
        "request: POST order/ro/77/complete/"]


@pytest.mark.parametrize("verb, ro, message", [
    ("issue", {"issue_date": "2003-06-03"},
     "return order RMA-0012 is already In Progress, issued 2003-06-03; there is nothing to do"),
    ("issue", {"status": 30},
     "return order RMA-0012 is Complete; issuing it needs Pending or On Hold"),
    ("complete", {"status": 30, "complete_date": "2003-07-02"},
     "return order RMA-0012 is already Complete, completed 2003-07-02; there is nothing to do"),
    ("complete", {"status": 10},
     "return order RMA-0012 is Pending; completing it needs In Progress; issue it first "
     "(`ro issue`)"),
    ("complete", {"status": 40},
     "return order RMA-0012 is Cancelled; completing it needs In Progress"),
])
def test_a_step_the_state_does_not_allow_is_refused(records, verb, ro, message):
    """Also one that has been made: a script that goes on to tell the
    customer would otherwise do so twice."""
    records(ro={**RO, **ro})
    assert refusal("ro", verb, "4") == message


@pytest.mark.parametrize("status, message", [
    (10, "return order RMA-0012 is Pending; receiving needs In Progress; issue it first "
         "(`ro issue`)"),
    (25, "return order RMA-0012 is On Hold; receiving needs In Progress; it was stopped on "
         "purpose. Once that is settled, `ro issue` takes it off hold"),
])
def test_receiving_needs_an_order_that_is_issued(records, status, message):
    records(ro={**RO, "status": status})
    assert refusal("ro", "receive", "4", "--line", "89", "--location", "Shelf",
                   data={"order/ro-line/": [LINE], "stock/607/": ITEM}) == message


# -- what a receipt takes with it ----------------------------------------------

SENT_ON = [{"pk": 611, "item": 607, "order": 312, "quantity": 1.0,
            "order_detail": {"reference": "SO-0031"}, "shipment_detail": {"reference": "1"}},
           # of another item, as a server that ignored the filter would answer
           {"pk": 612, "item": 608, "order": 313, "quantity": 1.0,
            "order_detail": {"reference": "SO-0032"}, "shipment_detail": {"reference": "1"}}]
RECEIVE = ("ro", "receive", "4", "--line", "89", "--location", "Shelf")


def test_a_receipt_says_and_logs_what_the_shipment_record_loses(monkeypatch, capsys):
    """The server deletes the sales order allocations of an item that is
    returned whole, off an order or on one (1.7.7 source, 2026-12-26)."""
    data = {"order/ro-line/": [LINE], "stock/607/": ITEM, "order/so-allocation/": SENT_ON}
    warning = ("warning: the server removes this item from the record of the sales order "
               "shipment it went out on (SO-0031 shipment 1; 1 allocation(s)); the write log "
               "keeps them")
    run(FakeClient(**data), *RECEIVE)
    assert capsys.readouterr().out.splitlines()[0] == warning
    c = applied(monkeypatch, *RECEIVE, data=data, answer={})
    assert [e["snapshot"] for e in c.logged] == [{"allocations": SENT_ON[:1]}]


def test_a_receipt_of_part_of_an_item_leaves_the_shipment_record(monkeypatch, capsys):
    data = {"order/ro-line/": [{**LINE, "quantity": 2.0}], "order/so-allocation/": SENT_ON,
            "stock/607/": {**ITEM, "serial": None, "quantity": 5.0}}
    c = applied(monkeypatch, *RECEIVE, data=data, answer={})
    assert ["snapshot" in e for e in c.logged] == [False]
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  RO RMA-0012 (In Progress): line 89, 2 of stock pk 607 into Stores/Shelf, "
        "status quarantined")


ACME = {"pk": 531, "name": "Acme", "is_customer": True, "active": True}
CUSTOMER = {"company/531/": ACME}
EXTRA = {"pk": 93, "order": 77, "reference": "Carriage", "quantity": 1.0, "price": "12.50"}
LISTED = {**RO, "customer_detail": ACME, "creation_date": "2003-06-02",
          "issue_date": "2003-06-03", "target_date": "2003-07-01", "complete_date": None,
          "line_items": 1, "customer_reference": "ACME-0041", "description": "Noisy fan"}
SHOWN = {**LINE, "item_detail": {"serial": "Q367"}, "part_detail": {"name": "WIDGET-A"},
         "notes": "noisy"}


def test_list_asks_for_the_open_orders_of_one_customer(capsys):
    client = FakeClient(**CUSTOMER, **{"order/ro/": [dict(LISTED)]})
    run(client, "ro", "list", "--open", "--customer", "pk:531")
    assert client.lists == [("order/ro/", {
        "ordering": "-reference", "customer_detail": "true", "customer": 531,
        "outstanding": "true"})]
    assert capsys.readouterr().out.splitlines() == [
        "pk  ref       customer  status       created     target      complete  lines  "
        "customer ref",
        "77  RMA-0012  Acme      In Progress  2003-06-02  2003-07-01            1      "
        "ACME-0041"]


def test_show_prints_the_lines_and_the_extra_lines(records, capsys):
    records(ro=LISTED)
    client = FakeClient(**{"order/ro-line/": [SHOWN], "order/ro-extra-line/": [EXTRA],
                           "company/531/": {"pk": 531, "name": "Globex"}})
    run(client, "ro", "show", "4")
    assert client.lists == [
        ("order/ro-line/", {"order": 77, "item_detail": "true", "part_detail": "true"}),
        ("order/ro-extra-line/", {"order": 77})]
    assert capsys.readouterr().out.splitlines() == [
        "pk            77",
        "reference     RMA-0012",
        "customer      531 Globex",
        "customer ref  ACME-0041",
        "status        In Progress",
        "created       2003-06-02",
        "issued        2003-06-03",
        "target        2003-07-01",
        "complete      ",
        "description   Noisy fan",
        "lines:",
        "pk  stock  serial  part      qty  received  notes",
        "89  607    Q367    WIDGET-A  1              noisy",
        "extra lines:",
        "pk  reference  qty  price  currency",
        "93  Carriage   1    12.50"]
    run(client, "ro", "show", "4", "--json")
    assert json.loads(capsys.readouterr().out) == {
        **LISTED, "lines": [SHOWN], "extra_lines": [EXTRA]}


CREATE = ("ro", "create", "--customer", "pk:531")


def test_create_takes_the_next_reference_from_the_server(monkeypatch, capsys):
    next_reference(monkeypatch, {"order/ro/": "RMA-0013"})
    assert sent(*CREATE, data=CUSTOMER) == (
        "ro.create", "POST", "order/ro/",
        {"customer": 531, "reference": "RMA-0013", "description": "",
         "customer_reference": "", "responsible": 1})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new RO RMA-0013 for Acme (pk 531)")
    taken = {**CUSTOMER, "order/ro/": lambda reference: [{"pk": 78, "reference": reference}]}
    assert refusal(*CREATE, data=taken) == "RO reference RMA-0013 already exists"
    next_reference(monkeypatch, {"order/ro/": None})
    assert refusal(*CREATE, data=CUSTOMER) == (
        "could not determine next RO reference; give --reference")


def test_create_sends_what_is_given():
    assert sent(*CREATE, "--reference", "RMA-0014", "--target", "2999-01-01",
                "--description", " Noisy fan ", "--customer-reference", " ACME-0041 ",
                data=CUSTOMER)[3] == {
        "customer": 531, "reference": "RMA-0014", "description": "Noisy fan",
        "customer_reference": "ACME-0041", "responsible": 1, "target_date": "2999-01-01"}


@pytest.mark.parametrize("more, data, message", [
    (["--reference", "RMA-0012"], {"order/ro/": lambda reference: [RO]},
     "RO reference RMA-0012 already exists"),
    (["--target", "01/07/2003"], {}, "target date must be YYYY-MM-DD, got '01/07/2003'"),
    ([], {"company/531/": {**ACME, "name": "Globex", "is_customer": False}},
     "company Globex is not flagged as a customer; if it is to be one, set that flag first "
     "(`company set pk:531 --customer`)"),
    ([], {"company/531/": {**ACME, "active": False}},
     "customer Acme is inactive; if it is to be used again, make it active first (`company set "
     "pk:531 --active`)"),
])
def test_creations_that_are_refused(more, data, message):
    assert refusal(*CREATE, *more, data={**CUSTOMER, **data}) == message


def test_a_target_date_that_is_past_is_sent_and_noted(records, capsys):
    """An order is often entered after it was due."""
    assert sent(*CREATE, "--reference", "RMA-0014", "--target", "2003-07-01",
                data=CUSTOMER)[3]["target_date"] == "2003-07-01"
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new RO RMA-0014 for Acme (pk 531); target date 2003-07-01 is in the past")
    assert sent("ro", "set", "4", "--target", "2003-07-01", "--description", "Late") == (
        "ro.set", "PATCH", "order/ro/77/",
        {"description": "Late", "target_date": "2003-07-01"})
    assert capsys.readouterr().out.splitlines()[2] == (
        "target:  RO RMA-0012 (In Progress): description, target_date; target date 2003-07-01 "
        "is in the past")
    records(ro={**RO, "target_date": "2003-07-01"})
    run(FakeClient(policy := Recorder()), "ro", "set", "4", "--target", "2003-07-01")
    assert policy.seen == []
    assert capsys.readouterr().out == "no change: RMA-0012 already reads as given\n"
    # whatever became of the order since: a command run again asks for nothing
    records(ro={**RO, "target_date": "2003-07-01", "status": 30})
    run(FakeClient(), "ro", "set", "4", "--target", "2003-07-01")
    assert capsys.readouterr().out == "no change: RMA-0012 already reads as given\n"


def test_create_takes_the_whole_name_of_a_customer():
    """An order for a customer who is not on record yet would otherwise go
    to the one whose name holds theirs."""
    globex = {"pk": 533, "name": "Globex & Sons", "is_customer": True, "active": True}
    assert refusal("ro", "create", "--customer", "Globex", data={"company/": [globex]}) == (
        "company 'Globex' is not the whole name of a company; it is part of: pk 533: Globex & "
        "Sons. Give the whole name or pk:<n>")
    assert sent("ro", "create", "--customer", "globex & sons",
                data={"company/": [globex]})[3]["customer"] == 533
    # a list filter goes on taking part of one
    client = FakeClient(**{"company/": [globex]})
    run(client, "ro", "list", "--customer", "Globex")
    assert client.lists[-1][1]["customer"] == 533


def test_create_gives_the_order_to_a_group_or_a_user():
    owners = {**CUSTOMER, "user/owner/": [
        {"pk": 1, "owner_model": "user", "owner_id": 1, "name": "alice"},
        {"pk": 2, "owner_model": "group", "owner_id": 1, "name": "Returns"}]}
    assert sent(*CREATE, "--responsible", "returns", data=owners)[3]["responsible"] == 2
    assert sent(*CREATE, "--responsible", "user:alice", data=owners)[3]["responsible"] == 1


ADD_EXTRA = ("ro", "add-extra", "4", "--reference", "Carriage", "--quantity")


@pytest.mark.parametrize("more, currency, payload", [
    ([], None, {}),
    (["--price", "12.5"], None, {"price": 12.5}),
    (["--price", "12.5"], "EUR", {"price": 12.5, "price_currency": "EUR"}),
    (["--price", "12.5", "--currency", "GBP"], "EUR", {"price": 12.5, "price_currency": "GBP"}),
])
def test_add_extra(more, currency, payload):
    config = Config(server="https://inventree.example", token="unused", log=None,
                    currency=currency)
    assert sent(*ADD_EXTRA, "1", *more, config=config) == (
        "ro.add-extra", "POST", "order/ro-extra-line/",
        {"order": 77, "reference": "Carriage", "quantity": 1.0, **payload})


def test_extra_lines_that_are_refused(records):
    assert refusal(*ADD_EXTRA, "0") == "quantity must be positive"
    assert refusal(*ADD_EXTRA, "0.333333") == (
        "quantity 0.333333 has more than five decimal places, the most the server holds")
    records(ro={**RO, "status": 30})
    assert refusal(*ADD_EXTRA, "1", data=setting("False")) == (
        "return order RMA-0012 is Complete, and this server locks a completed order: its "
        "setting RETURNORDER_EDIT_COMPLETED_ORDERS is off. If the order is to be corrected, an "
        "administrator turns that on first")


def setting(value):
    key = "RETURNORDER_EDIT_COMPLETED_ORDERS"
    return {f"settings/global/{key}/": {"key": key, "value": value}}


def test_a_complete_order_is_corrected_where_the_server_allows_it(records, capsys):
    """The customer's credit note is often agreed after the goods are back.
    What was to come back is fixed by then."""
    records(ro={**RO, "status": 30, "status_text": "Complete"})
    assert sent(*ADD_EXTRA, "1", data=setting("True"))[2] == "order/ro-extra-line/"
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  RO RMA-0012 (Complete): extra line 'Carriage' x 1 with no price")
    assert sent("ro", "set", "4", "--customer-reference", "ACME-0041",
                data=setting("True"))[3] == {"customer_reference": "ACME-0041"}
    assert capsys.readouterr().out.splitlines()[1] == (
        "target:  RO RMA-0012 (Complete): customer_reference")
    assert refusal("ro", "add-line", "4", "--item", "Q367", data=setting("True")) == (
        "return order RMA-0012 is Complete; the quantities of a closed order are fixed, and it "
        "takes no new part line")


def test_the_setting_is_read_only_for_a_complete_order():
    def unasked():
        raise AssertionError("an open order needs no setting")
    key = "settings/global/RETURNORDER_EDIT_COMPLETED_ORDERS/"
    assert sent(*ADD_EXTRA, "1", data={key: unasked})[2] == "order/ro-extra-line/"


DISCOUNT = ("ro", "add-extra", "4", "--reference", "Discount", "--quantity", "1", "--price")


@pytest.mark.parametrize("ro, more, shown", [
    ({"order_currency": "EUR"}, ["12.5"], "12.5 EUR"),
    ({"order_currency": "EUR"}, ["-50"], "-50 EUR, a credit"),
    ({"order_currency": "EUR", "total_price": "80.00"}, ["-50"], "-50 EUR, a credit"),
    ({"order_currency": "EUR", "total_price": "40.00"}, ["-50"],
     "-50 EUR, a credit; the order's total is then below zero, and the server takes no change "
     "to the order itself until a line is altered"),
    # the total is in the customer's currency where the order names none
    ({"total_price": "40.00"}, ["-50", "--currency", "USD"],
     "-50 USD, a credit; the order's total is then below zero, and the server takes no change "
     "to the order itself until a line is altered"),
    ({"total_price": "40.00"}, ["-50", "--currency", "GBP"], "-50 GBP, a credit"),
    ({"customer": None}, ["-50"], "-50 in the default currency of the server, a credit"),
])
def test_the_target_names_the_price_and_that_it_is_a_credit(records, capsys, ro, more, shown):
    records(ro={**RO, **ro})
    data = {"company/531/": {**ACME, "currency": "USD"}}
    assert sent(*DISCOUNT, *more, data=data)[3]["price"] == float(more[0])
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  RO RMA-0012 (In Progress): extra line 'Discount' x 1 at {shown}")


@pytest.mark.parametrize("ro, customer, currency", [
    ({"order_currency": "CHF"}, {"currency": "USD"}, "CHF"),
    ({}, {"currency": "USD"}, "USD"),
    ({}, {}, "EUR"),
])
def test_a_price_is_in_the_currency_of_the_order_before_the_configured_one(records, ro, customer,
                                                                           currency):
    records(ro={**RO, **ro})
    config = Config(server="https://inventree.example", token="unused", log=None,
                    currency="EUR")
    assert sent(*DISCOUNT, "12.5", config=config,
                data={"company/531/": {**ACME, **customer}})[3]["price_currency"] == currency


def test_set_sends_only_what_differs(records, capsys):
    records(ro={**RO, "description": "Noisy fan"})
    assert sent("ro", "set", "4", "--description", "Noisy fan", "--target", "2999-01-01",
                "--customer-reference", "ACME-0041") == (
        "ro.set", "PATCH", "order/ro/77/",
        {"customer_reference": "ACME-0041", "target_date": "2999-01-01"})
    assert capsys.readouterr().out.splitlines()[:3] == [
        "customer_reference: None -> 'ACME-0041'", "target_date: None -> '2999-01-01'",
        "target:  RO RMA-0012 (In Progress): customer_reference, target_date"]


def test_set_that_changes_nothing_is_not_sent(records, capsys):
    records(ro={**RO, "description": "Noisy fan"})
    policy = Recorder()
    run(FakeClient(policy), "ro", "set", "4", "--description", " Noisy fan ")
    assert policy.seen == []
    assert capsys.readouterr().out == "no change: RMA-0012 already reads as given\n"


@pytest.mark.parametrize("ro, more, message", [
    ({}, [], "nothing to set"),
    ({}, ["--description", " "],
     "description is empty; to empty the field use --clear description"),
    ({}, ["--target", "01/07/2003"], "target date must be YYYY-MM-DD, got '01/07/2003'"),
    ({"status": 30}, ["--description", "Noisy fan"],
     "return order RMA-0012 is Complete, and this server may lock a completed order: its "
     "setting RETURNORDER_EDIT_COMPLETED_ORDERS cannot be read. Correct the order in the web "
     "UI"),
    ({"status": 40}, ["--description", "Noisy fan"],
     "return order RMA-0012 is Cancelled; it can only be edited while Pending, In Progress or "
     "On Hold"),
])
def test_settings_that_are_refused(records, ro, more, message):
    records(ro={**RO, **ro})
    assert refusal("ro", "set", "4", *more) == message


def test_an_applied_change_is_logged_with_the_order_either_side(monkeypatch, capsys):
    before, after = {**RO, "description": ""}, {**RO, "description": "Noisy fan"}
    c = applied(monkeypatch, "ro", "set", "4", "--description", "Noisy fan",
                data={"order/ro/77/": before}, answer=after, after={"order/ro/77/": after})
    assert c.sent == [("PATCH", "order/ro/77/", {"description": "Noisy fan"}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(before, after)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 77"


def test_an_applied_creation_reports_the_new_record(monkeypatch, capsys):
    c = applied(monkeypatch, *CREATE, "--reference", "RMA-0013", data=CUSTOMER,
                answer={"pk": 94})
    assert c.sent == [("POST", "order/ro/", {
        "customer": 531, "reference": "RMA-0013", "description": "",
        "customer_reference": "", "responsible": 1}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(None, None)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 94"


@pytest.mark.parametrize("argv, sent, changed", [
    (("ro", "add-line", "4", "--item", "Q367"),
     ("POST", "order/ro-line/", {"order": 77, "item": 607, "quantity": 1.0, "notes": ""}),
     {"line_items": 1}),
    ((*ADD_EXTRA, "1", "--price", "12.5"),
     ("POST", "order/ro-extra-line/",
      {"order": 77, "reference": "Carriage", "quantity": 1.0, "price": 12.5}),
     {"total_price": "12.50"}),
])
def test_an_applied_line_is_logged_with_the_order_either_side(monkeypatch, capsys, argv,
                                                              sent, changed):
    before = {**RO, "line_items": 0, "total_price": "0.00"}
    after = {**before, **changed}
    c = applied(monkeypatch, *argv, data={"order/ro/77/": before}, answer={"pk": 94},
                after={"order/ro/77/": after})
    assert c.sent == [(*sent, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [(before, after)]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 94"


# -- an order with more lines than one read ---------------------------------

class Server(FakeClient):
    """Sends no more rows than a list asks for, as a server does. A list
    read whole asks for all of them."""

    def list(self, url, /, limit=200, **params):
        return super().list(url, limit=limit, **params)[:limit]


def long_order(last):
    """The lines of an order: two hundred that are back, then `last`."""
    return [*({**LINE, "pk": 1000 + n, "item": 2000 + n, "received_date": "2003-07-02"}
              for n in range(200)), last]


def test_complete_needs_every_line_of_a_long_order_back():
    """The server completes a return order without looking at its lines
    (1.7.7 source, 2026-12-25)."""
    assert refused(Server(**{"order/ro-line/": long_order(LINE)}), "ro", "complete", "4") == (
        "RMA-0012 is short: line 89 GADGET-A 0 of 1 received. Receive what is missing "
        "(`ro receive`); if the rest will not come, give --accept-short to close the order "
        "without it")


def test_an_order_is_closed_without_what_the_customer_keeps(capsys):
    """The server takes the request with no word of the lines."""
    data = {"order/ro-line/": [{**LINE, "received_date": "2003-07-02"},
                               {**LINE, "pk": 90, "item": 608},
                               {**LINE, "pk": 91, "item": 609, "quantity": 2.5}]}
    assert sent("ro", "complete", "4", "--accept-short", data=data) == (
        "ro.complete", "POST", "order/ro/77/complete/", {})
    assert capsys.readouterr().out.splitlines()[:2] == [
        "target:  RO RMA-0012 (In Progress) -> Complete, short: line 90 GADGET-A 0 of 1 "
        "received; line 91 GADGET-A 0 of 2.5 received",
        "warning: a Complete order is not opened again, here or in the web UI"]


def test_an_order_with_nothing_back_is_not_closed_short(capsys):
    fee = {"order/ro-extra-line/": [EXTRA]}
    assert refusal("ro", "complete", "4", "--accept-short",
                   data={**fee, "order/ro-line/": [LINE]}) == (
        "nothing has been received on RMA-0012; cancel it in the web UI")
    # extra lines alone leave nothing to come back
    assert sent("ro", "complete", "4", "--accept-short", data=fee)[2] == "order/ro/77/complete/"
    assert capsys.readouterr().out.splitlines()[:2] == [
        "note: --accept-short is not needed here",
        "target:  RO RMA-0012 (In Progress) -> Complete"]
    assert refusal("ro", "complete", "4", "--accept-short") == NO_LINES


def test_an_order_too_long_to_read_whole_is_not_completed_on_part_of_it():
    lines = [{**LINE, "pk": 10000 + n, "received_date": "2003-07-02"} for n in range(5001)]
    assert refusal("ro", "complete", "4", data={"order/ro-line/": lines}) == (
        "GET order/ro-line/: the server holds 5001 records and this command reads at most "
        "5000 before it decides. Refused, because it would decide on part of them")


def test_receive_reaches_a_line_past_the_first_two_hundred():
    policy = Recorder()
    run(Server(policy, **{"order/ro-line/": long_order(LINE), "stock/607/": ITEM}),
        "ro", "receive", "4", "--line", "89", "--location", "Shelf")
    assert [given["payload"] for _, given in policy.seen] == [
        {"items": [{"item": 89, "status": 75}], "location": 203, "note": ""}]


def test_an_item_on_a_long_order_is_not_added_again():
    assert refused(Server(**{"order/ro-line/": long_order(LINE)}),
                   "ro", "add-line", "4", "--item", "Q367") == (
        "stock pk 607 is already on RMA-0012")


def test_receive_names_a_line_the_order_does_not_have():
    assert refusal("ro", "receive", "4", "--line", "90", "--location", "Shelf",
                   data={"order/ro-line/": [LINE]}) == "RMA-0012 has no line with pk 90"


@pytest.mark.parametrize("limit, shown", [([], 200), (["--limit", "300"], 201)])
def test_show_lists_as_many_lines_as_the_limit_allows(limit, shown, capsys):
    client = Server(**{"order/ro-line/": long_order(LINE)})
    run(client, "ro", "show", "4", "--json", *limit)
    assert len(json.loads(capsys.readouterr().out)["lines"]) == shown


# -- a currency goes with a price ---------------------------------------------

NO_PRICE = "--currency is given without --price; a line with no price takes no currency"


def test_a_currency_with_no_price_is_refused_not_dropped():
    assert refusal(*ADD_EXTRA, "1", "--currency", "GBP") == NO_PRICE
    with pytest.raises(CliError) as e:
        v.check_ro_extra(RO, 1.0, None, "GBP")
    assert str(e.value) == NO_PRICE
    assert v.check_ro_extra(RO, 1.0, 12.5, "GBP") is None
    assert v.check_ro_extra(RO, 1.0, None) is None


def test_the_default_currency_alone_is_not_a_currency_given():
    config = Config(server="https://inventree.example", token="unused", log=None,
                    currency="EUR")
    assert sent(*ADD_EXTRA, "1", config=config)[3] == {
        "order": 77, "reference": "Carriage", "quantity": 1.0}


# -- what a policy is told ------------------------------------------------------

def test_an_upload_tells_the_policy_which_order_it_is_for(tmp_path):
    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF")
    policy = Recorder()
    run(FakeClient(policy), "ro", "attach", "4", str(f))
    (event, given), = policy.seen
    assert (event, given["url"], given["ro"]) == ("ro.attach", "attachment/", RO)


def test_a_pdf_says_when_no_copy_is_on_the_order(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(FakeClient, "download", lambda self, url, out: None)
    template = {"pk": 3, "name": "InvenTree Return Order", "enabled": True,
                "attach_to_model": False}
    applied(monkeypatch, "ro", "pdf", "4", "-o", str(tmp_path / "out.pdf"),
            data={"report/template/": [template]},
            answer={"pk": 141, "complete": True, "output": "/media/out.pdf"})
    assert capsys.readouterr().err == (
        "note: no copy is attached to RMA-0012; --attach adds one\n")


# -- how the stock and the numbers read ------------------------------------------

LABELLED = {**ITEM, "part_detail": {"IPN": "W-0001", "name": "WIDGET-A"}}


def target(capsys, *argv, data=None):
    run(FakeClient(**(data or {})), *argv)
    return capsys.readouterr().out.splitlines()[0]


def test_the_target_names_the_stock_as_the_stock_verbs_do(records, capsys):
    """By its serial and part, so that the item a serial found can be
    checked before --apply."""
    records(stock=LABELLED)
    assert target(capsys, "ro", "add-line", "4", "--item", "Q367") == (
        "target:  RO RMA-0012 (In Progress): 1 of stock Q367 (W-0001 WIDGET-A)")
    assert target(capsys, "ro", "receive", "4", "--line", "89", "--location", "Shelf",
                  data={"order/ro-line/": [LINE], "stock/607/": LABELLED}) == (
        "target:  RO RMA-0012 (In Progress): line 89, 1 of stock Q367 (W-0001 WIDGET-A) "
        "into Stores/Shelf, status quarantined")


def test_a_large_quantity_is_written_out_in_full():
    bulk = {**ITEM, "serial": None, "quantity": 1234567.5}
    with pytest.raises(CliError) as e:
        v.check_ro_add_line(RO, bulk, 1234568, [])
    assert str(e.value) == "stock pk 607 holds 1234567.5; cannot return 1234568"
    with pytest.raises(CliError) as e:
        v.check_ro_receive(RO, {**LINE, "quantity": 1234568}, bulk)
    assert str(e.value) == "stock pk 607 holds 1234567.5; line 89 returns 1234568"


@pytest.mark.parametrize("argv, flag", [
    (("ro", "add-line", "4", "--item", "Q367", "--quantity", "nan"), "--quantity"),
    ((*ADD_EXTRA, "inf"), "--quantity"),
    ((*ADD_EXTRA, "1", "--price", "nan"), "--price"),
])
def test_a_number_that_is_not_finite_is_a_usage_error(argv, flag, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(), *argv)
    assert e.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"inventree-cli ro {argv[1]}: error: argument {flag}: invalid finite_number value: "
        f"{argv[-1]!r}")


def test_a_return_finer_than_the_server_holds_is_refused():
    with pytest.raises(CliError) as e:
        v.check_ro_add_line(RO, {**ITEM, "serial": None, "quantity": 5}, 0.333333, [])
    assert str(e.value) == (
        "quantity 0.333333 has more than five decimal places, the most the server holds")


def test_the_states_have_names():
    assert (v.RO_PENDING, v.RO_IN_PROGRESS, v.RO_ON_HOLD) == (10, 20, 25)
    assert [v.RO_STATUS[s] for s in sorted(v.RO_OPEN)] == ["Pending", "In Progress", "On Hold"]
    assert [v.RO_STATUS[s] for s in sorted(v.RO_HOLDABLE)] == ["Pending", "In Progress"]


def test_an_order_on_hold_or_closed_is_not_put_on_hold(records, capsys):
    records(ro={**RO, "status": 25})
    run(FakeClient(policy := Recorder()), "ro", "hold", "4")
    assert capsys.readouterr().out == "no change: return order RMA-0012 is already On Hold\n"
    assert policy.seen == []
    records(ro={**RO, "status": 30})
    assert refusal("ro", "hold", "4") == (
        "return order RMA-0012 is Complete; a hold needs Pending or In Progress")


def test_a_line_may_be_given_as_a_pk_in_either_form():
    data = {"order/ro-line/": [LINE], "stock/607/": ITEM}
    for ref in ("89", "pk:89"):
        assert sent("ro", "receive", "4", "--line", ref, "--location", "Shelf",
                    data=data)[3]["items"] == [{"item": 89, "status": 75}]
    assert refusal("ro", "receive", "4", "--line", "GADGET-A", "--location", "Shelf",
                   data=data) == (
        "line 'GADGET-A': a line is named by its pk alone, as <n> or pk:<n>")


def test_an_issue_says_that_it_replaces_the_date_of_an_earlier_one(records, capsys):
    held = {**RO, "status": 25, "status_text": "On Hold", "issue_date": "2003-06-03"}
    records(ro=held)
    sent("ro", "issue", "4", data={"order/ro-line/": [LINE]})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  RO RMA-0012 (On Hold) -> In Progress; the server replaces its issue date, "
        "2003-06-03, with today's")


def test_a_target_before_the_start_date_of_the_order_is_refused(records):
    records(ro={**RO, "start_date": "2027-02-01"})
    assert refusal("ro", "set", "4", "--target", "2025-03-01") == (
        "target date 2025-03-01 is before the start date 2027-02-01 of RMA-0012; change the start "
        "date in the web UI first")
