"""References on the command line: each kind of record found by pk, by its
natural key and by a bare number, with the reads that takes, and the
refusals for a reference that names nothing or more than one record, or
that has a prefix its kind does not take. A number names an order or a
build by its number and never by its pk. Then a project code, and a line
of an order, a build or a BOM."""

import json

import pytest

from inventree_cli import ApiError, CliError, resolve, validate
from inventree_cli.api import LIST_ALL
from inventree_cli.config import Config
from inventree_cli.policy import Policy
from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, refusal


class Reads(FakeClient):
    """Notes every read in order, a list with its limit. A list read with
    list_all() has the limit LIST_ALL."""

    def __init__(self, policy=None, **data):
        super().__init__(policy, **data)
        self.reads = []

    def list(self, url, /, limit=200, **params):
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


BY_IPN = BY_NAME = ("part/", LIST_ALL)


@pytest.mark.parametrize("ref, pk, reads", [
    ("pk:402", 402, ["part/402/"]),
    # the name is looked for as well: another part may be called WIDGET-02
    ("WIDGET-02", 402, [(*BY_IPN, {"IPN": "WIDGET-02"}),
                        (*BY_NAME, {"search": "WIDGET-02"})]),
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
     "is WIDGET-02 Widget bracket rev B. Use pk:<n>, ipn:<IPN> or name:<name>"),
])
def test_a_part_reference_that_names_none_or_several_is_refused(ref, records, message):
    assert refusal("part", "show", ref, data=parts(*records)) == message


NAMED_AS_AN_IPN = {"pk": 405, "IPN": "WIDGET-05", "name": "WIDGET-01", "revision": "C"}
NUT = {"pk": 406, "IPN": "NUT", "name": "NUT", "revision": ""}


def test_the_ipn_of_one_part_that_is_the_name_of_another_is_refused(capsys):
    data = parts(WIDGET, NAMED_AS_AN_IPN, NUT)
    assert refusal("part", "show", "WIDGET-01", data=data) == (
        "part 'WIDGET-01' is ambiguous (2 matches): pk 401: WIDGET-01 Widget rev A; "
        "pk 405: WIDGET-05 WIDGET-01 rev C. Use pk:<n>")
    # a prefix says which is meant
    assert shown(capsys, "part", "ipn:WIDGET-01", data)[0] == 401
    assert shown(capsys, "part", "name:WIDGET-01", data)[0] == 405
    # a part found by its IPN and by its name is one match
    assert shown(capsys, "part", "NUT", data) == (
        406, [(*BY_IPN, {"IPN": "NUT"}), (*BY_NAME, {"search": "NUT"})])


# -- locations and categories --------------------------------------------

MAIN = {"pk": 203, "name": "Main", "pathstring": "Main"}
SPARES = {"pk": 204, "name": "Spares", "pathstring": "Main/Spares"}
OTHER = {"pk": 205, "name": "Spares", "pathstring": "Other/Spares"}
NUMBER = {"pk": 206, "name": "204", "pathstring": "Main/204"}

PLACES = [("location", "stock/location/"), ("category", "part/category/")]


def places(url, *records):
    """The server's filter for a name, which matches the whole of it in the
    case it is written in (1.7.7 source, 2026-12-26)."""
    def answer(name):
        return [r for r in records if r["name"] == name]
    return {url: answer, **{f"{url}{r['pk']}/": r for r in records}}


def named(url, value):
    return (url, LIST_ALL, {"name": value})


@pytest.mark.parametrize("noun, url", PLACES)
def test_a_place_is_found_by_name_or_path_then_pk(capsys, noun, url):
    data = places(url, MAIN, SPARES, OTHER)
    assert shown(capsys, noun, "Main", data) == (203, [named(url, "Main")])
    # the last place of a path is asked for by its name, which may hold a /
    assert shown(capsys, noun, "Main/Spares", data) == (
        204, [named(url, "Spares"), named(url, "Main/Spares")])
    assert shown(capsys, noun, "name:Other/Spares", data) == (
        205, [named(url, "Spares"), named(url, "Other/Spares")])
    assert shown(capsys, noun, "pk:205", data) == (205, [f"{url}205/"])
    assert shown(capsys, noun, "204", data) == (204, [named(url, "204"), f"{url}204/"])


@pytest.mark.parametrize("noun, url", PLACES)
def test_a_place_is_not_found_by_part_of_its_name_or_by_its_description(noun, url):
    described = {"pk": 209, "name": "Rack", "pathstring": "Main/Rack", "description": "Attic"}
    data = places(url, MAIN, SPARES, described)
    for ref in ("Spare", "spares", "Attic", "Main/", "Main Spares"):
        assert refusal(noun, "show", ref, data=data) == (
            f"{noun} {ref!r} not found (tried as name or path)")


@pytest.mark.parametrize("noun, url", PLACES)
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
            "is Main/Spares. Use pk:<n> or name:<name or path>"),
])
def test_a_place_that_names_none_or_several_is_refused(noun, url, ref, message):
    data = places(url, MAIN, SPARES, OTHER, NUMBER)
    assert refusal(noun, "show", ref, data=data) == message.format(noun)


@pytest.mark.parametrize("noun, url", PLACES)
def test_a_path_that_two_places_have_is_refused(noun, url):
    """A place called B/C under A has the path of C under B under A."""
    data = places(url, {"pk": 211, "name": "C", "pathstring": "A/B/C"},
                  {"pk": 212, "name": "B/C", "pathstring": "A/B/C"},
                  {"pk": 213, "name": "C", "pathstring": "A/C"})
    c = Reads(**data)
    assert refused(c, noun, "show", "A/B/C") == (
        f"{noun} 'A/B/C' is ambiguous (2 matches): pk 211: A/B/C; pk 212: A/B/C. Use pk:<n>")
    assert c.reads == [named(url, "C"), named(url, "B/C"), named(url, "A/B/C")]


@pytest.mark.parametrize("noun, url", PLACES)
def test_a_path_that_ends_in_a_slash_does_not_ask_for_every_place(noun, url):
    """An empty name is no filter to the server, which answers with all."""
    c = Reads(**places(url, MAIN))
    assert refused(c, noun, "show", "Main/") == (
        f"{noun} 'Main/' not found (tried as name or path)")
    assert c.reads == [named(url, "Main/")]


@pytest.mark.parametrize("noun, url", PLACES)
def test_the_answer_for_a_place_is_compared_again(noun, url):
    """A server that did not know the filter would answer with every place."""
    assert refusal(noun, "show", "Attic", data={url: [MAIN, SPARES]}) == (
        f"{noun} 'Attic' not found (tried as name or path)")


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
    ("acme", 511, [("company/", LIST_ALL, {"search": "acme"})]),
    # the whole name wins over a longer one that holds it
    ("Contoso", 512, [("company/", LIST_ALL, {"search": "Contoso"})]),
    # the search also finds Acme, whose description names Globex
    ("Glob", 514, [("company/", LIST_ALL, {"search": "Glob"})]),
    ("name:Glob", 514, [("company/", LIST_ALL, {"search": "Glob"})]),
    ("contoso p", 513, [("company/", LIST_ALL, {"search": "contoso p"})]),
    # any part of the name will do, not only its start
    ("Parts", 513, [("company/", LIST_ALL, {"search": "Parts"})]),
    ("name:tech", 515, [("company/", LIST_ALL, {"search": "tech"})]),
    # a number is never a partial name: "Initech 5130" does not make it 513
    ("513", 513, [("company/", LIST_ALL, {"search": "513"}), "company/513/"]),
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


def company_to_write(ref):
    data = companies(ACME, CONTOSO, CONTOSO_PARTS, GLOBEX, INITECH)
    return resolve.company(FakeClient(**data), ref, whole=True)["pk"]


@pytest.mark.parametrize("ref, pk", [
    ("contoso", 512), ("name:Contoso Parts", 513), ("pk:514", 514), ("514", 514)])
def test_a_write_finds_a_company_by_its_whole_name(ref, pk):
    assert company_to_write(ref) == pk


@pytest.mark.parametrize("ref, message", [
    ("Glob", "company 'Glob' is not the whole name of a company; it is part of: pk 514: "
             "Globex. Give the whole name or pk:<n>"),
    ("name:Cont", "company 'Cont' is not the whole name of a company; it is part of: pk 512: "
                  "Contoso; pk 513: Contoso Parts. Give the whole name or pk:<n>"),
    ("Nobody", "company 'Nobody' not found (tried as name)"),
    ("fasteners", "company 'fasteners' not found (tried as name)"),
    ("name:Nobody", "company 'name:Nobody' not found"),
    # a number is never taken for part of a name
    ("5130", "company '5130' not found (tried as name or pk)"),
])
def test_a_write_does_not_take_part_of_a_company_name(ref, message):
    with pytest.raises(CliError) as e:
        company_to_write(ref)
    assert str(e.value) == message


def test_a_refused_part_of_a_name_lists_ten_companies():
    crowd = [{**CONTOSO, "pk": 600 + n, "name": f"Smith {n}"} for n in range(12)]
    with pytest.raises(CliError) as e:
        resolve.company(FakeClient(**companies(*crowd)), "Smith", whole=True)
    assert str(e.value) == (
        "company 'Smith' is not the whole name of a company; it is part of: "
        + "; ".join(f"pk {600 + n}: Smith {n}" for n in range(10))
        + "; and 2 more. Give the whole name or pk:<n>")


@pytest.mark.parametrize("noun, what", [
    ("part", "part"), ("location", "location"), ("category", "category"),
    ("company", "company"), ("stock", "stock item"), ("po", "purchase order"),
    ("so", "sales order"), ("ro", "return order"), ("to", "transfer order"),
    ("build", "build order")])
@pytest.mark.parametrize("ref, message", [
    ("", "{} reference '' is empty"),
    ("  ", "{} reference '' is empty"),
    ("name:", "{} reference 'name:' is empty"),
    ("pk: ", "{} reference 'pk:' is empty"),
])
def test_an_empty_reference_is_refused_before_anything_is_read(noun, what, ref, message):
    c = Reads()
    assert refused(c, noun, "show", ref) == message.format(what)
    assert c.reads == []


def test_an_empty_reference_among_several_says_which_it_is():
    """The first reference is found; the refusal names the one left empty."""
    c = Reads(**SUPPLIED, **TESTED)
    assert refused(c, "stock", "set-supplier-part", "pk:601", "--supplier-part", "sku:") == (
        "supplier part reference 'sku:' is empty")
    assert refused(c, "part", "template-set", "pk:401", "key: ", "--description", "x") == (
        "test template reference 'key:' is empty")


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
BY_SKU = ("company/part/", LIST_ALL)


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
              "513)), and pk 541 is SKU W-1 (supplier 512). Use pk:<n> or sku:<SKU>"),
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

PATTERN = {"po": "settings/global/PURCHASEORDER_REFERENCE_PATTERN/",
           "so": "settings/global/SALESORDER_REFERENCE_PATTERN/",
           "ro": "settings/global/RETURNORDER_REFERENCE_PATTERN/",
           "to": "settings/global/TRANSFERORDER_REFERENCE_PATTERN/",
           "build": "settings/global/BUILDORDER_REFERENCE_PATTERN/"}

NEVER_A_PK = "A number is never read as the pk of a {}: for a pk, use pk:<n>"
NOT_FILLED = ("this tool does not fill in the server's pattern for a {}, {!r}, from a number: "
              "it fills in only fixed text around one number in digits, zero-padded to a "
              "width of 99 at most ({{ref}}, {{ref:04d}})")
CANNOT_FILL = ("; " + NOT_FILLED + ". A number is never read as a pk: give the whole "
               "reference, or pk:<n>")


def orders(url, prefix, *numbered):
    """The server matches a reference whole but in either case."""
    records = [{"pk": pk, "reference": prefix + number, "status": 10}
               for pk, number in numbered]

    def answer(reference):
        return [r for r in records if r["reference"].lower() == reference.lower()]
    return {url: answer, **{f"{url}{r['pk']}/": r for r in records}}


def with_pattern(noun, pattern, records):
    """Those orders on a server set to write a reference to this pattern,
    where the fake would answer InvenTree's default. None is a server that
    has no such setting."""
    key = PATTERN[noun].split("/")[2]
    return {**records,
            PATTERN[noun]: None if pattern is None else {"key": key, "value": pattern}}


def spelt(url, *references):
    """The lookups of those references, in the order they are asked for."""
    return [(url, LIST_ALL, {"reference": reference}) for reference in references]


def held(noun, ref, data):
    """The order `hold` found, and the reads that found it."""
    hold, payload, reads = written(noun, "hold", ref, data=data)
    return hold, reads


def turned_down(noun, ref, data):
    """The refusal of a reference, and what was read before it."""
    c = Reads(**data)
    return refused(c, noun, "hold", ref), c.reads


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_the_fake_answers_the_pattern_as_a_server_does(noun, url, what, prefix):
    key = PATTERN[noun].split("/")[2]
    assert FakeClient().get_or_none(PATTERN[noun]) == {
        "key": key, "value": prefix + "{ref:04d}"}
    own = {"key": key, "value": "N{ref}"}
    assert FakeClient(**{PATTERN[noun]: own}).get_or_none(PATTERN[noun]) == own
    assert FakeClient(**{PATTERN[noun]: None}).get_or_none(PATTERN[noun]) is None


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_a_number_is_an_order_number_in_three_spellings(noun, url, what, prefix):
    """As typed, after the usual prefix, and as the server's pattern writes
    it: InvenTree numbers orders PO-{ref:04d} unless told otherwise."""
    asked = [PATTERN[noun], *spelt(url, "12", f"{prefix}12", f"{prefix}0012")]
    for ref in ("12", "ref:12"):
        assert held(noun, ref, orders(url, "", (70, "12"))) == (f"{url}70/hold/", asked)
        assert held(noun, ref, orders(url, prefix, (75, "12"))) == (f"{url}75/hold/", asked)
        assert held(noun, ref, orders(url, prefix, (71, "0012"))) == (
            f"{url}71/hold/", asked)


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_each_distinct_spelling_is_asked_for_once(noun, url, what, prefix):
    data = orders(url, prefix, (71, "0012"), (76, "12345"))
    asked = PATTERN[noun]
    # typed with its zeros, the prefix and the pattern give one reference
    assert held(noun, "0012", data) == (
        f"{url}71/hold/", [asked, *spelt(url, "0012", f"{prefix}0012")])
    assert held(noun, "012", data) == (
        f"{url}71/hold/", [asked, *spelt(url, "012", f"{prefix}012", f"{prefix}0012")])
    assert held(noun, "12345", data) == (
        f"{url}76/hold/", [asked, *spelt(url, "12345", f"{prefix}12345")])
    # a pattern that differs from the usual prefix only in case adds nothing
    lower = prefix.lower()
    data = with_pattern(noun, lower + "{ref}", orders(url, lower, (75, "12")))
    assert held(noun, "12", data) == (
        f"{url}75/hold/", [asked, *spelt(url, "12", f"{prefix}12")])


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_a_reference_written_out_is_taken_whole(noun, url, what, prefix):
    """The setting is not read, and nothing is padded."""
    data = orders(url, prefix, (71, "0012"), (75, "12"))
    assert held(noun, f"{prefix}0012", data) == (
        f"{url}71/hold/", spelt(url, f"{prefix}0012"))
    assert held(noun, f"{prefix}12", data) == (f"{url}75/hold/", spelt(url, f"{prefix}12"))
    assert held(noun, f"ref:{prefix}0012", data) == (
        f"{url}71/hold/", spelt(url, f"{prefix}0012"))
    assert turned_down(noun, f"{prefix}0099", data) == (
        f"{what} '{prefix}0099' not found (tried as reference '{prefix}0099')",
        spelt(url, f"{prefix}0099"))
    assert turned_down(noun, f"ref:{prefix}99", data) == (
        f"{what} 'ref:{prefix}99' not found (tried as reference '{prefix}99')",
        spelt(url, f"{prefix}99"))


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_only_pk_gives_an_order_by_its_pk(noun, url, what, prefix):
    data = orders(url, prefix, (12, "0003"), (71, "0012"))
    assert held(noun, "pk:12", data) == (f"{url}12/hold/", [f"{url}12/"])
    assert held(noun, "pk:71", data) == (f"{url}71/hold/", [f"{url}71/"])
    # 12 is order number 12, whichever order has pk 12
    assert held(noun, "12", data) == (
        f"{url}71/hold/",
        [PATTERN[noun], *spelt(url, "12", f"{prefix}12", f"{prefix}0012")])
    assert turned_down(noun, "pk:99", data) == (f"{what} pk 99 not found", [f"{url}99/"])
    assert turned_down(noun, f"pk:{prefix}12", data) == (
        f"{what} pk must be numeric, got '{prefix}12'", [])


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_a_number_that_names_no_order_is_not_tried_as_a_pk(noun, url, what, prefix):
    """An order has pk 12, and nothing is read there."""
    data = orders(url, prefix, (12, "0003"))
    for ref in ("12", "ref:12"):
        assert turned_down(noun, ref, data) == (
            f"{what} {ref!r} not found (tried as reference '12', '{prefix}12' and "
            f"'{prefix}0012'). " + NEVER_A_PK.format(what),
            [PATTERN[noun], *spelt(url, "12", f"{prefix}12", f"{prefix}0012")])


def test_what_an_order_that_is_not_found_is_told():
    """The three refusals whole, for a purchase order."""
    data = orders("order/po/", "PO-", (12, "0003"))
    assert refusal("po", "hold", "PO-0099", data=data) == (
        "purchase order 'PO-0099' not found (tried as reference 'PO-0099')")
    assert refusal("po", "hold", "12", data=data) == (
        "purchase order '12' not found (tried as reference '12', 'PO-12' and 'PO-0012'). "
        "A number is never read as the pk of a purchase order: for a pk, use pk:<n>")
    dated = with_pattern("po", "PO-{date:%Y}-{ref:04d}", data)
    assert refusal("po", "hold", "12", data=dated) == (
        "purchase order '12' not found (tried as reference '12' and 'PO-12'); this tool "
        "does not fill in the server's pattern for a purchase order, "
        "'PO-{date:%Y}-{ref:04d}', from a number: it fills in only fixed text around one "
        "number in digits, zero-padded to a width of 99 at most ({ref}, {ref:04d}). A "
        "number is never read as a pk: give the whole reference, or pk:<n>")


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_a_number_that_names_two_orders_is_refused(noun, url, what, prefix):
    asked = [PATTERN[noun], *spelt(url, "12", f"{prefix}12", f"{prefix}0012")]
    two = orders(url, prefix, (71, "0012"), (75, "12"))
    for ref in ("12", "ref:12"):
        assert turned_down(noun, ref, two) == (
            f"{what} {ref!r} is ambiguous (2 matches): pk 75: {prefix}12; pk 71: "
            f"{prefix}0012. Use pk:<n>", asked)
    three = orders(url, "", (70, "12"), (71, f"{prefix}0012"), (75, f"{prefix}12"))
    assert turned_down(noun, "12", three) == (
        f"{what} '12' is ambiguous (3 matches): pk 70: 12; pk 75: {prefix}12; pk 71: "
        f"{prefix}0012. Use pk:<n>", asked)


@pytest.mark.parametrize("pattern", [None, "", "  "])
@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_with_no_pattern_a_number_is_tried_as_typed_and_after_the_prefix(
        noun, url, what, prefix, pattern):
    """A server that has no such setting, and one whose setting is empty."""
    asked = [PATTERN[noun], *spelt(url, "12", f"{prefix}12")]

    def on(*records):
        return with_pattern(noun, pattern, orders(url, "", *records))

    assert held(noun, "12", on((70, "12"))) == (f"{url}70/hold/", asked)
    assert held(noun, "12", on((71, f"{prefix}0012"), (75, f"{prefix}12"))) == (
        f"{url}75/hold/", asked)
    # 12 is not 0012, and not the order whose pk is 12
    for ref in ("12", "ref:12"):
        assert turned_down(noun, ref, on((12, f"{prefix}0003"), (71, f"{prefix}0012"))) == (
            f"{what} {ref!r} not found (tried as reference '12' and '{prefix}12'). "
            + NEVER_A_PK.format(what), asked)
    assert turned_down(noun, "12", on((70, "12"), (75, f"{prefix}12"))) == (
        f"{what} '12' is ambiguous (2 matches): pk 70: 12; pk 75: {prefix}12. Use pk:<n>",
        asked)


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_a_pattern_that_cannot_be_read_stops_the_command(noun, url, what, prefix):
    """Only a missing setting is no pattern. The refusal names the
    reference and the two ways to give it that need no pattern."""
    message = f"GET {PATTERN[noun]}: HTTP 500: Server Error"

    def fails():
        raise ApiError(message)

    data = {**orders(url, prefix, (12, "0012")), PATTERN[noun]: fails}
    for ref in ("12", "ref:12"):
        c = Reads(**data)
        with pytest.raises(ApiError) as stopped:
            run(c, noun, "hold", ref)
        assert str(stopped.value) == (
            f"{what} {ref!r}: cannot read the server's pattern for a {what} ({message}). "
            "Give the whole reference, or pk:<n>: neither needs the pattern")
        assert c.reads == [PATTERN[noun]]
    assert held(noun, f"{prefix}0012", data) == (
        f"{url}12/hold/", spelt(url, f"{prefix}0012"))
    assert held(noun, "pk:12", data) == (f"{url}12/hold/", [f"{url}12/"])


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_the_pattern_is_read_once_however_many_references_a_command_takes(
        noun, url, what, prefix):
    c = Reads(**orders(url, prefix, (71, "0012"), (72, "0013")))
    find = getattr(resolve, noun)
    assert [find(c, ref)["pk"] for ref in ("12", "13", "ref:12")] == [71, 72, 71]
    assert c.reads == [PATTERN[noun],
                       *spelt(url, "12", f"{prefix}12", f"{prefix}0012"),
                       *spelt(url, "13", f"{prefix}13", f"{prefix}0013"),
                       *spelt(url, "12", f"{prefix}12", f"{prefix}0012")]
    # each client reads its own server's
    other = Reads(**with_pattern(noun, "N{ref}", orders(url, "N", (75, "12"))))
    assert find(other, "12")["pk"] == 75
    assert other.reads == [PATTERN[noun], *spelt(url, "12", f"{prefix}12", "N12")]


def test_a_pattern_that_could_not_be_read_is_asked_for_again():
    answers = iter([ApiError("GET settings: HTTP 502: Bad Gateway"),
                    {"key": "PURCHASEORDER_REFERENCE_PATTERN", "value": "PO-{ref:04d}"}])

    def setting():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    c = Reads(**{**orders("order/po/", "PO-", (71, "0012")), PATTERN["po"]: setting})
    with pytest.raises(ApiError):
        resolve.po(c, "12")
    assert resolve.po(c, "12")["pk"] == 71
    assert c.reads[:2] == [PATTERN["po"], PATTERN["po"]]


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_an_order_number_under_a_pattern_of_the_sites_own(noun, url, what, prefix):
    data = with_pattern(noun, "N{ref:05d}/A", orders(url, "", (71, "N00012/A")))
    for ref in ("12", "ref:12"):
        assert held(noun, ref, data) == (
            f"{url}71/hold/", [PATTERN[noun], *spelt(url, "12", f"{prefix}12", "N00012/A")])
    assert turned_down(noun, "13", data) == (
        f"{what} '13' not found (tried as reference '13', '{prefix}13' and 'N00013/A'). "
        + NEVER_A_PK.format(what),
        [PATTERN[noun], *spelt(url, "13", f"{prefix}13", "N00013/A")])
    # one that pads nothing writes the number as it is typed: asked for once
    data = with_pattern(noun, prefix + "{ref}", orders(url, prefix, (75, "12")))
    assert held(noun, "12", data) == (
        f"{url}75/hold/", [PATTERN[noun], *spelt(url, "12", f"{prefix}12")])


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_a_number_under_a_pattern_it_cannot_fill(noun, url, what, prefix):
    """The year an order was raised is part of its reference here, so 12
    alone does not say which reference is meant. It is still looked for."""
    pattern = "{date:%Y}{ref:04d}"
    data = with_pattern(noun, pattern, orders(url, "", (12, "20260003"), (78, "20260012"),
                                              (75, f"{prefix}7")))

    def asked(number):
        return [PATTERN[noun], *spelt(url, number, prefix + number)]

    # the whole reference is a number
    for ref in ("20260012", "ref:20260012"):
        assert held(noun, ref, data) == (f"{url}78/hold/", asked("20260012"))
    # an order from before the pattern was set
    assert held(noun, "7", data) == (f"{url}75/hold/", asked("7"))
    for ref, number in [("20260099", "20260099"), ("12", "12"), ("ref:12", "12")]:
        assert turned_down(noun, ref, data) == (
            f"{what} {ref!r} not found (tried as reference {number!r} and "
            f"'{prefix}{number}')" + CANNOT_FILL.format(what, pattern), asked(number))
    assert held(noun, "pk:12", data) == (f"{url}12/hold/", [f"{url}12/"])
    # the server trims the setting, and the refusal quotes it trimmed
    spaced = with_pattern(noun, f"  {pattern} ", data)
    assert held(noun, "20260012", spaced) == (f"{url}78/hold/", asked("20260012"))
    assert turned_down(noun, "12", spaced) == (
        f"{what} '12' not found (tried as reference '12' and '{prefix}12')"
        + CANNOT_FILL.format(what, pattern), asked("12"))


@pytest.mark.parametrize("pattern", [
    "PO-{date:%Y}-{ref:04d}", "PO-??-{ref:04d}", "PO-{ref:04d}-#", "PO-{?:AA}-{ref}",
    "PO-{ref:x}", "PO-{ref:4d}", "PO-{ref:0100d}", "PO-{ref",
])
def test_no_pattern_refuses_a_number_before_it_is_looked_for(pattern):
    data = with_pattern("po", pattern, orders("order/po/", "PO-", (75, "12")))
    assert held("po", "12", data) == (
        "order/po/75/hold/", [PATTERN["po"], *spelt("order/po/", "12", "PO-12")])
    assert turned_down("po", "13", data) == (
        "purchase order '13' not found (tried as reference '13' and 'PO-13')"
        + CANNOT_FILL.format("purchase order", pattern),
        [PATTERN["po"], *spelt("order/po/", "13", "PO-13")])


@pytest.mark.parametrize("pattern, reference", [
    ("PO-{ref:04d}", "PO-0012"),
    ("PO-{ref}", "PO-12"),
    ("PO-{ref:d}", "PO-12"),
    ("PO-{ref:06d}", "PO-000012"),
    ("PO-{ref:03}/A", "PO-012/A"),
    ("po-{ref:04d}", "po-0012"),
    ("{ref:04d}", "0012"),
    ("{{PO}}-{ref:04d}", "{PO}-0012"),
    ("  PO-{ref:04d} ", "PO-0012"),  # the server trims it
    ("PO-{ref:01d}", "PO-12"),
    # a width of up to two digits after the zero
    ("PO-{ref:0}", "PO-12"),
    ("PO-{ref:0d}", "PO-12"),
    ("PO-{ref:010d}", "PO-0000000012"),
    ("PO-{ref:099d}", "PO-" + "0" * 97 + "12"),
    # no pattern: empty, or a server that has no such setting
    ("", None), ("  ", None), (None, None),
])
def test_the_reference_a_pattern_gives_a_number(pattern, reference):
    assert validate.numbered_reference(pattern, 12, "purchase order", "12") == reference


@pytest.mark.parametrize("pattern", [
    "PO-{date:%Y}-{ref:04d}",  # the year it was raised
    "PO-{date}-{ref}",
    "PO-??-{ref:04d}",         # any two characters
    "PO-{ref:04d}-#",          # any digit
    "PO-{?:AA}-{ref}",         # text for the user to replace
    "PO-{ref:x}",              # the number in hexadecimal
    "PO-{ref:4d}",             # padded with spaces
    "PO-{ref:0>4}",
    "PO-{ref:,d}",
    "PO-{ref:+d}",
    "PO-{ref:0100d}",          # wider than two digits say
    "PO-{ref:0999999999d}",
    "PO-{ref!r}",
    "PO-{ref.real}",
    "PO-{ref:{date}}",
    "PO-{ref}-{ref}",
    "PO-{}",
    "PO-0012",
    "PO-{ref",                 # not a format string
])
def test_a_pattern_that_holds_more_than_a_number_is_refused(pattern):
    with pytest.raises(CliError) as refused_:
        validate.numbered_reference(pattern, 12, "purchase order", "ref:12")
    assert str(refused_.value) == (
        "purchase order 'ref:12': " + NOT_FILLED.format("purchase order", pattern)
        + ". Give the whole reference, or pk:<n>")


def test_what_a_pattern_that_is_not_filled_in_is_told():
    """The refusal whole. It says what the tool does: the server itself
    can fill a pattern that pads with spaces or past 99 digits."""
    with pytest.raises(CliError) as refused_:
        validate.numbered_reference("PO-{ref:0100d}", 12, "purchase order", "12")
    assert str(refused_.value) == (
        "purchase order '12': this tool does not fill in the server's pattern for a "
        "purchase order, 'PO-{ref:0100d}', from a number: it fills in only fixed text "
        "around one number in digits, zero-padded to a width of 99 at most ({ref}, "
        "{ref:04d}). Give the whole reference, or pk:<n>")


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_an_order_reference_is_matched_in_either_case(noun, url, what, prefix):
    lower = prefix.lower()
    data = with_pattern(noun, lower + "{ref:04d}", orders(url, lower, (71, "0012")))
    # the server is asked as typed, and answers in either case
    for typed in (f"{prefix}0012", f"{lower}0012", f"ref:{prefix}0012"):
        assert held(noun, typed, data) == (
            f"{url}71/hold/", spelt(url, typed.removeprefix("ref:")))
    assert held(noun, "12", data) == (
        f"{url}71/hold/",
        [PATTERN[noun], *spelt(url, "12", f"{prefix}12", f"{lower}0012")])


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_two_references_that_differ_only_in_case_are_two_matches(noun, url, what, prefix):
    lower = prefix.lower()
    data = orders(url, "", (71, f"{prefix}12A"), (72, f"{prefix}12a"))
    for typed in (f"{prefix}12a", f"{prefix}12A", f"ref:{lower}12a"):
        assert turned_down(noun, typed, data) == (
            f"{what} {typed!r} is ambiguous (2 matches): pk 71: {prefix}12A; pk 72: "
            f"{prefix}12a. Use pk:<n>", spelt(url, typed.removeprefix("ref:")))
    # the number after the prefix and as the pattern writes it are then one reference
    data = with_pattern(noun, lower + "{ref}", orders(url, "", (75, f"{prefix}12"),
                                                      (76, f"{lower}12")))
    assert turned_down(noun, "12", data) == (
        f"{what} '12' is ambiguous (2 matches): pk 75: {prefix}12; pk 76: {lower}12. "
        "Use pk:<n>", [PATTERN[noun], *spelt(url, "12", f"{prefix}12")])


@pytest.mark.parametrize("noun, url, what, prefix", ORDERS)
def test_the_servers_answer_is_compared_with_what_was_asked(noun, url, what, prefix):
    """A server that did not know the filter would answer with every order,
    as this one does."""
    every = [{"pk": 71, "reference": f"{prefix}0012", "status": 10},
             {"pk": 72, "reference": f"{prefix}0013", "status": 10},
             # the reference asked for is the start of this one, and no more
             {"pk": 73, "reference": f"{prefix}00123", "status": 10},
             {"pk": 74, "reference": f"X{prefix}0012", "status": 10}]
    for typed in (f"{prefix}0012", f"ref:{prefix}0012"):
        assert held(noun, typed, {url: every}) == (
            f"{url}71/hold/", spelt(url, f"{prefix}0012"))
    assert held(noun, "13", {url: every}) == (
        f"{url}72/hold/", [PATTERN[noun], *spelt(url, "13", f"{prefix}13", f"{prefix}0013")])
    # the one order there is does not stand for the one asked for
    for typed in (f"{prefix}0099", f"ref:{prefix}0099"):
        assert turned_down(noun, typed, {url: every[:1]}) == (
            f"{what} {typed!r} not found (tried as reference '{prefix}0099')",
            spelt(url, f"{prefix}0099"))
    assert turned_down(noun, "99", {url: every[:1]}) == (
        f"{what} '99' not found (tried as reference '99', '{prefix}99' and "
        f"'{prefix}0099'). " + NEVER_A_PK.format(what),
        [PATTERN[noun], *spelt(url, "99", f"{prefix}99", f"{prefix}0099")])


# -- test templates ------------------------------------------------------

# The server makes the key from the name: lower case, no spaces, and an
# underscore before one that starts with a digit (1.7.7 source, 2026-12-25).
TEMPLATES = [
    {"pk": 471, "key": "firmware", "test_name": "Firmware", "description": ""},
    {"pk": 472, "key": "finalcheck", "test_name": "Final check", "description": ""},
    {"pk": 473, "key": "_472", "test_name": "472", "description": ""},
]
TESTED = {"part/401/": WIDGET, "part/test-template/": TEMPLATES}
OF_THE_PART = ["part/401/", ("part/test-template/", LIST_ALL, {"part": 401})]


def template_set(ref, data):
    return written("part", "template-set", "pk:401", ref, "--description", "Checked",
                   data=data)


def template_refused(ref, data):
    return refusal("part", "template-set", "pk:401", ref, "--description", "Checked",
                   data=data)


@pytest.mark.parametrize("ref, pk", [
    ("pk:472", 472), ("firmware", 471), ("key:finalcheck", 472), ("Final check", 472),
    ("name:Firmware", 471), ("final", 472), ("471", 471),
    # name: is the whole name, or failing that the start of one in either case
    ("name:Final check", 472), ("name:firmware", 471), ("name:final c", 472),
    # the name of 473 is a number, and 472 is the pk of another
    ("key:_472", 473), ("name:472", 473), ("_472", 473),
])
def test_a_template_is_found_within_the_part_by_key_name_or_pk(ref, pk):
    assert template_set(ref, TESTED) == (
        f"part/test-template/{pk}/", {"description": "Checked"}, OF_THE_PART)


@pytest.mark.parametrize("ref, message", [
    ("Voltage", "test template 'Voltage' not found (tried as key or name)"),
    ("479", "test template '479' not found (tried as key or name or pk)"),
    ("key:voltage", "test template 'key:voltage' not found"),
    ("name:Voltage", "test template 'name:Voltage' not found"),
    ("pk:479", "test template 'pk:479' not found"),
    # key: is the key alone: not a name, nor the start of one
    ("key:Firmware", "test template 'key:Firmware' not found"),
    ("key:Final check", "test template 'key:Final check' not found"),
    ("key:final", "test template 'key:final' not found"),
    # name: is the name alone, not a key
    ("name:finalcheck", "test template 'name:finalcheck' not found"),
    # neither is ever a pk: 471 is one, and the key of 473 is _472
    ("key:471", "test template 'key:471' not found"),
    ("name:471", "test template 'name:471' not found"),
    ("key:472", "test template 'key:472' not found"),
    # a name is found by its start, not by any part of it
    ("name:check", "test template 'name:check' not found"),
    ("check", "test template 'check' not found (tried as key or name)"),
    ("F", "test template 'F' is ambiguous (2 matches): pk 471: firmware Firmware; "
          "pk 472: finalcheck Final check. Use pk:<n>"),
    ("name:f", "test template 'name:f' is ambiguous (2 matches): pk 471: firmware "
               "Firmware; pk 472: finalcheck Final check. Use pk:<n>"),
    ("472", "test template '472' is ambiguous: key or name matches pk 473 (_472 472), and "
            "pk 472 is finalcheck Final check. Use pk:<n>, key:<key> or name:<name>"),
])
def test_a_template_that_names_none_or_several_is_refused(ref, message):
    assert template_refused(ref, TESTED) == message


@pytest.mark.parametrize("ref, shown_", [("pk:finalcheck", "finalcheck"), ("pk:47x", "47x"),
                                         ("pk:4:7", "4:7")])
def test_a_template_pk_that_is_no_number_is_refused_before_the_templates_are_read(
        ref, shown_):
    c = Reads(**TESTED)
    assert refused(c, "part", "template-set", "pk:401", ref, "--description", "x") == (
        f"test template pk must be numeric, got {shown_!r}")
    assert c.reads == ["part/401/"]


def test_a_whole_test_name_wins_over_the_start_of_a_longer_one():
    data = {**TESTED, "part/test-template/": [
        {"pk": 481, "key": "final", "test_name": "Final", "description": ""},
        {"pk": 482, "key": "finalcheck", "test_name": "Final check", "description": ""}]}
    for ref in ("name:Final", "key:final", "Final", "final"):
        assert template_set(ref, data) == (
            "part/test-template/481/", {"description": "Checked"}, OF_THE_PART)
    # in the other case it is the start of both names
    assert template_refused("name:final", data) == (
        "test template 'name:final' is ambiguous (2 matches): pk 481: final Final; "
        "pk 482: finalcheck Final check. Use pk:<n>")


def test_a_key_that_two_templates_have_is_refused():
    """The server keeps a key to one template of a part; were it not to,
    neither is chosen."""
    data = {**TESTED, "part/test-template/": [
        {"pk": 484, "key": "firmware", "test_name": "Firmware", "description": ""},
        {"pk": 485, "key": "firmware", "test_name": "Firm ware", "description": ""}]}
    assert template_refused("key:firmware", data) == (
        "test template 'key:firmware' is ambiguous (2 matches): pk 484: firmware "
        "Firmware; pk 485: firmware Firm ware. Use pk:<n>")
    assert template_set("name:Firm ware", data) == (
        "part/test-template/485/", {"description": "Checked"}, OF_THE_PART)


# -- prefixes ------------------------------------------------------------

# Each kind with the prefixes it takes, a command that reads one ({} is the
# reference), a pk the records hold, the records, and what the command
# reads before it comes to the reference.
KINDS = [
    ("part", "pk:, ipn: or name:", "part show {}", 402, parts(WIDGET, BRACKET), []),
    ("stock item", "pk: or serial:", "stock show {}", 601, {"stock/601/": ITEM}, []),
    ("location", "pk: or name:", "location show {}", 204,
     places("stock/location/", MAIN, SPARES), []),
    ("category", "pk: or name:", "category show {}", 204,
     places("part/category/", MAIN, SPARES), []),
    ("company", "pk: or name:", "company show {}", 513, companies(ACME, CONTOSO_PARTS), []),
    ("supplier part", "pk: or sku:", "stock set-supplier-part pk:601 --supplier-part {}",
     544, SUPPLIED, ["stock/601/"]),
    ("test template", "pk:, key: or name:",
     "part template-set pk:401 {} --description Checked", 471, TESTED, ["part/401/"]),
    *[(what, "pk: or ref:", noun + " show {}", 12, orders(url, prefix, (12, "0003")), [])
      for noun, url, what, prefix in ORDERS],
]


def does_not_apply():
    """Every prefix on every kind that does not take it. batch: on a stock
    item has a refusal of its own."""
    return [pytest.param(prefix, *kind, id=f"{kind[0]}-{prefix}")
            for kind in KINDS
            for prefix in ("serial", "ipn", "name", "ref", "key", "batch", "sku")
            if f"{prefix}:" not in kind[1] and (kind[0], prefix) != ("stock item", "batch")]


@pytest.mark.parametrize("prefix, what, takes, command, pk, data, read_first",
                         does_not_apply())
def test_a_prefix_its_kind_does_not_take_is_refused_before_it_is_read(
        prefix, what, takes, command, pk, data, read_first):
    c = Reads(**data)
    assert refused(c, *command.format(f"{prefix}:{pk}").split()) == (
        f"{what} '{prefix}:{pk}': the prefix {prefix}: does not apply to a {what}. "
        f"Use {takes}, or no prefix")
    assert c.reads == read_first


def test_a_batch_is_not_one_stock_item():
    c = Reads(**{"stock/601/": ITEM})
    assert refused(c, "stock", "show", "batch:601") == (
        "batch resolves to many items; use `stock list --batch`")
    assert c.reads == []


# -- what counts as a prefix, and as a number ----------------------------

BAY = {"pk": 207, "name": "bay:1", "pathstring": "Main/bay:1"}
REF = {"pk": 208, "name": "ref:A1", "pathstring": "Main/ref:A1"}


def test_a_colon_makes_a_prefix_only_after_a_word_the_tool_knows(capsys):
    data = places("stock/location/", MAIN, SPARES, BAY, REF)
    assert shown(capsys, "location", "bay:1", data) == (
        207, [named("stock/location/", "bay:1")])
    assert shown(capsys, "location", "name:ref:A1", data) == (
        208, [named("stock/location/", "ref:A1")])
    # a name that starts with a prefix is read as one, and needs name:
    for ref in ("ref:A1", " ref:204 "):
        c = Reads(**data)
        assert refused(c, "location", "show", ref) == (
            f"location {ref.strip()!r}: the prefix ref: does not apply to a location. "
            "Use pk: or name:, or no prefix")
        assert c.reads == []
    # a prefix is in lower case
    c = Reads(**data)
    assert refused(c, "location", "show", "REF:204") == (
        "location 'REF:204' not found (tried as name or path)")
    assert c.reads == [named("stock/location/", "REF:204")]


@pytest.mark.parametrize("command, message, reads", [
    ("part show pk:²", "part pk must be numeric, got '²'", []),
    ("part show ²", "part '²' not found (tried as IPN or name)",
     [(*BY_IPN, {"IPN": "²"}), (*BY_NAME, {"search": "²"})]),
    ("location show ²", "location '²' not found (tried as name or path)",
     [named("stock/location/", "²")]),
    ("po show pk:²", "purchase order pk must be numeric, got '²'", []),
    ("po show ²", "purchase order '²' not found (tried as reference '²')",
     [("order/po/", LIST_ALL, {"reference": "²"})]),
    ("part template-set pk:401 pk:² --description Checked",
     "test template pk must be numeric, got '²'", ["part/401/"]),
    ("part template-set pk:401 ² --description Checked",
     "test template '²' not found (tried as key or name)", OF_THE_PART),
])
def test_a_superscript_digit_is_not_a_number(command, message, reads):
    """str.isdigit() takes one and int() does not: it is refused as any
    other text is, and nothing is read at a pk."""
    c = Reads(**{**parts(WIDGET), **places("stock/location/", MAIN), **TESTED})
    assert refused(c, *command.split()) == message
    assert c.reads == reads


# The value typed in the digits of another script, which int() reads as 402.
ARABIC_402 = "\u0664\u0660\u0662"


@pytest.mark.parametrize("command, message, reads", [
    ("part show 0402", "part '0402' not found (tried as IPN or name)",
     [(*BY_IPN, {"IPN": "0402"}), (*BY_NAME, {"search": "0402"})]),
    (f"part show {ARABIC_402}", f"part '{ARABIC_402}' not found (tried as IPN or name)",
     [(*BY_IPN, {"IPN": ARABIC_402}), (*BY_NAME, {"search": ARABIC_402})]),
    ("location show 0204", "location '0204' not found (tried as name or path)",
     [named("stock/location/", "0204")]),
    ("category show 00204", "category '00204' not found (tried as name or path)",
     [named("part/category/", "00204")]),
    ("company show 0513", "company '0513' not found (tried as name)",
     [("company/", LIST_ALL, {"search": "0513"})]),
    ("stock show 000601", "stock item '000601' not found (tried as serial)",
     [("stock/", LIST_ALL, {"serial": "000601", "part_detail": "true"})]),
    ("stock set-supplier-part pk:601 --supplier-part 0541",
     "supplier part '0541' not found (tried as SKU)",
     ["stock/601/", (*BY_SKU, {"SKU": "0541"})]),
    ("part template-set pk:401 0471 --description Checked",
     "test template '0471' not found (tried as key or name)", OF_THE_PART),
])
def test_a_number_with_a_zero_in_front_is_never_a_pk(command, message, reads):
    """No pk is written that way: 0402 is a serial, a bin or a part number,
    and one that names nothing is not record 402."""
    c = Reads(**{**parts(WIDGET, BRACKET), **places("stock/location/", MAIN, SPARES),
                 **places("part/category/", MAIN, SPARES),
                 **companies(ACME, CONTOSO_PARTS), **SUPPLIED, **TESTED})
    assert refused(c, *command.split()) == message
    assert c.reads == reads


def test_a_zero_in_front_is_kept_for_a_natural_key_and_dropped_after_pk(capsys):
    padded = {"pk": 407, "IPN": "0402", "name": "Spacer", "revision": ""}
    data = parts(WIDGET, BRACKET, padded)
    assert shown(capsys, "part", "0402", data)[0] == 407
    assert shown(capsys, "part", "pk:0402", data) == (402, ["part/402/"])


# -- stock items ---------------------------------------------------------

def stock_items(*records):
    """The server's serial filter, which matches the whole serial."""
    def answer(serial, part_detail=None, part=None):
        return [r for r in records
                if r["serial"] == serial and part in (None, r["part"])]
    return {"stock/": answer, **{f"stock/{r['pk']}/": r for r in records}}


def serialised(pk, serial, part=401):
    return {"pk": pk, "serial": serial, "part": part, "part_detail": {"name": "Widget"}}


BY_SERIAL = ("stock/", LIST_ALL)


@pytest.mark.parametrize("ref, pk, reads", [
    ("pk:611", 611, ["stock/611/"]),
    ("Q301", 611, [(*BY_SERIAL, {"serial": "Q301", "part_detail": "true"})]),
    ("serial:612", 613, [(*BY_SERIAL, {"serial": "612", "part_detail": "true"})]),
    ("611", 611, [(*BY_SERIAL, {"serial": "611", "part_detail": "true"}), "stock/611/"]),
])
def test_a_stock_item_is_found_by_serial_then_pk(ref, pk, reads):
    """`stock show` reads attachments and notes as well, so the resolver
    is asked itself."""
    c = Reads(**stock_items(serialised(611, "Q301"), serialised(612, "Q302"),
                            serialised(613, "612")))
    assert resolve.stock(c, ref)["pk"] == pk
    assert c.reads == reads


def test_a_stock_item_that_names_none_or_several_is_refused():
    data = stock_items(serialised(611, "Q301"), serialised(612, "Q302"),
                       serialised(613, "612"), serialised(614, "Q301", part=402))
    assert refusal("stock", "show", "Q309", data=data) == (
        "stock item 'Q309' not found (tried as serial)")
    assert refusal("stock", "show", "619", data=data) == (
        "stock item '619' not found (tried as serial or pk)")
    assert refusal("stock", "show", "Q301", data=data) == (
        "stock item 'Q301' is ambiguous (2 matches): pk 611: serial Q301, Widget; "
        "pk 614: serial Q301, Widget. Use pk:<n>")
    assert refusal("stock", "show", "612", data=data) == (
        "stock item '612' is ambiguous: serial matches pk 613 (serial 612, Widget), and "
        "pk 612 is serial Q302, Widget. Use pk:<n> or serial:<serial>")


class SixDigits(Policy):
    global_serials = True

    def is_serial(self, value):
        return len(value) == 6 and value.isdigit()


def test_a_value_the_site_calls_a_serial_is_not_read_at_a_pk():
    c = Reads(SixDigits(), **stock_items(serialised(700007, "Q301"), serialised(615, "Q302")))
    assert refused(c, "stock", "show", "700007") == (
        "stock item '700007' not found (tried as serial or pk)")
    assert c.reads == [(*BY_SERIAL, {"serial": "700007", "part_detail": "true"})]
    assert resolve.stock(c, "615")["pk"] == 615
    assert c.reads[1:] == [(*BY_SERIAL, {"serial": "615", "part_detail": "true"}),
                           "stock/615/"]


# -- reads that cannot change the answer ---------------------------------

TWIN = {"pk": 207, "name": "204", "pathstring": "Other/204"}


@pytest.mark.parametrize("command, data, message, reads", [
    ("location show 204", places("stock/location/", MAIN, SPARES, NUMBER, TWIN),
     "location '204' is ambiguous (2 matches): pk 206: Main/204; pk 207: Other/204. "
     "Use pk:<n>", [named("stock/location/", "204")]),
    ("category show 204", places("part/category/", MAIN, SPARES, NUMBER, TWIN),
     "category '204' is ambiguous (2 matches): pk 206: Main/204; pk 207: Other/204. "
     "Use pk:<n>", [named("part/category/", "204")]),
    ("part show 402", parts(BRACKET, NUMBERED, {**NUMBERED, "pk": 408, "revision": "B"}),
     "part '402' is ambiguous (2 matches): pk 404: 402 Washer rev A; pk 408: 402 Washer "
     "rev B. Use pk:<n>", [(*BY_IPN, {"IPN": "402"}), (*BY_NAME, {"search": "402"})]),
    ("stock show 612",
     stock_items(serialised(612, "Q302"), serialised(613, "612"), serialised(616, "612", 402)),
     "stock item '612' is ambiguous (2 matches): pk 613: serial 612, Widget; pk 616: "
     "serial 612, Widget. Use pk:<n>",
     [(*BY_SERIAL, {"serial": "612", "part_detail": "true"})]),
])
def test_the_pk_is_not_read_where_several_records_already_match(
        command, data, message, reads):
    """The value is refused whatever record has that pk."""
    c = Reads(**data)
    assert refused(c, *command.split()) == message
    assert c.reads == reads


# -- a list longer than one read ------------------------------------------

class Server(Reads):
    """Sends no more rows than a list asks for, as a server does. A list
    read with list_all() asks for LIST_ALL of them."""

    def list(self, url, /, limit=200, **params):
        return super().list(url, limit=limit, **params)[:limit]


def crowd(count, first=1000):
    """Parts the search for Widget finds, none of them called that."""
    return [{"pk": first + i, "IPN": f"W-{i:04d}", "name": f"Widget {i:04d}", "revision": ""}
            for i in range(count)]


def test_a_part_past_the_first_hundred_the_search_finds_is_found():
    c = Server(**parts(*crowd(100), WIDGET))
    assert resolve.part(c, "Widget")["pk"] == 401
    assert resolve.part(c, "name:Widget")["pk"] == 401


def test_a_second_part_of_that_name_past_the_first_hundred_is_not_hidden():
    c = Server(**parts(WIDGET, *crowd(100), REVISED))
    assert refused(c, "part", "show", "Widget") == (
        "part 'Widget' is ambiguous (2 matches): pk 401: WIDGET-01 Widget rev A; "
        "pk 403: WIDGET-03 Widget rev B. Use pk:<n>")


@pytest.mark.parametrize("noun, url, others", [("location", "stock/location/", 500),
                                               ("category", "part/category/", 1000)])
def test_a_place_past_the_old_limit_is_found_and_not_passed_over_for_a_pk(
        capsys, noun, url, others):
    bins = [{"pk": 3000 + i, "name": f"Bin {i}", "pathstring": f"Main/Bin {i}"}
            for i in range(others)]
    last = {"pk": 208, "name": "Attic", "pathstring": "Main/Attic"}
    data = places(url, SPARES, *bins, NUMBER, last)
    c = Server(**data)
    run(c, noun, "show", "Attic", "--json")
    assert json.loads(capsys.readouterr().out)["pk"] == 208
    # 204 names the place past the limit, so it is not read as the pk of Main/Spares
    assert refused(Server(**data), noun, "show", "204") == (
        f"{noun} '204' is ambiguous: name or path matches pk 206 (Main/204), and pk 204 "
        "is Main/Spares. Use pk:<n> or name:<name or path>")


def test_a_company_past_the_first_hundred_the_search_finds_is_found():
    others = [{**ACME, "pk": 2000 + i, "name": f"Acme {i}"} for i in range(100)]
    c = Server(**companies(*others, ACME))
    assert resolve.company(c, "Acme")["pk"] == 511


def test_every_template_owner_and_holder_of_a_serial_is_read():
    templates = [{"pk": 2000 + i, "key": f"check{i}", "test_name": f"Check {i}"}
                 for i in range(200)]
    c = Server(**{"part/test-template/": [*templates, TEMPLATES[0]]})
    assert resolve.template(c, 401, "key:firmware")["pk"] == 471
    users = [{"pk": 2000 + i, "owner_model": "user", "owner_id": 3000 + i, "name": f"user{i}"}
             for i in range(200)]
    group = {"pk": 901, "owner_model": "group", "owner_id": 5, "name": "Purchasing"}
    mine = {"pk": 902, "owner_model": "user", "owner_id": 1, "name": "tester"}
    c = Server(**{"user/owner/": [*users, group, mine]})
    assert resolve.group_owner(c, "purchasing") == group
    assert resolve.my_owner(c) == mine
    holders = [serialised(4000 + i, "Q369", part=500 + i) for i in range(21)]
    held_on_every_part = Server(SixDigits(), **stock_items(*holders))
    assert resolve.serial_holders(held_on_every_part, ["Q369"], 401) == {"Q369": holders}
    assert resolve.serial_holders(Server(**stock_items(*holders)), ["Q369", "Q370"], 520) == {
        "Q369": [holders[20]], "Q370": []}


def test_a_list_too_long_to_read_whole_is_refused_and_not_decided_on():
    """Before, a part was looked for among the first hundred and then
    reported as not found, or read as a pk."""
    data = parts(*crowd(LIST_ALL + 1))
    assert refusal("part", "show", "Widget", data=data) == (
        f"GET part/: the server holds {LIST_ALL + 1} records and this command reads at most "
        f"{LIST_ALL} before it decides. Refused, because it would decide on part of them. "
        "Name it by pk:<n> or ipn:<IPN>")


@pytest.mark.parametrize("noun, url", [
    ("company", "company/"), ("location", "stock/location/"), ("stock", "stock/")])
def test_a_reference_that_reads_too_much_says_to_give_the_pk(noun, url):
    crowded = [{"pk": n, "name": "Bay 1", "serial": "Bay 1"} for n in range(LIST_ALL + 1)]
    assert refusal(noun, "show", "Bay 1", data={url: crowded}) == (
        f"GET {url}: the server holds {LIST_ALL + 1} records and this command reads at most "
        f"{LIST_ALL} before it decides. Refused, because it would decide on part of them. "
        "Name it by pk:<n>")


def test_an_owner_is_a_group_or_a_user_on_a_flag_and_as_the_default():
    group = {"pk": 901, "owner_model": "group", "owner_id": 5, "name": "Purchasing"}
    alice = {"pk": 902, "owner_model": "user", "owner_id": 1, "name": "alice"}
    owners = {"user/owner/": [group, alice]}

    def site(responsible):
        return FakeClient(config=Config(server="https://inventree.example", token="unused",
                                        log=None, responsible=responsible), **owners)
    c = site(None)
    assert resolve.responsible(c, "purchasing") == group
    assert resolve.responsible(c, "group:Purchasing") == group
    assert resolve.responsible(c, "user:Alice") == alice
    assert resolve.group_owner(c, "user:alice") == alice
    # INVENTREE_CLI_RESPONSIBLE, and with neither the token's own user
    assert resolve.responsible(site("user:alice"), None) == alice
    assert resolve.responsible(site("Purchasing"), None) == group
    assert resolve.responsible(c, None) == alice
    with pytest.raises(CliError) as e:
        resolve.responsible(site("alice"), None)
    assert str(e.value) == ("owner group 'alice' not found; groups: 'Purchasing'; a user is "
                            "given as user:alice")


# -- project codes -------------------------------------------------------

SHED = {"pk": 301, "code": "GLOBEX-SHED", "description": "Garden shed"}
ANVIL = {"pk": 302, "code": "ACME-ANVIL", "description": ""}
NUMBERED_CODE = {"pk": 303, "code": "302", "description": ""}
SEVEN = {"pk": 304, "code": "7", "description": ""}
EVERY_CODE = ("project-code/", LIST_ALL, {})


def codes(*records):
    return {"project-code/": list(records),
            **{f"project-code/{r['pk']}/": r for r in records}}


@pytest.mark.parametrize("ref, pk, reads", [
    ("GLOBEX-SHED", 301, [EVERY_CODE]),
    (" ACME-ANVIL ", 302, [EVERY_CODE]),
    ("7", 304, [EVERY_CODE]),
    # names no code, so it is a pk: the record is among those already read
    ("301", 301, [EVERY_CODE]),
    ("pk:302", 302, ["project-code/302/"]),
    ("pk:0304", 304, ["project-code/304/"]),
])
def test_a_project_code_is_found_by_its_code_then_pk(ref, pk, reads):
    c = Reads(**codes(SHED, ANVIL, SEVEN))
    assert resolve.project_code(c, ref)["pk"] == pk
    assert c.reads == reads


@pytest.mark.parametrize("ref, message", [
    ("CONTOSO", "project code 'CONTOSO' not found (tried as code)"),
    # the whole code, in the case it is written in
    ("globex-shed", "project code 'globex-shed' not found (tried as code)"),
    ("GLOBEX", "project code 'GLOBEX' not found (tried as code)"),
    ("399", "project code '399' not found (tried as code or pk)"),
    ("0301", "project code '0301' not found (tried as code)"),
    ("pk:399", "project code pk 399 not found"),
    ("pk:SHED", "project code pk must be numeric, got 'SHED'"),
    ("", "project code reference '' is empty"),
    ("pk:", "project code reference 'pk:' is empty"),
    ("name:GLOBEX-SHED", "project code 'name:GLOBEX-SHED': the prefix name: does not apply "
                         "to a project code. Use pk:, or no prefix"),
    ("302", "project code '302' is ambiguous: code matches pk 303 (302), and pk 302 is "
            "ACME-ANVIL. Use pk:<n>"),
    ("TWICE", "project code 'TWICE' is ambiguous (2 matches): pk 305: TWICE; pk 306: "
              "TWICE. Use pk:<n>"),
])
def test_a_project_code_that_names_none_or_several_is_refused(ref, message):
    twice = [{"pk": 305, "code": "TWICE"}, {"pk": 306, "code": "TWICE"}]
    c = Reads(**codes(SHED, ANVIL, NUMBERED_CODE, SEVEN, *twice))
    with pytest.raises(CliError) as refused_:
        resolve.project_code(c, ref)
    assert str(refused_.value) == message


def test_every_project_code_is_read():
    others = [{"pk": 2000 + i, "code": f"CODE-{i}"} for i in range(200)]
    assert resolve.project_code(Server(**codes(*others, SHED)), "GLOBEX-SHED") == SHED
    with pytest.raises(CliError) as refused_:
        resolve.project_code(Reads(**codes(*others * 26)), "GLOBEX-SHED")
    assert str(refused_.value) == (
        f"GET project-code/: the server holds 5200 records and this command reads at most "
        f"{LIST_ALL} before it decides. Refused, because it would decide on part of them. "
        "Name it by pk:<n>")


# -- a line of an order, a build or a BOM ----------------------------------

LINES = [{"pk": 9, "part": 401, "sub_part": 401, "sku": "W-1"},
         {"pk": 12, "part": 402, "sub_part": 402, "sku": "W-2"},
         {"pk": 15, "part": 402, "sub_part": 402, "sku": "12"},
         {"pk": 20, "part": 409, "sub_part": 409, "sku": "777"}]
STOCKED = parts(WIDGET, BRACKET, NUMBERED)


def line(ref, what="build line", on="BO-0012", **key):
    """The pk of the line found, and what was read to find it."""
    c = Reads(**STOCKED)
    return resolve.line(c, LINES, ref, what, on, **key)["pk"], c.reads


def no_line(ref, what="build line", on="BO-0012", **key):
    c = Reads(**STOCKED)
    with pytest.raises(CliError) as refused_:
        resolve.line(c, LINES, ref, what, on, **key)
    return str(refused_.value), c.reads


@pytest.mark.parametrize("key", [{}, {"part_field": "part"}, {"sku_field": "sku"}])
@pytest.mark.parametrize("ref, pk", [("pk:9", 9), ("9", 9), (" pk: 15 ", 15), ("pk:012", 12),
                                     ("20", 20), (20, 20)])
def test_a_line_is_found_by_its_pk_among_the_lines_given(key, ref, pk):
    """Also as the number a flag declared type=int hands over."""
    assert line(ref, **key) == (pk, [])


@pytest.mark.parametrize("key", [{}, {"part_field": "part"}, {"sku_field": "sku"}])
@pytest.mark.parametrize("ref, message", [
    ("pk:abc", "build line pk must be numeric, got 'abc'"),
    ("pk:9:5", "build line pk must be numeric, got '9:5'"),
    ("pk:²", "build line pk must be numeric, got '²'"),
    ("pk:-9", "build line pk must be numeric, got '-9'"),
    ("pk:9.0", "build line pk must be numeric, got '9.0'"),
    ("pk:99", "BO-0012 has no build line with pk 99"),
    # 401 is a part, and the pk of no line
    ("pk:401", "BO-0012 has no build line with pk 401"),
    ("", "build line reference '' is empty"),
    ("pk:", "build line reference 'pk:' is empty"),
])
def test_a_line_pk_is_read_strictly(key, ref, message):
    assert no_line(ref, **key) == (message, [])


@pytest.mark.parametrize("field", ["part", "sub_part"])
@pytest.mark.parametrize("ref, pk, reads", [
    ("WIDGET-01", 9, [(*BY_IPN, {"IPN": "WIDGET-01"}), (*BY_NAME, {"search": "WIDGET-01"})]),
    ("ipn:widget-01", 9, [(*BY_IPN, {"IPN": "widget-01"})]),
    ("name:Widget", 9, [(*BY_NAME, {"search": "Widget"})]),
])
def test_a_line_is_found_by_its_part(field, ref, pk, reads):
    assert line(ref, part_field=field) == (pk, reads)


@pytest.mark.parametrize("ref, message, reads", [
    # two lines are for the bracket
    ("WIDGET-02", "BO-0012 has 2 build lines for part 402 Widget bracket (pk 12, 15): give "
                  "the one meant as pk:<n>",
     [(*BY_IPN, {"IPN": "WIDGET-02"}), (*BY_NAME, {"search": "WIDGET-02"})]),
    ("ipn:402", "BO-0012 has no build line for part 404 Washer", [(*BY_IPN, {"IPN": "402"})]),
    ("WIDGET-09", "part 'WIDGET-09' not found (tried as IPN or name)",
     [(*BY_IPN, {"IPN": "WIDGET-09"}), (*BY_NAME, {"search": "WIDGET-09"})]),
    # a number is a line's pk and no part is looked for, whatever part has that IPN or pk
    ("402", "BO-0012 has no build line with pk 402. A bare number is a line's pk: to name "
            "the line by its part, use ipn:<IPN> or name:<name>", []),
    # not written as a pk is, so it is a part
    ("0009", "part '0009' not found (tried as IPN or name)",
     [(*BY_IPN, {"IPN": "0009"}), (*BY_NAME, {"search": "0009"})]),
    ("sku:W-1", "build line 'sku:W-1': the prefix sku: does not apply to a build line. "
                "Use pk:, ipn: or name:, or no prefix", []),
    ("ref:BO-0012", "build line 'ref:BO-0012': the prefix ref: does not apply to a build "
                    "line. Use pk:, ipn: or name:, or no prefix", []),
])
def test_a_line_that_its_part_does_not_single_out_is_refused(ref, message, reads):
    assert no_line(ref, part_field="part") == (message, reads)


@pytest.mark.parametrize("ref, pk", [("W-1", 9), ("sku:W-2", 12), ("sku:12", 15),
                                     ("777", 20), ("sku:777", 20)])
def test_a_line_is_found_by_its_sku_without_a_read(ref, pk):
    assert line(ref, "line", "PO-0012", sku_field="sku") == (pk, [])


@pytest.mark.parametrize("ref, message", [
    ("W-9", "PO-0012 has no line with SKU 'W-9'"),
    ("sku:9", "PO-0012 has no line with SKU '9'"),
    ("w-1", "PO-0012 has no line with SKU 'w-1'"),
    ("99", "PO-0012 has no line with pk or SKU '99'"),
    # the pk of one line and the SKU of another
    ("12", "PO-0012 has 2 lines with pk or SKU '12' (pk 12, 15): give the one meant as "
           "pk:<n>"),
    ("ipn:WIDGET-01", "line 'ipn:WIDGET-01': the prefix ipn: does not apply to a line. "
                      "Use pk: or sku:, or no prefix"),
])
def test_a_line_that_its_sku_does_not_single_out_is_refused(ref, message):
    assert no_line(ref, "line", "PO-0012", sku_field="sku") == (message, [])


def test_two_lines_with_one_sku_are_refused():
    lines = [*LINES, {"pk": 21, "part": 401, "sku": "W-1"}]
    with pytest.raises(CliError) as refused_:
        resolve.line(Reads(), lines, "W-1", "line", "PO-0012", sku_field="sku")
    assert str(refused_.value) == (
        "PO-0012 has 2 lines with SKU 'W-1' (pk 9, 21): give the one meant as pk:<n>")


@pytest.mark.parametrize("ref, message", [
    ("bolts", "extra line 'bolts': an extra line is named by its pk alone, as <n> or pk:<n>"),
    # not written as a pk is
    ("0009", "extra line '0009': an extra line is named by its pk alone, as <n> or pk:<n>"),
    ("99", "SO-0012 has no extra line with pk 99"),
    ("sku:W-1", "extra line 'sku:W-1': the prefix sku: does not apply to an extra line. "
                "Use pk:, or no prefix"),
])
def test_a_line_with_no_natural_key_is_given_by_pk_alone(ref, message):
    assert no_line(ref, "extra line", "SO-0012") == (message, [])


# -- a serial, looked for where it belongs ---------------------------------

def stock_held(*records):
    """The server's stock list, which answers the filters it is given."""
    def answer(serial, part_detail=None, part=None, build=None):
        return [r for r in records if r["serial"] == serial
                and part in (None, r["part"]) and build in (None, r.get("build"))]
    return {"stock/": answer, **{f"stock/{r['pk']}/": r for r in records}}


MINE, OTHERS = serialised(611, "Q301"), serialised(614, "Q301", part=402)
OUTPUT = {**serialised(615, "Q301", part=403), "build": 73}
WHOLE_SERIAL = {"serial": "Q301", "part_detail": "true"}


@pytest.mark.parametrize("ref", ["serial:Q301", "Q301"])
def test_a_serial_is_looked_for_where_it_belongs(ref):
    """A serial is unique within a part and not across parts, so the part
    of an order line, or the build an output is made on, says which item
    is meant."""
    c = Reads(**stock_held(MINE, OTHERS, OUTPUT))
    assert resolve.stock(c, ref, part=401) == MINE
    assert resolve.stock(c, ref, build=73) == OUTPUT
    assert c.reads == [(*BY_SERIAL, {**WHOLE_SERIAL, "part": 401}),
                       (*BY_SERIAL, {**WHOLE_SERIAL, "build": 73})]


def test_a_serial_that_is_not_where_it_belongs_is_looked_for_on_every_part():
    """The caller's own check then says which part or build has it."""
    c = Reads(**stock_held(OTHERS))
    assert resolve.stock(c, "serial:Q301", part=401) == OTHERS
    assert resolve.stock(c, "serial:Q301", build=73) == OTHERS
    assert c.reads == [(*BY_SERIAL, {**WHOLE_SERIAL, "part": 401}), (*BY_SERIAL, WHOLE_SERIAL),
                       (*BY_SERIAL, {**WHOLE_SERIAL, "build": 73}), (*BY_SERIAL, WHOLE_SERIAL)]
    with pytest.raises(CliError) as nowhere:
        resolve.stock(c, "serial:Q309", part=401)
    assert str(nowhere.value) == "stock item with serial 'serial:Q309' not found"


def test_a_pk_names_one_item_wherever_it_is():
    c = Reads(**stock_held(MINE, OTHERS))
    assert resolve.stock(c, "pk:614", part=401, build=73) == OTHERS
    assert c.reads == ["stock/614/"]


def test_several_holders_of_a_serial_are_handed_to_the_caller():
    """A verb words that refusal in terms of its own line or build."""
    twin = serialised(612, "Q301")
    c = FakeClient(**stock_held(MINE, twin, OTHERS))
    with pytest.raises(resolve.AmbiguousError) as several:
        resolve.stock(c, "serial:Q301", part=401)
    assert str(several.value) == (
        "stock item with serial 'serial:Q301' is ambiguous (2 matches): pk 611: serial Q301, "
        "Widget; pk 612: serial Q301, Widget. Use pk:<n>")
    assert several.value.matches == [MINE, twin]
    assert isinstance(several.value, CliError)
