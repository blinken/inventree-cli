"""Part fields and flags, BOM edits, price breaks and categories."""

import datetime as dt
import types

import pytest

from inventree_cli import ApiError, CliError, cmd_part, resolve, validate
from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, applied, lost, refusal, sent

PART = {"pk": 401, "name": "WIDGET", "description": "A widget", "active": True,
        "assembly": True, "component": True, "trackable": False, "salable": False,
        "testable": False, "purchaseable": True, "locked": False, "units": "",
        "revision": "", "category": 242, "is_template": False, "virtual": False,
        "minimum_stock": 0.0, "revision_of": None, "variant_of": None,
        "consumable": False}
CHIP = {**PART, "pk": 409, "name": "CHIP", "assembly": False}
LINE = {"pk": 451, "part": 401, "sub_part": 409, "quantity": 2.0, "note": "",
        "reference": "", "optional": False}


REAL_PART = resolve.part


@pytest.fixture(autouse=True)
def parts(monkeypatch):
    """WIDGET and CHIP are found without a read; any other reference goes
    to the real resolver."""
    found = {"WIDGET": PART, "CHIP": CHIP}
    monkeypatch.setattr(resolve, "part",
                        lambda c, ref: found[ref] if ref in found else REAL_PART(c, ref))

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
     "making WIDGET trackable would also make these trackable: BOARD. If that is meant, "
     "set them first"),
    (["--units", "m"], {"stock/": [{"pk": 601}]},
     "part WIDGET has stock, supplier parts or BOM lines; changing its units would "
     "change what they mean. Where the figures are right as they stand, change the units "
     "in the web UI"),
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
        "units": "", "is_template": False, "virtual": False}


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
                   data={"bom/": both}) == "already on the BOM of WIDGET: part 409"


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
        "assembly using it. If that is meant, set that flag first (`part set pk:401 "
        "--trackable`)")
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
    assert refusal("part", "related-add", "WIDGET", "--other", "CHIP", "--note", "a pair",
                   data={"part/related/": [{"pk": 461, "part_1": 409, "part_2": 401,
                                            "note": "a set"}]}) == (
        "parts WIDGET and CHIP are already related (pk 461), with the note 'a set'; change "
        "the note in the web UI")


def test_bom_validate_once():
    data = {"bom/": [LINE], "part/401/bom-validate/": {"bom_validated": False}}
    assert sent("part", "bom-validate", "WIDGET", data=data) == (
        "part.bom-validate", "PATCH", "part/401/bom-validate/", {"valid": True})


def test_price_breaks():
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "sale",
                   "--quantity", "1", "--price", "2") == (
        "part WIDGET is not salable; if it is to be sold, set that flag first (`part set "
        "pk:401 --salable`)")
    assert sent("part", "price-break-add", "WIDGET", "--kind", "internal",
                "--quantity", "25", "--price", "2") == (
        "part.price-break-add", "POST", "pricing/internal-price/",
        {"part": 401, "quantity": 25.0, "price": 2.0})
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "internal",
                   "--quantity", "25", "--price", "2",
                   data={"pricing/internal-price/": [
                       {"pk": 471, "part": 401, "quantity": "25.00000",
                        "price": "3.000000"}]}) == (
        "part WIDGET already has an internal price break at 25 (pk 471); change its price "
        "in the web UI")


def test_parameter_template_and_stocktake():
    assert sent("part", "param-template-add", "--name", "Colour",
                "--choices", "red,blue") == (
        "part.param-template-add", "POST", "parameter/template/",
        {"name": "Colour", "model_type": "part.part", "choices": "red,blue"})
    held = {"parameter/template/": [{"pk": 312, "name": "colour", "model_type": "part.part",
                                     "choices": "red,blue"}]}
    colour = ("part", "param-template-add", "--name", "Colour", "--choices")
    assert refusal(*colour, "red", data=held) == (
        "parameter template 'colour' already exists (pk 312)")
    held["parameter/template/"][0]["name"] = "Colour"
    assert refusal(*colour, "red,blue", data=held) == (
        "parameter template 'Colour' is already there as asked (pk 312)")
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
                   data=data) == "category Boards is already there as asked (pk 241)"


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
        "making WIDGET trackable would also make these trackable: VARIANT. If that is "
        "meant, set them first")
    data["part/"][0]["trackable"] = True
    assert sent("part", "set", "WIDGET", "--trackable", data=data)[3] == {"trackable": True}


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


TESTED = {**PART, "IPN": "WIDGET-001", "testable": True, "salable": True}
LEAK = {"pk": 331, "part": 401, "key": "leaktest", "test_name": "Leak test",
        "description": "", "enabled": True, "required": True, "requires_value": False,
        "requires_attachment": False, "choices": "", "results": 2}
FITTED = {"pk": 311, "name": "Fitted", "checkbox": True}
COLOUR = {"pk": 312, "name": "Colour", "checkbox": False}


def parameters(**stored):
    """The templates, and the part's parameters as {template name: data}."""
    pks = {"Fitted": 311, "Colour": 312}
    return {"parameter/template/": [FITTED, COLOUR],
            "parameter/": lambda model_type, model_id: [
                {"pk": pks[name] + 8, "template": pks[name], "data": data}
                for name, data in stored.items()
                if (model_type, model_id) == ("part.part", 401)]}


@pytest.mark.parametrize("argv, widget, data, pk, sends, before, said", [
    (["bom-add", "WIDGET", "--part", "CHIP", "--quantity", "2", "--note", "two  each"],
     PART, {}, 452,
     ("part.bom-add", "POST", "bom/",
      {"part": 401, "sub_part": 409, "quantity": 2.0, "note": "two each"}),
     None, ["target:  BOM of 401 WIDGET: 2 off of CHIP", "applied: pk 452"]),
    (["set-description", "WIDGET", "--description", " A better widget "],
     PART, {"part/401/": PART}, 401,
     ("part.set-description", "PATCH", "part/401/", {"description": "A better widget"}),
     PART, ["current: A widget", "target:  part 401 WIDGET: description replaced",
            "applied: pk 401"]),
    (["set-ipn", "WIDGET", "--ipn", "WIDGET-001"],
     PART, {"part/401/": PART}, 401,
     ("part.set-ipn", "PATCH", "part/401/", {"IPN": "WIDGET-001"}),
     PART, ["target:  part 401 WIDGET: IPN '' -> 'WIDGET-001'", "applied: pk 401"]),
    (["set-ipn", "WIDGET", "--ipn", "WIDGET-002", "--replace"],
     TESTED, {"part/401/": TESTED, "settings/global/PART_ALLOW_EDIT_IPN/": {"value": "True"}},
     401, ("part.set-ipn", "PATCH", "part/401/", {"IPN": "WIDGET-002"}),
     TESTED, ["target:  part 401 WIDGET: IPN 'WIDGET-001' -> 'WIDGET-002'",
              "applied: pk 401"]),
    (["set-testable", "WIDGET"],
     PART, {"part/401/": PART}, 401,
     ("part.set-testable", "PATCH", "part/401/", {"testable": True}),
     PART, ["target:  part 401 WIDGET: testable no -> yes", "applied: pk 401"]),
    (["template-add", "WIDGET", "--name", " Leak test ", "--description",
      "Holds pressure", "--choices", "pass, fail", "--requires-value"],
     TESTED, {}, 332,
     ("part.template-add", "POST", "part/test-template/",
      {"part": 401, "test_name": "Leak test", "description": "Holds pressure",
       "enabled": True, "required": True, "requires_value": True,
       "requires_attachment": False, "choices": "pass,fail"}),
     None, ["target:  part 401 WIDGET-001 WIDGET: new template 'Leak test'",
            "applied: pk 332"]),
    (["template-set", "WIDGET", "leaktest", "--not-required"],
     TESTED, {"part/test-template/": [LEAK], "part/test-template/331/": LEAK}, 331,
     ("part.template-set", "PATCH", "part/test-template/331/", {"required": False}),
     LEAK, ["required: True -> False", "note: 2 existing result(s) are unaffected",
            "target:  part 401 WIDGET, template 331 'Leak test': required",
            "applied: pk 331"]),
    (["related-add", "WIDGET", "--other", "CHIP", "--note", "same footprint"],
     PART, {}, 461,
     ("part.related-add", "POST", "part/related/",
      {"part_1": 401, "part_2": 409, "note": "same footprint"}),
     None, ["target:  relate part 401 WIDGET and 409 CHIP", "applied: pk 461"]),
    (["price-break-add", "WIDGET", "--kind", "sale", "--quantity", "10", "--price",
      "4.5", "--currency", "GBP"],
     TESTED, {}, 471,
     ("part.price-break-add", "POST", "pricing/sale-price/",
      {"part": 401, "quantity": 10.0, "price": 4.5, "price_currency": "GBP"}),
     None, ["target:  part 401 WIDGET: sale price 4.5 GBP from 10", "applied: pk 471"]),
    (["param-set", "WIDGET", "--name", "Fitted", "--value", "Yes"],
     PART, parameters(Colour="red"), 319,
     ("part.param-set", "POST", "parameter/",
      {"model_type": "part.part", "model_id": 401, "template": 311, "data": "True"}),
     None, ["target:  part 401 WIDGET: Fitted None -> 'True'", "applied: pk 319"]),
    (["param-set", "WIDGET", "--name", "Fitted", "--value", "OFF"],
     PART, {**parameters(Fitted="True"),
            "parameter/319/": {"pk": 319, "template": 311, "data": "True"}}, 319,
     ("part.param-set", "PATCH", "parameter/319/", {"data": "False"}),
     {"pk": 319, "template": 311, "data": "True"},
     ["target:  part 401 WIDGET: Fitted 'True' -> 'False'", "applied: pk 319"]),
    (["param-set", "WIDGET", "--name", "Colour", "--value", " yes "],
     PART, {**parameters(Colour="red"),
            "parameter/320/": {"pk": 320, "template": 312, "data": "red"}}, 320,
     ("part.param-set", "PATCH", "parameter/320/", {"data": "yes"}),
     {"pk": 320, "template": 312, "data": "red"},
     ["target:  part 401 WIDGET: Colour 'red' -> 'yes'", "applied: pk 320"]),
])
def test_what_an_applied_write_sends_and_logs(argv, widget, data, pk, sends, before,
                                              said, parts, monkeypatch, capsys):
    """The server answers with what it was sent. `said` is what is printed
    around the echo of the request."""
    parts(WIDGET=widget)
    c = applied(monkeypatch, "part", *argv, data=data,
                answer=lambda payload: {"pk": pk, **payload})
    (method, url, payload, files), = c.sent
    assert (c.event, method, url, payload, files) == (*sends, {})
    assert [e["before"] for e in c.logged] == [before]
    lines = capsys.readouterr().out.splitlines()
    assert lines[:lines.index(f"request: {method} {url}")] + lines[-1:] == said


@pytest.mark.parametrize("argv, data, message", [
    (["bom-add", "WIDGET", "--part", "CHIP", "--quantity", "3"],
     {"bom/": lambda part: [LINE] if part == 401 else []},
     "CHIP is already on the BOM of WIDGET (line 451, quantity 2); if a second "
     "line is meant, give --again"),
    (["set-ipn", "CHIP", "--ipn", " WIDGET-001 "],
     {"part/": lambda IPN: [TESTED] if IPN == "WIDGET-001" else []},
     "IPN 'WIDGET-001' is already used by part 401 WIDGET"),
    (["template-add", "WIDGET", "--name", "leak test", "--description", "d"],
     {"part/test-template/": lambda part: [LEAK] if part == 401 else []},
     "part already has template 'Leak test' (pk 331, key leaktest)"),
])
def test_a_write_reads_what_is_there_first(argv, data, message, parts):
    parts(WIDGET=TESTED)
    assert refusal("part", *argv, data=data) == message


@pytest.mark.parametrize("value", ["fitted", "none", "2"])
def test_a_checkbox_parameter_takes_only_a_word_for_true_or_false(value):
    # the server saves any other text as False and reports success
    assert refusal("part", "param-set", "WIDGET", "--name", "Fitted", "--value", value,
                   data=parameters()) == (
        f"parameter 'Fitted' is a checkbox; {value!r} is neither true "
        "(1, y, yes, t, true, ok, on) nor false (0, n, no, f, false, off)")


def test_a_checkbox_parameter_is_sent_as_the_server_stores_it(capsys):
    assert [validate.param_value(FITTED, word) for word in
            ["1", "y", "Yes", "t", "TRUE", "ok", "on", "0", "n", "No", "f", "FALSE", "off"]] == ["True"] * 7 + ["False"] * 6
    assert validate.param_value(COLOUR, " on ") == "on"
    assert sent("part", "param-set", "WIDGET", "--name", "Fitted", "--value", "1",
                data=parameters()) == (
        "part.param-set", "POST", "parameter/",
        {"model_type": "part.part", "model_id": 401, "template": 311, "data": "True"})
    assert sent("part", "param-set", "WIDGET", "--name", "Fitted", "--value", "n",
                data=parameters(Fitted="True")) == (
        "part.param-set", "PATCH", "parameter/319/", {"data": "False"})
    capsys.readouterr()
    run(FakeClient(**parameters(Fitted="True")), "part", "param-set", "WIDGET",
        "--name", "Fitted", "--value", "yes")
    run(FakeClient(**parameters(Fitted="False")), "part", "param-set", "WIDGET",
        "--name", "Fitted", "--value", "No")
    assert capsys.readouterr().out == (
        "no change: Fitted already reads 'True'\nno change: Fitted already reads 'False'\n")


def test_list_filters_and_cuts_off_by_date(capsys):
    rows = [{"pk": 409, "IPN": "CHIP-001", "name": "CHIP", "revision": "B",
             "active": False, "total_in_stock": 4.0, "category_name": "Boards",
             "creation_date": "2003-02-03"},
            {"pk": 401, "IPN": "WIDGET-001", "name": "WIDGET",
             "creation_date": "2003-02-02"}]
    c = FakeClient(**{"part/": rows})
    run(c, "part", "list", "--since", "2003-02-03", "--inactive")
    assert c.lists == [("part/", {"ordering": "-creation_date", "active": "false",
                                  "created_after": "2003-02-02"})]
    assert capsys.readouterr().out == (
        "pk   IPN       name  rev  active  stock  category\n"
        "409  CHIP-001  CHIP  B    no      4      Boards\n")
    c = FakeClient(**{"part/category/242/": CATEGORIES[1]})
    run(c, "part", "list", "--category", "242", "--active", "--search", "wid")
    assert c.lists[-1] == ("part/", {"ordering": "IPN", "category": 242,
                                     "active": "true", "search": "wid"})


def test_list_refuses_a_category_the_server_would_ignore():
    # the server lists every part for a category pk it does not have
    assert refusal("part", "list", "--category", "999") == (
        "category '999' not found (tried as name or path or pk)")


def test_templates_and_parameters_are_listed_for_the_part(capsys, parts):
    parts(WIDGET=TESTED)
    c = FakeClient(**{
        "part/test-template/": [LEAK],
        "parameter/": [{"pk": 319, "template": 311, "data": "True",
                        "template_detail": FITTED}]})
    run(c, "part", "templates", "WIDGET")
    run(c, "part", "params", "WIDGET")
    assert c.lists == [
        ("part/test-template/", {"part": 401, "ordering": "test_name"}),
        ("parameter/", {"model_type": "part.part", "model_id": 401,
                        "template_detail": "true"})]
    assert capsys.readouterr().out == (
        "part 401 WIDGET-001 WIDGET rev \n"
        "pk   key       name       enabled  required  value  attach  choices  results\n"
        "331  leaktest  Leak test  yes      yes       no     no               2\n"
        "pk   template  name    value\n"
        "319  311       Fitted  True\n")


def test_making_a_part_trackable_says_its_stock_keeps_no_serials(capsys):
    c = FakeClient(**full(), **{"stock/": [{"pk": 601}]})
    run(c, "part", "set", "WIDGET", "--trackable")
    assert c.lists[-1] == ("stock/", {"part": 401})
    assert capsys.readouterr().out.splitlines()[:3] == [
        "trackable: False -> True",
        "note: existing stock is not serialised by this; `stock serialise` gives it "
        "serials",
        "target:  part 401 WIDGET: trackable"]
    run(FakeClient(**full()), "part", "set", "WIDGET", "--trackable")
    assert capsys.readouterr().out.splitlines()[:2] == [
        "trackable: False -> True", "target:  part 401 WIDGET: trackable"]


# -- a template is changed on the part that owns it ---------------------------

INHERITED = {**LEAK, "part": 400}


def test_a_template_is_changed_only_on_the_part_that_owns_it(parts):
    # the server lists a part's templates with those of the parts above it
    parts(WIDGET=TESTED)
    assert refusal("part", "template-set", "WIDGET", "leaktest", "--disabled",
                   data={"part/test-template/": [INHERITED]}) == (
        "template 331 'Leak test' is inherited from part 400; change it there")
    validate.check_template_own(TESTED, LEAK)
    # the server names the owner of every template; a record without one is not refused
    validate.check_template_own(TESTED, {"pk": 331, "test_name": "Leak test"})
    with pytest.raises(CliError) as e:
        validate.check_template_own(TESTED, INHERITED)
    assert str(e.value) == "template 331 'Leak test' is inherited from part 400; change it there"


# -- an empty reference is refused, not dropped --------------------------------

BOARDS = {"part/category/": [{"pk": 242, "name": "Boards", "pathstring": "Boards",
                              "structural": False, "parent": None}]}


@pytest.mark.parametrize("argv, message", [
    (["category", "create", "--name", "New", "--parent", ""],
     "category reference '' is empty"),
    (["category", "create", "--name", "New", "--like", ""],
     "category reference '' is empty"),
    (["category", "set", "Boards", "--keywords", "k", "--parent", ""],
     "category reference '' is empty"),
    (["category", "set", "Boards", "--keywords", "k", "--default-location", ""],
     "default_location is empty; to empty the field use --clear default-location"),
    (["part", "create", "--name", "N", "--description", "d", "--category", ""],
     "category reference '' is empty"),
    (["part", "create", "--name", "N", "--description", "d", "--like", ""],
     "part reference '' is empty"),
    (["part", "create", "--name", "N", "--description", "d", "--variant-of", ""],
     "part reference '' is empty"),
    (["part", "create", "--name", "N", "--description", "d", "--revision-of", "",
      "--revision", "B"], "part reference '' is empty"),
    (["part", "set", "WIDGET", "--keywords", "k", "--category", ""],
     "category reference '' is empty"),
    (["part", "set", "WIDGET", "--keywords", "k", "--default-location", ""],
     "default_location is empty; to empty the field use --clear default-location"),
    (["part", "list", "--category", ""], "category reference '' is empty"),
    (["part", "list", "--since", ""], "--since must be YYYY-MM-DD, got ''"),
])
def test_an_empty_reference_is_refused(argv, message):
    assert refusal(*argv, data={**full(), **BOARDS}) == message


# -- test templates -----------------------------------------------------------

NO_DESCRIPTION = "description is empty; the server refuses a test template without one"


def test_a_template_needs_a_description(parts, capsys):
    parts(WIDGET=TESTED)
    with pytest.raises(SystemExit) as e:
        run(FakeClient(), "part", "template-add", "WIDGET", "--name", "Burst test")
    assert e.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        "inventree-cli part template-add: error: the following arguments are required: "
        "--description")
    assert refusal("part", "template-add", "WIDGET", "--name", "Burst test",
                   "--description", " ") == NO_DESCRIPTION
    assert refusal("part", "template-set", "WIDGET", "leaktest", "--description", "",
                   data={"part/test-template/": [LEAK]}) == NO_DESCRIPTION


def test_the_choices_of_a_template_are_not_cleared_by_an_empty_value(parts):
    parts(WIDGET=TESTED)
    assert refusal("part", "template-set", "WIDGET", "leaktest", "--choices", "",
                   data={"part/test-template/": [{**LEAK, "choices": "pass,fail"}]}) == (
        "choices is empty; to empty the field use --clear choices")
    assert refusal("part", "template-add", "WIDGET", "--name", "Burst test",
                   "--description", "d", "--choices", " ") == (
        "choices is empty; leave --choices out for a template that has none")


def unlisted(**params):
    # what the server answers for a part that is not testable (1.7.7)
    raise ApiError('GET part/test-template/: HTTP 400: {"part":["Select a valid choice. '
                   'That choice is not one of the available choices."]}')


@pytest.mark.parametrize("argv", [
    ["templates", "WIDGET"],
    ["template-add", "WIDGET", "--name", "Burst test", "--description", "d"],
    ["template-set", "WIDGET", "leaktest", "--disabled"],
])
def test_templates_are_not_asked_for_of_a_part_that_is_not_testable(argv):
    assert refusal("part", *argv, data={"part/test-template/": unlisted}) == (
        "part WIDGET is not flagged testable; if it is to be tested, set that flag first "
        "(`part set pk:401 --testable`)")


def test_a_part_that_does_not_say_whether_it_is_testable_is_left_to_the_server():
    validate.check_testable({"pk": 401, "name": "WIDGET"})
    validate.check_testable({"pk": 401, "name": "WIDGET", "testable": True})
    assert check_refuses(validate.check_testable, {"pk": 401, "name": "WIDGET",
                                                   "testable": False}) == (
        "part WIDGET is not flagged testable; if it is to be tested, set that flag first "
        "(`part set pk:401 --testable`)")


FLOW = {"pk": 306, "part": 412, "test_name": "Flow check", "enabled": True,
        "requires_value": False, "requires_attachment": False, "choices": "pass, fail"}
TESTED_ITEM = {"pk": 604, "part": 412}


def check_refuses(check, *args, **kw) -> str:
    with pytest.raises(CliError) as e:
        check(*args, **kw)
    return str(e.value)


def test_a_result_for_a_template_with_choices_needs_one_of_them():
    # the server refuses a value that is not a choice, the empty one among them
    assert check_refuses(validate.check_test_add, FLOW, TESTED_ITEM, None, None, [],
                         False) == "template 'Flow check' needs --value: one of pass, fail"
    assert check_refuses(validate.check_test_add, FLOW, TESTED_ITEM, "", None, [],
                         False) == "template 'Flow check' needs --value: one of pass, fail"
    validate.check_test_add(FLOW, TESTED_ITEM, "fail", None, [], False)
    validate.check_test_add({**FLOW, "choices": ""}, TESTED_ITEM, None, None, [], False)


def test_a_disabled_template_takes_no_result():
    assert check_refuses(validate.check_test_add, {**FLOW, "enabled": False}, TESTED_ITEM,
                         "pass", None, [], False) == (
        "template 'Flow check' is disabled; if the test is in use again, enable it first "
        "(`part template-set pk:412 pk:306 --enabled`)")


def test_a_result_may_cite_a_template_of_a_part_above_the_items():
    above = {**FLOW, "part": 400, "choices": ""}
    validate.check_test_add(above, TESTED_ITEM, None, None, [], False, inherited=True)
    assert check_refuses(validate.check_test_add, above, TESTED_ITEM, None, None, [],
                         False) == (
        "template 'Flow check' belongs to part 400, stock item is part 412")


# -- part set -------------------------------------------------------------------

def test_a_part_with_a_trackable_component_stays_trackable():
    # the server would turn the flag back on at the next save of such a line
    tracked = {**LINE, "sub_part_detail": {"pk": 409, "name": "CHIP", "trackable": True}}
    loose = {**LINE, "pk": 452, "sub_part": 410,
             "sub_part_detail": {"pk": 410, "name": "BOLT", "trackable": False}}

    def bom(**params):
        return [tracked, loose] if params.get("part") == 401 else []
    data = {**full(trackable=True), "bom/": bom}
    c = FakeClient(**data)
    assert refused(c, "part", "set", "WIDGET", "--no-trackable") == (
        "part WIDGET has trackable components (CHIP); it stays trackable")
    assert c.lists[-1] == ("bom/", {"part": 401, "sub_part_trackable": "true",
                                    "sub_part_detail": "true"})
    assert check_refuses(validate.check_part_set, PART, {"trackable": False},
                         trackable_components=[{"sub_part": 409}]) == (
        "part WIDGET has trackable components (part 409); it stays trackable")


def test_set_applies_the_family_rules_of_create(parts):
    revision = {**PART, "pk": 402, "name": "WIDGET-B", "revision": "B", "revision_of": 401}
    parts(REV=revision)
    stranger = {**PART, "pk": 403, "name": "GADGET"}

    def found(**params):
        return {"WIDGET": [PART], "GADGET": [stranger]}.get(params.get("search"), [])
    data = {"part/402/": revision, "part/": found}
    assert sent("part", "set", "REV", "--name", "WIDGET", data=data) == (
        "part.set", "PATCH", "part/402/", {"name": "WIDGET"})
    assert refusal("part", "set", "REV", "--name", "GADGET", data=data) == (
        "part 'GADGET' already exists (pk 403); a part that shares a name needs an IPN of its "
        "own: give this one an IPN first (`part set-ipn pk:402`)")

    def family(**params):
        return [revision] if params == {"revision_of": 401} else []
    assert refusal("part", "set", "WIDGET", "--revision", "b",
                   data={**full(), "part/": family}) == (
        "revision b is already used in the family of WIDGET: part 402 WIDGET-B")
    assert refusal("part", "set", "REV", "--revision", "A",
                   data={"part/402/": revision, "part/401/": {**PART, "revision": "A"}}) == (
        "revision A is already used in the family of WIDGET-B: part 401 WIDGET")
    assert sent("part", "set", "WIDGET", "--revision", "C",
                data={**full(), "part/": family}) == (
        "part.set", "PATCH", "part/401/", {"revision": "C"})
    # a record that does not say which part it is has no family to share a name with
    assert check_refuses(validate.check_part_set, {"name": "WIDGET", "IPN": "W-1"},
                         {"name": "GADGET"}, same_name=[{**stranger, "IPN": "W-1"}]) == (
        "part 'GADGET' with IPN 'W-1' already exists (pk 403)")


def test_set_probes_without_reading_lists(monkeypatch):
    probed = []
    held = FakeClient.exists

    def exists(self, url, /, **params):
        probed.append((url, params))
        return held(self, url, **params)
    monkeypatch.setattr(FakeClient, "exists", exists)
    run(FakeClient(**full(trackable=True)), "part", "set", "WIDGET", "--units", "m",
        "--no-trackable", "--no-assembly")
    assert probed == [("stock/", {"part": 401}), ("company/part/", {"part": 401}),
                      ("bom/", {"part": 401}),
                      ("stock/", {"part": 401, "serialized": "true"})]


# -- the testable flag --------------------------------------------------------------

TESTS_KEPT = "part WIDGET has test templates; it stays testable"


def test_a_template_part_can_be_made_testable(parts):
    # its tests are inherited by every variant
    parts(WIDGET={**PART, "is_template": True})
    assert sent("part", "set-testable", "WIDGET") == (
        "part.set-testable", "PATCH", "part/401/", {"testable": True})
    assert sent("part", "set", "WIDGET", "--testable", data=full(is_template=True)) == (
        "part.set", "PATCH", "part/401/", {"testable": True})


@pytest.mark.parametrize("changes, message", [
    ({"active": False}, "part WIDGET is inactive; if it is to be used again, make it active "
                        "first (`part set pk:401 --active`)"),
    ({"virtual": True}, "part WIDGET is virtual; it has no stock to test"),
])
def test_a_part_that_is_not_tested_is_not_made_testable(changes, message, parts):
    parts(WIDGET={**PART, **changes})
    assert refusal("part", "set-testable", "WIDGET") == message
    assert refusal("part", "set", "WIDGET", "--testable", data=full(**changes)) == message


def test_a_part_made_active_can_be_made_testable_with_it():
    assert sent("part", "set", "WIDGET", "--testable", "--active",
                data=full(active=False))[3] == {"active": True, "testable": True}


def test_a_part_stays_testable_while_tests_hang_on_it():
    """Its variants and their builds would otherwise pass as having no
    required tests."""
    argv = ("part", "set", "WIDGET", "--no-testable")
    tested = full(testable=True)
    assert sent(*argv, data=tested) == (
        "part.set", "PATCH", "part/401/", {"testable": False})
    # its own or inherited: the server lists both for the part
    for template in (LEAK, INHERITED):
        assert refusal(*argv, data={**tested, "part/test-template/": [template]}) == TESTS_KEPT
    red, blue = {"pk": 431, "name": "BLUE"}, {"pk": 432, "name": "RED"}
    c = FakeClient(**tested, **{
        "part/": lambda ancestor, testable: [red, blue],
        "part/test-template/": lambda part: [LEAK] if part == 432 else []})
    assert refused(c, *argv) == (
        "part 432 RED, a variant of part WIDGET, has test templates; WIDGET stays testable")
    assert c.lists == [("part/test-template/", {"part": 401}),
                       ("part/", {"ancestor": 401, "testable": "true"}),
                       ("part/test-template/", {"part": 431}),
                       ("part/test-template/", {"part": 432}),
                       ("stock/test/", {"part": 401})]
    c = FakeClient(**tested, **{"stock/test/": [{"pk": 117}]})
    assert refused(c, *argv) == "stock of part WIDGET has test results; it stays testable"
    assert check_refuses(validate.check_part_set, PART, {"testable": False},
                         test_templates=[LEAK]) == TESTS_KEPT


# -- part create ------------------------------------------------------------------

TAKEN = ("part {!r} already exists (pk {}); a part that shares a name needs an IPN of its own: "
         "give --ipn")


def test_create_looks_for_the_name_as_it_will_be_stored():
    data = {**BOARDS, "part/": [{"pk": 500, "name": "Widget A"}]}
    assert refusal("part", "create", "--name", "Widget  A", "--description", "d",
                   "--category", "Boards", data=data) == TAKEN.format("Widget A", 500)


def same_name(*parts):
    """The parts the server finds, by whichever of the two it is asked for."""
    def found(IPN=None, search=None):
        return [p for p in parts if IPN is None or (p.get("IPN") or "").lower() == IPN.lower()]
    return {**BOARDS, "part/": found}


WASHER = {"pk": 9, "name": "M3 washer", "IPN": "HW-009"}
NEW_WASHER = ("part", "create", "--name", "M3 washer", "--description", "Nylon",
              "--category", "Boards")


def test_parts_with_an_ipn_of_their_own_may_share_a_name(capsys):
    """The server tells parts apart by name, IPN and revision together."""
    assert refusal(*NEW_WASHER, data=same_name(WASHER)) == TAKEN.format("M3 washer", 9)
    assert sent(*NEW_WASHER, "--ipn", " HW-010 ", data=same_name(WASHER)) == (
        "part.create", "POST", "part/",
        {"name": "M3 washer", "description": "Nylon", "category": 242, "IPN": "HW-010"})
    # a part with no IPN counts as different, as it does for the server
    run(FakeClient(**same_name(WASHER, {"pk": 12, "name": "m3 washer", "IPN": ""})),
        *NEW_WASHER, "--ipn", "HW-010")
    run(FakeClient(**BOARDS), *NEW_WASHER, "--ipn", "HW-010")
    assert targets(capsys) == [
        "target:  new part 'M3 washer' in category Boards, IPN 'HW-010'; part(s) 9 have the "
        "same name",
        "target:  new part 'M3 washer' in category Boards, IPN 'HW-010'; part(s) 9, 12 have "
        "the same name",
        "target:  new part 'M3 washer' in category Boards, IPN 'HW-010'"]


def test_a_new_part_takes_no_ipn_that_is_in_use():
    assert refusal(*NEW_WASHER, "--ipn", "hw-009", data=same_name(WASHER)) == (
        "part 'M3 washer' with IPN 'hw-009' already exists (pk 9)")
    assert refusal(*NEW_WASHER, "--ipn", "hw-009",
                   data=same_name({**WASHER, "name": "M3 nut"})) == (
        "IPN 'hw-009' is already used by part 9 M3 nut")
    assert refusal(*NEW_WASHER, "--ipn", " ", data=BOARDS) == "IPN is empty"


def test_a_new_part_that_is_there_as_asked_is_said_to_be():
    """It stays a refusal: what a script does next, such as booking stock
    of the new part, would be done twice."""
    held = {**WASHER, "description": "Nylon", "category": 242}
    assert refusal(*NEW_WASHER, "--ipn", "HW-009", data=same_name(held)) == (
        "part 'M3 washer' with IPN 'HW-009' is already there as asked (pk 9)")
    assert refusal(*NEW_WASHER, data=same_name(held)) == (
        "part 'M3 washer' is already there as asked (pk 9)")
    revision = {**PART, "pk": 402, "revision": "B", "revision_of": 401}
    argv = ("part", "create", "--name", "WIDGET", "--revision-of", "WIDGET", "--revision",
            "B", "--description")
    assert refusal(*argv, "A widget", data={"part/": [PART, revision]}) == (
        "revision B of 'WIDGET' is already there as asked (pk 402)")
    assert refusal(*argv, "Another", data={"part/": [PART, revision]}) == (
        "revision B of 'WIDGET' already exists (pk 402)")


def test_a_part_with_an_ipn_of_its_own_can_take_a_name_in_use(capsys):
    data = {**same_name(WASHER), "part/401/": {**PART, "IPN": "HW-010"}}
    assert sent("part", "set", "WIDGET", "--name", "M3 washer", data=data)[3] == {
        "name": "M3 washer"}
    assert targets(capsys) == [
        "target:  part 401 WIDGET: name; part(s) 9 have the same name"]


REVISION_A = {**PART, "revision": "A", "IPN": "W-1"}
REVISION_B = {**PART, "pk": 402, "revision": "B", "revision_of": 401}


def test_the_revisions_of_one_part_may_share_its_ipn(parts, capsys):
    parts(WIDGET=REVISION_A, REV=REVISION_B)
    data = {"part/": lambda IPN=None, **_: [REVISION_A] if IPN in (None, "W-1") else []}
    assert sent("part", "set-ipn", "REV", "--ipn", "W-1", data=data) == (
        "part.set-ipn", "PATCH", "part/402/", {"IPN": "W-1"})
    assert sent("part", "create", "--name", "WIDGET", "--description", "d", "--ipn", "W-1",
                "--revision-of", "WIDGET", "--revision", "C", data=data)[3]["IPN"] == "W-1"
    assert targets(capsys) == [
        "target:  part 402 WIDGET: IPN '' -> 'W-1', as part 401 WIDGET rev A",
        "target:  new part 'WIDGET', revision C of part 401, IPN 'W-1', as part 401 WIDGET "
        "rev A"]
    # the original takes the one its revisions have
    parts(WIDGET=PART)
    held = {**REVISION_B, "IPN": "W-1"}
    run(FakeClient(**{"part/": [held, {**held, "pk": 403, "revision": "C"}]}),
        "part", "set-ipn", "WIDGET", "--ipn", "W-1")
    assert targets(capsys) == [
        "target:  part 401 WIDGET: IPN '' -> 'W-1', as part 402 WIDGET rev B and part 403 "
        "WIDGET rev C"]
    # no other part's, nor by any other form of create
    stranger = {**PART, "pk": 404, "name": "GADGET", "IPN": "W-1"}
    assert refusal("part", "set-ipn", "REV", "--ipn", "W-1",
                   data={"part/": [REVISION_A, stranger]}) == (
        "IPN 'W-1' is already used by part 404 GADGET")
    assert refusal("part", "create", "--name", "GADGET", "--description", "d", "--ipn", "W-1",
                   "--like", "REV", data={"part/": lambda IPN=None, **_: [
                       REVISION_A] if IPN else []}) == (
        "IPN 'W-1' is already used by part 401 WIDGET")


EDIT_IPN = "settings/global/PART_ALLOW_EDIT_IPN/"


def test_an_ipn_is_replaced_only_when_that_is_asked(parts, capsys):
    parts(WIDGET=TESTED)
    argv = ("part", "set-ipn", "WIDGET", "--ipn", "WIDGET-002")
    assert refusal(*argv) == (
        "part WIDGET already has IPN 'WIDGET-001'; --replace puts the new one in its place")
    assert refusal(*argv, "--replace", data={EDIT_IPN: {"value": "False"}}) == (
        "part WIDGET already has IPN 'WIDGET-001', and this server does not let an IPN be "
        "changed: its setting PART_ALLOW_EDIT_IPN is off. If the IPN is to be corrected, an "
        "administrator turns that on first")
    assert refusal(*argv, "--replace") == (
        "part WIDGET already has IPN 'WIDGET-001', and this server may not let an IPN be "
        "changed: its setting PART_ALLOW_EDIT_IPN cannot be read. Correct the IPN in the web "
        "UI")
    # a part that has none is given its first one, whatever the setting
    parts(WIDGET=PART)
    assert sent(*argv, "--replace", data={EDIT_IPN: {"value": "False"}})[3] == {
        "IPN": "WIDGET-002"}
    parts(WIDGET=TESTED)
    capsys.readouterr()
    run(FakeClient(), "part", "set-ipn", "WIDGET", "--ipn", "WIDGET-001", "--replace")
    assert capsys.readouterr().out == "no change: part 401 IPN is already 'WIDGET-001'\n"


def test_a_new_part_like_one_that_is_retired_virtual_or_in_no_category(parts, capsys):
    parts(OLD={**PART, "pk": 405, "name": "OLD", "active": False, "category_name": "Boards"},
          LICENCE={**PART, "pk": 406, "name": "LICENCE", "virtual": True, "category": None},
          CABLE={**PART, "pk": 430, "name": "CABLE", "is_template": True})
    argv = ("part", "create", "--name", "NEW", "--description", "d", "--like")
    payload = sent(*argv, "OLD")[3]
    assert "active" not in payload  # so the server makes the new part active
    assert payload["category"] == 242
    payload = sent(*argv, "LICENCE")[3]
    assert (payload["virtual"], payload["category"]) == (True, None)
    assert targets(capsys) == [
        "target:  new part 'NEW' in category Boards, flags as the inactive part OLD",
        "target:  new part 'NEW' in no category, flags as LICENCE"]
    assert refusal(*argv, "CABLE") == (
        "pattern part CABLE is a template; use --variant-of to make a variant of it")


def test_a_variant_is_made_of_a_template_in_use(parts):
    parts(CABLE={**PART, "pk": 430, "name": "CABLE", "is_template": True, "active": False})
    argv = ("part", "create", "--name", "NEW", "--description", "d", "--variant-of")
    assert refusal(*argv, "CABLE") == (
        "part CABLE is inactive; if it is to be used again, make it active first (`part set "
        "pk:430 --active`)")
    assert refusal(*argv, "WIDGET") == (
        "part WIDGET is not a template; if it is to have variants, make it one in the web UI")


@pytest.mark.parametrize("argv, target", [
    (["--like", "WIDGET"], "in category Boards, flags as WIDGET, testable"),
    (["--category", "Boards"], "in category Boards, testable"),
    (["--variant-of", "CABLE"], ", a variant of CABLE, testable"),
    (["--revision-of", "WIDGET", "--revision", "B"], ", revision B of part 401, testable"),
])
def test_a_new_part_can_be_made_testable_in_every_form(argv, target, parts, capsys):
    parts(WIDGET={**PART, "category_name": "Boards"},
          CABLE={**PART, "pk": 430, "name": "CABLE", "is_template": True})
    assert sent("part", "create", "--name", "NEW", "--description", "d", "--testable", *argv,
                data=BOARDS)[3]["testable"] is True
    assert targets(capsys) == [f"target:  new part 'NEW'{'' if target[0] == ',' else ' '}"
                               f"{target}"]


def test_a_new_part_is_virtual_only_as_its_original_is(parts):
    firmware = {**PART, "pk": 420, "name": "FIRMWARE", "virtual": True}
    cable = {**PART, "pk": 430, "name": "CABLE", "is_template": True, "virtual": True}
    parts(FIRMWARE=firmware, CABLE=cable)

    def flags(*argv):
        payload = sent("part", "create", "--description", "d", *argv)[3]
        return payload.get("virtual"), payload.get("is_template")
    assert flags("--name", "FIRMWARE", "--revision-of", "FIRMWARE", "--revision",
                 "B") == (True, False)
    assert flags("--name", "CABLE-2M", "--variant-of", "CABLE") == (True, False)
    assert flags("--name", "WIDGET-2", "--like", "WIDGET") == (False, False)


@pytest.mark.parametrize("argv, message", [
    (["--category", "Boards", "--revision", "B"], "--revision goes with --revision-of"),
])
def test_create_flags_that_go_together(argv, message):
    assert refusal("part", "create", "--name", "N", "--description", "d", *argv,
                   data=BOARDS) == message


# -- lists --------------------------------------------------------------------------

@pytest.fixture
def cut(monkeypatch):
    """The fake cuts a list at its limit, as the server's paging does."""
    held = FakeClient.list
    monkeypatch.setattr(FakeClient, "list", lambda self, url, /, limit=200, **params:
                        held(self, url, limit=limit, **params)[:limit])


@pytest.mark.parametrize("since", ["2026-1-5", "20260105", "05/01/2026", "yesterday"])
def test_list_since_takes_a_date_and_nothing_else(since):
    assert refusal("part", "list", "--since", since) == (
        f"--since must be YYYY-MM-DD, got {since!r}")


def test_list_since_is_asked_of_the_server_and_keeps_to_the_limit(cut, capsys):
    rows = [{"pk": pk, "IPN": f"WIDGET-{pk}", "name": "WIDGET", "creation_date": day}
            for pk, day in ((403, "2003-02-04"), (402, "2003-02-03"), (401, "2003-02-03"),
                            (400, "2003-02-02"))]
    c = FakeClient(**{"part/": rows})
    run(c, "part", "list", "--since", "2003-02-03", "--limit", "2")
    # the server's filter is "after", so the day before is asked for
    assert c.lists == [("part/", {"ordering": "-creation_date",
                                  "created_after": "2003-02-02"})]
    assert capsys.readouterr().out == (
        "pk   IPN         name    rev  active  stock  category\n"
        "403  WIDGET-403  WIDGET\n"
        "402  WIDGET-402  WIDGET\n")
    run(c, "part", "list", "--since", "2003-02-03")
    assert [line.split()[0] for line in capsys.readouterr().out.splitlines()[1:]] == [
        "403", "402", "401"]


def test_parameters_keep_to_the_limit_and_json_keeps_the_name(cut, capsys):
    rows = [{"pk": 319 + n, "template": 311 + n, "data": "x",
             "template_detail": {"name": f"P{n}"}} for n in range(3)]
    run(FakeClient(**{"parameter/": rows}), "part", "params", "WIDGET", "--limit", "2")
    assert capsys.readouterr().out == ("pk   template  name  value\n"
                                       "319  311       P0    x\n"
                                       "320  312       P1    x\n")
    run(FakeClient(**{"parameter/": rows[:1]}), "part", "params", "WIDGET", "--json")
    assert '"name": "P0"' in capsys.readouterr().out


def test_category_list_keeps_to_the_limit(cut, capsys):
    rows = [{"pk": 1000 + n, "name": f"C{n:03}", "pathstring": f"C{n:03}"}
            for n in range(620)]
    c = FakeClient(**{"part/category/": rows})
    for argv, shown in (([], 500), (["--limit", "3"], 3), (["--limit", "600"], 600)):
        run(c, "category", "list", *argv)
        assert len(capsys.readouterr().out.splitlines()) == 1 + shown
    assert c.lists == [("part/category/", {"ordering": "pathstring"})] * 3


def test_category_search_compares_every_hit_of_the_servers_own(capsys):
    """The server's search takes in the description, and the words of a
    phrase one by one."""
    rows = [{"pk": 1000 + n, "pathstring": f"Zebra/C{n:03}"} for n in range(620)]
    c = FakeClient(**{"part/category/": [
        {"pk": 9, "pathstring": "Boards", "description": "zebra"}, *rows]})
    run(c, "category", "list", "--search", "zebra")
    out, err = capsys.readouterr()
    assert (len(out.splitlines()), out.splitlines()[1]) == (501, "1000  Zebra/C000")
    assert err == "warning: 620 results, showing 500 (raise --limit)\n"
    run(c, "category", "list", "--search", "zebra", "--limit", "2")
    out, err = capsys.readouterr()
    assert out == ("pk    path        description  structural  parts\n"
                   "1000  Zebra/C000\n"
                   "1001  Zebra/C001\n")
    assert err == "warning: 620 results, showing 2 (raise --limit)\n"
    assert c.lists == [("part/category/", {"search": "zebra", "ordering": "pathstring"})] * 2


# -- categories -----------------------------------------------------------------------

def test_a_category_beside_one_that_differs_in_case_can_still_be_changed():
    # the server allows Boards and boards under one parent
    twins = {"part/category/": [
        {"pk": 241, "name": "Boards", "pathstring": "Boards", "parent": None},
        {"pk": 243, "name": "boards", "pathstring": "boards", "parent": None}]}
    assert sent("category", "set", "pk:241", "--description", "Printed circuit boards",
                data={**twins, "part/category/241/": twins["part/category/"][0]}) == (
        "category.set", "PATCH", "part/category/241/",
        {"description": "Printed circuit boards"})
    assert refusal("category", "set", "pk:243", "--name", "Boards",
                   data={**twins, "part/category/243/": twins["part/category/"][1]}) == (
        "category Boards already exists (pk 241)")
    validate.check_category_set(twins["part/category/"][0], None, None,
                                twins["part/category/"])
    assert check_refuses(validate.check_category_set, twins["part/category/"][1],
                         "Boards", None, twins["part/category/"]) == (
        "category Boards already exists (pk 241)")


def test_a_new_category_says_where_it_goes(capsys):
    data = {"part/category/": CATEGORIES}
    for argv in (["--parent", "Boards"], ["--like", "Boards/Spares"], ["--like", "Boards"]):
        run(FakeClient(**data), "category", "create", "--name", "Cables", *argv)
    assert [line for line in capsys.readouterr().out.splitlines()
            if line.startswith("target:")] == [
        "target:  new category 'Cables' under Boards",
        "target:  new category 'Cables' under Boards, as Spares",
        "target:  new category 'Cables' at the top level, as Boards"]


def test_siblings_are_asked_of_the_server():
    c = FakeClient(**{"part/category/": CATEGORIES})
    run(c, "category", "create", "--name", "Cables", "--parent", "Boards")
    run(c, "category", "create", "--name", "Cables", "--like", "Boards")
    assert [q for q in c.lists if "name" not in q[1]] == [
        ("part/category/", {"parent": 241}), ("part/category/", {"top_level": "true"})]


def test_a_category_is_created_at_the_top_level():
    data = {"part/category/": CATEGORIES}
    policy = Recorder()
    run(FakeClient(policy, **data), "category", "create", "--name", "Cables", "--top-level")
    (event, given), = policy.seen
    assert (event, given["payload"]) == ("category.create", {
        "name": "Cables", "description": "", "parent": None})
    assert not {"like", "category"} & set(given)


@pytest.mark.parametrize("argv, error", [
    ([], "one of the arguments --like --parent --top-level is required"),
    (["--parent", "Boards", "--top-level"],
     "argument --top-level: not allowed with argument --parent"),
])
def test_a_new_category_has_one_place(argv, error, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(), "category", "create", "--name", "Cables", *argv)
    assert e.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"inventree-cli category create: error: {error}")


def test_a_category_like_another_takes_its_settings_and_not_its_description():
    spares = {**CATEGORIES[1], "description": "Boards for repair", "structural": True,
              "default_location": 251, "default_keywords": "spare"}
    assert sent("category", "create", "--name", "Cables", "--like", "Spares",
                data={"part/category/": [CATEGORIES[0], spares]})[3] == {
        "name": "Cables", "description": "", "parent": 241, "structural": True,
        "default_location": 251, "default_keywords": "spare"}


def test_a_new_category_that_is_there_as_asked_is_said_to_be():
    data = {"part/category/": [CATEGORIES[0], {**CATEGORIES[1], "description": "For repair"}]}
    argv = ("category", "create", "--name", "Spares", "--parent", "Boards", "--description")
    assert refusal(*argv, "For repair", data=data) == (
        "category Boards/Spares is already there as asked (pk 242)")
    assert refusal(*argv, "Other", data=data) == (
        "category Boards/Spares already exists (pk 242)")


def test_a_category_is_moved_with_what_is_in_it(capsys):
    spares = {**CATEGORIES[1], "subcategories": 3, "part_count": 120}
    data = {"part/category/": [CATEGORIES[0], spares]}
    assert sent("category", "set", "Spares", "--top-level", data=data) == (
        "category.set", "PATCH", "part/category/242/", {"parent": None})
    assert sent("category", "set", "Boards", "--parent", "Kits", "--description", "x", data={
        "part/category/": [*CATEGORIES, {"pk": 245, "name": "Kits", "pathstring": "Kits",
                                         "parent": None}]})[3] == {
        "description": "x", "parent": 245}
    run(FakeClient(**data), "category", "set", "Boards", "--top-level")
    assert targets(capsys) == [
        "target:  category Boards/Spares: parent; it moves from under Boards to the top level "
        "with 3 sub-category(ies) and 120 part(s)",
        "target:  category Boards: description, parent; it moves from the top level to under "
        "Kits",
        "no change: category Boards already reads as given"]


def test_a_category_moved_to_the_top_clashes_with_what_is_there():
    twins = {"part/category/": [*CATEGORIES, {"pk": 246, "name": "spares",
                                              "pathstring": "spares", "parent": None}]}
    assert refusal("category", "set", "Boards/Spares", "--top-level", data=twins) == (
        "category spares already exists (pk 246)")
    assert check_refuses(validate.check_category_set, CATEGORIES[1], None, None,
                         twins["part/category/"][2:], top_level=True) == (
        "category spares already exists (pk 246)")


# -- BOM ----------------------------------------------------------------------------------

SETTING = "settings/global/PART_ENABLE_LOCKING/"
LOCKING = {SETTING: {"key": "PART_ENABLE_LOCKING", "value": "True"}}
BOLT = {**CHIP, "pk": 30, "name": "BOLT"}
OTHER = {**PART, "pk": 402, "name": "OTHER"}
OTHERS_LINE = {"pk": 453, "part": 402, "sub_part": 30, "quantity": 4.0,
               "sub_part_detail": {"name": "BOLT", "active": True}}
NOT_AN_ASSEMBLY = ("part CHIP is not an assembly; if it is to have a BOM, set that flag first "
                   "(`part set pk:409 --assembly`)")
INACTIVE_BOLT = ("part BOLT is inactive; if it is to be used again, make it active first "
                 "(`part set pk:30 --active`)")


def locked(what: str) -> str:
    return (f"part WIDGET is locked, which marks a design that is not to change; {what} cannot "
            "be changed. If it is to change, `part set pk:401 --unlocked` lifts the lock and "
            "--locked puts it back")


def targets(capsys) -> list[str]:
    return [line for line in capsys.readouterr().out.splitlines()
            if line.startswith(("target:", "no change:"))]


@pytest.mark.parametrize("argv, target", [
    (["bom-add", "WIDGET", "--part", "BOLT", "--quantity", "2"], "2 off of BOLT"),
    (["bom-set", "WIDGET", "--line", "451", "--note", "x"], None),
    (["substitute-add", "WIDGET", "--line", "451", "--substitute", "BOLT"],
     "BOLT may replace part 409 on line 451"),
    (["bom-copy", "WIDGET", "--from", "OTHER"], "add 1 line(s) from 402 OTHER"),
    (["bom-validate", "WIDGET"], "1 line(s) recorded as checked by you"),
])
def test_a_design_that_is_not_active_yet_can_be_given_its_bom(argv, target, parts, capsys):
    parts(WIDGET={**PART, "active": False}, BOLT=BOLT, OTHER=OTHER)
    data = {"bom/": lambda part, **_: [LINE] if part == 401 else [OTHERS_LINE],
            "part/401/bom-validate/": {"bom_validated": False}}
    run(FakeClient(**data), "part", *argv)
    assert targets(capsys) == [
        f"target:  BOM of 401 WIDGET (inactive): {target}" if target else
        "target:  BOM of 401 WIDGET (inactive), line 451: note"]


def test_an_inactive_part_is_not_put_on_a_bom(parts):
    parts(BOLT={**BOLT, "active": False})
    data = {"bom/": [LINE]}
    assert refusal("part", "bom-add", "WIDGET", "--part", "BOLT", "--quantity", "2",
                   data=data) == INACTIVE_BOLT
    assert refusal("part", "substitute-add", "WIDGET", "--line", "451", "--substitute",
                   "BOLT", data=data) == INACTIVE_BOLT


def test_a_part_goes_on_a_bom_by_its_component_flag(parts):
    parts(BOLT={**BOLT, "component": False})
    message = ("part BOLT is not flagged as a component; if it is to go into other parts, set "
               "that flag first (`part set pk:30 --component`)")
    data = {"bom/": [LINE]}
    assert refusal("part", "bom-add", "WIDGET", "--part", "BOLT", "--quantity", "2",
                   data=data) == message
    assert refusal("part", "substitute-add", "WIDGET", "--line", "451", "--substitute",
                   "BOLT", data=data) == message
    assert refusal("part", "bom-add", "CHIP", "--part", "BOLT", "--quantity",
                   "2") == NOT_AN_ASSEMBLY


def test_a_component_goes_on_a_second_line_only_with_again(capsys):
    data = {"bom/": [LINE]}
    argv = ("part", "bom-add", "WIDGET", "--part", "CHIP", "--quantity")
    assert sent(*argv, "1", "--again", data=data)[3] == {
        "part": 401, "sub_part": 409, "quantity": 1.0}
    assert targets(capsys) == [
        "target:  BOM of 401 WIDGET: 1 off of CHIP; already on line 451, quantity 2"]
    # the same line again is one more line, once it is asked for
    twice = {"bom/": [LINE, {**LINE, "pk": 452, "quantity": 0.5}]}
    run(FakeClient(**twice), *argv, "2", "--again")
    assert targets(capsys) == [
        "target:  BOM of 401 WIDGET: 2 off of CHIP; already on line 451, quantity 2, and "
        "line 452, quantity 0.5"]
    run(FakeClient(), *argv, "2", "--again")
    assert targets(capsys) == ["target:  BOM of 401 WIDGET: 2 off of CHIP"]
    assert refusal(*argv, "3", data=twice) == (
        "CHIP is already on the BOM of WIDGET (line 451, quantity 2; line 452, quantity "
        "0.5); if a second line is meant, give --again")


# -- a command run again whose result is there -------------------------------------------

@pytest.mark.parametrize("argv, data, said", [
    (["bom-add", "WIDGET", "--part", "CHIP", "--quantity", "2"], {"bom/": [LINE]},
     "CHIP is already on the BOM of WIDGET as asked (line 451)"),
    (["bom-add", "WIDGET", "--part", "CHIP", "--quantity", "1", "--note", "spare"],
     {"bom/": [LINE, {**LINE, "pk": 452, "quantity": 1.0, "note": "spare"}]},
     "CHIP is already on the BOM of WIDGET as asked (line 452)"),
    (["substitute-add", "WIDGET", "--line", "451", "--substitute", "BOLT"],
     {"bom/": [LINE], "bom/substitute/": [{"pk": 465, "bom_item": 451, "part": 30}]},
     "BOLT is already a substitute on line 451 (pk 465)"),
    (["related-add", "WIDGET", "--other", "CHIP"],
     {"part/related/": [{"pk": 461, "part_1": 409, "part_2": 401, "note": "a pair"}]},
     "parts WIDGET and CHIP are already related as asked (pk 461)"),
    (["related-add", "WIDGET", "--other", "CHIP", "--note", "a pair"],
     {"part/related/": [{"pk": 461, "part_1": 401, "part_2": 409, "note": "a pair"}]},
     "parts WIDGET and CHIP are already related as asked (pk 461)"),
    (["price-break-add", "WIDGET", "--kind", "internal", "--quantity", "25", "--price", "2"],
     {"pricing/internal-price/": [{"pk": 471, "part": 401, "quantity": 25.0, "price": 2.0,
                                   "price_currency": "EUR"}]},
     "part WIDGET already has an internal price break at 25 as asked, 2 EUR (pk 471)"),
    (["price-break-add", "WIDGET", "--kind", "internal", "--quantity", "25", "--price", "2",
      "--currency", "EUR"],
     {"pricing/internal-price/": [{"pk": 471, "part": 401, "quantity": "25.00000",
                                   "price": "2.000000", "price_currency": "EUR"}]},
     "part WIDGET already has an internal price break at 25 as asked, 2 EUR (pk 471)"),
])
def test_an_add_that_is_there_as_asked_is_no_change(argv, data, said, parts, capsys):
    parts(BOLT=BOLT)
    run(FakeClient(**data), "part", *argv)
    assert capsys.readouterr().out == f"no change: {said}\n"


@pytest.mark.parametrize("argv, data, message", [
    (["bom-add", "WIDGET", "--part", "CHIP", "--quantity", "2", "--note", "spare"],
     {"bom/": [LINE]},
     "CHIP is already on the BOM of WIDGET (line 451, quantity 2); if a second "
     "line is meant, give --again"),
    (["related-add", "WIDGET", "--other", "CHIP", "--note", "a pair"],
     {"part/related/": [{"pk": 461, "part_1": 401, "part_2": 409, "note": ""}]},
     "parts WIDGET and CHIP are already related (pk 461), with no note; change the note in "
     "the web UI"),
    (["price-break-add", "WIDGET", "--kind", "internal", "--quantity", "25", "--price", "2",
      "--currency", "GBP"],
     {"pricing/internal-price/": [{"pk": 471, "part": 401, "quantity": 25.0, "price": 2.0,
                                   "price_currency": "EUR"}]},
     "part WIDGET already has an internal price break at 25 (pk 471); change its price in "
     "the web UI"),
])
def test_an_add_that_differs_from_what_is_there_is_refused(argv, data, message):
    assert refusal("part", *argv, data=data) == message


def test_what_is_as_asked_holds_every_value_of_the_request():
    rows = [LINE, {**LINE, "pk": 452, "quantity": 1.0}]
    asked = {"part": 401, "sub_part": 409, "quantity": 1}
    assert validate.as_asked(rows, asked)["pk"] == 452
    assert validate.as_asked(rows, {**asked, "note": "spare"}) is None
    assert validate.as_asked([], asked) is None

@pytest.mark.parametrize("quantity", ["0.000004", "0.3333333333333333"])
def test_a_bom_quantity_is_one_the_server_stores_as_given(quantity):
    message = (f"quantity {quantity} has more than five decimal places, the most the server "
               "holds")
    assert refusal("part", "bom-add", "WIDGET", "--part", "CHIP", "--quantity",
                   quantity) == message
    assert refusal("part", "bom-set", "WIDGET", "--line", "451", "--quantity", quantity,
                   data={"bom/": [LINE]}) == message
    assert check_refuses(validate.check_bom_quantity, float(quantity), CHIP) == message


def test_a_trackable_component_is_counted_in_whole_numbers(parts):
    message = "CHIP is trackable; the server takes only a whole number of it on a BOM, not 1.5"
    parts(WIDGET={**PART, "trackable": True}, CHIP={**CHIP, "trackable": True})
    assert refusal("part", "bom-add", "WIDGET", "--part", "CHIP", "--quantity",
                   "1.5") == message
    line = {**LINE, "sub_part_detail": {"pk": 409, "name": "CHIP", "trackable": True}}
    assert refusal("part", "bom-set", "WIDGET", "--line", "451", "--quantity", "1.5",
                   data={"bom/": [line]}) == message
    validate.check_bom_quantity(2.0, {"name": "CHIP", "trackable": True})
    validate.check_bom_quantity(1.5, {"name": "CHIP", "trackable": False})
    assert check_refuses(validate.check_bom_quantity, 0, CHIP) == "quantity must be positive"


def test_a_substitute_is_trackable_as_the_component_is(parts):
    parts(ALT={**CHIP, "pk": 410, "name": "ALT"}, SERIAL={**CHIP, "pk": 411,
                                                         "name": "SERIAL", "trackable": True})
    tracked = {**LINE, "sub_part_detail": {"pk": 409, "name": "CHIP", "trackable": True}}
    loose = {**LINE, "sub_part_detail": {"pk": 409, "name": "CHIP", "trackable": False}}
    assert refusal("part", "substitute-add", "WIDGET", "--line", "451", "--substitute",
                   "ALT", data={"bom/": [tracked]}) == (
        "part ALT is not trackable and CHIP is; the server allocates a substitute only "
        "where the two agree")
    assert refusal("part", "substitute-add", "WIDGET", "--line", "451", "--substitute",
                   "SERIAL", data={"bom/": [loose]}) == (
        "part SERIAL is trackable and CHIP is not; the server allocates a substitute "
        "only where the two agree")
    assert sent("part", "substitute-add", "WIDGET", "--line", "451", "--substitute",
                "SERIAL", data={"bom/": [tracked]})[3] == {"bom_item": 451, "part": 411}


@pytest.mark.parametrize("argv", [
    ["bom-set", "WIDGET", "--line", "pk:abc", "--note", "x"],
    ["substitute-add", "WIDGET", "--line", "pk:abc", "--substitute", "CHIP"],
])
def test_a_line_pk_that_is_not_a_number_is_refused(argv):
    assert refusal("part", *argv, data={"bom/": [LINE]}) == (
        "BOM line pk must be numeric, got 'abc'")


def test_a_bom_line_is_one_line_of_the_assembly(parts):
    parts(BOLT={**CHIP, "pk": 410, "name": "BOLT"})
    twice = {"bom/": [LINE, {**LINE, "pk": 452}]}
    assert refusal("part", "bom-set", "WIDGET", "--line", "CHIP", "--note", "x",
                   data=twice) == (
        "part 401 WIDGET has 2 BOM lines for part 409 CHIP (pk 451, 452): give the one "
        "meant as pk:<n>")
    assert refusal("part", "bom-set", "WIDGET", "--line", "BOLT", "--note", "x",
                   data=twice) == "part 401 WIDGET has no BOM line for part 410 BOLT"
    assert refusal("part", "bom-set", "WIDGET", "--line", "409", "--note", "x",
                   data=twice) == (
        "part 401 WIDGET has no BOM line with pk 409. A bare number is a line's pk: to "
        "name the line by its part, use ipn:<IPN> or name:<name>")


def test_bom_copy_names_what_is_in_the_way_and_what_is_inactive(parts, capsys):
    parts(OTHER={**PART, "pk": 402, "name": "OTHER"})
    theirs = [{"pk": 453, "part": 402, "sub_part": 409,
               "sub_part_detail": {"name": "CHIP", "active": True}},
              {"pk": 454, "part": 402, "sub_part": 30,
               "sub_part_detail": {"name": "BOLT", "active": True}}]

    def both(part, **_):
        return [LINE, {**LINE, "pk": 455, "sub_part": 30}] if part == 401 else theirs
    assert refusal("part", "bom-copy", "WIDGET", "--from", "OTHER", data={"bom/": both}) == (
        "already on the BOM of WIDGET: part 30 BOLT, part 409 CHIP")
    # an obsolete component is the usual reason to start a new design from an old one
    theirs[1]["sub_part_detail"]["active"] = False
    run(FakeClient(**{"bom/": lambda part, **_: theirs if part == 402 else []}),
        "part", "bom-copy", "WIDGET", "--from", "OTHER")
    assert capsys.readouterr().out.splitlines()[:3] == [
        "note: inactive on this BOM: part 30 BOLT",
        "target:  BOM of 401 WIDGET: add 2 line(s) from 402 OTHER",
        "request: POST part/401/bom-copy/"]


def test_a_bom_is_validated_only_where_there_is_one():
    assert refusal("part", "bom-validate", "WIDGET") == "part WIDGET has no BOM"
    assert refusal("part", "bom-validate", "CHIP") == NOT_AN_ASSEMBLY


def test_a_locked_bom_can_be_validated(parts, capsys):
    """A design is locked when it is signed off, and its BOM recorded as
    checked then. The server's validation passes its own lock by."""
    parts(WIDGET={**PART, "locked": True})
    data = {"bom/": [LINE], "part/401/bom-validate/": {"bom_validated": False}}
    c = FakeClient(**data, **LOCKING)
    assert sent("part", "bom-validate", "WIDGET", data=data) == (
        "part.bom-validate", "PATCH", "part/401/bom-validate/", {"valid": True})
    validate.check_bom_validate({**PART, "locked": True}, [LINE])
    # its lines stay as they are
    assert refused(c, "part", "bom-set", "WIDGET", "--line", "451", "--note", "x") == (
        locked("its BOM"))


@pytest.mark.parametrize("argv", [
    ["bom-add", "WIDGET", "--part", "BOLT", "--quantity", "2"],
    ["bom-set", "WIDGET", "--line", "451", "--note", "x"],
    ["substitute-add", "WIDGET", "--line", "451", "--substitute", "BOLT"],
    ["bom-copy", "WIDGET", "--from", "OTHER"],
])
def test_a_lock_holds_a_bom_where_the_server_holds_to_it(argv, parts):
    parts(WIDGET={**PART, "locked": True}, BOLT=BOLT, OTHER=OTHER)
    data = {"bom/": lambda part, **_: [LINE] if part == 401 else [OTHERS_LINE]}
    for setting, value in (("True", "True"), ("None", None)):  # unreadable counts as on
        c = FakeClient(**data, **{SETTING: {"value": value}})
        assert refused(c, "part", *argv) == locked("its BOM"), setting
    assert sent("part", *argv, data={**data, SETTING: {"value": "False"}})[0] == (
        f"part.{argv[0]}")


def test_the_locking_setting_is_read_only_for_a_locked_part(monkeypatch, parts):
    read = []
    held = FakeClient.get_or_none

    def get_or_none(self, url):
        read.append(url)
        return held(self, url)
    monkeypatch.setattr(FakeClient, "get_or_none", get_or_none)
    argv = ("part", "bom-set", "WIDGET", "--line", "451", "--note", "x")
    run(FakeClient(**{"bom/": [LINE]}), *argv)
    assert read == []
    parts(WIDGET={**PART, "locked": True})
    refused(FakeClient(**{"bom/": [LINE]}), *argv)
    assert read == [SETTING]


def test_a_lock_is_the_part_flag_and_the_setting():
    part = {**PART, "locked": True}
    for setting in (None, True, "True"):
        assert check_refuses(validate.check_bom_open, part, locking=setting) == (
            locked("its BOM"))
    validate.check_bom_open(part, locking="False")
    validate.check_bom_open(part, locking=False)
    validate.check_bom_open({**PART, "locked": False})


def test_targets_say_which_fields_change(capsys, parts):
    run(FakeClient(**{"bom/": [LINE]}), "part", "bom-set", "WIDGET", "--line", "451",
        "--quantity", "3", "--note", "glue it")
    assert capsys.readouterr().out.splitlines()[:3] == [
        "quantity: 2.0 -> 3.0", "note: '' -> 'glue it'",
        "target:  BOM of 401 WIDGET, line 451: quantity, note"]


# -- writes that reach the variants --------------------------------------------------------

def variants(**params):
    return [{"pk": 431}, {"pk": 432}] if params == {"ancestor": 401} else []


def test_a_test_on_a_template_part_says_how_many_variants_it_reaches(parts, capsys):
    parts(WIDGET={**TESTED, "is_template": True})
    data = {"part/": variants, "part/test-template/": [LEAK]}
    run(FakeClient(**data), "part", "template-add", "WIDGET", "--name", "Burst test",
        "--description", "d")
    run(FakeClient(**data), "part", "template-set", "WIDGET", "leaktest", "--choices",
        "pass,fail")
    # one that has no variants yet reaches none
    run(FakeClient(**{"part/test-template/": [LEAK]}), "part", "template-set", "WIDGET",
        "leaktest", "--choices", "pass,fail")
    parts(WIDGET=TESTED)
    c = FakeClient(**data)
    run(c, "part", "template-set", "WIDGET", "leaktest", "--choices", "pass,fail")
    assert targets(capsys) == [
        "target:  part 401 WIDGET-001 WIDGET: new template 'Burst test'; applies to its 2 "
        "variant(s)",
        "target:  part 401 WIDGET, template 331 'Leak test': choices; applies to its 2 "
        "variant(s)",
        "target:  part 401 WIDGET, template 331 'Leak test': choices",
        "target:  part 401 WIDGET, template 331 'Leak test': choices"]
    assert c.lists == [("part/test-template/", {"part": 401})]


def test_a_test_no_longer_required_says_which_outputs_it_lets_through(parts, capsys):
    parts(WIDGET={**TESTED, "is_template": True})
    outputs = [{"pk": 601 + n, "is_building": n < 3} for n in range(4)]
    data = {"part/": variants, "part/test-template/": [LEAK],
            "stock/": lambda **params: outputs if params == {
                "part": 401, "is_building": "true"} else []}
    for flag in ("--not-required", "--disabled"):
        run(FakeClient(**data), "part", "template-set", "WIDGET", "leaktest", flag)
    # nor are there any where none is in production
    run(FakeClient(**{**data, "stock/": []}), "part", "template-set", "WIDGET", "leaktest",
        "--disabled")
    reached = "applies to its 2 variant(s)"
    assert targets(capsys) == [
        f"target:  part 401 WIDGET, template 331 'Leak test': required; {reached}; 3 output(s) "
        "in production no longer need to pass it",
        f"target:  part 401 WIDGET, template 331 'Leak test': enabled; {reached}; 3 output(s) "
        "in production no longer need to pass it",
        f"target:  part 401 WIDGET, template 331 'Leak test': enabled; {reached}"]


def test_a_test_is_lifted_only_where_it_was_in_force():
    assert validate.lifts_test(LEAK, {"required": False}) is True
    assert validate.lifts_test(LEAK, {"enabled": False}) is True
    assert validate.lifts_test(LEAK, {"choices": "pass,fail"}) is False
    assert validate.lifts_test({**LEAK, "required": False}, {"enabled": False}) is False
    assert validate.lifts_test({**LEAK, "enabled": False}, {"required": False}) is False
    assert validate.lifts_test({**LEAK, "enabled": False}, {"enabled": True}) is False


def test_an_inherited_line_says_how_many_variants_have_it(parts, capsys):
    parts(BOLT=BOLT)
    inherited = {**LINE, "inherited": True}
    for line in (inherited, LINE):
        data = {"part/": variants, "bom/": [line]}
        run(FakeClient(**data), "part", "bom-set", "WIDGET", "--line", "451", "--quantity", "3")
        run(FakeClient(**data), "part", "substitute-add", "WIDGET", "--line", "451",
            "--substitute", "BOLT")
    run(FakeClient(**{"bom/": [inherited]}), "part", "bom-set", "WIDGET", "--line", "451",
        "--quantity", "3")
    assert targets(capsys) == [
        "target:  BOM of 401 WIDGET, line 451: quantity; its 2 variant(s) inherit the line",
        "target:  BOM of 401 WIDGET: BOLT may replace part 409 on line 451; its 2 variant(s) "
        "inherit the line",
        "target:  BOM of 401 WIDGET, line 451: quantity",
        "target:  BOM of 401 WIDGET: BOLT may replace part 409 on line 451",
        "target:  BOM of 401 WIDGET, line 451: quantity"]


# -- prices and numbers ------------------------------------------------------------------

def test_a_price_break_starts_at_one():
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "internal",
                   "--quantity", "0.5", "--price", "3") == (
        "quantity must be at least 1; the server refuses a price break below it")
    # rounded to 1 without a word by the server
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "internal",
                   "--quantity", "1.0000001", "--price", "3") == (
        "quantity 1.0000001 has more than five decimal places, the most the server holds")


def test_numbers_are_shown_in_full(capsys):
    run(FakeClient(), "part", "price-break-add", "WIDGET", "--kind", "internal",
        "--quantity", "1234567", "--price", "12345.67", "--currency", "EUR")
    run(FakeClient(), "part", "price-break-add", "WIDGET", "--kind", "internal",
        "--quantity", "1234567", "--price", "0.1234567")
    run(FakeClient(), "part", "bom-add", "WIDGET", "--part", "CHIP", "--quantity",
        "1234567")
    assert [line for line in capsys.readouterr().out.splitlines()
            if line.startswith("target:")] == [
        "target:  part 401 WIDGET: internal price 12345.67 EUR from 1234567",
        "target:  part 401 WIDGET: internal price 0.1234567 in the default currency of the server from 1234567",
        "target:  BOM of 401 WIDGET: 1234567 off of CHIP"]
    assert refusal("part", "price-break-add", "WIDGET", "--kind", "internal",
                   "--quantity", "1234567", "--price", "2",
                   data={"pricing/internal-price/": [
                       {"pk": 471, "quantity": "1234567.00000", "price": "3.000000"}]}) == (
        "part WIDGET already has an internal price break at 1234567 (pk 471); change its "
        "price in the web UI")
    run(FakeClient(**{"pricing/part/401/": {"overall_min": 12345.67,
                                            "overall_max": 1234567.0}}),
        "part", "pricing", "WIDGET")
    assert capsys.readouterr().out == (
        "part 401 WIDGET\noverall min  12345.67\noverall max  1234567\n")


@pytest.mark.parametrize("argv", [
    ["bom-add", "WIDGET", "--part", "CHIP", "--quantity", "nan"],
    ["bom-set", "WIDGET", "--line", "451", "--quantity", "inf"],
    ["set", "WIDGET", "--minimum-stock", "nan"],
    ["price-break-add", "WIDGET", "--kind", "internal", "--quantity", "nan", "--price", "1"],
    ["price-break-add", "WIDGET", "--kind", "internal", "--quantity", "1", "--price=-inf"],
])
def test_a_number_that_is_not_finite_is_not_parsed(argv, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(**full()), "part", *argv)
    assert e.value.code == 2
    assert "invalid finite_number value" in capsys.readouterr().err


# -- parameters ----------------------------------------------------------------------------

def test_a_locked_part_keeps_its_parameters(parts):
    parts(WIDGET={**PART, "locked": True})
    argv = ("part", "param-set", "WIDGET", "--name", "Colour", "--value", "red")
    assert refusal(*argv, data=parameters()) == locked("its parameters")
    assert refusal(*argv, data={**parameters(), **LOCKING}) == locked("its parameters")
    assert check_refuses(validate.check_param_set, "Colour", "red", [COLOUR], [],
                         part={"pk": 401, "name": "WIDGET", "locked": True}) == (
        locked("its parameters"))
    # the server takes the change where locking is turned off there
    assert sent(*argv, data={**parameters(), SETTING: {"value": "False"}}) == (
        "part.param-set", "POST", "parameter/",
        {"model_type": "part.part", "model_id": 401, "template": 312, "data": "red"})


@pytest.mark.parametrize("template, message", [
    ({**COLOUR, "enabled": False}, "parameter template 'Colour' is disabled; if it "
     "is in use again, enable it in the web UI first"),
    ({**COLOUR, "model_type": "company.company"},
     "parameter template 'Colour' is for company.company, not for a part"),
])
def test_a_parameter_takes_a_template_meant_for_parts(template, message):
    assert refusal("part", "param-set", "WIDGET", "--name", "Colour", "--value", "red",
                   data={"parameter/template/": [template]}) == message
    assert check_refuses(validate.check_param_set, "Colour", "red", [template], []) == message


def test_a_parameter_template_is_asked_for_by_name():
    c = FakeClient(**parameters())
    run(c, "part", "param-set", "WIDGET", "--name", "Colour", "--value", "red")
    assert c.lists == [("parameter/template/", {"name": "Colour"}),
                       ("parameter/", {"model_type": "part.part", "model_id": 401})]
    assert sent("part", "param-set", "WIDGET", "--name", "Colour", "--value", "red",
                data={"parameter/template/": [{**COLOUR, "model_type": "part.part",
                                               "enabled": True}]})[3]["template"] == 312


# -- stocktake -------------------------------------------------------------------------------

def test_a_stocktake_of_a_template_says_its_variants_get_one_too(capsys):
    def variants(**params):
        return [{"pk": 431}, {"pk": 432}] if params == {"ancestor": 401,
                                                        "active": "true"} else []
    run(FakeClient(**{"part/": variants}), "part", "stocktake", "WIDGET")
    run(FakeClient(), "part", "stocktake", "WIDGET")
    assert [line for line in capsys.readouterr().out.splitlines()
            if line.startswith("target:")] == [
        "target:  part 401 WIDGET: stocktake entry for the part and its 2 active variant(s)",
        "target:  part 401 WIDGET: stocktake entry"]


class Day(dt.date):
    @classmethod
    def today(cls):
        return cls(2003, 2, 3)


@pytest.fixture
def today(monkeypatch):
    """The command's own date is 2003-02-03."""
    monkeypatch.setattr(cmd_part, "dt", types.SimpleNamespace(date=Day,
                                                              timedelta=dt.timedelta))


def test_a_stocktake_is_not_repeated_on_the_day_of_the_last(today, capsys):
    run(FakeClient(**{"part/stocktake/": [{"pk": 160, "date": "2003-01-31"},
                                          {"pk": 161, "date": "2003-02-03"}]}),
        "part", "stocktake", "WIDGET")
    assert capsys.readouterr().out == (
        "no change: part 401 WIDGET already has a stocktake entry dated 2003-02-03; the "
        "server records one a day\n")


def test_a_stocktake_the_server_skips_is_explained(today, monkeypatch, capsys):
    # the server dates and skips by its own clock, which may be a day behind
    monkeypatch.setattr(FakeClient, "wait_seconds", 0)
    applied(monkeypatch, "part", "stocktake", "WIDGET", answer={},
            data={"part/stocktake/": [{"pk": 161, "date": "2003-02-02"}]})
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "queued; no result yet: do not send it again; check part/stocktake/",
        "note: no entry was added. The server holds one dated 2003-02-02 and records "
        "one a day by its own date, which may still be that day"]


def test_a_stocktake_that_cannot_be_read_again_is_no_failure(today, monkeypatch, capsys):
    """The server made the entry, and the read after it is for a note."""
    old, new = {"pk": 161, "date": "2003-02-02"}, {"pk": 162, "date": "2003-02-03"}
    reads = iter([[old], [old], [old, new]])  # the last is the end of the wait

    def entries(**params):
        rows = next(reads, None)
        return lost("part/stocktake/")() if rows is None else rows
    applied(monkeypatch, "part", "stocktake", "WIDGET", answer={},
            data={"part/stocktake/": entries})
    out, err_ = capsys.readouterr()
    assert (out.splitlines()[-1], err_) == (
        "applied", "waiting for the server to finish\n"
        "note: the stocktakes of part 401 WIDGET could not be read again (GET part/stocktake/: "
        "HTTP 502: Bad Gateway); what was sent stands\n")


def test_a_stocktake_long_after_the_last_is_only_queued(today, monkeypatch, capsys):
    monkeypatch.setattr(FakeClient, "wait_seconds", 0)
    applied(monkeypatch, "part", "stocktake", "WIDGET", answer={},
            data={"part/stocktake/": [{"pk": 161, "date": "2003-02-01"}]})
    assert capsys.readouterr().out.splitlines()[-1] == (
        "queued; no result yet: do not send it again; check part/stocktake/")


def test_an_inactive_part_has_no_stocktake(parts):
    parts(WIDGET={**PART, "active": False})
    message = ("part WIDGET is inactive; if it is to be used again, make it active first "
               "(`part set pk:401 --active`). The server skips an inactive part")
    assert refusal("part", "stocktake", "WIDGET") == message
    assert check_refuses(validate.check_stocktake_part,
                         {"pk": 401, "name": "WIDGET", "active": False}) == message


# -- lists a check decides on --------------------------------------------------------------

def many(url: str) -> str:
    return (f"GET {url}: the server holds 5001 records and this command reads at most "
            "5000 before it decides. Refused, because it would decide on part of them")


@pytest.mark.parametrize("argv, url", [
    (["part", "bom-add", "WIDGET", "--part", "CHIP", "--quantity", "2"], "bom/"),
    (["part", "bom-set", "WIDGET", "--line", "451", "--note", "x"], "bom/"),
    (["part", "bom-copy", "WIDGET", "--from", "CHIP"], "bom/"),
    (["part", "bom-validate", "WIDGET"], "bom/"),
    (["part", "set", "WIDGET", "--trackable"], "bom/"),
    (["part", "substitute-add", "WIDGET", "--line", "451", "--substitute", "CHIP"], "bom/"),
    (["part", "related-add", "WIDGET", "--other", "CHIP"], "part/related/"),
    (["part", "param-set", "WIDGET", "--name", "Colour", "--value", "red"],
     "parameter/template/"),
    (["part", "param-template-add", "--name", "Colour"], "parameter/template/"),
    (["part", "price-break-add", "WIDGET", "--kind", "internal", "--quantity", "1",
      "--price", "2"], "pricing/internal-price/"),
    (["part", "set-ipn", "WIDGET", "--ipn", "WIDGET-001"], "part/"),
    (["part", "stocktake", "WIDGET"], "part/stocktake/"),
    (["category", "create", "--name", "Cables", "--parent", "pk:241"], "part/category/"),
])
def test_a_check_does_not_decide_on_part_of_a_list(argv, url):
    rows = [{"pk": 7000 + n} for n in range(5001)]
    data = {**full(), "part/category/241/": CATEGORIES[0], url: rows}
    assert refusal(*argv, data=data) == many(url)


# -- what a policy is told -------------------------------------------------------------------

BOARDS_CATEGORY, SPARES_CATEGORY = CATEGORIES


@pytest.mark.parametrize("argv, data, told", [
    (["part", "bom-add", "WIDGET", "--part", "CHIP", "--quantity", "2"], {},
     {"part": PART, "child": CHIP}),
    (["part", "set-description", "WIDGET", "--description", "A better widget"], {},
     {"part": PART}),
    (["part", "set-ipn", "WIDGET", "--ipn", "WIDGET-001"], {}, {"part": PART}),
    (["part", "set-testable", "WIDGET"], {}, {"part": PART}),
    (["part", "template-add", "TESTED", "--name", "Burst test", "--description", "d"], {},
     {"part": TESTED}),
    (["part", "template-set", "TESTED", "leaktest", "--disabled"],
     {"part/test-template/": [LEAK]}, {"part": TESTED, "template": LEAK}),
    (["part", "label", "WIDGET", "CHIP", "--template", "Small"],
     {"label/template/": [{"pk": 21, "name": "Small", "enabled": True}]},
     {"items": [PART, CHIP]}),
    (["part", "param-template-add", "--name", "Colour"], {}, {}),
    (["category", "create", "--name", "Cables", "--parent", "Boards"],
     {"part/category/": CATEGORIES}, {"category": BOARDS_CATEGORY}),
    (["category", "create", "--name", "Cables", "--like", "Boards/Spares"],
     {"part/category/": CATEGORIES}, {"like": SPARES_CATEGORY}),
])
def test_what_a_policy_is_told(argv, data, told, parts):
    parts(TESTED=TESTED)
    policy = Recorder()
    run(FakeClient(policy, **data), *argv)
    (event, given), = policy.seen
    assert event == ".".join(argv[:2])
    assert {k: v for k, v in given.items()
            if k not in ("client", "args", "method", "url", "payload", "lifted")} == told


def test_a_policy_is_told_the_part_a_file_goes_on(tmp_path):
    drawing = tmp_path / "drawing.pdf"
    drawing.write_bytes(b"%PDF")
    policy = Recorder()
    run(FakeClient(policy), "part", "attach", "WIDGET", str(drawing))
    (event, given), = policy.seen
    assert (event, given["part"]) == ("part.attach", PART)


# -- numbers and categories the checks are given directly --------------------------------

@pytest.mark.parametrize("number", [float("nan"), float("inf")])
def test_the_checks_refuse_a_number_that_is_not_finite(number):
    message = f"quantity must be a finite number, got {number}"
    assert check_refuses(validate.check_bom_quantity, number, {"trackable": True}) == message
    assert check_refuses(validate.check_price_break, PART, "internal", number, 1.0,
                         []) == message
    assert check_refuses(validate.check_price_break, PART, "internal", 1.0, number,
                         []) == f"price must be a finite number, got {number}"
    assert check_refuses(validate.check_price_break, PART, "internal", 1.0, -1.0,
                         []) == "price must not be negative"


def test_a_part_does_not_go_in_a_structural_category():
    shelf = {"pk": 245, "name": "Kits", "pathstring": "Boards/Kits", "structural": True}
    message = "category Boards/Kits is structural; parts cannot be placed in it"
    data = {**full(), "part/category/245/": shelf}
    assert refusal("part", "set", "WIDGET", "--category", "pk:245", data=data) == message
    assert refusal("part", "create", "--name", "N", "--description", "d", "--category",
                   "pk:245", data=data) == message
    assert check_refuses(validate.check_part_category, shelf) == message
    validate.check_part_category({**shelf, "structural": False})


def test_an_empty_category_name_is_refused_as_empty():
    twins = [{"pk": 241, "name": "Boards", "pathstring": "Boards", "parent": None},
             {"pk": 243, "name": "boards", "pathstring": "boards", "parent": None}]
    assert refusal("category", "set", "pk:241", "--name", " ",
                   data={"part/category/": twins, "part/category/241/": twins[0]}) == (
        "name is empty; this field is not emptied by this tool")


# -- what the server would refuse or store otherwise ------------------------------------------

SHADE = {"pk": 313, "name": "Shade", "checkbox": False, "choices": "red, green ,blue"}
ONE_OF = "parameter 'Shade' takes one of red, green, blue; {!r} is not one of them"


def test_a_parameter_takes_one_of_the_choices_of_its_template():
    """The server refuses any other value, so it would pass the dry run
    and fail on --apply."""
    data = {"parameter/template/": [SHADE]}
    argv = ("part", "param-set", "WIDGET", "--name", "Shade", "--value")
    assert sent(*argv, " green ", data=data)[3] == {
        "model_type": "part.part", "model_id": 401, "template": 313, "data": "green"}
    assert refusal(*argv, "mauve", data=data) == ONE_OF.format("mauve")
    # the server compares the value as written
    assert refusal(*argv, "Red", data=data) == ONE_OF.format("Red")
    assert check_refuses(validate.check_param_set, "Shade", "mauve", [SHADE], []) == (
        ONE_OF.format("mauve"))
    # a template that takes its choices from a selection list is the server's to judge
    listed = {**SHADE, "selectionlist": 7}
    assert validate.check_param_set("Shade", "mauve", [listed], []) == ("POST", listed, None)
    assert validate.check_param_set("Colour", "mauve", [{**COLOUR, "choices": ""}], []) == (
        "POST", {**COLOUR, "choices": ""}, None)


def test_a_new_name_is_sent_as_create_would_store_it(capsys):
    """Runs of white space as one space: the name is looked for that way
    among the parts there are, and was then sent as typed."""
    assert sent("part", "set", "WIDGET", "--name", " Widget   bracket ", data=full()) == (
        "part.set", "PATCH", "part/401/", {"name": "Widget bracket"})
    capsys.readouterr()
    run(FakeClient(**full(name="Widget bracket")), "part", "set", "WIDGET", "--name",
        "Widget  bracket")
    assert capsys.readouterr().out == (
        "no change: part 401 Widget bracket already reads as given\n")
    assert refusal("part", "set", "WIDGET", "--name", " ", data=full()) == (
        "name is empty; this field is not emptied by this tool")


# -- what the server refuses beyond the assembly's own record ---------------------------

NO_DUPLICATES = {"settings/global/PART_ALLOW_DUPLICATE_IPN/": {"value": "False"}}


def test_an_ipn_is_not_shared_where_the_server_gives_none_to_two_parts(parts):
    """Its setting makes no exception for the revisions of one part."""
    parts(WIDGET=REVISION_A, REV=REVISION_B)
    data = {"part/": lambda IPN=None, **_: [REVISION_A] if IPN in (None, "W-1") else [],
            **NO_DUPLICATES}
    message = ("IPN 'W-1' is that of part 401 WIDGET rev A, and this server gives no IPN to two "
               "parts, revisions of one part included: its setting PART_ALLOW_DUPLICATE_IPN is "
               "off. If they are to share it, an administrator turns that on first")
    revision = ("part", "create", "--name", "WIDGET", "--revision-of", "WIDGET", "--revision", "C")
    assert refusal("part", "set-ipn", "REV", "--ipn", "W-1", data=data) == message
    assert refusal(*revision, "--ipn", "W-1", data=data) == message
    # an IPN that nobody has is given whatever the setting
    assert sent("part", "set-ipn", "REV", "--ipn", "W-2", data=data)[3] == {"IPN": "W-2"}
    assert sent(*revision, "--ipn", "W-2", data=data)[3]["IPN"] == "W-2"


def test_the_setting_on_shared_ipns_is_read_only_where_it_decides(parts):
    parts(WIDGET=REVISION_A)
    asked = []

    def setting():
        asked.append("read")
        return {"value": "True"}
    data = {"settings/global/PART_ALLOW_DUPLICATE_IPN/": setting, "part/": [REVISION_A]}
    run(FakeClient(**data), "part", "set-ipn", "WIDGET", "--ipn", "W-1")
    assert asked == []  # its own IPN is no other part's


def test_a_line_that_a_locked_variant_inherits_is_not_changed(parts):
    parts(BOLT=BOLT)
    red = {"pk": 410, "name": "WIDGET-RED", "locked": True}
    data = {"part/": lambda **_: [{"pk": 411, "name": "WIDGET-BLUE", "locked": False}, red],
            "bom/": [{**LINE, "inherited": True}]}
    setting = "settings/global/PART_ENABLE_LOCKING/"
    writes = (("part", "bom-set", "WIDGET", "--line", "451", "--quantity", "3"),
              ("part", "substitute-add", "WIDGET", "--line", "451", "--substitute", "BOLT"))
    for argv in writes:
        assert refusal(*argv, data=data) == (
            "part WIDGET-RED is locked, which marks a design that is not to change; a BOM line "
            "that it inherits cannot be changed. If it is to change, `part set pk:410 --unlocked` "
            "lifts the lock and --locked puts it back")
        assert sent(*argv, data={**data, setting: {"value": "False"}})[0] == f"part.{argv[1]}"
        # a line of the assembly's own is not the variant's
        assert sent(*argv, data={**data, "bom/": [LINE]})[0] == f"part.{argv[1]}"


def test_a_part_may_be_created_without_a_description(capsys):
    """As a blank cell of a parts list leaves it."""
    argv = ("part", "create", "--name", "M3 washer", "--category", "Boards", "--ipn", "HW-010")
    assert sent(*argv, data=same_name(WASHER)) == (
        "part.create", "POST", "part/", {"name": "M3 washer", "category": 242, "IPN": "HW-010"})
    assert targets(capsys) == [
        "target:  new part 'M3 washer' in category Boards, no description, IPN 'HW-010'; part(s) "
        "9 have the same name"]
    assert refusal(*argv, "--description", " ", data=same_name(WASHER)) == (
        "part description is empty")
