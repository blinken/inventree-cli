"""Part fields and flags, BOM edits, price breaks and categories."""

import pytest

from inventree_cli import resolve
from inventree_cli.testing import FakeClient, run

from support import refusal, sent

PART = {"pk": 401, "name": "WIDGET", "description": "A widget", "active": True,
        "assembly": True, "component": True, "trackable": False, "salable": False,
        "testable": False, "purchaseable": True, "locked": False, "units": "",
        "revision": "", "category": 242, "is_template": False, "virtual": False,
        "minimum_stock": 0.0, "revision_of": None, "variant_of": None,
        "consumable": False}
CHIP = {**PART, "pk": 409, "name": "CHIP", "assembly": False}
LINE = {"pk": 451, "part": 401, "sub_part": 409, "quantity": 2.0, "note": "",
        "reference": "", "optional": False}


@pytest.fixture(autouse=True)
def parts(monkeypatch):
    found = {"WIDGET": PART, "CHIP": CHIP}
    monkeypatch.setattr(resolve, "part", lambda c, ref: found[ref])

    def put(**records):
        found.update(records)
    return put


def full(**changes):
    return {"part/401/": {**PART, **changes}}


def test_set_sends_only_what_differs():
    assert sent("part", "set", "WIDGET", "--minimum-stock", "5", "--salable",
                "--active", data=full()) == (
        "part.set", "PATCH", "part/401/", {"minimum_stock": 5.0, "salable": True})


@pytest.mark.parametrize("argv, data, message", [
    (["--trackable"],
     {"bom/": [{"part": 428, "part_detail": {"name": "BOARD", "trackable": False}}]},
     "making WIDGET trackable would also make these trackable: BOARD. Set them first"),
    (["--units", "m"], {"stock/": [{"pk": 601}]},
     "part WIDGET has stock, supplier parts or BOM lines; changing its units would "
     "change what they mean"),
    (["--no-assembly"], {"bom/": [LINE]},
     "part WIDGET has a BOM; it stays an assembly"),
    (["--no-component"], {"bom/": [LINE]},
     "part WIDGET is on a BOM; it stays a component"),
])
def test_set_refuses_what_would_leave_other_records_wrong(argv, data, message):
    assert refusal("part", "set", "WIDGET", *argv, data={**full(), **data}) == message


def test_a_trackable_part_with_serials_stays_trackable():
    data = {**full(trackable=True), "stock/": [{"pk": 601}]}
    assert refusal("part", "set", "WIDGET", "--no-trackable", data=data) == (
        "part WIDGET has serialised stock; it stays trackable")


def test_create_in_a_category_or_as_a_revision():
    data = {"part/category/": [{"pk": 242, "name": "Boards", "pathstring": "Boards",
                                "structural": False}]}
    assert sent("part", "create", "--name", "NEW", "--description", "d",
                "--category", "Boards", data=data) == (
        "part.create", "POST", "part/",
        {"name": "NEW", "description": "d", "category": 242})
    event, method, url, payload = sent(
        "part", "create", "--name", "WIDGET", "--description", "d",
        "--revision-of", "WIDGET", "--revision", "B", data={"part/": [PART]})
    assert payload == {
        "name": "WIDGET", "description": "d", "revision": "B", "revision_of": 401,
        "category": 242, "component": True, "purchaseable": True, "salable": False,
        "trackable": False, "testable": False, "assembly": True, "consumable": False,
        "units": ""}


def test_bom_set_finds_the_line_by_component():
    data = {"bom/": [LINE]}
    assert sent("part", "bom-set", "WIDGET", "--line", "CHIP", "--quantity", "3",
                data=data) == (
        "part.bom-set", "PATCH", "bom/451/",
        {"part": 401, "sub_part": 409, "quantity": 3.0})
    assert refusal("part", "bom-set", "WIDGET", "--line", "451", "--quantity", "3",
                   data={"bom/": [{**LINE, "part": 428}]}) == (
        "BOM line 451 is inherited from part 428; change it there")


def test_bom_copy_never_removes(parts):
    source = {**PART, "pk": 402, "name": "OTHER"}
    parts(OTHER=source)

    def bom(part, **_):
        return [{"pk": 453, "part": 402, "sub_part": 409}] if part == 402 else []
    assert sent("part", "bom-copy", "WIDGET", "--from", "OTHER", data={"bom/": bom}) == (
        "part.bom-copy", "POST", "part/401/bom-copy/",
        {"part": 402, "remove_existing": False, "include_inherited": False,
         "skip_invalid": False, "copy_substitutes": True})
    def both(part, **_):
        return [LINE] if part == 401 else bom(part)
    assert refusal("part", "bom-copy", "WIDGET", "--from", "OTHER",
                   data={"bom/": both}) == "already on the BOM of WIDGET: part(s) 409"


def test_bom_copy_takes_only_the_sources_own_lines(parts):
    parts(OTHER={**PART, "pk": 402, "name": "OTHER"})
    inherited = [{"pk": 454, "part": 428, "sub_part": 409, "inherited": True}]

    def bom(part, **_):
        return inherited if part == 402 else []
    assert refusal("part", "bom-copy", "WIDGET", "--from", "OTHER",
                   data={"bom/": bom}) == "part OTHER has no BOM lines of its own to copy"


def test_bom_copy_does_not_make_the_target_trackable(parts):
    parts(OTHER={**PART, "pk": 402, "name": "OTHER"})

    def bom(part, **_):
        return [{"pk": 453, "part": 402, "sub_part": 409,
                 "sub_part_detail": {"name": "CHIP", "trackable": True}}
                ] if part == 402 else []
    assert refusal("part", "bom-copy", "WIDGET", "--from", "OTHER",
                   data={"bom/": bom}) == (
        "CHIP: trackable, so the server would make WIDGET trackable too, and every "
        "assembly using it. Run `part set pk:401 --trackable --apply` first")
    parts(WIDGET={**PART, "trackable": True})
    assert sent("part", "bom-copy", "WIDGET", "--from", "OTHER",
                data={"bom/": bom})[2] == "part/401/bom-copy/"


def test_stocktake_needs_the_server_to_record_it():
    off = {"settings/global/STOCKTAKE_ENABLE/": {"value": "False"}}
    assert refusal("part", "stocktake", "WIDGET", data=off) == (
        "stocktake is turned off on this server (STOCKTAKE_ENABLE); it would accept "
        "the request and record nothing")


def test_substitute_and_related(parts):
    parts(ALT={**CHIP, "pk": 410, "name": "ALT"})
    assert sent("part", "substitute-add", "WIDGET", "--line", "451", "--substitute",
                "ALT", data={"bom/": [LINE]}) == (
        "part.substitute-add", "POST", "bom/substitute/", {"bom_item": 451, "part": 410})
    assert refusal("part", "related-add", "WIDGET", "--other", "CHIP",
                   data={"part/related/": [{"part_1": 409, "part_2": 401}]}) == (
        "parts WIDGET and CHIP are already related")


def test_bom_validate_once():
    data = {"bom/": [LINE], "part/401/bom-validate/": {"bom_validated": False}}
    assert sent("part", "bom-validate", "WIDGET", data=data) == (
        "part.bom-validate", "PATCH", "part/401/bom-validate/", {"valid": True})


def test_price_breaks():
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "sale",
                   "--quantity", "1", "--price", "2") == "part WIDGET is not salable"
    assert sent("part", "price-break-add", "WIDGET", "--kind", "internal",
                "--quantity", "25", "--price", "2") == (
        "part.price-break-add", "POST", "pricing/internal-price/",
        {"part": 401, "quantity": 25.0, "price": 2.0})
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "internal",
                   "--quantity", "25", "--price", "2",
                   data={"pricing/internal-price/": [{"quantity": "25.00000"}]}) == (
        "part WIDGET already has a internal price break at 25")


def test_parameter_template_and_stocktake():
    assert sent("part", "param-template-add", "--name", "Colour",
                "--choices", "red,blue") == (
        "part.param-template-add", "POST", "parameter/template/",
        {"name": "Colour", "model_type": "part.part", "choices": "red,blue"})
    assert sent("part", "stocktake", "WIDGET") == (
        "part.stocktake", "POST", "part/stocktake/generate/",
        {"part": 401, "generate_entry": True, "generate_report": False})


def test_reports(capsys):
    run(FakeClient(**{"part/401/requirements/": {"total_stock": 4}}),
        "part", "requirements", "WIDGET")
    run(FakeClient(**{"pricing/part/401/": {"overall_min": 2}}),
        "part", "pricing", "WIDGET")
    run(FakeClient(), "part", "used-in", "CHIP")
    assert capsys.readouterr().out == (
        "part 401 WIDGET\ntotal stock  4\npart 401 WIDGET\noverall min  2\n"
        "part 409 CHIP\n(none)\n")


CATEGORIES = [{"pk": 241, "name": "Boards", "pathstring": "Boards", "parent": None},
              {"pk": 242, "name": "Spares", "pathstring": "Boards/Spares", "parent": 241}]


def test_a_top_level_category_clashes_only_at_the_top():
    data = {"part/category/": CATEGORIES}
    assert sent("category", "create", "--name", "Spares", "--like", "Boards", data=data) == (
        "category.create", "POST", "part/category/",
        {"name": "Spares", "description": "", "parent": None})
    assert refusal("category", "create", "--name", "Boards", "--like", "Boards",
                   data=data) == "category Boards already exists (pk 241)"


def test_category_set():
    data = {"part/category/": CATEGORIES}
    assert refusal("category", "set", "Boards", "--parent", "Spares", data=data) == (
        "category Boards cannot be moved into itself")
    assert sent("category", "set", "Spares", "--keywords", "spare", data=data) == (
        "category.set", "PATCH", "part/category/242/", {"default_keywords": "spare"})


def test_a_bom_shows_the_pieces_per_assembly(capsys):
    run(FakeClient(**{"bom/": [{**LINE, "quantity": 0.7, "piece_count": 3}]}),
        "part", "bom", "WIDGET")
    assert [line.split() for line in capsys.readouterr().out.splitlines()[1:]] == [
        ["pk", "part", "name", "qty", "pieces", "units", "note"],
        ["451", "409", "0.7", "3"]]


def test_trackable_reaches_the_variants_that_inherit_a_line():
    inherited = {"pk": 455, "part": 428, "inherited": True,
                 "part_detail": {"name": "TEMPLATE", "trackable": True}}
    data = {**full(), "bom/": [inherited],
            "part/": [{"pk": 429, "name": "VARIANT", "trackable": False}]}
    assert refusal("part", "set", "WIDGET", "--trackable", data=data) == (
        "making WIDGET trackable would also make these trackable: VARIANT. Set them first")


@pytest.mark.parametrize("name, key", [
    ("Height (m)", "heightm"), ("Height (µm)", "heightµm"), ("1st go", "_1stgo"),
    ("Side_1", "side_1"), ("  ", ""),
])
def test_template_keys_are_derived_as_the_server_does(name, key):
    from inventree_cli import validate
    assert validate.template_key(name) == key


def test_a_stocktake_is_done_once_its_entry_shows(monkeypatch):
    entries = [{"pk": 161, "date": "2001-06-05"}]
    c = FakeClient(**{"part/stocktake/": lambda **params: list(entries)})
    given = {}
    monkeypatch.setattr(c, "write", lambda *args, **kw: given.update(kw))
    run(c, "part", "stocktake", "WIDGET")
    assert given["done"]() is False
    entries.insert(0, {"pk": 162, "date": "2003-02-03"})
    assert given["done"]() is True
