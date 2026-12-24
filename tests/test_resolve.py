"""References on the command line: each kind of record found by pk, by its
natural key and by a bare number, with the reads that takes, and the
refusals for a reference that names nothing or more than one record."""

import json

import pytest

from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, refusal


class Reads(FakeClient):
    """Notes every read in order, a list with its limit."""

    def __init__(self, policy=None, **data):
        super().__init__(policy, **data)
        self.reads = []

    def list(self, url, limit=200, **params):
        self.reads.append((url, limit, params))
        return super().list(url, limit=limit, **params)

    def get_or_none(self, url):
        self.reads.append(url)
        return super().get_or_none(url)


def shown(capsys, noun, ref, data):
    """The pk of the record `show` found, and the reads that found it."""
    c = Reads(**data)
    run(c, noun, "show", ref, "--json")
    return json.loads(capsys.readouterr().out)["pk"], c.reads


def written(*argv, data):
    """The one write a command would make and every read before it."""
    c = Reads(Recorder(), **data)
    run(c, *argv)
    (event, given), = c.policy.seen
    return given["url"], given["payload"], c.reads


# -- parts ---------------------------------------------------------------

WIDGET = {"pk": 401, "IPN": "WIDGET-01", "name": "Widget", "revision": "A"}
BRACKET = {"pk": 402, "IPN": "WIDGET-02", "name": "Widget bracket", "revision": "B"}


def parts(*records):
    """The server's part list: IPN is matched whole, a search in part."""
    def answer(IPN=None, search=None):
        if IPN is not None:
            return [r for r in records if r["IPN"].lower() == IPN.lower()]
        return [r for r in records if search.lower() in r["name"].lower()]
    return {"part/": answer, **{f"part/{r['pk']}/": r for r in records}}


BY_IPN, BY_NAME = ("part/", 50), ("part/", 100)


@pytest.mark.parametrize("ref, pk, reads", [
    ("pk:402", 402, ["part/402/"]),
    ("WIDGET-02", 402, [(*BY_IPN, {"IPN": "WIDGET-02"})]),
    ("ipn:WIDGET-01", 401, [(*BY_IPN, {"IPN": "WIDGET-01"})]),
    # the search also finds "Widget bracket"; only the whole name counts
    ("Widget", 401, [(*BY_IPN, {"IPN": "Widget"}), (*BY_NAME, {"search": "Widget"})]),
    ("name:Widget", 401, [(*BY_NAME, {"search": "Widget"})]),
    ("402", 402, [(*BY_IPN, {"IPN": "402"}), (*BY_NAME, {"search": "402"}), "part/402/"]),
])
def test_a_part_is_found_by_ipn_then_name_then_pk(capsys, ref, pk, reads):
    assert shown(capsys, "part", ref, parts(WIDGET, BRACKET)) == (pk, reads)


REVISED = {**WIDGET, "pk": 403, "IPN": "WIDGET-03", "revision": "B"}
NUMBERED = {**WIDGET, "pk": 404, "IPN": "402", "name": "Washer"}


@pytest.mark.parametrize("ref, records, message", [
    ("WIDGET-09", [WIDGET], "part 'WIDGET-09' not found (tried as IPN or name)"),
    ("409", [WIDGET], "part '409' not found (tried as IPN or name or pk)"),
    ("ipn:WIDGET-09", [WIDGET], "part with IPN 'ipn:WIDGET-09' not found"),
    ("name:Widget bracket", [WIDGET], "part named 'name:Widget bracket' not found"),
    ("pk:409", [WIDGET], "part pk 409 not found"),
    ("pk:WIDGET-01", [WIDGET], "part pk must be numeric, got 'WIDGET-01'"),
    ("Widget", [WIDGET, REVISED],
     "part 'Widget' is ambiguous (2 matches): pk 401: WIDGET-01 Widget rev A; "
     "pk 403: WIDGET-03 Widget rev B. Use pk:<n>"),
    ("name:Widget", [WIDGET, REVISED],
     "part named 'name:Widget' is ambiguous (2 matches): pk 401: WIDGET-01 Widget rev A; "
     "pk 403: WIDGET-03 Widget rev B. Use pk:<n>"),
    ("402", [BRACKET, NUMBERED],
     "part '402' is ambiguous: IPN or name matches pk 404 (402 Washer rev A), and pk 402 "
     "is WIDGET-02 Widget bracket rev B. Use pk:<n> or a IPN or name prefix"),
])
def test_a_part_reference_that_names_none_or_several_is_refused(ref, records, message):
    assert refusal("part", "show", ref, data=parts(*records)) == message


# -- locations and categories --------------------------------------------

MAIN = {"pk": 203, "name": "Main", "pathstring": "Main"}
SPARES = {"pk": 204, "name": "Spares", "pathstring": "Main/Spares"}
OTHER = {"pk": 205, "name": "Spares", "pathstring": "Other/Spares"}
NUMBER = {"pk": 206, "name": "204", "pathstring": "Main/204"}

PLACES = [("location", "stock/location/", 500), ("category", "part/category/", 1000)]


def places(url, *records):
    return {url: list(records), **{f"{url}{r['pk']}/": r for r in records}}


@pytest.mark.parametrize("noun, url, limit", PLACES)
def test_a_place_is_found_by_name_or_path_then_pk(capsys, noun, url, limit):
    data, every = places(url, MAIN, SPARES, OTHER), (url, limit, {})
    assert shown(capsys, noun, "Main", data) == (203, [every])
    assert shown(capsys, noun, "Main/Spares", data) == (204, [every])
    assert shown(capsys, noun, "name:Other/Spares", data) == (205, [every])
    assert shown(capsys, noun, "pk:205", data) == (205, [f"{url}205/"])
    assert shown(capsys, noun, "204", data) == (204, [every, f"{url}204/"])


@pytest.mark.parametrize("noun, url, limit", PLACES)
@pytest.mark.parametrize("ref, message", [
    ("Attic", "{} 'Attic' not found (tried as name or path)"),
    ("209", "{} '209' not found (tried as name or path or pk)"),
    ("name:Attic", "{} 'name:Attic' not found"),
    ("pk:209", "{} pk 209 not found"),
    ("pk:Main", "{} pk must be numeric, got 'Main'"),
    ("Spares", "{} 'Spares' is ambiguous (2 matches): pk 204: Main/Spares; "
               "pk 205: Other/Spares. Use pk:<n>"),
    ("name:Spares", "{} 'name:Spares' is ambiguous (2 matches): pk 204: Main/Spares; "
                    "pk 205: Other/Spares. Use pk:<n>"),
    ("204", "{} '204' is ambiguous: name or path matches pk 206 (Main/204), and pk 204 "
            "is Main/Spares. Use pk:<n> or a name or path prefix"),
])
def test_a_place_that_names_none_or_several_is_refused(noun, url, limit, ref, message):
    data = places(url, MAIN, SPARES, OTHER, NUMBER)
    assert refusal(noun, "show", ref, data=data) == message.format(noun)


# -- companies -----------------------------------------------------------

ACME = {"pk": 511, "name": "Acme", "description": "Anvils, and agent for Globex",
        "website": "https://tools.example", "tax_id": "513"}
CONTOSO = {"pk": 512, "name": "Contoso", "description": "", "website": "",
           "tax_id": "ZZ-0042"}
CONTOSO_PARTS = {"pk": 513, "name": "Contoso Parts", "description": "", "website": "",
                 "tax_id": ""}
GLOBEX = {"pk": 514, "name": "Globex", "description": "Fasteners, made for Contoso",
          "website": "", "tax_id": ""}
INITECH = {"pk": 515, "name": "Initech 5130", "description": "", "website": "",
           "tax_id": ""}

SEARCHED =("name", "description", "website", "tax_id")


def companies(*records):
    """The server's search: every word of it must be part of the name, the
    description, the website or the tax number, in either case (1.7.7
    source, 2026-12-24)."""
    def answer(search):
        return [r for r in records
                if all(any(word in r[field].lower() for field in SEARCHED)
                       for word in search.lower().split())]
    return {"company/": answer, **{f"company/{r['pk']}/": r for r in records}}


@pytest.mark.parametrize("ref, pk, reads", [
    ("pk:513", 513, ["company/513/"]),
    ("acme", 511, [("company/", 100, {"search": "acme"})]),
    # the whole name wins over a longer one that holds it
    ("Contoso", 512, [("company/", 100, {"search": "Contoso"})]),
    # the search also finds Acme, whose description names Globex
    ("Glob", 514, [("company/", 100, {"search": "Glob"})]),
    ("name:Glob", 514, [("company/", 100, {"search": "Glob"})]),
    ("contoso p", 513, [("company/", 100, {"search": "contoso p"})]),
    # any part of the name will do, not only its start
    ("Parts", 513, [("company/", 100, {"search": "Parts"})]),
    ("name:tech", 515, [("company/", 100, {"search": "tech"})]),
    # a number is never a partial name: "Initech 5130" does not make it 513
    ("513", 513, [("company/", 100, {"search": "513"}), "company/513/"]),
])
def test_a_company_is_found_by_name_then_pk(capsys, ref, pk, reads):
    data = companies(ACME, CONTOSO, CONTOSO_PARTS, GLOBEX, INITECH)
    assert shown(capsys, "company", ref, data) == (pk, reads)


@pytest.mark.parametrize("ref, message", [
    ("Nobody", "company 'Nobody' not found (tried as name)"),
    ("519", "company '519' not found (tried as name or pk)"),
    ("name:Nobody", "company 'name:Nobody' not found"),
    ("name:513", "company 'name:513' not found"),
    # found by the search in a description, a website and a tax number
    ("fasteners", "company 'fasteners' not found (tried as name)"),
    ("name:fasteners", "company 'name:fasteners' not found"),
    ("tools.example", "company 'tools.example' not found (tried as name)"),
    ("name:tools.example", "company 'name:tools.example' not found"),
    ("ZZ-0042", "company 'ZZ-0042' not found (tried as name)"),
    ("name:ZZ-0042", "company 'name:ZZ-0042' not found"),
    # each word is in the name of Contoso Parts, the phrase is not
    ("Parts Contoso", "company 'Parts Contoso' not found (tried as name)"),
    ("name:Parts Contoso", "company 'name:Parts Contoso' not found"),
    ("pk:519", "company pk 519 not found"),
    ("pk:Acme", "company pk must be numeric, got 'Acme'"),
    # two names hold it; Globex, whose description does, is not counted
    ("Cont", "company 'Cont' is ambiguous (2 matches): pk 512: Contoso; "
             "pk 513: Contoso Parts. Use pk:<n>"),
    ("name:Cont", "company 'name:Cont' is ambiguous (2 matches): pk 512: Contoso; "
                  "pk 513: Contoso Parts. Use pk:<n>"),
])
def test_a_company_that_names_none_or_several_is_refused(ref, message):
    data = companies(ACME, CONTOSO, CONTOSO_PARTS, GLOBEX, INITECH)
    assert refusal("company", "show", ref, data=data) == message


@pytest.mark.parametrize("noun", ["part", "location", "category", "company", "stock",
                                  "po", "so", "ro", "to", "build"])
@pytest.mark.parametrize("ref, message", [
    ("", "reference '' is empty"),
    ("  ", "reference '' is empty"),
    ("name:", "reference 'name:' is empty"),
    ("pk: ", "reference 'pk:' is empty"),
])
def test_an_empty_reference_is_refused_before_anything_is_read(noun, ref, message):
    c = Reads()
    assert refused(c, noun, "show", ref) == message
    assert c.reads == []


# -- supplier parts ------------------------------------------------------

ITEM = {"pk": 601, "part": 401, "supplier_part": None, "purchase_order": None}
SUPPLIER_PARTS = [
    {"pk": 541, "SKU": "W-1", "supplier": 512, "part": 401},
    {"pk": 542, "SKU": "W-1", "supplier": 513, "part": 401},
    {"pk": 543, "SKU": "W-2", "supplier": 512, "part": 401},
    {"pk": 544, "SKU": "w-2", "supplier": 513, "part": 401},
    {"pk": 545, "SKU": "541", "supplier": 513, "part": 401},
]


def supplier_parts(SKU, supplier=None):
    """The server's SKU filter is exact (1.7.7 source, 2026-12-24). It
    answers with both cases only where the database's collation ignores
    case, which is the database this stands for."""
    return [r for r in SUPPLIER_PARTS
            if r["SKU"].lower() == SKU.lower() and supplier in (None, r["supplier"])]


SUPPLIED = {"stock/601/": ITEM, "company/513/": CONTOSO_PARTS,
            "company/part/": supplier_parts,
            **{f"company/part/{r['pk']}/": r for r in SUPPLIER_PARTS}}
BY_SKU = ("company/part/", 50)


@pytest.mark.parametrize("argv, pk, reads", [
    (["pk:541"], 541, ["company/part/541/"]),
    # a database that ignores case answers with W-2 and w-2
    (["W-2"], 543, [(*BY_SKU, {"SKU": "W-2"})]),
    (["sku:w-2"], 544, [(*BY_SKU, {"SKU": "w-2"})]),
    (["W-1", "--supplier", "pk:513"], 542,
     ["company/513/", (*BY_SKU, {"SKU": "W-1", "supplier": 513})]),
    (["544"], 544, [(*BY_SKU, {"SKU": "544"}), "company/part/544/"]),
])
def test_a_supplier_part_is_found_by_sku_then_pk(argv, pk, reads):
    assert written("stock", "set-supplier-part", "pk:601", "--supplier-part", *argv,
                   data=SUPPLIED) == (
        "stock/601/", {"supplier_part": pk}, ["stock/601/", *reads])


@pytest.mark.parametrize("argv, message", [
    (["W-9"], "supplier part 'W-9' not found (tried as SKU)"),
    (["549"], "supplier part '549' not found (tried as SKU or pk)"),
    (["sku:W-9"], "supplier part with SKU 'sku:W-9' not found"),
    (["pk:549"], "supplier part pk 549 not found"),
    (["pk:W-1"], "supplier part pk must be numeric, got 'W-1'"),
    # pk 543 is another supplier's
    (["543", "--supplier", "pk:513"], "supplier part '543' not found (tried as SKU or pk)"),
    (["W-1"], "supplier part 'W-1' is ambiguous (2 matches): pk 541: SKU W-1 "
              "(supplier 512); pk 542: SKU W-1 (supplier 513). Use pk:<n>"),
    (["sku:W-1"], "supplier part with SKU 'sku:W-1' is ambiguous (2 matches): pk 541: "
                  "SKU W-1 (supplier 512); pk 542: SKU W-1 (supplier 513). Use pk:<n>"),
    (["541"], "supplier part '541' is ambiguous: SKU matches pk 545 (SKU 541 (supplier "
              "513)), and pk 541 is SKU W-1 (supplier 512). Use pk:<n> or a SKU prefix"),
])
def test_a_supplier_part_that_names_none_or_several_is_refused(argv, message):
    assert refusal("stock", "set-supplier-part", "pk:601", "--supplier-part", *argv,
                   data=SUPPLIED) == message


# -- orders and builds ---------------------------------------------------

ORDERS = [("po", "order/po/", "purchase order", "PO-"),
          ("so", "order/so/", "sales order", "SO-"),
          ("ro", "order/ro/", "return order", "RMA-"),
          ("to", "order/transfer-order/", "transfer order", "TO-"),
          ("build", "build/", "build order", "BO-")]


def orders(url, prefix, *numbered):
    """The server matches a reference whole but in either case."""
    records = [{"pk": pk, "reference": prefix + number, "status": 10}
               for pk, number in numbered]

    def answer(reference):
        return [r for r in records if r["reference"].lower() == reference.lower()]
    return {url: answer, **{f"{url}{r['pk']}/": r for r in records}}


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_an_order_is_found_by_reference_then_pk(noun, url, what, prefix):
    data = orders(url, prefix, (71, "0012"), (75, "12"))

    def held(ref):
        hold, payload, reads = written(noun, "hold", ref, data=data)
        return hold, reads

    by_reference = [(url, 20, {"reference": f"{prefix}0012"})]
    assert held(f"{prefix}0012") == (f"{url}71/hold/", by_reference)
    assert held(f"{prefix.lower()}0012") == (f"{url}71/hold/", by_reference)
    assert held(f"ref:{prefix}0012") == (f"{url}71/hold/", by_reference)
    assert held("pk:71") == (f"{url}71/hold/", [f"{url}71/"])
    # a bare number is the order number as written: 12 is not 0012
    assert held("12") == (f"{url}75/hold/",
                          [(url, 20, {"reference": f"{prefix}12"}), f"{url}12/"])
    assert held("ref:12") == (f"{url}75/hold/", [(url, 20, {"reference": f"{prefix}12"})])
    assert held("71") == (f"{url}71/hold/",
                          [(url, 20, {"reference": f"{prefix}71"}), f"{url}71/"])


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_an_order_that_names_none_or_two_is_refused(noun, url, what, prefix):
    data = orders(url, prefix, (12, "0003"), (75, "12"))

    def refused(ref):
        return refusal(noun, "hold", ref, data=data)

    assert refused(f"{prefix}0099") == f"{what} '{prefix}0099' not found (tried as reference)"
    assert refused("99") == f"{what} '99' not found (tried as reference or pk)"
    assert refused("ref:99") == f"{what} 'ref:99' not found"
    assert refused("pk:99") == f"{what} pk 99 not found"
    assert refused(f"pk:{prefix}12") == f"{what} pk must be numeric, got '{prefix}12'"
    assert refused("12") == (
        f"{what} '12' is ambiguous: reference matches pk 75 ({prefix}12), and pk 12 is "
        f"{prefix}0003. Use pk:<n> or a reference prefix")


# -- test templates ------------------------------------------------------

TEMPLATES = [
    {"pk": 471, "key": "firmware", "test_name": "Firmware", "description": ""},
    {"pk": 472, "key": "finalcheck", "test_name": "Final check", "description": ""},
    {"pk": 473, "key": "472", "test_name": "472", "description": ""},
]
TESTED = {"part/401/": WIDGET, "part/test-template/": TEMPLATES}


@pytest.mark.parametrize("ref, pk", [
    ("pk:472", 472), ("firmware", 471), ("key:finalcheck", 472), ("Final check", 472),
    ("name:Firmware", 471), ("final", 472), ("471", 471),
])
def test_a_template_is_found_within_the_part_by_key_name_or_pk(ref, pk):
    assert written("part", "template-set", "pk:401", ref, "--description", "Checked",
                   data=TESTED) == (
        f"part/test-template/{pk}/", {"description": "Checked"},
        ["part/401/", ("part/test-template/", 200, {"part": 401})])


@pytest.mark.parametrize("ref, message", [
    ("Voltage", "test template 'Voltage' not found (tried as key or name)"),
    ("479", "test template '479' not found (tried as key or name or pk)"),
    ("key:voltage", "test template 'key:voltage' not found"),
    ("pk:479", "test template 'pk:479' not found"),
    ("F", "test template 'F' is ambiguous (2 matches): pk 471: firmware Firmware; "
          "pk 472: finalcheck Final check. Use pk:<n>"),
    ("name:f", "test template 'name:f' is ambiguous (2 matches): pk 471: firmware "
               "Firmware; pk 472: finalcheck Final check. Use pk:<n>"),
    ("472", "test template '472' is ambiguous: key or name matches pk 473 (472 472), and "
            "pk 472 is finalcheck Final check. Use pk:<n> or a key or name prefix"),
])
def test_a_template_that_names_none_or_several_is_refused(ref, message):
    assert refusal("part", "template-set", "pk:401", ref, "--description", "Checked",
                   data=TESTED) == message
