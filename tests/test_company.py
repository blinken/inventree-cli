"""Company records: roles, contacts, supplier parts and addresses. Stock
locations, and the listing of part categories."""

import pytest

from inventree_cli import CliError, SentError, resolve
from inventree_cli import validate as v
from inventree_cli.api import Client
from inventree_cli.config import Config
from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, applied, refusal, sent

RETIRE = "; to stop using it give --inactive, or drop the role in the web UI"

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

find_company = resolve.company


@pytest.fixture(autouse=True)
def records(monkeypatch):
    monkeypatch.setattr(resolve, "company", lambda c, ref, **k: CO)
    monkeypatch.setattr(resolve, "supplier_part", lambda c, ref, **k: SP)


def resolved_as(monkeypatch, **roles):
    monkeypatch.setattr(resolve, "company", lambda c, ref, **k: {**CO, **roles})


def err(fn, *args, **kw):
    with pytest.raises(CliError) as e:
        fn(*args, **kw)
    return str(e.value)


def target(capsys, *argv, data=None):
    """The line of the plan that says what a command would do."""
    capsys.readouterr()
    run(FakeClient(**(data or {})), *argv)
    return next(line for line in capsys.readouterr().out.splitlines()
                if line.startswith("target:"))


def nothing_sent(capsys, *argv, data=None):
    """What a command prints that finds nothing to change."""
    policy = Recorder()
    run(FakeClient(policy, **(data or {})), *argv)
    assert policy.seen == []
    return capsys.readouterr().out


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


def test_a_company_has_a_description(capsys):
    assert sent("company", "create", "--name", "Acme", "--description", " Fasteners ")[3] == {
        "name": "Acme", "is_supplier": True, "is_customer": False, "is_manufacturer": False,
        "website": "", "email": "", "description": "Fasteners"}
    capsys.readouterr()
    assert sent("company", "set", "Contoso", "--description", "Springs") == (
        "company.set", "PATCH", "company/512/", {"description": "Springs"})
    assert capsys.readouterr().out.splitlines()[:2] == [
        "description: None -> 'Springs'", "target:  company 512 Contoso: description"]
    too_long = "description is 501 characters; InvenTree allows 500"
    for argv in (("create", "--name", "Acme"), ("set", "Contoso")):
        assert refusal("company", *argv, "--description", "x" * 501) == too_long
        assert sent("company", *argv, "--description", "x" * 500)[3]["description"] == "x" * 500
    assert refusal("company", "create", "--name", "Acme", "--description", "") == (
        "--description is empty")
    assert refusal("company", "set", "Contoso", "--description", "") == (
        "description is empty; to empty the field use --clear description")
    assert err(v.check_company_description, "x" * 501) == too_long
    assert v.check_company_description(None) is None


def test_a_company_that_is_there_is_refused_and_said_to_be_as_asked_or_not():
    """What a script does after a create would be done twice if a second
    one ended as a success."""
    acme = {"pk": 513, "name": "Acme", "is_supplier": True, "is_customer": False,
            "is_manufacturer": False, "website": "", "email": None, "currency": "EUR"}
    argv = ("company", "create", "--name", "Acme")
    assert refusal(*argv, data={"company/": [acme]}) == (
        "company 'Acme' is already there as asked (pk 513)")
    assert refusal(*argv, "--customer", data={"company/": [acme]}) == (
        "company 'Acme' already exists (pk 513)")


def test_set_sends_only_what_differs():
    assert sent("company", "set", "Contoso", "--customer", "--currency", "EUR",
                "--supplier") == (
        "company.set", "PATCH", "company/512/", {"is_customer": True})


@pytest.mark.parametrize("argv, data, message", [
    (["--no-supplier"], {"company/part/": [SP]},
     "Contoso has supplier parts or open purchase orders; it stays a supplier" + RETIRE),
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
        "'Contoso' already has a contact 'Sam' (pk 218); change it in the web UI")


def test_a_contact_that_is_there_as_asked_is_no_change(capsys):
    sam = {"pk": 218, "company": 512, "name": "Sam Smith", "phone": "555 0100", "email": None,
           "role": "Sales"}
    data = {"company/contact/": [sam]}
    argv = ("company", "contact-add", "Contoso", "--name", "Sam  Smith")
    said = "no change: contact 'Sam Smith' of Contoso is already there as asked (pk 218)\n"
    assert nothing_sent(capsys, *argv, "--phone", "555 0100", data=data) == said
    assert nothing_sent(capsys, *argv, data=data) == said
    assert refusal(*argv, "--phone", "555 0199", data=data) == (
        "'Contoso' already has a contact 'Sam Smith' (pk 218); change it in the web UI")
    assert v.given_values({"name": "", "phone": "", "primary": False, "price": 0.0},
                          ("name",)) == {"name": "", "price": 0.0}


def test_supplier_price_breaks():
    argv = ["company", "price-break-add", "Contoso", "--supplier-part", "W-1",
            "--quantity", "25", "--price", "0.5"]
    assert sent(*argv) == (
        "company.price-break-add", "POST", "company/price-break/",
        {"part": 541, "quantity": 25.0, "price": 0.5, "price_currency": "EUR"})
    assert refusal(*argv, data={"company/price-break/": [{"pk": 571, "quantity": 25}]}) == (
        "supplier part 'W-1' already has a price break at 25 (pk 571); change it in the web UI")
    assert refusal(*BREAK, "25.0000001") == (
        "quantity 25.0000001 has more than five decimal places, the most the server holds")


def test_a_price_break_that_is_there_as_asked_is_no_change(capsys):
    held = {"pk": 571, "part": 541, "quantity": 25.0, "price": 0.5, "price_currency": "EUR"}
    data = {"company/price-break/": [held]}
    assert nothing_sent(capsys, *BREAK, "25", data=data) == (
        "no change: price break of 'W-1' at 25 is already there as asked (pk 571)\n")
    clash = "supplier part 'W-1' already has a price break at 25 (pk 571); change it in the web UI"
    assert refusal(*BREAK, "25", "--currency", "USD", data=data) == clash
    assert refusal("company", "price-break-add", "Contoso", "--supplier-part", "W-1",
                   "--quantity", "25", "--price", "0", data=data) == clash


def test_a_price_break_is_in_the_currency_of_its_supplier(monkeypatch):
    def currency(*more, config=None):
        return sent(*BREAK, "25", *more, config=config)[3].get("price_currency")
    francs = Config(server="https://inventree.example", token="unused", log=None, currency="CHF")
    assert currency(config=francs) == "EUR"
    assert currency("--currency", "GBP", config=francs) == "GBP"
    assert refusal(*BREAK, "25", "--currency", "") == "--currency is empty"
    resolved_as(monkeypatch, currency="")
    assert currency(config=francs) == "CHF"
    assert currency() is None


def test_pack_quantity_waits_for_open_lines(capsys):
    argv = ["company", "supplier-part-set", "Contoso", "--supplier-part", "W-1",
            "--pack", "25"]
    assert sent(*argv) == (
        "company.supplier-part-set", "PATCH", "company/part/541/",
        {"pack_quantity": "25"})
    data = {"order/po-line/": [
        {"pk": 85, "order": 73, "order_detail": {"reference": "PO-0007"}},
        {"pk": 86, "order": 73, "order_detail": {"reference": "PO-0007"}},
        {"pk": 87, "order": 74, "order_detail": {"reference": "PO-0011"}}]}
    lines = "3 open line(s) for it, on PO-0007 and PO-0011"
    assert refusal(*argv, data=data) == (
        f"supplier part 'W-1': {lines}, would be received by the new pack quantity; if those "
        "too come in the new pack, give --allow-open-lines")
    assert target(capsys, *argv, "--allow-open-lines", data=data) == (
        f"target:  Contoso W-1: pack_quantity; {lines}, will be received by the new pack quantity")
    assert target(capsys, *argv, "--allow-open-lines") == "target:  Contoso W-1: pack_quantity"
    assert v.check_supplier_part_set(CO, SP, {"note": "x"}, True) == ""
    assert err(v.check_supplier_part_set, CO, SP, {"pack_quantity": "25"}, True) == (
        "supplier part 'W-1': open line(s) for it, would be received by the new pack quantity; "
        "if those too come in the new pack, give --allow-open-lines")


def test_an_applied_pack_quantity_is_shown_as_the_server_converted_it(monkeypatch, capsys):
    stored = {**SP, "pack_quantity": "1 m", "pack_quantity_native": "1000.0000000000"}
    c = applied(monkeypatch, "company", "supplier-part-set", "Contoso", "--supplier-part", "W-1",
                "--pack", "1m", data={"company/part/541/": SP}, answer=stored,
                after={"company/part/541/": stored})
    assert c.sent == [("PATCH", "company/part/541/", {"pack_quantity": "1 m"}, {})]
    said = "one pack of 'W-1' holds 1000 of the part's own units"
    assert capsys.readouterr().out.splitlines()[-2:] == ["applied: pk 541", said]
    applied(monkeypatch, "company", "part-add", "Contoso", "--part", "pk:401", "--sku", "W-1",
            "--pack", "1 m", data={"part/401/": WIDGET}, answer=stored)
    assert capsys.readouterr().out.splitlines()[-1] == said
    assert v.pack_text({"SKU": "W-1"}) is None


def test_the_primary_mark_is_moved_and_said_to_be(monkeypatch, capsys):
    """The server takes it off the other address without a word (1.7.7
    source, 2026-12-26)."""
    office = {"pk": 217, "company": 512, "title": "Office", "primary": True}
    data = {"company/address/": [ADDRESS, office], "company/address/216/": ADDRESS,
            "company/address/217/": office}
    argv = ("company", "address-set", "Contoso", "--address", "216")
    assert sent(*argv, "--city", "Town", data=data) == (
        "company.address-set", "PATCH", "company/address/216/", {"postal_city": "Town"})
    assert sent(*argv, "--primary", data=data)[3] == {"primary": True}
    moved = ("; address 217 'Office' is then no longer primary; open orders and unsent shipments "
             "of Contoso with no address of their own then use this one")
    assert target(capsys, *argv, "--primary", data=data) == (
        f"target:  company 512 Contoso: address 216: primary{moved}")
    # both addresses are in the log, before and after
    now = {**ADDRESS, "primary": True}
    then = {**office, "primary": False}
    c = applied(monkeypatch, *argv, "--primary", data=data, answer=now,
                after={"company/address/216/": now, "company/address/217/": then})
    assert log(c) == [("company.address-set", "company/address/216/", [ADDRESS, office],
                       [now, then], [216])]
    capsys.readouterr()

    assert target(capsys, *ADDRESS_ADD[:4], "Depot", *ADDRESS_ADD[5:], "--primary",
                  data=data) == f"target:  company 512 Contoso: address 'Depot'{moved}"
    new = {"pk": 218, "company": 512, "title": "Depot", "primary": True}
    c = applied(monkeypatch, *ADDRESS_ADD[:4], "Depot", *ADDRESS_ADD[5:], "--primary",
                data=data, answer=new, after={"company/address/217/": then})
    assert log(c) == [("company.address-add", "company/address/", [office], [then], [218])]
    assert v.demotion_note(CO, []) == ""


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


def test_a_company_that_is_written_to_is_named_in_full(monkeypatch):
    monkeypatch.setattr(resolve, "company", find_company)
    data = {"company/": [CO], "company/address/": [{**ADDRESS, "title": "Depot"}],
            "part/401/": WIDGET}
    message = ("company 'Con' is not the whole name of a company; it is part of: pk 512: "
               "Contoso. Give the whole name or pk:<n>")
    part_of_it = ("--supplier-part", "W-1")
    writes = [("part-add", "Con", "--part", "pk:401"), ("attach", "Con", __file__),
              ("address-add", "Con", *ADDRESS_ADD[3:]), ("set", "Con", "--currency", "USD"),
              ("contact-add", "Con", "--name", "Sam"),
              ("address-set", "Con", "--address", "216", "--city", "Town"),
              ("price-break-add", "Con", *part_of_it, "--quantity", "1", "--price", "1"),
              ("supplier-part-set", "Con", *part_of_it, "--note", "x")]
    for argv in writes:
        assert refusal("company", *argv, data=data) == message
        assert sent("company", argv[0], "CONTOSO", *argv[2:], data=data)[0] == (
            f"company.{argv[0]}")
    for argv in (("show",), ("parts",), ("contacts",), ("maker-parts",), ("attachments",),
                 ("price-breaks", *part_of_it)):
        run(FakeClient(**data), "company", argv[0], "Con", *argv[1:])


def test_part_add():
    argv = ["company", "part-add", "Contoso", "--part", "pk:401", "--pack", "1  m"]
    assert sent(*argv, data={"part/401/": WIDGET}) == (
        "company.part-add", "POST", "company/part/",
        {"part": 401, "supplier": 512, "SKU": "WIDGET-1", "pack_quantity": "1 m"})
    assert refusal(*argv, data={"part/401/": WIDGET,
                                "company/part/": only({"supplier": 512, "part": 401},
                                                      SP)}) == (
        "Contoso already supplies WIDGET-1 (supplier part 541, 'W-1'); give --sku to record "
        "another number")
    assert refusal(*argv, "--maker", data={"part/401/": WIDGET}) == (
        "company Contoso is not flagged as a manufacturer; if it is to be one, set that flag first "
        "(`company set pk:512 --manufacturer`)")


def test_a_part_may_have_several_numbers_at_one_supplier(capsys):
    """Cut tape and a reel are sold under two. The server holds only part,
    supplier and SKU together to be unique (1.7.7 source, 2026-12-25)."""
    argv = ("company", "part-add", "Contoso", "--part", "pk:401", "--sku")
    reel = {**SP, "pk": 542, "SKU": "W-1-REEL"}
    data = {"part/401/": WIDGET, "company/part/": supplier_parts(SP, reel)}
    assert sent(*argv, "W-1-CT", data=data)[3] == {"part": 401, "supplier": 512, "SKU": "W-1-CT"}
    assert target(capsys, *argv, "W-1-CT", data=data) == (
        "target:  Contoso supplies WIDGET-1 as 'W-1-CT' (also supplied as 'W-1', pk 541; "
        "'W-1-REEL', pk 542): supplier part")
    assert refusal(*argv, "w-1-reel", data=data) == (
        "Contoso already has a supplier part 'w-1-reel' (pk 542, part 401)")
    assert v.also_supplied({"pk": 402}, [SP, reel]) == ""


def test_a_supplier_part_that_is_there_as_asked_is_no_change(monkeypatch, capsys):
    argv = ("company", "part-add", "Contoso", "--part", "pk:401", "--sku", "W-1")
    data = {"part/401/": WIDGET, "company/part/": supplier_parts(
        {**SP, "pack_quantity": "1 m", "manufacturer_part": 561})}
    said = "no change: supplier part 'W-1' of Contoso is already there as asked (pk 541)\n"
    assert nothing_sent(capsys, *argv, data=data) == said
    assert nothing_sent(capsys, *argv, "--pack", "1m", data=data) == said
    clash = "Contoso already has a supplier part 'W-1' (pk 541, part 401)"
    assert refusal(*argv, "--pack", "2 m", data=data) == clash
    # with --maker both records have to be there, and linked
    resolved_as(monkeypatch, is_manufacturer=True)
    made = {"company/part/manufacturer/": [{"pk": 561, "MPN": "W-1"}]}
    assert nothing_sent(capsys, *argv, "--maker", data={**data, **made}) == said
    assert refusal(*argv, "--maker", data=data) == clash
    assert refusal(*argv, "--maker", data={**data, **made, "company/part/": supplier_parts(SP)}
                   ) == clash


@pytest.mark.parametrize("argv, message", [
    (("part-add", "Contoso", "--part", "pk:401", "--sku", ""), "--sku is empty"),
    (("part-add", "Contoso", "--part", "pk:401", "--pack", " "), "--pack is empty"),
    (("supplier-part-set", "Contoso", "--supplier-part", "W-1", "--pack", ""),
     "--pack is empty"),
    (("create", "--name", "Acme", "--currency", ""), "--currency is empty"),
    (("address-add", "Contoso", "--title", "Works", "--line1", "1 Road", "--country", ""),
     "--country is empty"),
    (("address-add", "Contoso", "--title", "Works", "--line1", "1 Road", "--postcode", ""),
     "--postcode is empty"),
    (("address-add", "Contoso", "--title", "Works", "--line1", "1 Road", "--city", " "),
     "--city is empty"),
])
def test_an_empty_value_is_refused_and_not_taken_as_left_out(argv, message):
    assert refusal("company", *argv, data={"part/401/": WIDGET}) == message


def test_a_supplier_part_is_refused_with_the_way_to_what_it_lacks(monkeypatch):
    argv = ("company", "part-add", "Contoso", "--part", "pk:401")

    def lacking(**part):
        return refusal(*argv, data={"part/401/": {**WIDGET, **part}})
    assert lacking(active=False) == (
        "part WIDGET-1 is inactive; if it is to be used again, make it active first "
        "(`part set pk:401 --active`)")
    assert lacking(purchaseable=False) == (
        "part WIDGET-1 is not purchaseable; if it is to be bought, set that flag first "
        "(`part set pk:401 --purchaseable`)")
    resolved_as(monkeypatch, active=False)
    assert lacking() == (
        "supplier Contoso is inactive; if it is to be used again, make it active first "
        "(`company set pk:512 --active`)")
    resolved_as(monkeypatch, is_supplier=False)
    assert lacking() == (
        "company Contoso is not flagged as a supplier; if it is to be one, set that flag first "
        "(`company set pk:512 --supplier`)")


MAKER_ARGV = ["company", "part-add", "Contoso", "--part", "pk:401", "--sku", "M-1", "--maker"]
MAKER_PART = ("POST", "company/part/manufacturer/",
              {"part": 401, "manufacturer": 512, "MPN": "M-1"})
SUPPLIED = {"part": 401, "supplier": 512, "SKU": "M-1"}


def test_a_maker_gets_a_manufacturer_part_first(monkeypatch, capsys):
    resolved_as(monkeypatch, is_manufacturer=True)
    policy = Recorder()
    c = FakeClient(policy, **{"part/401/": WIDGET})
    run(c, *MAKER_ARGV)
    assert c.lists == [("company/part/", {"supplier": 512, "part": 401}),
                       ("company/part/", {"supplier": 512, "search": "M-1"}),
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


def test_a_manufacturer_part_the_server_does_not_name_ends_the_command(monkeypatch):
    resolved_as(monkeypatch, is_manufacturer=True)
    with pytest.raises(SentError) as e:
        applied(monkeypatch, *MAKER_ARGV, answer={}, data={"part/401/": WIDGET})
    assert str(e.value) == (
        "the manufacturer part 'M-1' was created, but the server did not say which it is, so "
        "the supplier part was not sent. Run the command again: it finds the one and adds the "
        "other")
    assert e.value.exit_code == 3


CUSTOMER = "Contoso has open sales orders or holds stock; it stays a customer" + RETIRE


@pytest.mark.parametrize("flag, url, query, message", [
    ("--no-customer", "order/so/", {"customer": 512, "outstanding": "true"}, CUSTOMER),
    ("--no-customer", "stock/", {"customer": 512}, CUSTOMER),
    ("--no-manufacturer", "company/part/manufacturer/", {"manufacturer": 512},
     "Contoso has manufacturer parts; it stays a manufacturer" + RETIRE),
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


@pytest.mark.parametrize("noun, url, query, rows, printed", [
    ("location", "stock/location/", {"search": "SHELF"},
     [SHELF, {"pk": 201, "name": "Stores", "pathstring": "Stores", "structural": True}],
     ["pk   path          description    structural  external  items  type",
      "203  Stores/Shelf  Open shelving  no          no        4      21"]),
    ("category", "part/category/", {"search": "SHELF"},
     [{"pk": 242, "pathstring": "Boards/Shelf brackets", "description": "Steel",
       "structural": False, "part_count": 3}, {"pk": 241, "pathstring": "Boards"}],
     ["pk   path                   description  structural  parts",
      "242  Boards/Shelf brackets  Steel        no          3"]),
])
def test_a_tree_is_listed_by_path_and_searched_in_it(noun, url, query, rows, printed, capsys):
    assert reads(capsys, noun, "list", "--search", "SHELF", data={url: rows}) == (
        [(url, {**query, "ordering": "pathstring"})], printed)


def test_a_new_location_copies_its_neighbour(capsys):
    data = {"stock/location/203/": SHELF, "stock/location/": [SHELF]}
    assert sent("location", "create", "--name", " Bin  2 ", "--like", "pk:203",
                data=data) == (
        "location.create", "POST", "stock/location/",
        {"name": "Bin 2", "description": "", "parent": 201,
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
        "target:  new location 'Yard' at the top level, as Stores", "applied: pk 204")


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


# -- lists longer than one read ------------------------------------------------

class Server(FakeClient):
    """Sends no more rows than a list asks for, as a server does. A list
    read whole asks for all of them."""

    def list(self, url, /, limit=200, **params):
        return super().list(url, limit=limit, **params)[:limit]


def after(count, last, **fields):
    """A list in which `last` comes after `count` other records."""
    return [*({"pk": 3000 + n, **{k: f"{value} {n}" for k, value in fields.items()}}
              for n in range(count)), last]


def supplier_parts(*rows):
    """The supplier parts the server finds: those of one part where a part
    is asked for, and those a search finds, which takes either case."""
    def answer(supplier, part=None, search=None):
        return [r for r in rows
                if r["supplier"] == supplier and part in (None, r["part"])
                and (search or "").lower() in r["SKU"].lower()]
    return answer


PART_ADD = ("company", "part-add", "Contoso", "--part", "pk:401")


@pytest.mark.parametrize("clash, message", [
    (SP, "Contoso already supplies WIDGET-1 (supplier part 541, 'W-1'); give --sku to "
         "record another number"),
    ({**SP, "part": 402, "SKU": "widget-1"},
     "Contoso already has a supplier part 'WIDGET-1' (pk 541, part 402)"),
])
def test_a_supplier_part_past_the_first_two_hundred_still_clashes(clash, message):
    """The server holds only part, supplier and SKU together to be unique
    (1.7.7 source, 2026-12-25)."""
    others = [{**SP, "pk": 3000 + n, "part": 5000 + n, "SKU": f"X-{n}"} for n in range(225)]
    c = Server(**{"part/401/": WIDGET, "company/part/": supplier_parts(*others, clash)})
    assert refused(c, *PART_ADD) == message
    assert c.lists == [("company/part/", {"supplier": 512, "part": 401}),
                       ("company/part/", {"supplier": 512, "search": "WIDGET-1"})]


def test_a_supplier_part_number_is_the_sku_given_or_the_part_name():
    assert v.supplier_part_number(WIDGET, None) == "WIDGET-1"
    assert v.supplier_part_number(WIDGET, "  W  1 ") == "W 1"
    assert v.supplier_part_number({"pk": 401, "name": None}, " ") == ""


ADDRESS_ADD = ("company", "address-add", "Contoso", "--title", "Works", "--line1", "1 Road",
               "--postcode", "AB1 2CD", "--city", "Town")
OFFICE = {"pk": 217, "title": "Office", "line1": "2 Lane", "postal_code": "ZZ9 9ZZ",
          "primary": True}


@pytest.mark.parametrize("argv, data, message", [
    ((*ADDRESS_ADD[:4], "Office", *ADDRESS_ADD[5:]),
     {"company/address/": after(50, OFFICE, title="Depot", line1="Lane")},
     "'Contoso' already has an address titled 'Office' (pk 217); change it with `company "
     "address-set`, or give this one another title"),
    (("company", "address-set", "Contoso", "--address", "216", "--title", "Office"),
     {"company/address/": [ADDRESS, *after(50, OFFICE, title="Depot", line1="Lane")]},
     "'Contoso' already has an address titled 'Office' (pk 217)"),
    (("company", "contact-add", "Contoso", "--name", "sam"),
     {"company/contact/": after(200, {"pk": 218, "name": "Sam"}, name="Contact")},
     "'Contoso' already has a contact 'Sam' (pk 218); change it in the web UI"),
    (("company", "price-break-add", "Contoso", "--supplier-part", "W-1", "--quantity", "25",
      "--price", "0.5"),
     {"company/price-break/": [*({"pk": 3000 + n, "quantity": 1000 + n} for n in range(200)),
                               {"pk": 571, "quantity": 25}]},
     "supplier part 'W-1' already has a price break at 25 (pk 571); change it in the web UI"),
    (("company", "create", "--name", "acme"),
     {"company/": after(100, {"pk": 513, "name": "Acme"}, name="Acme")},
     "company 'Acme' already exists (pk 513)"),
    (("company", "set", "Contoso", "--name", "acme"),
     {"company/": after(100, {"pk": 513, "name": "Acme"}, name="Acme")},
     "company 'Acme' already exists (pk 513)"),
])
def test_a_check_reads_the_whole_list_it_decides_on(argv, data, message):
    assert refused(Server(**data), *argv) == message


def test_an_address_past_the_first_fifty_can_be_changed():
    policy = Recorder()
    run(Server(policy, **{"company/address/": after(50, ADDRESS, title="Depot")}),
        "company", "address-set", "Contoso", "--address", "216", "--city", "Town")
    assert [(given["url"], given["payload"]) for _, given in policy.seen] == [
        ("company/address/216/", {"postal_city": "Town"})]


def test_a_manufacturer_part_past_the_first_fifty_is_linked_not_repeated(monkeypatch):
    resolved_as(monkeypatch, is_manufacturer=True)
    made = [*({"pk": 3000 + n, "MPN": f"M-{n + 100}"} for n in range(50)),
            {"pk": 561, "MPN": "M-1"}]
    policy = Recorder()
    run(Server(policy, **{"part/401/": WIDGET, "company/part/manufacturer/": made}),
        *MAKER_ARGV)
    assert [(given["url"], given["payload"]) for _, given in policy.seen] == [
        ("company/part/", {**SUPPLIED, "manufacturer_part": 561})]


# -- asking whether any record exists -----------------------------------------

class Paging(FakeClient):
    """Canned lists, paged as the server pages them and read by the real
    client, so that its warning about a list cut short shows."""

    list, list_all, exists = Client.list, Client.list_all, Client.exists

    def get(self, url, /, limit=None, offset=0, **params):
        answer = super().get(url, **params)
        if limit is None:
            return answer
        rows = answer or []
        return {"count": len(rows), "results": rows[offset:offset + limit]}


PACK = ("company", "supplier-part-set", "Contoso", "--supplier-part", "W-1", "--pack", "25")


@pytest.mark.parametrize("argv, url, message", [
    (("company", "set", "Contoso", "--no-supplier"), "company/part/",
     "Contoso has supplier parts or open purchase orders; it stays a supplier" + RETIRE),
    (("company", "set", "Contoso", "--no-supplier"), "order/po/",
     "Contoso has supplier parts or open purchase orders; it stays a supplier" + RETIRE),
])
def test_asking_whether_a_record_exists_warns_of_no_list_cut_short(argv, url, message, capsys):
    assert refused(Paging(**{url: [{"pk": 3000 + n} for n in range(37)]}), *argv) == message
    assert capsys.readouterr().err == ""


def test_pack_quantity_waits_only_for_lines_short_of_their_quantity():
    """The server's `pending` is every line of an open order, received or
    not; `received=false` is a line short of its quantity on an open order
    (1.7.7 source, 2026-12-25)."""
    asked = {"part": 541, "received": "false", "order_detail": "true"}
    c = FakeClient(**{"order/po-line/": only(asked, {"pk": 85, "order": 73})})
    assert refused(c, *PACK) == (
        "supplier part 'W-1': 1 open line(s) for it, on order pk 73, would be received by the "
        "new pack quantity; if those too come in the new pack, give --allow-open-lines")
    assert c.lists == [("order/po-line/", asked)]


# -- addresses and price breaks as the server stores them --------------------------

def test_the_first_address_of_a_company_is_its_primary_one(capsys):
    """The server makes the only address of a company primary whatever it
    is sent (1.7.7 source, 2026-12-25)."""
    assert sent(*ADDRESS_ADD) == (
        "company.address-add", "POST", "company/address/",
        {"company": 512, "title": "Works", "primary": True, "line1": "1 Road", "line2": "",
         "postal_code": "AB1 2CD", "postal_city": "Town", "province": "", "country": ""})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  company 512 Contoso: address 'Works' (first address, so primary)")
    assert sent(*ADDRESS_ADD, data={"company/address/": [OFFICE]})[3]["primary"] is False
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  company 512 Contoso: address 'Works'")


def test_an_address_may_have_no_postcode_or_city(capsys):
    """Some countries have no postcodes."""
    argv = ("company", "address-add", "Contoso", "--title", "Works", "--line1", "1 Road")
    assert sent(*argv, "--city", "Town", data={"company/address/": [OFFICE]}) == (
        "company.address-add", "POST", "company/address/",
        {"company": 512, "title": "Works", "primary": False, "line1": "1 Road", "line2": "",
         "postal_code": "", "postal_city": "Town", "province": "", "country": ""})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  company 512 Contoso: address 'Works', no postcode")
    assert target(capsys, *argv) == (
        "target:  company 512 Contoso: address 'Works' (first address, so primary), no postcode, "
        "no city")
    assert v.address_gaps("AB1 2CD", "Town") == ""


def test_an_address_is_there_already_where_all_its_lines_match():
    held = {"pk": 213, "title": "Depot", "line1": "PO Box 12", "line2": "Dock 3",
            "postal_code": "AB1 2CD", "postal_city": "Anytown"}

    def add(line1, line2, postcode, city, title="Works"):
        return v.check_address_add(CO, [held], title, line1, postcode, city, False, line2)
    there = "'Contoso' already has this address (pk 213)"
    assert err(add, "po box 12", "dock  3", "ab12cd", "ANYTOWN") == there
    assert add("PO Box 12", "Dock 3", "AB1 2CD", "Othertown") == "Works"
    assert add("PO Box 12", "Dock 4", "AB1 2CD", "Anytown") == "Works"
    assert add("PO Box 12", "Dock 3", None, "Anytown") == "Works"
    assert err(add, " ", "", "AB1 2CD", "Town") == "address line 1 is required"


def test_an_address_that_is_there_as_asked_is_no_change(capsys):
    held = {"pk": 216, "company": 512, "title": "Works", "primary": True, "line1": "1 Road",
            "line2": "", "postal_code": "AB1 2CD", "postal_city": "Town", "province": "",
            "country": "Ireland"}
    data = {"company/address/": [held]}
    said = "no change: address 'Works' of Contoso is already there as asked (pk 216)\n"
    assert nothing_sent(capsys, *ADDRESS_ADD, data=data) == said
    assert nothing_sent(capsys, *ADDRESS_ADD, "--primary", data=data) == said
    clash = ("'Contoso' already has an address titled 'Works' (pk 216); change it with `company "
             "address-set`, or give this one another title")
    assert refusal(*ADDRESS_ADD, "--country", "France", data=data) == clash
    assert refusal(*ADDRESS_ADD, "--primary",
                   data={"company/address/": [{**held, "primary": False}]}) == clash
    # a line left out is not a line that matches
    assert refusal(*ADDRESS_ADD[:-2], data=data) == clash


def test_a_new_address_is_primary_when_asked_or_when_it_is_the_only_one():
    assert v.address_primary([], False) is True
    assert v.address_primary([OFFICE], False) is False
    assert v.address_primary([{**OFFICE, "primary": False}], True) is True


BREAK = ("company", "price-break-add", "Contoso", "--supplier-part", "W-1", "--price", "0.5",
         "--quantity")


def test_a_price_break_starts_at_one_or_more():
    """The server takes no price break below a quantity of 1 (1.7.7
    source, 2026-12-25)."""
    message = "a price break starts at a quantity of 1 or more, got 0.5"
    assert refusal(*BREAK, "0.5") == message
    with pytest.raises(CliError) as e:
        v.check_supplier_price_break(SP, 0.5, 0.5, [])
    assert str(e.value) == message
    assert v.check_supplier_price_break(SP, 1, 0.5, []) is None


def test_the_target_of_a_price_break_names_the_currency(monkeypatch, capsys):
    assert target(capsys, *BREAK, "25") == "target:  Contoso W-1: price 0.5 EUR from 25"
    resolved_as(monkeypatch, currency="")
    assert target(capsys, *BREAK, "25") == (
        "target:  Contoso W-1: price 0.5 in the default currency of the server from 25")


# -- a supplier part of another company --------------------------------------------

def test_a_supplier_part_of_another_company_is_refused(monkeypatch):
    monkeypatch.setattr(resolve, "supplier_part", lambda c, ref, **k: {**SP, "supplier": 513})
    assert refusal("company", "price-breaks", "Contoso", "--supplier-part", "pk:541") == (
        "supplier part 'W-1' is not Contoso's")
    with pytest.raises(CliError) as e:
        v.check_supplier_part_owner(CO, {**SP, "supplier": 513})
    assert str(e.value) == "supplier part 'W-1' is not Contoso's"
    assert v.check_supplier_part_owner(CO, SP) is None


def test_an_address_of_another_company_is_refused():
    assert refusal("company", "address-set", "Contoso", "--address", "219", "--city", "Town",
                   data={"company/address/": [ADDRESS]}) == (
        "address 219 is not an address of Contoso")


# -- what a policy is told ------------------------------------------------------

def told(*argv, data=None):
    """Each write a command makes, with the records the policy is given."""
    policy = Recorder()
    run(FakeClient(policy, **(data or {})), *argv)
    return [(event, given["url"], {k: v for k, v in given.items()
                                   if k not in ("client", "args", "method", "url", "payload", "lifted")})
            for event, given in policy.seen]


def test_the_policy_is_told_the_company_and_the_part(monkeypatch, tmp_path):
    maker = {**CO, "is_manufacturer": True}
    resolved_as(monkeypatch, is_manufacturer=True)
    assert told(*MAKER_ARGV, data={"part/401/": WIDGET}) == [
        ("company.part-add", "company/part/manufacturer/", {"company": maker, "part": WIDGET}),
        ("company.part-add", "company/part/", {"company": maker, "part": WIDGET})]
    assert told(*ADDRESS_ADD) == [
        ("company.address-add", "company/address/", {"company": maker})]
    f = tmp_path / "terms.pdf"
    f.write_bytes(b"%PDF")
    assert told("company", "attach", "Contoso", str(f)) == [
        ("company.attach", "attachment/", {"company": maker})]


# -- how a target and a number read ----------------------------------------------

def test_an_address_change_names_the_fields_in_its_target(capsys):
    run(FakeClient(**{"company/address/": [ADDRESS]}), "company", "address-set", "Contoso",
        "--address", "216", "--city", "Town", "--postcode", "AB1 2CD")
    assert capsys.readouterr().out.splitlines()[:3] == [
        "postal_code: None -> 'AB1 2CD'", "postal_city: None -> 'Town'",
        "target:  company 512 Contoso: address 216: postal_code, postal_city"]


def test_a_large_price_break_is_written_out_in_full(capsys):
    run(FakeClient(), *BREAK, "1234567.5")
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  Contoso W-1: price 0.5 EUR from 1234567.5")
    with pytest.raises(CliError) as e:
        v.check_supplier_price_break(SP, 1234567.5, 0.5, [
            {"pk": 571, "quantity": "1234567.50000"}])
    assert str(e.value) == ("supplier part 'W-1' already has a price break at 1234567.5 (pk 571); "
                            "change it in the web UI")


@pytest.mark.parametrize("argv, flag", [((*BREAK, "nan"), "--quantity"),
                                        ((*BREAK[:-2], "inf", "--quantity", "1"), "--price")])
def test_a_number_that_is_not_finite_is_a_usage_error(argv, flag, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(), *argv)
    assert e.value.code == 2
    bad = "nan" if flag == "--quantity" else "inf"
    assert capsys.readouterr().err.splitlines()[-1] == (
        "inventree-cli company price-break-add: error: argument "
        f"{flag}: invalid finite_number value: {bad!r}")


@pytest.mark.parametrize("argv, said", [
    (("company", "set", "Contoso", "--currency", "EUR"), "Contoso already reads as given"),
    (("company", "supplier-part-set", "Contoso", "--supplier-part", "W-1", "--active"),
     "supplier part 'W-1' already reads as given"),
    (("company", "address-set", "Contoso", "--address", "216", "--title", "Works"),
     "address 216 already reads as given"),
])
def test_a_change_that_changes_nothing_says_no_change_and_is_not_sent(argv, said, capsys):
    policy = Recorder()
    run(FakeClient(policy, **{"company/address/": [ADDRESS]}), *argv)
    assert policy.seen == []
    assert capsys.readouterr().out == f"no change: {said}\n"


# -- text from the server that would act on a terminal ------------------------------

CLEAR = "\x1b[2J"


def test_a_control_character_in_a_record_is_shown_not_sent_to_the_terminal(monkeypatch, capsys):
    resolved_as(monkeypatch, name=f"Con{CLEAR}toso")
    monkeypatch.setattr(resolve, "supplier_part", lambda c, ref, **k: {**SP, "SKU": f"W{CLEAR}"})
    data = {"attachment/": [{"pk": 159, "filename": f"terms{CLEAR}.pdf", "comment": CLEAR}],
            "company/address/": [{**ADDRESS, "title": f"Works{CLEAR}", "line1": f"1{CLEAR}"}]}
    for argv in (("show", "Contoso"), ("parts", "Contoso"), ("contacts", "Contoso"),
                 ("maker-parts", "Contoso"),
                 ("price-breaks", "Contoso", "--supplier-part", "W-1")):
        run(FakeClient(**data), "company", *argv)
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert [line for line in out.splitlines() if "\\x1b" in line] == [
        "name            Con\\x1b[2Jtoso",
        "  159  terms\\x1b[2J.pdf  \\x1b[2J",
        "  216  Works\\x1b[2J: 1\\x1b[2J",
        "company 512 Con\\x1b[2Jtoso", "company 512 Con\\x1b[2Jtoso",
        "company 512 Con\\x1b[2Jtoso", "Con\\x1b[2Jtoso W\\x1b[2J"]


def test_a_company_takes_a_name_that_no_other_has():
    """The server's search finds a part of a name as well."""
    data = {"company/": [CO, {"pk": 514, "name": "Contoso Tools Ltd"}]}
    assert sent("company", "set", "Contoso", "--name", "Contoso Tools", data=data)[3] == {
        "name": "Contoso Tools"}
