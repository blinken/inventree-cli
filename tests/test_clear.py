"""--clear on the set verbs: a field is emptied where it is named, and in no
other way. One table of cases for every verb, so that each has the same
form, and then what differs between them."""

import argparse

import pytest

from inventree_cli import CliError
from inventree_cli import validate as v
from inventree_cli.__main__ import build_parser
from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, applied, refusal, sent

SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "parent": None,
         "description": "Resistors 10k", "structural": False, "location_type": 21}
BOARDS = {"pk": 242, "name": "Boards", "pathstring": "Boards", "parent": None,
          "description": "Printed boards", "default_location": 203, "default_keywords": "pcb"}
CONTOSO = {"pk": 512, "name": "Contoso", "description": "Springs", "currency": "GBP",
           "website": "https://contoso.example", "email": "sales@contoso.example",
           "is_supplier": True, "active": True}
SOURCE = {"pk": 541, "SKU": "WIDGET-1", "supplier": 512, "part": 401, "description": "Reel",
          "link": "https://contoso.example/widget-1", "note": "Ask for tape", "active": True}
WORKS = {"pk": 216, "company": 512, "title": "Works", "line1": "34 Example Row",
         "line2": "Unit 4", "postal_code": "AB1 2CD", "postal_city": "Anytown",
         "province": "Exampleshire", "country": "United Kingdom", "primary": True}
WIDGET = {"pk": 401, "name": "WIDGET", "full_name": "WIDGET", "active": True, "testable": True,
          "assembly": True, "keywords": "resistor", "link": "https://acme.example/widget",
          "default_location": 203, "locked": False}
BOM_LINE = {"pk": 451, "part": 401, "sub_part": 409, "quantity": 2.0, "note": "Glue it",
            "reference": "R1 R2", "sub_part_detail": {"name": "PEG-RED"}}
LEAK = {"pk": 331, "part": 401, "key": "leaktest", "test_name": "Leak test",
        "description": "Shake it.", "choices": "pass,fail", "required": True, "enabled": True}
REEL = {"pk": 605, "serial": None, "part": 401, "quantity": 5.0, "part_detail": {"name": "WIDGET"},
        "expiry_date": "2004-03-29", "packaging": "reel", "owner": 62,
        "link": "https://acme.example/reel"}
PO = {"pk": 73, "reference": "PO-0014", "status": 20, "status_text": "Placed", "supplier": 512,
      "supplier_name": "Contoso", "description": "Spares", "supplier_reference": "C-88",
      "address": 216, "target_date": "2003-07-02"}
PO_LINE = {"pk": 85, "order": 73, "part": 541, "sku": "WIDGET-1", "quantity": 10.0,
           "received": 0, "notes": "By air", "target_date": "2003-07-02"}
PO_EXTRA = {"pk": 89, "order": 73, "reference": "Carriage", "quantity": 1.0, "notes": "By air"}
SO = {"pk": 72, "reference": "SO-0012", "status": 15, "customer": 531, "description": "Spares",
      "customer_reference": "G-7", "target_date": "2003-07-02"}
SO_LINE = {"pk": 81, "order": 72, "part": 401, "quantity": 5.0, "sale_price": None,
           "notes": "By air", "target_date": "2003-07-02", "part_detail": {"name": "GADGET-A"}}
SO_EXTRA = {"pk": 82, "order": 72, "reference": "Carriage", "quantity": 1.0, "price": None,
            "notes": "By air", "target_date": "2003-07-02"}
SHIPMENT = {"pk": 91, "order": 72, "reference": "1", "shipment_date": None, "checked_by": None,
            "tracking_number": "TRKAAA1", "delivery_date": None, "invoice_number": "INV-A",
            "link": "https://globex.example/1", "shipment_address": 217}
SENT = {**SHIPMENT, "shipment_date": "2003-06-20", "delivery_date": "2003-06-23"}
RO = {"pk": 77, "reference": "RMA-0012", "status": 20, "status_text": "In Progress",
      "customer": 531, "description": "Noisy fan", "customer_reference": "G-8",
      "target_date": "2003-07-02"}
BUILD = {"pk": 74, "reference": "BO-0013", "status": 20, "status_text": "Production",
         "part": 401, "part_name": "WIDGET", "quantity": 7, "title": "Rush",
         "target_date": "2003-07-02", "destination": 203}

LATE = "; with no target date it is never overdue"

# event: the command, the URL, what is sent with every change, the target up
# to its fields, the record, and of each flag the field, what empties it and
# what the target says of that.
VERBS = {
    "location.set": (["pk:203"], "stock/location/203/", {}, "location Stores/Shelf: ", SHELF, {
        "description": ("description", "", ""),
        "type": ("location_type", None, "")}),
    "category.set": (["pk:242"], "part/category/242/", {}, "category Boards: ", BOARDS, {
        "description": ("description", "", ""),
        "default-location": (
            "default_location", None, "; parts without one of their own then use that of the "
            "category above, if it has one"),
        "keywords": ("default_keywords", "", "")}),
    "company.set": (["pk:512"], "company/512/", {}, "company 512 Contoso: ", CONTOSO, {
        "description": ("description", "", ""),
        "website": ("website", "", ""),
        "email": ("email", "", "")}),
    "company.supplier-part-set": (
        ["pk:512", "--supplier-part", "pk:541"], "company/part/541/", {},
        "Contoso WIDGET-1: ", SOURCE, {
            "description": ("description", "", ""),
            "link": ("link", "", ""),
            "note": ("note", "", "")}),
    "company.address-set": (
        ["pk:512", "--address", "216"], "company/address/216/", {},
        "company 512 Contoso: address 216: ", WORKS, {
            "line2": ("line2", "", ""),
            "postcode": ("postal_code", "", ""),
            "city": ("postal_city", "", ""),
            "province": ("province", "", ""),
            "country": ("country", "", "")}),
    "part.set": (["pk:401"], "part/401/", {}, "part 401 WIDGET: ", WIDGET, {
        "keywords": ("keywords", "", ""),
        "link": ("link", "", ""),
        "default-location": (
            "default_location", None,
            "; the default location of its category is then used, if it has one")}),
    "part.bom-set": (
        ["pk:401", "--line", "451"], "bom/451/", {"part": 401, "sub_part": 409},
        "BOM of 401 WIDGET, line 451: ", BOM_LINE, {
            "note": ("note", "", ""),
            "reference": ("reference", "", "")}),
    "part.template-set": (
        ["pk:401", "leaktest"], "part/test-template/331/", {},
        "part 401 WIDGET, template 331 'Leak test': ", LEAK, {
            "choices": ("choices", "", "; any value is then accepted")}),
    "stock.set": (["pk:605"], "stock/605/", {}, "stock pk 605 (WIDGET): ", REEL, {
        "expiry": ("expiry_date", None, "; it no longer expires"),
        "packaging": ("packaging", "", ""),
        "link": ("link", "", ""),
        "owner": ("owner", None, "")}),
    "po.set": (["pk:73"], "order/po/73/", {}, "PO PO-0014 (Contoso, Placed): ", PO, {
        "description": ("description", "", ""),
        "supplier-reference": ("supplier_reference", "", ""),
        "address": ("address", None, "; the supplier's primary address is then used"),
        "target": ("target_date", None, LATE)}),
    "po.set-line": (
        ["pk:73", "--line", "pk:85"], "order/po-line/85/",
        {"order": 73, "part": 541, "auto_pricing": False},
        "PO PO-0014 (Contoso, Placed): line 85 WIDGET-1: ", PO_LINE, {
            "notes": ("notes", "", ""),
            "target": ("target_date", None, LATE)}),
    "po.set-extra": (
        ["pk:73", "--line", "89"], "order/po-extra-line/89/", {"order": 73},
        "PO PO-0014 (Contoso, Placed): extra line 89 'Carriage': ", PO_EXTRA, {
            "notes": ("notes", "", "")}),
    "so.set": (["pk:72"], "order/so/72/", {}, "SO SO-0012 (In Progress): ", SO, {
        "description": ("description", "", ""),
        "target": ("target_date", None, LATE),
        "customer-reference": ("customer_reference", "", "")}),
    "so.shipment-set": (
        ["pk:72", "--shipment", "1"], "order/so/shipment/91/", {}, "SO SO-0012 shipment 1: ",
        SHIPMENT, {
            "tracking": ("tracking_number", "", ""),
            "delivery-date": ("delivery_date", None,
                              "; the shipment then reads as not delivered"),
            "invoice": ("invoice_number", "", ""),
            "link": ("link", "", ""),
            "address": ("shipment_address", None, "; the order's address is then used, or else "
                                                  "the customer's primary one")}),
    "so.set-line": (
        ["pk:72", "--line", "81"], "order/so-line/81/", {"order": 72, "part": 401},
        "SO SO-0012 (In Progress): line 81 GADGET-A: ", SO_LINE, {
            "notes": ("notes", "", ""),
            "target": ("target_date", None, LATE)}),
    "so.set-extra": (
        ["pk:72", "--line", "82"], "order/so-extra-line/82/", {"order": 72},
        "SO SO-0012 (In Progress): extra line 82 'Carriage': ", SO_EXTRA, {
            "notes": ("notes", "", ""),
            "target": ("target_date", None, "")}),
    "ro.set": (["pk:77"], "order/ro/77/", {}, "RO RMA-0012 (In Progress): ", RO, {
        "description": ("description", "", ""),
        "target": ("target_date", None, LATE),
        "customer-reference": ("customer_reference", "", "")}),
    "build.set": (["pk:74"], "build/74/", {}, "build BO-0013 (WIDGET, Production): ", BUILD, {
        "title": ("title", "", ""),
        "target": ("target_date", None, LATE),
        "destination": ("destination", None,
                        "; new outputs then go to the part's default location")}),
}
# the record that each verb says is as asked already
UNCHANGED = {
    "location.set": "location Stores/Shelf", "category.set": "category Boards",
    "company.set": "Contoso", "company.supplier-part-set": "supplier part 'WIDGET-1'",
    "company.address-set": "address 216", "part.set": "part 401 WIDGET",
    "part.bom-set": "BOM line 451", "part.template-set": "template 331 'Leak test'",
    "stock.set": "stock pk 605 (WIDGET)", "po.set": "PO PO-0014 (Contoso, Placed)",
    "po.set-line": "PO PO-0014 (Contoso, Placed): line 85 WIDGET-1",
    "po.set-extra": "PO PO-0014 (Contoso, Placed): extra line 89", "so.set": "SO-0012",
    "so.shipment-set": "shipment 1", "so.set-line": "line 81 GADGET-A",
    "so.set-extra": "extra line 82 'Carriage'", "ro.set": "RMA-0012", "build.set": "BO-0013"}
CASES = [(event, flag) for event, (*_, flags) in VERBS.items() for flag in flags]


def server(**changed):
    """Every record named above, each as `changed` has it by its URL, in the
    list it is read from and under its own address."""
    records = {url: {**record, **changed.get(url, {})}
               for _, url, _, _, record, _ in VERBS.values()}

    def rows(url):
        return [records[f"{url}{pk}/"] for pk in
                (int(u.removeprefix(url).strip("/")) for u in records
                 if u.startswith(url) and u.removeprefix(url).strip("/").isdigit())]
    lists = ("stock/location/", "part/category/", "company/part/", "company/address/", "bom/",
             "part/test-template/", "order/po-line/", "order/po-extra-line/", "order/so-line/",
             "order/so-extra-line/", "order/so/shipment/")
    return {**records, **{url: rows(url) for url in lists},
            "stock/location-type/": [{"pk": 21, "name": "Bin"}]}


def command(event: str, *more) -> list[str]:
    return [*event.split("."), *VERBS[event][0], *more]


def plan(capsys, *argv, data=None) -> list[str]:
    """What a dry run prints ahead of the request."""
    run(FakeClient(**(data or server())), *argv)
    out = capsys.readouterr().out.splitlines()
    return out[:next((i for i, line in enumerate(out) if line.startswith("request:")), len(out))]


def held(event: str, flag: str) -> dict:
    """A server where the field holds something, as each does here but the
    delivery date of a shipment that has not been sent."""
    return server(**({"order/so/shipment/91/": SENT} if flag == "delivery-date" else {}))


def again(flag: str) -> list[str]:
    return ["--replace"] if flag == "delivery-date" else []


# -- the rule, on every verb ----------------------------------------------------------

def test_which_fields_each_verb_empties():
    """The list is fixed in the parser. No name, price, quantity or number
    of a record is on it."""
    offered = {}
    nouns = next(x.choices for x in build_parser()._actions
                 if isinstance(x, argparse._SubParsersAction))
    for noun, parser in nouns.items():
        verbs = next((x.choices for x in parser._actions
                      if isinstance(x, argparse._SubParsersAction)), {})
        for verb, p in verbs.items():
            flags = p._option_string_actions
            if "--clear" in flags:
                offered[f"{noun}.{verb}"] = list(flags["--clear"].choices)
                assert {f"--{name}" for name in offered[f"{noun}.{verb}"]} <= set(flags)
    assert offered == {event: list(flags) for event, (*_, flags) in VERBS.items()}


@pytest.mark.parametrize("event, flag", CASES, ids=[" ".join(case) for case in CASES])
def test_a_field_named_with_clear_is_emptied_and_the_plan_shows_what_it_held(event, flag,
                                                                             capsys):
    _, url, kept, target, record, flags = VERBS[event]
    field, empty, then = flags[flag]
    argv, data = command(event, "--clear", flag, *again(flag)), held(event, flag)
    assert sent(*argv, data=data) == (event, "PATCH", url, {**kept, field: empty})
    capsys.readouterr()
    assert plan(capsys, *argv, data=data) == [
        f"{field}: {data[url][field]!r} -> {empty!r}",
        f"target:  {target}empty {field}{then}"]


@pytest.mark.parametrize("nothing", [None, ""])
@pytest.mark.parametrize("event", VERBS)
def test_fields_that_are_empty_already_are_no_change(event, nothing, capsys):
    _, url, _, _, _, flags = VERBS[event]
    policy = Recorder()
    data = server(**{url: {field: nothing for field, *_ in flags.values()}})
    run(FakeClient(policy, **data), *command(event, *(
        word for flag in flags for word in ("--clear", flag))))
    assert policy.seen == []
    has = "has these values" if event == "part.template-set" else "reads as given"
    assert capsys.readouterr().out == f"no change: {UNCHANGED[event]} already {has}\n"


@pytest.mark.parametrize("event, flag", CASES, ids=[" ".join(case) for case in CASES])
def test_an_empty_value_is_refused_and_the_way_to_empty_the_field_is_named(event, flag):
    """An unset shell variable gives an empty value, so it empties nothing."""
    client = FakeClient(**server())
    value = {"address": "216"}.get(flag, " ")  # a pk, which argparse reads as a number
    if flag == "address":
        said = "give --address or --clear address, not both"
        assert refused(client, *command(event, "--address", value, "--clear", flag)) == said
    else:
        field = VERBS[event][-1][flag][0]
        assert refused(client, *command(event, f"--{flag}", value)) == (
            f"{field} is empty; to empty the field use --clear {flag}")
        assert refused(client, *command(event, f"--{flag}", value, "--clear", flag)) == (
            f"give --{flag} or --clear {flag}, not both")
    assert client.lists == []


@pytest.mark.parametrize("name", ["", "name", "nmae", "expiry_date"])
def test_a_name_that_is_not_on_the_list_is_a_usage_error(name, capsys):
    client = FakeClient(**server())
    with pytest.raises(SystemExit) as e:
        run(client, *command("stock.set", "--clear", name))
    assert e.value.code == 2
    # Python versions quote the names differently, and 3.15 suggests a near one
    said = capsys.readouterr().err.splitlines()[-1].replace("'", "")
    assert said.replace(", maybe you meant expiry?", "") == (
        f"inventree-cli stock set: error: argument --clear: invalid choice: {name} "
        "(choose from expiry, packaging, link, owner)")
    assert client.lists == []


@pytest.mark.parametrize("command_, message", [
    ("location set pk:203 --name", "name is empty"),
    ("company set pk:512 --currency", "currency is empty"),
    ("company address-set pk:512 --address 216 --line1", "line1 is empty"),
    ("part set pk:401 --revision", "revision is empty"),
    ("po set pk:73 --currency", "order_currency is empty"),
    ("po set-extra pk:73 --line 89 --reference", "reference is empty"),
])
def test_a_field_that_cannot_be_emptied_is_refused_as_before(command_, message):
    assert refusal(*command_.split(), "", data=server()) == (
        f"{message}; this field is not emptied by this tool")


# -- the shared check --------------------------------------------------------------------

def test_clear_is_read_against_the_flags_of_the_verb():
    flags = v.CLEARABLE["stock.set"]
    given = dict.fromkeys(flags)
    assert v.check_clear(flags, [], given) == []
    link, expiry = v.check_clear(flags, ["link", "expiry", "link"], given)
    assert (link.field, link.empty, link.then) == ("link", "", "")
    assert (expiry.field, expiry.empty, expiry.then) == (
        "expiry_date", None, "it no longer expires")
    with pytest.raises(CliError) as e:
        v.check_clear(flags, ["link"], {**given, "packaging": ""})
    assert str(e.value) == "packaging is empty; to empty the field use --clear packaging"


def test_the_shared_check_adds_what_is_emptied_to_what_differs():
    clear = v.check_clear(v.CLEARABLE["stock.set"], ["expiry", "owner"], {})
    assert v.check_field_changes(REEL, {"packaging": "tray"}, clear) == {
        "packaging": "tray", "expiry_date": None, "owner": None}
    assert v.check_field_changes(REEL, {"packaging": None}, clear) == {
        "expiry_date": None, "owner": None}
    bare = {**REEL, "expiry_date": None, "owner": None}
    assert v.check_field_changes(bare, {"packaging": "reel"}, clear) is None
    assert v.check_field_changes(bare, {}, clear) is None


# -- what differs between verbs ------------------------------------------------------------

def test_a_field_is_replaced_and_another_emptied_in_one_change(capsys):
    argv = command("po.set", "--description", "Spares for July", "--clear", "address",
                   "--clear", "supplier-reference")
    assert sent(*argv, data=server())[3] == {
        "description": "Spares for July", "address": None, "supplier_reference": ""}
    capsys.readouterr()
    assert plan(capsys, *argv) == [
        "description: 'Spares' -> 'Spares for July'",
        "address: 216 -> None",
        "supplier_reference: 'C-88' -> ''",
        "target:  PO PO-0014 (Contoso, Placed): replace description, empty address, empty "
        "supplier_reference; the supplier's primary address is then used"]


def test_the_target_says_what_follows_from_each_field_emptied(capsys):
    assert plan(capsys, *command("build.set", "--priority", "2", "--clear", "destination",
                                 "--clear", "target"))[-1] == (
        "target:  build BO-0013 (WIDGET, Production): priority, empty destination, empty "
        "target_date; new outputs then go to the part's default location; with no target date "
        "it is never overdue")


def test_a_location_moves_to_the_top_and_loses_its_description_in_one_change(capsys):
    under = {"stock/location/203/": {"parent": 201, "items": 4, "sublocations": 2}}
    argv = command("location.set", "--top-level", "--clear", "description")
    assert sent(*argv, data=server(**under))[3] == {"description": "", "parent": None}
    capsys.readouterr()
    assert plan(capsys, *argv, data=server(**under)) == [
        "description: 'Resistors 10k' -> ''",
        "parent: 201 -> None",
        "target:  location Stores/Shelf: parent, empty description; it moves from under Stores "
        "to the top level with 2 sub-location(s) and 4 stock item(s)"]


@pytest.mark.parametrize("flag, message", [
    ("tracking", "shipment 1 was sent with tracking number 'TRKAAA1'; give --replace to empty "
                 "it"),
    ("delivery-date", "shipment 1 records delivery on 2003-06-23; give --replace to empty it"),
    ("address", "shipment 1 has been sent; give --replace to change its address"),
])
def test_what_a_sent_shipment_records_is_emptied_only_with_replace(flag, message):
    data = server(**{"order/so/shipment/91/": SENT})
    argv = command("so.shipment-set", "--clear", flag)
    assert refusal(*argv, data=data) == message
    field, empty, _ = VERBS["so.shipment-set"][-1][flag]
    assert sent(*argv, "--replace", data=data)[3] == {field: empty}


@pytest.mark.parametrize("flag", ["invoice", "link"])
def test_and_what_is_replaced_without_it_is_emptied_without_it(flag):
    field, empty, _ = VERBS["so.shipment-set"][-1][flag]
    assert sent(*command("so.shipment-set", "--clear", flag),
                data=server(**{"order/so/shipment/91/": SENT}))[3] == {field: empty}


@pytest.mark.parametrize("flag", ["target", "destination"])
def test_only_the_title_of_a_complete_build_is_emptied(flag):
    complete = server(**{"build/74/": {"status": 40}})
    assert sent(*command("build.set", "--clear", "title"), data=complete)[3] == {"title": ""}
    assert refusal(*command("build.set", "--clear", flag), data=complete) == (
        "build BO-0013 is Complete; only its title can still be changed")


def test_an_order_that_takes_no_change_has_no_field_emptied():
    assert refusal(*command("po.set", "--clear", "target"),
                   data=server(**{"order/po/73/": {"status": 40}})) == (
        "PO PO-0014 is Cancelled; it can only be edited while Pending, Placed or On Hold")


def test_the_log_keeps_what_the_field_held(monkeypatch):
    after = {**REEL, "expiry_date": None, "link": ""}
    c = applied(monkeypatch, *command("stock.set", "--clear", "expiry", "--clear", "link"),
                data=server(), answer=after, after={"stock/605/": after})
    assert c.sent == [("PATCH", "stock/605/", {"expiry_date": None, "link": ""}, {})]
    (entry,) = c.logged
    assert (entry["payload"], entry["before"], entry["after"]) == (
        {"expiry_date": None, "link": ""}, REEL, after)


def test_a_policy_reads_which_fields_are_emptied():
    policy = Recorder()
    run(FakeClient(policy, **server()), *command("stock.set", "--clear", "owner"))
    ((event, given),) = policy.seen
    assert (event, given["args"].clear, given["payload"]) == (
        "stock.set", ["owner"], {"owner": None})
