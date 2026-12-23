"""Company records: roles, contacts, supplier parts and addresses."""

import pytest

from inventree_cli import resolve

from support import refusal, sent

CO = {"pk": 512, "name": "Contoso", "is_supplier": True, "is_customer": False,
      "is_manufacturer": False, "active": True, "website": "", "email": "",
      "currency": "EUR"}
SP = {"pk": 541, "supplier": 512, "SKU": "W-1", "part": 401, "pack_quantity": "",
      "description": "", "link": "", "note": "", "active": True}
ADDRESS = {"pk": 216, "company": 512, "title": "Works", "line1": "1 Road",
           "primary": False}


@pytest.fixture(autouse=True)
def records(monkeypatch):
    monkeypatch.setattr(resolve, "company", lambda c, ref: CO)
    monkeypatch.setattr(resolve, "supplier_part", lambda c, ref, **k: SP)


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
