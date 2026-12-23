"""The site policy seam: what a policy is told about each write, and the
places outside write() where a policy or a site default changes what the
tool does. Canned server answers throughout (inventree_cli.testing)."""

import pytest

from inventree_cli import resolve
from inventree_cli.config import Config
from inventree_cli.policy import Policy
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
              "item_detail": {"pk": 607, "serial": "Q367", "status": 10,
                              "in_stock": True, "is_building": False}}
RECEIVING = {"order/po-line/": [PO_LINE], "company/part/541/": {"pk": 541, "part": 401},
             "part/401/": WIDGET}

RO = {"pk": 77, "reference": "RMA-0012", "status": 20, "customer": 531}
RO_LINE = {"pk": 89, "order": 77, "item": 607, "quantity": 1, "received_date": None}
LOOSE = {"pk": 605, "serial": None, "part": 401, "quantity": 10.0, "allocated": 0,
         "in_stock": True, "status": 10, "batch": ""}

# event, command line, records resolved, server answers, context keys passed
WRITES = [
    ("po.create", ["po", "create", "--supplier", "Contoso"],
     {"company": SUPPLIER}, {}, ["supplier"]),
    ("po.issue", ["po", "issue", "14"],
     {"po": {**PO, "status": 10}}, {"order/po-line/": [PO_LINE]}, ["po"]),
    ("po.receive", ["po", "receive", "14", "--line", "85", "--quantity", "1",
                    "--location", "Shelf", "--serials", "Q369"],
     {"po": PO, "location": SHELF}, RECEIVING, ["line", "part", "po", "serials"]),
    ("stock.create", ["stock", "create", "--part", "WIDGET", "--location", "Shelf",
                      "--serials", "Q369"],
     {"part": WIDGET, "location": SHELF}, {}, ["location", "part", "serials"]),
    ("stock.set-batch", ["stock", "set-batch", "Q367", "--batch", "LOT AB"],
     {"stock": ITEM}, {}, ["item"]),
    ("build.create", ["build", "create", "--part", "WIDGET", "--quantity", "1"],
     {"part": WIDGET}, {}, ["part"]),
    ("build.issue", ["build", "issue", "13"], {"build": BUILD}, {}, ["build"]),
    ("build.add-outputs", ["build", "add-outputs", "13", "--serials", "Q369"],
     {"build": {**BUILD, "status": 20}, "part": WIDGET}, {}, ["build", "serials"]),
    ("so.create", ["so", "create", "--customer", "Globex"],
     {"company": CUSTOMER}, {}, ["customer"]),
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
    assert sorted(given) == keys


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


def test_the_currency_is_the_flag_else_the_default_else_left_to_the_server(records, capsys):
    part = {"pk": 541, "SKU": "W-1", "supplier": 512, "active": True}
    records(po=PO, supplier_part=part)
    line = ("po", "add-line", "14", "--supplier-part", "W-1", "--quantity", "2",
            "--price", "1.5")
    run(FakeClient(), *line)
    assert "purchase_price_currency" not in capsys.readouterr().out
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
