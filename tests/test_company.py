"""Company records: roles, contacts, supplier parts and addresses. Stock
locations, and the listing of part categories."""

import pytest

from inventree_cli import resolve
from inventree_cli.testing import FakeClient, run

from support import Recorder, applied, refusal, sent

CO = {"pk": 512, "name": "Contoso", "is_supplier": True, "is_customer": False,
      "is_manufacturer": False, "active": True, "website": "", "email": "",
      "currency": "EUR"}
SP = {"pk": 541, "supplier": 512, "SKU": "W-1", "part": 401, "pack_quantity": "",
      "description": "", "link": "", "note": "", "active": True}
ADDRESS = {"pk": 216, "company": 512, "title": "Works", "line1": "1 Road",
           "primary": False}
WIDGET = {"pk": 401, "name": "WIDGET-1", "active": True, "purchaseable": True}
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "parent": 201,
         "description": "Open shelving", "structural": False, "external": False,
         "location_type": 21, "items": 4}
TYPES = [{"pk": 21, "name": "Shelf"}, {"pk": 22, "name": "Bin"}]


@pytest.fixture(autouse=True)
def records(monkeypatch):
    monkeypatch.setattr(resolve, "company", lambda c, ref: CO)
    monkeypatch.setattr(resolve, "supplier_part", lambda c, ref, **k: SP)


def resolved_as(monkeypatch, **roles):
    monkeypatch.setattr(resolve, "company", lambda c, ref: {**CO, **roles})


def only(query, *rows):
    """An answer for one exact query, so that a wrong filter finds nothing."""
    return lambda **asked: list(rows) if asked == query else []


def reads(capsys, *argv, data=None):
    """What a read verb asks the server for, and the lines it prints."""
    c = FakeClient(**(data or {}))
    run(c, *argv)
    return c.lists, [line.rstrip() for line in capsys.readouterr().out.splitlines()]


def log(c):
    """What the log holds of each write an applied command made."""
    return [(e["event"], e["url"], e["before"], e["after"], e["result_pks"])
            for e in c.logged]


def test_create_takes_the_roles_named():
    event, method, url, payload = sent("company", "create", "--name", "Acme",
                                       "--customer")
    assert payload == {"name": "Acme", "is_supplier": False, "is_customer": True,
                       "is_manufacturer": False, "website": "", "email": ""}
    assert sent("company", "create", "--name", "Acme")[3]["is_supplier"] is True


def test_set_sends_only_what_differs():
    assert sent("company", "set", "Contoso", "--customer", "--currency", "EUR",
                "--supplier") == (
        "company.set", "PATCH", "company/512/", {"is_customer": True})


@pytest.mark.parametrize("argv, data, message", [
    (["--no-supplier"], {"company/part/": [SP]},
     "Contoso has supplier parts or open purchase orders; it stays a supplier"),
    (["--name", "Acme"], {"company/": [{"pk": 513, "name": "ACME"}]},
     "company 'ACME' already exists (pk 513)"),
])
def test_set_refuses(argv, data, message):
    assert refusal("company", "set", "Contoso", *argv, data=data) == message


def test_contacts():
    assert sent("company", "contact-add", "Contoso", "--name", " Sam  Smith ") == (
        "company.contact-add", "POST", "company/contact/",
        {"company": 512, "name": "Sam Smith", "phone": "", "email": "", "role": ""})
    assert refusal("company", "contact-add", "Contoso", "--name", "sam",
                   data={"company/contact/": [{"pk": 218, "name": "Sam"}]}) == (
        "'Contoso' already has a contact 'Sam' (pk 218)")


def test_supplier_price_breaks():
    argv = ["company", "price-break-add", "Contoso", "--supplier-part", "W-1",
            "--quantity", "25", "--price", "0.5"]
    assert sent(*argv) == (
        "company.price-break-add", "POST", "company/price-break/",
        {"part": 541, "quantity": 25.0, "price": 0.5})
    assert refusal(*argv, data={"company/price-break/": [{"quantity": 25}]}) == (
        "supplier part 'W-1' already has a price break at 25")


def test_pack_quantity_waits_for_open_lines():
    argv = ["company", "supplier-part-set", "Contoso", "--supplier-part", "W-1",
            "--pack", "25"]
    assert sent(*argv) == (
        "company.supplier-part-set", "PATCH", "company/part/541/",
        {"pack_quantity": "25"})
    assert refusal(*argv, data={"order/po-line/": [{"pk": 85}]}) == (
        "supplier part 'W-1' has purchase order lines not yet received; its pack "
        "quantity would change what they deliver")


def test_address_set_demotes_nobody():
    data = {"company/address/": [ADDRESS, {"pk": 217, "title": "Office", "primary": True}]}
    assert sent("company", "address-set", "Contoso", "--address", "216", "--city",
                "Town", data=data) == (
        "company.address-set", "PATCH", "company/address/216/", {"postal_city": "Town"})
    assert refusal("company", "address-set", "Contoso", "--address", "216", "--primary",
                   data=data) == (
        "'Contoso' already has a primary address (pk 217); change it in the web UI")


def test_show_lists_attachments_and_addresses(capsys):
    data = {"attachment/": [{"pk": 159, "filename": "terms.pdf", "comment": "2003 terms"},
                            {"pk": 160, "filename": "map.png", "comment": None}],
            "company/address/": [
                {**ADDRESS, "line2": "", "postal_code": "AB1 2CD", "postal_city": "Town",
                 "province": None, "country": "GB", "primary": True},
                {"pk": 217, "title": "Office", "line1": "2 Lane"}]}
    assert reads(capsys, "company", "show", "Contoso", data=data) == (
        [("attachment/", {"model_type": "company", "model_id": 512}),
         ("company/address/", {"company": 512})],
        ["pk              512", "name            Contoso", "supplier        yes",
         "manufacturer    no", "customer        no", "active          yes",
         "currency        EUR", "description", "website", "email", "parts supplied",
         "attachments (2):", "  159  terms.pdf  2003 terms", "  160  map.png",
         "addresses (2):", "  216  Works [primary]: 1 Road, AB1 2CD, Town, GB",
         "  217  Office: 2 Lane"])


@pytest.mark.parametrize("flags, filters", [
    ([], {}),
    (["--supplier", "--customer"], {"is_supplier": "true", "is_customer": "true"}),
])
def test_list_filters_by_role(flags, filters, capsys):
    globex = {"pk": 513, "name": "Globex", "is_supplier": False, "is_customer": True,
              "active": False, "description": "Fasteners"}
    assert reads(capsys, "company", "list", *flags, data={"company/": [CO, globex]}) == (
        [("company/", {"ordering": "name", **filters})],
        ["pk   name     supplier  customer  active  description",
         "512  Contoso  yes       no        yes",
         "513  Globex   no        yes       no      Fasteners"])


@pytest.mark.parametrize("argv, url, query, row, printed", [
    (["parts", "Contoso"], "company/part/", {"supplier": 512, "part_detail": "true"},
     {**SP, "MPN": "M-1", "pack_quantity": "25",
      "part_detail": {"IPN": "W-0001", "name": "WIDGET-1"}},
     ["company 512 Contoso",
      "pk   SKU  MPN  part  IPN     name      active  pack",
      "541  W-1  M-1  401   W-0001  WIDGET-1  yes     25"]),
    (["contacts", "Contoso"], "company/contact/", {"company": 512},
     {"pk": 218, "name": "Sam Smith", "role": "Sales", "phone": "555 0100",
      "email": "sam@contoso.example"},
     ["company 512 Contoso",
      "pk   name       role   phone     email",
      "218  Sam Smith  Sales  555 0100  sam@contoso.example"]),
    (["maker-parts", "Contoso"], "company/part/manufacturer/",
     {"manufacturer": 512, "part_detail": "true"},
     {"pk": 561, "MPN": "M-1", "part": 401, "part_detail": {"name": "WIDGET-1"},
      "link": "https://contoso.example/m-1"},
     ["company 512 Contoso",
      "pk   MPN  part  name      link",
      "561  M-1  401   WIDGET-1  https://contoso.example/m-1"]),
    (["price-breaks", "Contoso", "--supplier-part", "W-1"], "company/price-break/",
     {"part": 541},
     {"pk": 571, "quantity": 25.0, "price": "0.500000", "price_currency": "EUR"},
     ["Contoso W-1", "pk   qty  price     currency", "571  25   0.500000  EUR"]),
])
def test_a_company_listing_asks_for_its_own_records(argv, url, query, row, printed, capsys):
    assert reads(capsys, "company", *argv, data={url: only(query, row)}) == (
        [(url, query)], printed)


def test_part_add():
    argv = ["company", "part-add", "Contoso", "--part", "pk:401", "--pack", "1  m"]
    assert sent(*argv, data={"part/401/": WIDGET}) == (
        "company.part-add", "POST", "company/part/",
        {"part": 401, "supplier": 512, "SKU": "WIDGET-1", "pack_quantity": "1 m"})
    assert refusal(*argv, data={"part/401/": WIDGET,
                                "company/part/": only({"supplier": 512}, SP)}) == (
        "Contoso already supplies WIDGET-1 (supplier part 541, 'W-1')")
    assert refusal(*argv, "--maker", data={"part/401/": WIDGET}) == (
        "Contoso is not flagged as a manufacturer")


MAKER_ARGV = ["company", "part-add", "Contoso", "--part", "pk:401", "--sku", "M-1", "--maker"]
MAKER_PART = ("POST", "company/part/manufacturer/",
              {"part": 401, "manufacturer": 512, "MPN": "M-1"})
SUPPLIED = {"part": 401, "supplier": 512, "SKU": "M-1"}


def test_a_maker_gets_a_manufacturer_part_first(monkeypatch, capsys):
    resolved_as(monkeypatch, is_manufacturer=True)
    policy = Recorder()
    c = FakeClient(policy, **{"part/401/": WIDGET})
    run(c, *MAKER_ARGV)
    assert c.lists == [("company/part/", {"supplier": 512}),
                       ("company/part/manufacturer/", {"part": 401, "manufacturer": 512})]
    assert [(g["method"], g["url"], g["payload"]) for _, g in policy.seen] == [
        MAKER_PART, ("POST", "company/part/", SUPPLIED)]
    assert [line for line in capsys.readouterr().out.splitlines()
            if line.startswith(("target", "then"))] == [
        "target:  Contoso supplies WIDGET-1 as 'M-1': manufacturer part",
        "then the supplier part, linked to the manufacturer part created above:",
        "target:  Contoso supplies WIDGET-1 as 'M-1': supplier part"]


def test_a_manufacturer_part_already_there_is_linked_not_repeated(monkeypatch):
    resolved_as(monkeypatch, is_manufacturer=True)
    made = only({"part": 401, "manufacturer": 512},
                {"pk": 560, "MPN": "M-2"}, {"pk": 561, "MPN": "M-1"})
    assert sent(*MAKER_ARGV, data={"part/401/": WIDGET,
                                   "company/part/manufacturer/": made}) == (
        "company.part-add", "POST", "company/part/", {**SUPPLIED, "manufacturer_part": 561})


def test_an_applied_manufacturer_part_is_linked_to_the_supplier_part(monkeypatch):
    resolved_as(monkeypatch, is_manufacturer=True)
    in_turn = iter([{"pk": 561}, {"pk": 542}])
    c = applied(monkeypatch, *MAKER_ARGV, answer=lambda payload: next(in_turn),
                data={"part/401/": WIDGET})
    assert c.sent == [
        (*MAKER_PART, {}),
        ("POST", "company/part/", {**SUPPLIED, "manufacturer_part": 561}, {})]
    assert log(c) == [
        ("company.part-add", "company/part/manufacturer/", None, None, [561]),
        ("company.part-add", "company/part/", None, None, [542])]


CUSTOMER = "Contoso has open sales orders or holds stock; it stays a customer"


@pytest.mark.parametrize("flag, url, query, message", [
    ("--no-customer", "order/so/", {"customer": 512, "outstanding": "true"}, CUSTOMER),
    ("--no-customer", "stock/", {"customer": 512}, CUSTOMER),
    ("--no-manufacturer", "company/part/manufacturer/", {"manufacturer": 512},
     "Contoso has manufacturer parts; it stays a manufacturer"),
])
def test_a_role_stays_while_records_depend_on_it(flag, url, query, message, monkeypatch):
    resolved_as(monkeypatch, is_customer=True, is_manufacturer=True)
    assert refusal("company", "set", "Contoso", flag,
                   data={url: only(query, {"pk": 91})}) == message


def test_a_role_nothing_depends_on_is_dropped(monkeypatch):
    resolved_as(monkeypatch, is_customer=True, is_manufacturer=True)
    assert sent("company", "set", "Contoso", "--no-customer", "--no-manufacturer") == (
        "company.set", "PATCH", "company/512/",
        {"is_customer": False, "is_manufacturer": False})


@pytest.mark.parametrize("noun, url, rows, printed", [
    ("location", "stock/location/",
     [SHELF, {"pk": 201, "name": "Stores", "pathstring": "Stores", "structural": True}],
     ["pk   path          description    structural  external  items  type",
      "203  Stores/Shelf  Open shelving  no          no        4      21"]),
    ("category", "part/category/",
     [{"pk": 242, "pathstring": "Boards/Shelf brackets", "description": "Steel",
       "structural": False, "part_count": 3}, {"pk": 241, "pathstring": "Boards"}],
     ["pk   path                   description  structural  parts",
      "242  Boards/Shelf brackets  Steel        no          3"]),
])
def test_a_tree_is_listed_by_path_and_searched_in_it(noun, url, rows, printed, capsys):
    assert reads(capsys, noun, "list", "--search", "SHELF", data={url: rows}) == (
        [(url, {"ordering": "pathstring"})], printed)


def test_a_new_location_copies_its_neighbour(capsys):
    data = {"stock/location/203/": SHELF, "stock/location/": [SHELF]}
    assert sent("location", "create", "--name", " Bin  2 ", "--like", "pk:203",
                data=data) == (
        "location.create", "POST", "stock/location/",
        {"name": "Bin 2", "description": "Open shelving", "parent": 201,
         "structural": False, "external": False, "location_type": 21})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new location 'Bin 2' under Stores, as Shelf")
    assert refusal("location", "create", "--name", "shelf", "--like", "pk:203",
                   data=data) == "location Stores/Shelf already exists (pk 203)"


def test_an_applied_location_is_created_at_the_top_level(monkeypatch, capsys):
    stores = {"pk": 201, "name": "Stores", "pathstring": "Stores", "parent": None,
              "structural": True, "external": False, "location_type": None}
    payload = {"name": "Yard", "description": "Outside", "parent": None,
               "structural": True, "external": False, "location_type": None}
    c = applied(monkeypatch, "location", "create", "--name", "Yard", "--like", "pk:201",
                "--description", "Outside", answer={"pk": 204, **payload},
                data={"stock/location/201/": stores, "stock/location/": [stores, SHELF]})
    assert c.sent == [("POST", "stock/location/", payload, {})]
    assert log(c) == [("location.create", "stock/location/", None, None, [204])]
    out = capsys.readouterr().out.splitlines()
    assert (out[0], out[-1]) == (
        "target:  new location 'Yard' under (top level), as Stores", "applied: pk 204")


def test_a_location_type_is_given_by_name(capsys):
    data = {"stock/location/203/": SHELF, "stock/location-type/": TYPES}
    assert sent("location", "set", "pk:203", "--type", "bin", data=data) == (
        "location.set", "PATCH", "stock/location/203/", {"location_type": 22})
    assert refusal("location", "set", "pk:203", "--type", "Rack", data=data) == (
        "location type 'Rack' matches 0 types")
    capsys.readouterr()
    run(FakeClient(**data), "location", "set", "pk:203", "--type", "SHELF")
    assert capsys.readouterr().out == (
        "no change: location Stores/Shelf already reads as given\n")


def test_an_applied_location_change_is_logged_before_and_after(monkeypatch):
    after = {**SHELF, "location_type": 22}
    c = applied(monkeypatch, "location", "set", "pk:203", "--type", "Bin", answer=after,
                after={"stock/location/203/": after},
                data={"stock/location/203/": SHELF, "stock/location-type/": TYPES})
    assert c.sent == [("PATCH", "stock/location/203/", {"location_type": 22}, {})]
    assert log(c) == [("location.set", "stock/location/203/", SHELF, after, [203])]
