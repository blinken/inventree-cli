"""The site policy seam: what a policy is told about each write, and the
places outside write() where a policy or a site default changes what the
tool does. Canned server answers throughout (inventree_cli.testing)."""

import argparse
import re

import pytest

from inventree_cli import CliError, resolve
from inventree_cli.__main__ import build_parser
from inventree_cli.config import Config
from inventree_cli.policy import LIFTS, Policy
from inventree_cli.testing import FakeClient, refused, run


class Recorder(Policy):
    def __init__(self):
        self.seen = []

    def check(self, event, **given):
        self.seen.append((event, given))


@pytest.fixture
def records(monkeypatch):
    def put(**found):
        for kind, record in found.items():
            monkeypatch.setattr(resolve, kind, lambda c, ref, *a, record=record, **k: record)
    return put


ME = {"user/me/": {"pk": 7, "username": "alice"},
      "user/owner/": [{"pk": 62, "owner_model": "group", "name": "Purchasing"},
                      {"pk": 63, "owner_model": "user", "owner_id": 7}]}
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}
SUPPLIER = {"pk": 512, "name": "Contoso", "is_supplier": True, "active": True}
CUSTOMER = {"pk": 531, "name": "Globex", "is_customer": True, "active": True}
WIDGET = {"pk": 401, "name": "WIDGET", "full_name": "WIDGET", "IPN": "", "revision": "A",
          "active": True, "trackable": True, "assembly": True}
PO = {"pk": 73, "reference": "PO-0014", "status": 20, "supplier": 512,
      "supplier_name": "Contoso", "status_text": "Placed", "target_date": None}
PO_LINE = {"pk": 85, "order": 73, "sku": "W-1", "part": 541, "quantity": 10.0,
           "received": 4.0}
BUILD = {"pk": 74, "reference": "BO-0013", "status": 10, "notes": "", "part": 401,
         "part_name": "WIDGET", "status_text": "Pending", "quantity": 7}
SO = {"pk": 72, "reference": "SO-0012", "status": 15, "issue_date": "2003-09-05",
      "customer": 531}
SO_LINE = {"pk": 81, "order": 72, "part": 401, "quantity": 5, "allocated": 0, "shipped": 0}
SHIPMENT = {"pk": 91, "order": 72, "reference": "1", "shipment_date": None,
            "delivery_date": None, "checked_by": None, "tracking_number": "T1",
            "allocated_items": 1}
ITEM = {"pk": 607, "serial": "Q367", "part": 401, "in_stock": True, "status": 10,
        "allocated": 0, "batch": "", "part_detail": {"name": "WIDGET"}}
ALLOCATION = {"pk": 95, "item": 607, "serial": "Q367", "quantity": 1,
              "item_detail": {"pk": 607, "serial": "Q367", "quantity": 1, "status": 10,
                              "in_stock": True, "is_building": False}}
RECEIVING = {"order/po-line/": [PO_LINE], "company/part/541/": {"pk": 541, "part": 401},
             "part/401/": WIDGET}

RO = {"pk": 77, "reference": "RMA-0012", "status": 20, "customer": 531}
RO_LINE = {"pk": 89, "order": 77, "item": 607, "quantity": 1, "received_date": None}
LOOSE = {"pk": 605, "serial": None, "part": 401, "quantity": 10.0, "allocated": 0,
         "in_stock": True, "status": 10, "batch": ""}

# a file there is, for the verbs that upload one
FILE = __file__
CHIP = {"pk": 409, "name": "CHIP", "active": True, "component": True}
TESTABLE = {**WIDGET, "testable": True}
LEAK = {"pk": 331, "part": 401, "key": "leaktest", "test_name": "Leak test",
        "description": "", "enabled": True}
BOARDS = {"pk": 242, "name": "Boards", "pathstring": "Boards", "parent": None}
LABELS = {"label/template/": [{"pk": 9, "name": "Small", "enabled": True}]}
CODE = {"pk": 321, "code": "GLOBEX-SHED", "active": False}
CODES = {"project-code/": [CODE]}
STORES = {"pk": 201, "name": "Stores", "pathstring": "Stores", "parent": None}
SUPPLIED = {"pk": 541, "SKU": "W-1", "supplier": 512, "part": 401, "active": True}
PO_EXTRA = {"pk": 89, "order": 73, "reference": "Carriage", "quantity": 1.0, "price": 9.0}
PRODUCTION = {**BUILD, "status": 20, "status_text": "Production"}
BUILD_LINE = {"pk": 86, "build": 74, "part": 401, "quantity": 5.0, "allocated": 0.0,
              "consumed": 0.0, "bom_item": 455, "part_detail": {"name": "WIDGET"}}
BUILD_ITEM = {"pk": 96, "build_line": 86, "install_into": None, "quantity": 2.0}
OUTPUT = {**ITEM, "build": 74, "is_building": True, "quantity": 1}
TESTS = {"part/test-template/": [{"pk": 1, "test_name": "Look over", "enabled": True,
                                  "required": True}],
         "stock/test/": [{"pk": 5, "template": 1, "result": True,
                          "date": "2003-10-26T01:10:00Z"}]}
SHIPMENTS = {"order/so/shipment/": [SHIPMENT]}
TO = {"pk": 75, "reference": "TO-0007", "status": 20, "status_text": "Issued"}

# event, command line, records resolved, server answers, context keys passed
WRITES = [
    ("po.create", ["po", "create", "--supplier", "Contoso"],
     {"company": SUPPLIER}, {}, ["supplier"]),
    ("po.create", ["po", "create", "--supplier", "Contoso", "--project-code", "GLOBEX-SHED"],
     {"company": SUPPLIER}, CODES, ["project_code", "supplier"]),
    ("po.issue", ["po", "issue", "14"],
     {"po": {**PO, "status": 10}}, {"order/po-line/": [PO_LINE]}, ["po"]),
    ("po.receive", ["po", "receive", "14", "--line", "85", "--quantity", "1",
                    "--location", "Shelf", "--serials", "Q369"],
     {"po": PO, "location": SHELF}, RECEIVING,
     ["line", "location", "part", "po", "serials", "supplier_part"]),
    ("stock.create", ["stock", "create", "--part", "WIDGET", "--location", "Shelf",
                      "--serials", "Q369"],
     {"part": WIDGET, "location": SHELF}, {}, ["location", "part", "serials"]),
    ("stock.set-batch", ["stock", "set-batch", "Q367", "--batch", "LOT AB"],
     {"stock": ITEM}, {}, ["item"]),
    ("build.create", ["build", "create", "--part", "WIDGET", "--quantity", "1"],
     {"part": WIDGET}, {}, ["part"]),
    ("build.create", ["build", "create", "--part", "WIDGET", "--quantity", "1",
                      "--project-code", "GLOBEX-SHED"],
     {"part": WIDGET}, CODES, ["part", "project_code"]),
    ("build.issue", ["build", "issue", "13"], {"build": BUILD}, {}, ["build"]),
    ("build.add-outputs", ["build", "add-outputs", "13", "--serials", "Q369"],
     {"build": {**BUILD, "status": 20}, "part": WIDGET}, {}, ["build", "serials"]),
    ("so.create", ["so", "create", "--customer", "Globex"],
     {"company": CUSTOMER}, {}, ["customer"]),
    ("so.create", ["so", "create", "--customer", "Globex", "--project-code", "GLOBEX-SHED"],
     {"company": CUSTOMER}, CODES, ["customer", "project_code"]),
    ("so.allocate", ["so", "allocate", "12", "--line", "81", "--serials", "Q367"],
     {"so": SO, "stock": ITEM},
     {"order/so-line/": [SO_LINE], "order/so/shipment/": [SHIPMENT]},
     ["items", "line", "shipment", "so"]),
    ("so.shipment-ship", ["so", "shipment-ship", "12", "--shipment", "1",
                          "--date", "2003-09-09"],
     {"so": SO},
     {"order/so/shipment/": [{**SHIPMENT, "checked_by": 7}],
      "order/so-allocation/": [ALLOCATION]},
     ["allocations", "shipment", "so"]),
    ("part.param-set", ["part", "param-set", "WIDGET", "--name", "Colour",
                        "--value", "red"],
     {"part": WIDGET}, {"parameter/template/": [{"pk": 312, "name": "Colour"}]}, ["part"]),
    ("project.create", ["project", "create", "--code", "P-1", "--description", "d"],
     {}, {}, []),
    ("po.set", ["po", "set", "14", "--description", "d"], {"po": PO}, {}, ["po"]),
    ("po.set-line", ["po", "set-line", "14", "--line", "85", "--notes", "n"],
     {"po": PO}, {"order/po-line/": [PO_LINE]}, ["line", "po"]),
    ("ro.receive", ["ro", "receive", "12", "--line", "89", "--location", "Shelf"],
     {"ro": RO, "location": SHELF},
     {"order/ro-line/": [RO_LINE], "stock/607/": {**ITEM, "customer": 531, "quantity": 1}},
     ["item", "line", "location", "ro"]),
    ("stock.return", ["stock", "return", "Q367", "--location", "Shelf", "--notes", "n"],
     {"stock": {**ITEM, "customer": 531, "quantity": 1}, "location": SHELF}, {},
     ["item", "location"]),
    ("stock.count", ["stock", "count", "605", "--quantity", "3"],
     {"stock": LOOSE}, {}, ["item"]),
    ("stock.count", ["stock", "count", "605", "--quantity", "3", "--location", "Shelf"],
     {"stock": LOOSE, "location": SHELF}, {}, ["item", "location"]),
    ("build.scrap-outputs", ["build", "scrap-outputs", "13", "--outputs", "Q367",
                             "--location", "Shelf", "--notes", "n"],
     {"build": {**BUILD, "status": 20}, "location": SHELF,
      "stock": {**ITEM, "build": 74, "is_building": True, "quantity": 1}}, {},
     ["build", "location", "outputs"]),
    # parts and categories
    ("part.bom-add", ["part", "bom-add", "pk:401", "--part", "pk:409", "--quantity", "2"],
     {}, {"part/401/": WIDGET, "part/409/": CHIP}, ["child", "part"]),
    ("part.set-description", ["part", "set-description", "WIDGET", "--description", "Better"],
     {"part": WIDGET}, {}, ["part"]),
    ("part.set-ipn", ["part", "set-ipn", "WIDGET", "--ipn", "W-401"],
     {"part": WIDGET}, {}, ["part"]),
    ("part.set-testable", ["part", "set-testable", "WIDGET"], {"part": WIDGET}, {}, ["part"]),
    ("part.template-add", ["part", "template-add", "WIDGET", "--name", "Burn in",
                           "--description", "Runs for a day"],
     {"part": TESTABLE}, {}, ["part"]),
    ("part.template-set", ["part", "template-set", "WIDGET", "leaktest", "--description",
                           "Holds pressure"],
     {"part": TESTABLE}, {"part/test-template/": [LEAK]}, ["part", "template"]),
    ("part.attach", ["part", "attach", "WIDGET", FILE], {"part": WIDGET}, {}, ["part"]),
    ("part.label", ["part", "label", "WIDGET", "--template", "Small"],
     {"part": WIDGET}, LABELS, ["items"]),
    ("category.create", ["category", "create", "--name", "Sensors", "--like", "Boards"],
     {"category": BOARDS}, {}, ["like"]),
    ("category.create", ["category", "create", "--name", "Sensors", "--parent", "Boards"],
     {"category": BOARDS}, {}, ["category"]),
    ("category.create", ["category", "create", "--name", "Sensors", "--top-level"], {}, {}, []),
    # locations
    ("location.create", ["location", "create", "--name", "Rack", "--like", "Stores"],
     {"location": STORES}, {}, ["like"]),
    ("location.create", ["location", "create", "--name", "Rack", "--parent", "Stores"],
     {"location": STORES}, {}, ["location"]),
    ("location.create", ["location", "create", "--name", "Rack", "--top-level"], {}, {}, []),
    ("location.set", ["location", "set", "Stores", "--name", "Store"],
     {"location": STORES}, {}, ["location"]),
    # stock and test results
    ("stock.status", ["stock", "status", "Q367", "--status", "quarantined"],
     {"stock": ITEM}, {}, ["item"]),
    ("stock.split", ["stock", "split", "605", "--quantity", "3", "--location", "Shelf"],
     {"stock": {**LOOSE, "location": 201}, "location": SHELF}, {}, ["item", "location"]),
    ("stock.set-supplier-part", ["stock", "set-supplier-part", "605", "--supplier-part", "W-1"],
     {"stock": LOOSE, "supplier_part": SUPPLIED}, {}, ["item", "supplier_part"]),
    ("stock.attach", ["stock", "attach", "Q367", FILE], {"stock": ITEM}, {}, ["item"]),
    ("stock.label", ["stock", "label", "Q367", "--template", "Small"],
     {"stock": ITEM}, LABELS, ["items"]),
    ("test.add", ["test", "add", "Q367", "leaktest", "--pass"],
     {"stock": ITEM}, {"part/test-template/": [LEAK]}, ["item", "results", "template"]),
    ("test.add", ["test", "add", "Q367", "leaktest", "--pass", "--again"],
     {"stock": ITEM}, {"part/test-template/": [LEAK],
                       "stock/test/": [{"pk": 5, "template": 331, "result": False}]},
     ["item", "results", "template"]),
    # purchase orders
    ("po.add-line", ["po", "add-line", "14", "--supplier-part", "W-1", "--quantity", "2",
                     "--price", "1.5"],
     {"po": PO, "supplier_part": SUPPLIED}, {}, ["po", "supplier_part"]),
    ("po.add-extra", ["po", "add-extra", "14", "--reference", "Carriage", "--quantity", "1",
                      "--price", "9"],
     {"po": PO}, {}, ["po"]),
    ("po.complete", ["po", "complete", "14"],
     {"po": PO}, {"order/po-line/": [{**PO_LINE, "received": 10.0}]}, ["po"]),
    ("po.attach", ["po", "attach", "14", FILE], {"po": PO}, {}, ["po"]),
    ("po.set", ["po", "set", "14", "--address", "216"],
     {"po": PO}, {"company/address/216/": {"pk": 216, "company": 512}}, ["address", "po"]),
    ("po.set-extra", ["po", "set-extra", "14", "--line", "89", "--price", "10"],
     {"po": PO}, {"order/po-extra-line/": [PO_EXTRA]}, ["line", "po"]),
    # builds
    ("build.allocate", ["build", "allocate", "13", "--line", "86", "--stock", "605"],
     {"build": PRODUCTION, "stock": LOOSE},
     {"build/line/": [BUILD_LINE], "bom/455/": {"pk": 455, "quantity": 1.0}},
     ["build", "item", "line", "outputs"]),
    ("build.unallocate", ["build", "unallocate", "13", "--line", "86"],
     {"build": PRODUCTION},
     {"build/line/": [{**BUILD_LINE, "allocated": 2.0}], "build/item/": [BUILD_ITEM]},
     ["allocations", "build", "line", "outputs"]),
    ("build.auto-allocate", ["build", "auto-allocate", "13"],
     {"build": PRODUCTION},
     {"build/line/": [BUILD_LINE], "bom/455/": {"pk": 455}, "stock/": [LOOSE]},
     ["build", "location"]),
    ("build.complete-outputs", ["build", "complete-outputs", "13", "--outputs", "Q367",
                                "--location", "Shelf"],
     {"build": PRODUCTION, "stock": OUTPUT, "location": SHELF}, TESTS,
     ["build", "location", "outputs", "untested"]),
    ("build.finish", ["build", "finish", "13"],
     {"build": {**PRODUCTION, "completed": 7}}, {"build/74/": PRODUCTION}, ["build"]),
    ("build.attach", ["build", "attach", "13", FILE], {"build": BUILD}, {}, ["build"]),
    ("build.label", ["build", "label", "13", "--template", "Small"],
     {"build": BUILD}, LABELS, ["builds"]),
    # sales orders
    ("so.set", ["so", "set", "12", "--description", "Spares"], {"so": SO}, {}, ["so"]),
    ("so.add-line", ["so", "add-line", "12", "--part", "WIDGET", "--quantity", "2"],
     {"so": SO, "part": {**WIDGET, "salable": True}}, {}, ["part", "so"]),
    ("so.issue", ["so", "issue", "12"],
     {"so": {**SO, "status": 10}}, {"order/so-line/": [SO_LINE]}, ["so"]),
    ("so.shipment-set", ["so", "shipment-set", "12", "--shipment", "1", "--address", "216"],
     {"so": SO}, {**SHIPMENTS, "company/address/216/": {"pk": 216, "company": 531}},
     ["address", "shipment", "so"]),
    ("so.shipment-set", ["so", "shipment-set", "12", "--shipment", "1", "--tracking", "T2"],
     {"so": SO}, SHIPMENTS, ["shipment", "so"]),
    ("so.shipment-check", ["so", "shipment-check", "12", "--shipment", "1"],
     {"so": SO}, {**SHIPMENTS, "order/so-allocation/": [ALLOCATION]},
     ["allocations", "shipment", "so"]),
    ("so.complete", ["so", "complete", "12"],
     {"so": SO},
     {"order/so-line/": [{**SO_LINE, "shipped": 5}],
      "order/so/shipment/": [{**SHIPMENT, "shipment_date": "2003-09-09"}]}, ["so"]),
    ("so.shipment-notes", ["so", "shipment-notes", "12", "--shipment", "1", "--notes",
                           "Fragile"],
     {"so": SO}, SHIPMENTS, ["shipment", "so"]),
    ("so.attach", ["so", "attach", "12", FILE], {"so": SO}, {}, ["so"]),
    # companies, return orders and transfer orders
    ("company.part-add", ["company", "part-add", "Contoso", "--part", "WIDGET"],
     {"company": SUPPLIER, "part": {**WIDGET, "purchaseable": True}}, {},
     ["company", "part"]),
    ("company.address-add", ["company", "address-add", "Contoso", "--title", "Works",
                             "--line1", "34 Example Row", "--postcode", "AB1 2CD",
                             "--city", "Anytown"],
     {"company": SUPPLIER}, {}, ["company"]),
    ("company.attach", ["company", "attach", "Contoso", FILE],
     {"company": SUPPLIER}, {}, ["company"]),
    ("ro.attach", ["ro", "attach", "12", FILE], {"ro": RO}, {}, ["ro"]),
    ("to.attach", ["to", "attach", "7", FILE], {"to": TO}, {}, ["to"]),
]


@pytest.mark.parametrize("event, argv, found, answers, keys", WRITES,
                         ids=[w[0] for w in WRITES])
def test_what_a_policy_is_told(event, argv, found, answers, keys, records, capsys):
    policy = Recorder()
    c = FakeClient(policy, **{**ME, **answers})
    records(**found)
    run(c, *argv)
    assert capsys.readouterr().out.rstrip().endswith("dry run; re-run with --apply to send")
    (seen, given), = policy.seen
    assert seen == event
    assert given.pop("client") is c
    assert given.pop("args") is c.args
    assert given.pop("method") in ("POST", "PATCH")
    assert isinstance(given.pop("url"), str) and isinstance(given.pop("payload"), dict)
    assert given.pop("lifted") == [f[2:] for f in argv if f[2:] in LIFTS]
    assert sorted(given) == keys


def commands(parser, *path):
    """Each command of the tool, as its words and its flags."""
    below = [x.choices for x in parser._actions if isinstance(x, argparse._SubParsersAction)]
    if not below:
        yield " ".join(path), parser._option_string_actions
    for name, inner in below[0].items() if below else ():
        yield from commands(inner, *path, name)


def test_every_flag_that_lifts_a_safeguard_is_one_a_policy_is_told_of():
    """A flag named like one, and left out of LIFTS, would pass every site's
    policy without a word."""
    flags = {f[2:] for _, given in commands(build_parser()) for f in given if f[:2] == "--"}
    assert {f for f in flags if re.match(r"(accept|allow|again|force|ignore|override|replace|"
                                         r"resend|skip|unchecked|untested|without)\b", f)
            } == set(LIFTS)


@pytest.mark.parametrize("argv, lifted", [
    (["stock", "remove", "pk:405", "--quantity", "1"], []),
    (["stock", "remove", "pk:405", "--quantity", "1", "--resend"], ["resend"]),
    (["stock", "remove", "pk:405", "--quantity", "10", "--allow-delete"], ["allow-delete"]),
    (["stock", "remove", "pk:405", "--quantity", "10", "--resend", "--allow-delete"],
     ["allow-delete", "resend"])])
def test_a_policy_is_told_which_safeguards_the_command_lifts(argv, lifted):
    policy = Recorder()
    item = {**ITEM, "quantity": 10.0, "delete_on_deplete": True, "serial": None}
    run(FakeClient(policy, **{"stock/405/": item}), *argv)
    (_, given), = policy.seen
    assert given["lifted"] == lifted


def test_a_site_refuses_the_safeguards_it_does_not_know():
    class Site(Policy):
        def check(self, event, *, lifted, **given):
            for flag in set(lifted) - {"again"}:
                raise CliError(f"--{flag} is not used here")
    item = {**ITEM, "quantity": 10.0, "delete_on_deplete": True, "serial": None}
    assert refused(FakeClient(Site(), **{"stock/405/": item}), "stock", "remove", "pk:405",
                   "--quantity", "10", "--allow-delete") == "--allow-delete is not used here"


def test_a_policy_is_given_the_records_themselves(records):
    """A site refuses a code that is no longer active, and asks for an
    approval where a repeat follows a failure: both are taken here."""
    policy = Recorder()
    records(company=CUSTOMER, stock=ITEM)
    failed = {"pk": 5, "template": 331, "result": False}
    c = FakeClient(policy, **ME, **CODES, **{"part/test-template/": [LEAK],
                                             "stock/test/": [failed]})
    run(c, "so", "create", "--customer", "Globex", "--project-code", "GLOBEX-SHED")
    run(c, "test", "add", "Q367", "leaktest", "--pass", "--again")
    assert policy.seen[0][1]["project_code"] == CODE
    assert policy.seen[1][1]["results"] == [failed]


class NothingShort(Policy):
    """A site where closing an order short takes an approval."""

    def check(self, event, *, args, **given):
        if getattr(args, "accept_short", False):
            raise CliError(f"{event} --accept-short needs an approval")


FINISHING = {**PRODUCTION, "completed": 6}


@pytest.mark.parametrize("argv, found, answers, accepts", [
    (["po", "complete", "14"], {"po": PO}, {"order/po-line/": [PO_LINE]},
     {"accept_incomplete": True}),
    (["so", "complete", "12"], {"so": SO},
     {"order/so-line/": [{**SO_LINE, "shipped": 2}],
      "order/so/shipment/": [{**SHIPMENT, "shipment_date": "2003-09-09"}]},
     {"accept_incomplete": True}),
    # the server takes no such word: the command line is what says it
    (["ro", "complete", "12"], {"ro": RO},
     {"order/ro-line/": [{**RO_LINE, "received_date": "2003-07-02"}, {**RO_LINE, "pk": 90}]}, {}),
    (["to", "complete", "7"], {"to": {**TO, "consume": True}},
     {"order/transfer-order-line/": [{"pk": 87, "part": 401, "quantity": 4, "allocated": 1}]},
     {"accept_incomplete_allocation": True}),
    (["build", "finish", "13"], {"build": FINISHING}, {"build/74/": FINISHING},
     {"accept_incomplete": True, "accept_overallocated": "reject", "accept_unallocated": False}),
], ids=["po", "so", "ro", "to", "build"])
def test_a_policy_can_refuse_what_is_closed_short(argv, found, answers, accepts, records):
    records(**found)
    policy = Recorder()
    run(FakeClient(policy, **{**ME, **answers}), *argv, "--accept-short")
    (event, given), = policy.seen
    assert (given["args"].accept_short, given["payload"]) == (True, accepts)
    assert refused(FakeClient(NothingShort(), **{**ME, **answers}), *argv,
                   "--accept-short") == f"{event} --accept-short needs an approval"


def test_the_base_policy_adds_no_rules():
    policy = Policy()
    assert policy.global_serials is False
    assert policy.is_serial("700007") is False
    assert policy.check("po.create", client=None, args=None, method="POST",
                        url="order/po/", payload={}, supplier={}) is None


# -- serials ---------------------------------------------------------------------

class SixDigits(Policy):
    global_serials = True

    def is_serial(self, value):
        return len(value) == 6 and value.isdigit()


def test_a_number_that_names_no_serial_is_read_as_a_pk():
    c = FakeClient(**{"stock/700007/": {"pk": 700007, "serial": None}})
    assert resolve.stock(c, "700007") == {"pk": 700007, "serial": None}


def test_unless_the_site_says_it_can_only_be_a_serial():
    c = FakeClient(SixDigits(), **{"stock/700007/": {"pk": 700007, "serial": None},
                                     "stock/615/": {"pk": 615, "serial": None}})
    assert refused(c, "stock", "show", "700007") == \
        "stock item '700007' not found (tried as serial or pk)"
    assert resolve.stock(c, "615") == {"pk": 615, "serial": None}


def test_a_serial_must_be_free_on_its_own_part():
    c = FakeClient()
    assert resolve.serial_holders(c, ["Q369"], 401) == {"Q369": []}
    assert c.lists == [("stock/", {"serial": "Q369", "part_detail": "true", "part": 401})]


def test_or_on_every_part_where_the_site_wants_that():
    c = FakeClient(SixDigits())
    resolve.serial_holders(c, ["Q369"], 401)
    assert c.lists == [("stock/", {"serial": "Q369", "part_detail": "true"})]


def test_a_serial_in_use_on_another_part_is_not_a_clash_by_default(records, capsys):
    other = {"pk": 604, "part": 412, "serial": "Q369", "part_detail": {"name": "GADGET"}}
    answers = {"stock/": lambda part=None, **q: [] if part == 401 else [other]}
    records(part=WIDGET, location=SHELF)
    create = ("stock", "create", "--part", "WIDGET", "--location", "Shelf",
              "--serials", "Q369")
    run(FakeClient(**answers), *create)
    assert '"serial_numbers": "Q369"' in capsys.readouterr().out
    assert refused(FakeClient(SixDigits(), **answers), *create) == \
        "serial already in use: Q369 (stock pk 604, part GADGET)"


# -- site defaults ---------------------------------------------------------------------

def site(**settings):
    return Config(server="https://inventree.example", token="unused", log=None, **settings)


def test_a_new_order_belongs_to_the_group_named_else_the_default_else_the_user():
    assert resolve.responsible(FakeClient(**ME), "purchasing")["pk"] == 62
    assert resolve.responsible(FakeClient(config=site(responsible="Purchasing"), **ME),
                               None)["pk"] == 62
    assert resolve.responsible(FakeClient(**ME), None)["pk"] == 63


def test_the_currency_is_the_flag_else_the_orders_else_the_default(records, capsys):
    part = {"pk": 541, "SKU": "W-1", "supplier": 512, "active": True}
    records(po=PO, supplier_part=part)
    line = ("po", "add-line", "14", "--supplier-part", "W-1", "--quantity", "2",
            "--price", "1.5")
    # neither the order nor its supplier names one: left to the server
    run(FakeClient(), *line)
    assert "purchase_price_currency" not in capsys.readouterr().out
    run(FakeClient(**{"company/512/": {**SUPPLIER, "currency": "GBP"}}), *line)
    assert '"purchase_price_currency": "GBP"' in capsys.readouterr().out
    run(FakeClient(config=site(currency="EUR"),
                   **{"company/512/": {**SUPPLIER, "currency": "GBP"}}), *line)
    assert '"purchase_price_currency": "GBP"' in capsys.readouterr().out
    run(FakeClient(config=site(currency="EUR")), *line)
    assert '"purchase_price_currency": "EUR"' in capsys.readouterr().out
    run(FakeClient(config=site(currency="EUR")), *line, "--currency", "USD")
    assert '"purchase_price_currency": "USD"' in capsys.readouterr().out


def test_the_country_of_a_new_address_defaults_to_the_sites(records, capsys):
    records(company=SUPPLIER)
    address = ("company", "address-add", "Contoso", "--title", "Works", "--line1",
               "34 Example Row", "--postcode", "AB1 2CD", "--city", "Anytown")
    run(FakeClient(), *address)
    assert '"country": ""' in capsys.readouterr().out
    run(FakeClient(config=site(country="Ireland")), *address)
    assert '"country": "Ireland"' in capsys.readouterr().out


def test_order_dates_and_build_notes_are_optional_without_a_policy(records, capsys):
    records(company=SUPPLIER, part=WIDGET)
    run(FakeClient(**ME), "po", "create", "--supplier", "Contoso")
    assert "target_date" not in capsys.readouterr().out
    run(FakeClient(**ME), "build", "create", "--part", "WIDGET", "--quantity", "1")
    out = capsys.readouterr().out
    assert "request: POST build/" in out
    assert "note" not in out


def test_what_a_site_noun_builds_on_stays_importable():
    """A site's own nouns wrap these and reuse their columns."""
    from inventree_cli import cmd_company, cmd_po, cmd_stock, validate
    assert [c[0] for c in cmd_stock.COLS] == [
        "pk", "serial", "batch", "part", "IPN", "qty", "status", "location"]
    assert cmd_po.COLS[0] == ("pk", "pk", 6)
    assert cmd_company.SHOW[0] == ("pk", "pk")
    for name in ("register", "run", "show", "list_"):
        assert callable(getattr(cmd_company, name))
    for name in ("PO_OPEN", "check_company_is_supplier", "not_future", "parse_date"):
        assert hasattr(validate, name)
