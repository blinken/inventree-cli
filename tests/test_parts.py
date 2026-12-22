"""Part fields and flags, BOM edits, price breaks and categories."""

import pytest

from inventree_cli import resolve
from inventree_cli.testing import FakeClient, run

from support import refusal, sent

PART = {"pk": 248, "name": "WIDGET", "description": "A widget", "active": True,
        "assembly": True, "component": True, "trackable": False, "salable": False,
        "testable": False, "purchaseable": True, "locked": False, "units": "",
        "revision": "", "category": 2, "is_template": False, "virtual": False,
        "minimum_stock": 0.0, "revision_of": None, "variant_of": None}
CHIP = {**PART, "pk": 9, "name": "CHIP", "assembly": False}
LINE = {"pk": 31, "part": 248, "sub_part": 9, "quantity": 2.0, "note": "",
        "reference": "", "optional": False}


@pytest.fixture(autouse=True)
def parts(monkeypatch):
    found = {"WIDGET": PART, "CHIP": CHIP}
    monkeypatch.setattr(resolve, "part", lambda c, ref: found[ref])

    def put(**records):
        found.update(records)
    return put


def full(**changes):
    return {"part/248/": {**PART, **changes}}


def test_set_sends_only_what_differs():
    assert sent("part", "set", "WIDGET", "--minimum-stock", "5", "--salable",
                "--active", data=full()) == (
        "part.set", "PATCH", "part/248/", {"minimum_stock": 5.0, "salable": True})


@pytest.mark.parametrize("argv, data, message", [
    (["--trackable"],
     {"bom/": [{"part": 1, "part_detail": {"name": "BOARD", "trackable": False}}]},
     "making WIDGET trackable would also make these trackable: BOARD. Set them first"),
    (["--units", "m"], {"stock/": [{"pk": 1}]},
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
    data = {**full(trackable=True), "stock/": [{"pk": 1}]}
    assert refusal("part", "set", "WIDGET", "--no-trackable", data=data) == (
        "part WIDGET has serialised stock; it stays trackable")


def test_create_in_a_category_or_as_a_revision():
    data = {"part/category/": [{"pk": 2, "name": "Boards", "pathstring": "Boards",
                                "structural": False}]}
    assert sent("part", "create", "--name", "NEW", "--description", "d",
                "--category", "Boards", data=data) == (
        "part.create", "POST", "part/",
        {"name": "NEW", "description": "d", "category": 2})
    event, method, url, payload = sent(
        "part", "create", "--name", "WIDGET", "--description", "d",
        "--revision-of", "WIDGET", "--revision", "B", data={"part/": [PART]})
    assert payload == {
        "name": "WIDGET", "description": "d", "revision": "B", "revision_of": 248,
        "category": 2, "component": True, "purchaseable": True, "salable": False,
        "trackable": False, "testable": False, "assembly": True, "units": ""}


def test_bom_set_finds_the_line_by_component():
    data = {"bom/": [LINE]}
    assert sent("part", "bom-set", "WIDGET", "--line", "CHIP", "--quantity", "3",
                data=data) == (
        "part.bom-set", "PATCH", "bom/31/",
        {"part": 248, "sub_part": 9, "quantity": 3.0})
    assert refusal("part", "bom-set", "WIDGET", "--line", "31", "--quantity", "3",
                   data={"bom/": [{**LINE, "part": 1}]}) == (
        "BOM line 31 is inherited from part 1; change it there")


def test_bom_copy_never_removes(parts):
    source = {**PART, "pk": 249, "name": "OTHER"}
    parts(OTHER=source)

    def bom(part, **_):
        return [{"pk": 1, "part": 249, "sub_part": 9}] if part == 249 else []
    assert sent("part", "bom-copy", "WIDGET", "--from", "OTHER", data={"bom/": bom}) == (
        "part.bom-copy", "POST", "part/248/bom-copy/",
        {"part": 249, "remove_existing": False, "include_inherited": False,
         "skip_invalid": False, "copy_substitutes": True})
    def both(part, **_):
        return [LINE] if part == 248 else bom(part)
    assert refusal("part", "bom-copy", "WIDGET", "--from", "OTHER",
                   data={"bom/": both}) == "already on the BOM of WIDGET: part(s) 9"


def test_bom_copy_takes_only_the_sources_own_lines(parts):
    parts(OTHER={**PART, "pk": 249, "name": "OTHER"})
    inherited = [{"pk": 2, "part": 1, "sub_part": 9, "inherited": True}]

    def bom(part, **_):
        return inherited if part == 249 else []
    assert refusal("part", "bom-copy", "WIDGET", "--from", "OTHER",
                   data={"bom/": bom}) == "part OTHER has no BOM lines of its own to copy"


def test_bom_copy_does_not_make_the_target_trackable(parts):
    parts(OTHER={**PART, "pk": 249, "name": "OTHER"})

    def bom(part, **_):
        return [{"pk": 1, "part": 249, "sub_part": 9,
                 "sub_part_detail": {"name": "CHIP", "trackable": True}}
                ] if part == 249 else []
    assert refusal("part", "bom-copy", "WIDGET", "--from", "OTHER",
                   data={"bom/": bom}) == (
        "CHIP: trackable, so the server would make WIDGET trackable too, and every "
        "assembly using it. Run `part set pk:248 --trackable --apply` first")
    parts(WIDGET={**PART, "trackable": True})
    assert sent("part", "bom-copy", "WIDGET", "--from", "OTHER",
                data={"bom/": bom})[2] == "part/248/bom-copy/"


def test_stocktake_needs_the_server_to_record_it():
    off = {"settings/global/STOCKTAKE_ENABLE/": {"value": "False"}}
    assert refusal("part", "stocktake", "WIDGET", data=off) == (
        "stocktake is turned off on this server (STOCKTAKE_ENABLE); it would accept "
        "the request and record nothing")


def test_substitute_and_related(parts):
    parts(ALT={**CHIP, "pk": 10, "name": "ALT"})
    assert sent("part", "substitute-add", "WIDGET", "--line", "31", "--substitute",
                "ALT", data={"bom/": [LINE]}) == (
        "part.substitute-add", "POST", "bom/substitute/", {"bom_item": 31, "part": 10})
    assert refusal("part", "related-add", "WIDGET", "--other", "CHIP",
                   data={"part/related/": [{"part_1": 9, "part_2": 248}]}) == (
        "parts WIDGET and CHIP are already related")


def test_bom_validate_once():
    data = {"bom/": [LINE], "part/248/bom-validate/": {"bom_validated": False}}
    assert sent("part", "bom-validate", "WIDGET", data=data) == (
        "part.bom-validate", "PATCH", "part/248/bom-validate/", {"valid": True})


def test_price_breaks():
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "sale",
                   "--quantity", "1", "--price", "2") == "part WIDGET is not salable"
    assert sent("part", "price-break-add", "WIDGET", "--kind", "internal",
                "--quantity", "10", "--price", "2") == (
        "part.price-break-add", "POST", "part/internal-price/",
        {"part": 248, "quantity": 10.0, "price": 2.0})
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "internal",
                   "--quantity", "10", "--price", "2",
                   data={"part/internal-price/": [{"quantity": "10.00000"}]}) == (
        "part WIDGET already has a internal price break at 10")


def test_parameter_template_and_stocktake():
    assert sent("part", "param-template-add", "--name", "Colour",
                "--choices", "red,blue") == (
        "part.param-template-add", "POST", "parameter/template/",
        {"name": "Colour", "model_type": "part.part", "choices": "red,blue"})
    assert sent("part", "stocktake", "WIDGET") == (
        "part.stocktake", "POST", "part/stocktake/generate/",
        {"part": 248, "generate_entry": True, "generate_report": False})


def test_reports(capsys):
    run(FakeClient(**{"part/248/requirements/": {"total_stock": 4}}),
        "part", "requirements", "WIDGET")
    run(FakeClient(**{"part/248/pricing/": {"overall_min": 2}}),
        "part", "pricing", "WIDGET")
    run(FakeClient(), "part", "used-in", "CHIP")
    assert capsys.readouterr().out == (
        "part 248 WIDGET\ntotal stock  4\npart 248 WIDGET\noverall min  2\n"
        "part 9 CHIP\n(none)\n")


CATEGORIES = [{"pk": 1, "name": "Boards", "pathstring": "Boards", "parent": None},
              {"pk": 2, "name": "RF", "pathstring": "Boards/RF", "parent": 1}]


def test_a_top_level_category_clashes_only_at_the_top():
    data = {"part/category/": CATEGORIES}
    assert sent("category", "create", "--name", "RF", "--like", "Boards", data=data) == (
        "category.create", "POST", "part/category/",
        {"name": "RF", "description": "", "parent": None})
    assert refusal("category", "create", "--name", "Boards", "--like", "Boards",
                   data=data) == "category Boards already exists (pk 1)"


def test_category_set():
    data = {"part/category/": CATEGORIES}
    assert refusal("category", "set", "Boards", "--parent", "RF", data=data) == (
        "category Boards cannot be moved into itself")
    assert sent("category", "set", "RF", "--keywords", "radio", data=data) == (
        "category.set", "PATCH", "part/category/2/", {"default_keywords": "radio"})
