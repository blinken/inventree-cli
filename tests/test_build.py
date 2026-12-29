"""Build orders: what each check refuses, and what each verb reads, sends,
logs and tells a policy. Canned server answers throughout."""

import datetime as dt

import pytest

from inventree_cli import CliError
from inventree_cli import validate as v
from inventree_cli.api import Client
from inventree_cli.config import Config
from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, applied, lost, refusal, sent

TODAY = dt.date(2003, 5, 1)


def err(fn, *args, **kwargs) -> str:
    with pytest.raises(CliError) as e:
        fn(*args, **kwargs)
    return str(e.value)


# -- the checks ------------------------------------------------------------

ASSEMBLY = {"pk": 401, "name": "WIDGET", "full_name": "WIDGET", "IPN": "WIDGET-01",
            "active": True, "assembly": True, "trackable": False}


def test_a_build_is_for_a_whole_number_whatever_the_part():
    assert v.check_build_create(ASSEMBLY, 2.0, None, None, TODAY) == ""
    assert err(v.check_build_create, ASSEMBLY, 2.5, None, None, TODAY) == (
        "quantity must be a whole number, got 2.5: a build order is for whole units, and "
        "the server would store 2")
    # less than one the server refuses, having made nothing of it
    assert err(v.check_build_create, ASSEMBLY, 0.5, None, None, TODAY) == (
        "quantity must be a whole number, got 0.5: a build order is for whole units")
    assert err(v.check_build_create, {**ASSEMBLY, "trackable": True}, 2.5, None, None,
               TODAY) == "part WIDGET is trackable; quantity must be a whole number"


def test_an_empty_target_date_is_refused_not_dropped():
    assert err(v.check_build_create, ASSEMBLY, 2, "", None, TODAY) == (
        "target date must be YYYY-MM-DD, got ''")
    # one that is past is taken: the build is late, and shows as late
    assert v.check_build_create(ASSEMBLY, 2, "2003-04-28", None, TODAY) == ""


@pytest.mark.parametrize("part, message", [
    ({"active": False}, "part WIDGET is inactive; if it is to be used again, make it active first "
                        "(`part set pk:401 --active`)"),
    ({"is_template": True}, "part WIDGET is a template; build one of its variants"),
    ({"virtual": True}, "part WIDGET is virtual"),
    ({"assembly": False}, "part WIDGET is not an assembly, which a build order needs; if it is "
                          "to be built from other parts, set that flag first (`part set pk:401 "
                          "--assembly`)"),
])
def test_a_part_that_is_not_built_is_refused_with_the_way_on(part, message):
    assert err(v.check_build_create, {**ASSEMBLY, **part}, 2, None, None) == message


BUILD = {"pk": 73, "reference": "BO-0013", "status": 20, "part": 401, "part_name": "WIDGET",
         "status_text": "Production", "quantity": 5, "completed": 0, "priority": 0,
         "title": "", "destination": None, "target_date": None,
         "part_detail": {"pk": 401, "name": "WIDGET", "testable": True}}
TRACKED = {"pk": 401, "name": "WIDGET", "trackable": True}


def output(pk, serial, **over):
    return {"pk": pk, "serial": serial, "build": 73, "part": 401, "is_building": True,
            "quantity": 1.0, "status": 10, "part_detail": {"name": "WIDGET"}, **over}


def test_a_scrapped_output_leaves_room_for_its_replacement():
    """Four completed and one scrapped: the server counts neither the
    scrapped one as completed nor as in production."""
    b = {**BUILD, "completed": 4}
    done = [output(641 + n, f"Q36{n + 1}", is_building=False) for n in range(4)]
    scrapped = output(645, "Q365", is_building=False, status=65)
    assert v.check_build_add_outputs(b, TRACKED, ["Q369"], [*done, scrapped]) == 1
    assert err(v.check_build_add_outputs, b, TRACKED, ["Q369", "Q370"],
               [*done, scrapped]) == "2 serials given; BO-0013 has room for 1 more output(s)"
    making = output(646, "Q366")
    assert err(v.check_build_add_outputs, b, TRACKED, ["Q369"], [*done, scrapped, making]) == (
        "1 serials given; BO-0013 has room for 0 more output(s)")
    # more made than asked for is no room, not less than none
    assert err(v.check_build_add_outputs, {**b, "quantity": 3}, TRACKED, ["Q369"],
               [making]) == "1 serials given; BO-0013 has room for 0 more output(s)"


def test_an_output_without_serials_takes_the_room_of_its_quantity():
    trays = [output(641, None, quantity=2.0), output(642, None, quantity=1.0)]
    more = {**BUILD, "quantity": 10, "completed": 3}
    assert v.check_build_add_outputs(more, ASSEMBLY, [], trays, 4.0) == 4
    assert err(v.check_build_add_outputs, more, ASSEMBLY, [], trays, 5.0) == (
        "quantity 5 given; BO-0013 has room for 4 more piece(s)")
    assert err(v.check_build_add_outputs, more, TRACKED, list("ABCDE"), trays) == (
        "5 serials given; BO-0013 has room for 4 more output(s)")
    for bad, shown in ((0.0, "0"), (-1.0, "-1"), (2.5, "2.5")):
        assert err(v.check_build_add_outputs, more, ASSEMBLY, [], [], bad) == (
            f"--quantity must be a whole number, 1 or more, got {shown}")


def test_serials_are_asked_for_where_the_bom_holds_a_trackable_part():
    # the product being trackable does not ask for them: it can be followed by batch
    assert v.check_build_add_outputs(BUILD, TRACKED, [], [], 5.0) == 5
    assert err(v.check_build_add_outputs, BUILD, TRACKED, [], [], 5.0, ["SENSOR", "PUMP"]) == (
        "the BOM of WIDGET holds trackable parts (SENSOR, PUMP), so each output needs a serial; "
        "give --serials in place of --quantity")
    assert err(v.check_build_add_outputs, BUILD, {**TRACKED, "trackable": False}, [], [], 5.0,
               ["SENSOR"]) == (
        "the BOM of WIDGET holds trackable parts (SENSOR), so each output needs a serial; give "
        "--serials in place of --quantity, once WIDGET is itself flagged trackable (`part set "
        "pk:401 --trackable`)")
    assert err(v.check_build_add_outputs, BUILD, {**TRACKED, "trackable": False}, ["Q1"], []) == (
        "part WIDGET is not trackable, so its outputs carry no serials; give --quantity in place "
        "of --serials, or if each unit is to have a serial, set that flag first (`part set pk:401 "
        "--trackable`)")


def test_an_output_is_named_by_its_serial_or_by_what_it_is():
    assert v.output_text(Q361) == "Q361"
    assert v.output_text(output(641, "", quantity=20.0, batch="B1")) == "pk 641 (20 pieces, batch B1)"
    assert v.output_text(output(641, None, quantity=1.0, batch="")) == "pk 641 (1 piece)"


LINE = {"pk": 86, "build": 73, "part": 421, "quantity": 24.0, "allocated": 0.0,
        "consumed": 0.0, "trackable": False, "consumable": False, "optional": False,
        "allow_variants": False, "part_detail": {"name": "PEG"}}
PEGS = {"pk": 612, "part": 421, "quantity": 65.0, "allocated": 0.0, "in_stock": True,
        "status": 10, "status_text": "OK", "part_detail": {"name": "PEG"}}
DAMAGED = ("is damaged, not OK; if a recorded decision releases it, give --accept-status damaged "
           "--concession <its reference>")
UNMADE = ("One that is made is completed (`build complete-outputs`), one that failed is scrapped "
          "(`build scrap-outputs`), and one that was never made is deleted in the web UI")
BOM = {"pk": 455, "quantity": 2.0}
Q361 = output(641, "Q361")
Q362 = output(642, "Q362")
UNTESTABLE = {**BUILD, "part_detail": {"pk": 401, "name": "WIDGET", "testable": False}}


def held(*quantities):
    return [{"pk": 96 + n, "build_line": 86, "install_into": 641, "quantity": q}
            for n, q in enumerate(quantities)]


def test_a_trackable_line_is_filled_per_output_and_not_per_request():
    line = {**LINE, "trackable": True}
    one = {**PEGS, "pk": 613, "serial": "S7", "quantity": 1.0}
    # two serialised items make up the two that one unit needs
    assert v.check_build_allocate(BUILD, line, one, None, Q361, BOM) == 1.0
    assert v.check_build_allocate(BUILD, line, one, 1.0, Q361, BOM) == 1.0
    assert v.check_build_allocate(BUILD, line, one, None, Q361, BOM, held=held(1.0)) == 1.0
    assert v.check_build_allocate(BUILD, line, PEGS, None, Q361, BOM, held=held(0.5)) == 1.5
    assert err(v.check_build_allocate, BUILD, line, PEGS, 2.0, Q361, BOM, held=held(0.5)) == (
        "output Q361 takes 1.5 more on line 86 PEG (0.5 of 2 allocated, BOM 2 per unit); "
        "cannot allocate 2")
    assert err(v.check_build_allocate, BUILD, line, one, None, Q361, BOM,
               held=held(1.0, 1.0)) == (
        "output Q361 already has the 2 that line 86 PEG needs for it (BOM 2 per unit)")
    assert err(v.check_build_allocate, BUILD, line, PEGS, 3.0, {**Q361, "serial": None}, BOM) == (
        "output pk 641 takes 2 more on line 86 PEG (0 of 2 allocated, BOM 2 per unit); "
        "cannot allocate 3")


@pytest.mark.parametrize("item, asked, result", [
    ({**PEGS, "quantity": 0.3, "allocated": 0.1}, 0.2, 0.2),
    ({**PEGS, "quantity": 0.3, "allocated": 0.1}, None, 0.2),
    ({**PEGS, "quantity": 2.3, "allocated": 1.1}, 1.2, 1.2),
], ids=["asked for", "by default", "above one"])
def test_what_an_item_has_free_is_worked_out_as_the_server_does(item, asked, result):
    assert v.check_build_allocate(BUILD, LINE, item, asked, None, BOM) == result


def test_a_quantity_the_server_cannot_hold_is_refused():
    """It keeps five decimal places, and refuses a sixth once it is sent."""
    allocation = {"pk": 96, "quantity": 0.1}
    for quantity in (1.234567, 0.000001):
        message = (f"quantity {quantity:f} has more than five decimal places, the most the "
                   "server holds")
        assert err(v.check_build_allocate, BUILD, LINE, PEGS, quantity, None, BOM) == message
        assert err(v.check_build_set_allocation, BUILD, LINE, PEGS, allocation,
                   quantity) == message
    assert v.check_build_allocate(BUILD, LINE, PEGS, 1.23456, None, BOM) == 1.23456
    assert err(v.check_build_allocate, BUILD, LINE, PEGS, 0.0, None, BOM) == (
        "quantity must be positive")


def test_a_substitute_is_allocated_and_no_other_part():
    clip = {**PEGS, "part": 423, "part_detail": {"name": "CLIP"}}
    assert v.check_build_allocate(BUILD, LINE, clip, 2.0, None, BOM, substitute=True) == 2.0
    assert err(v.check_build_allocate, BUILD, LINE, clip, 2.0, None, BOM) == (
        "stock item 612 is part CLIP, line 86 needs PEG, and CLIP is not a substitute for it")


@pytest.mark.parametrize("status, ending", [
    (30, "Cancelled; allocation needs Pending or Production or On Hold"),
    (40, "Complete; allocation needs Pending or Production or On Hold")])
def test_stock_is_allocated_to_a_build_until_it_is_closed(status, ending):
    for still in (10, 20, 25):
        assert v.check_build_open({**BUILD, "status": still}) is None
    assert err(v.check_build_open, {**BUILD, "status": status}) == f"build BO-0013 is {ending}"


def test_an_allocation_is_changed_within_exact_figures():
    allocation = {"pk": 96, "quantity": 0.1}
    item = {**PEGS, "quantity": 0.3, "allocated": 0.2}
    assert v.check_build_set_allocation(BUILD, LINE, item, allocation, 0.2) is True
    line = {**LINE, "quantity": 0.3, "allocated": 0.2}
    assert v.check_build_set_allocation(BUILD, line, PEGS, allocation, 0.2) is True
    assert v.check_build_set_allocation(BUILD, line, PEGS, allocation, 0.1) is False
    assert err(v.check_build_set_allocation, BUILD, line, PEGS, allocation, 0.3) == (
        "line 86 needs 0.2 from this allocation; cannot allocate 0.3")
    assert err(v.check_build_set_allocation, BUILD, LINE, item, allocation, 0.3) == (
        "stock item 612 has 0.2 free for this allocation; cannot allocate 0.3")


def test_an_allocation_is_not_raised_on_stock_that_is_not_ok():
    allocation = {"pk": 96, "quantity": 2.0}
    line = {**LINE, "allocated": 2.0}
    damaged = {**PEGS, "allocated": 2.0, "status": 55, "status_text": "Damaged"}
    gone = {**PEGS, "allocated": 2.0, "in_stock": False}
    assert err(v.check_build_set_allocation, BUILD, line, damaged, allocation, 8.0) == (
        f"stock item 612 {DAMAGED}")
    assert v.check_build_set_allocation(BUILD, line, damaged, allocation, 8.0,
                                        accepted=55) is True
    assert err(v.check_build_set_allocation, BUILD, line, gone, allocation, 8.0) == (
        "stock item 612 is not in stock")
    # taking some of it back is always allowed
    assert v.check_build_set_allocation(BUILD, line, damaged, allocation, 1.0) is True
    assert v.check_build_set_allocation(BUILD, line, gone, allocation, 1.0) is True


@pytest.mark.parametrize("status, text", [(50, "attention"), (55, "damaged"), (85, "returned")])
def test_stock_released_by_a_recorded_decision_is_allocated(status, text):
    item = {**PEGS, "status": status}
    assert err(v.check_build_allocate, BUILD, LINE, item, 2.0, None, BOM) == (
        f"stock item 612 is {text}, not OK; if a recorded decision releases it, give "
        f"--accept-status {text} --concession <its reference>")
    assert v.check_build_allocate(BUILD, LINE, item, 2.0, None, BOM, accepted=status) == 2.0


def test_stock_no_decision_releases_is_named_by_its_state():
    """in_stock is false for it as well, which would not say why."""
    item = {**PEGS, "status": 75, "in_stock": False}
    assert err(v.check_build_allocate, BUILD, LINE, item, 2.0, None, BOM) == (
        "stock item 612 is quarantined, not OK")
    assert err(v.check_build_allocate, BUILD, LINE, item, 2.0, None, BOM, accepted=50) == (
        "stock item 612 is quarantined; only OK or attention stock is accepted here")


FINISHED = {**BUILD, "completed": 5}


def finish_line(**over):
    return {"pk": 87, "part_detail": {"name": "Wire"}, "quantity": 4.0, "allocated": 4.0,
            "consumed": 0.0, "trackable": False, "consumable": False, "optional": False,
            **over}


def test_finish_asks_of_the_lines_what_the_server_asks():
    assert v.check_build_finish(
        FINISHED, [finish_line(quantity=0.8, allocated=0.7, consumed=0.1)], []) == []
    # attrition and setup quantity are in a trackable line's quantity and in no output
    assert v.check_build_finish(FINISHED, [finish_line(quantity=5.5, allocated=0.0, consumed=5.0,
                                                       trackable=True)], []) == []
    assert v.check_build_finish(FINISHED, [finish_line(allocated=0.0, consumable=True)], []) == []


def test_a_build_is_finished_without_its_optional_lines():
    """The BOM says that they may be left out. The server is told so, as
    it counts them."""
    wire = finish_line(allocated=1.0, consumed=0.5, optional=True)
    assert v.check_build_finish(FINISHED, [finish_line(pk=86), wire], []) == [wire]
    # a line that is not optional is asked for as before, and is the one named
    assert err(v.check_build_finish, FINISHED, [finish_line(pk=86, allocated=3.0), wire], []) == (
        "lines not fully allocated: line 86 Wire 3/4. Allocate the rest with `build allocate`")


def test_a_build_with_a_line_over_allocated_is_not_finished():
    """The server refuses it, and says only that something is."""
    over = [finish_line(pk=86, allocated=6.0), finish_line(allocated=4.0, consumed=1.5),
            finish_line(pk=88, allocated=2.0, consumed=4.0, trackable=True)]
    assert err(v.check_build_finish, FINISHED, over, []) == (
        "the server does not finish a build that has more allocated than it needs: line 86 Wire "
        "has 6 allocated and needs 4 (0 consumed of 4); line 87 Wire has 4 allocated and needs "
        "2.5 (1.5 consumed of 4); line 88 Wire has 2 allocated and needs 0 (4 consumed of 4). "
        "Take the surplus off first with `build set-allocation` or `build unallocate`")
    # the server does not count a consumable line
    assert v.check_build_finish(FINISHED, [finish_line(allocated=6.0, consumable=True)], []) == []


def test_finishing_says_how_much_it_takes():
    lines = [finish_line(pk=86), finish_line(), finish_line(pk=88, trackable=True),
             finish_line(pk=89, allocated=0.0, optional=True),
             finish_line(pk=90, allocated=1.0, optional=True)]
    assert v.build_finish_text(lines[:3], [], 12) == "12 allocation(s) on 2 line(s) are consumed"
    assert v.build_finish_text(lines, lines[3:], 13) == (
        "13 allocation(s) on 3 line(s) are consumed; left short, being optional: line 89 Wire 0/4, "
        "line 90 Wire 1/4")


# one of five was scrapped
SHORT = {**BUILD, "completed": 4}


def two_each(**over):
    """A line of two for each of the five units, with its BOM line."""
    bom = {"pk": 455, "quantity": 2.0, "piece_count": 1, "attrition": 0.0,
           "setup_quantity": 0.0, "rounding_multiple": None, **over.pop("bom", {})}
    return finish_line(**{"quantity": 10.0, "allocated": 10.0, "bom_item_detail": bom, **over})


def test_a_build_is_finished_short_only_when_that_is_asked_for():
    assert err(v.check_build_finish, SHORT, [two_each()], []) == (
        "BO-0013 is short: 4 of 5 completed. Make what is missing (`build add-outputs`); if the "
        "rest will not be made, give --accept-short to finish the build without it")
    assert v.check_build_finish(SHORT, [two_each()], [], accept_short=True) == []
    assert (v.build_short(SHORT), v.build_short(FINISHED)) == (["4 of 5 completed"], [])
    # an output in production is completed or scrapped first, whatever the flag
    assert err(v.check_build_finish, SHORT, [two_each()], [Q361], accept_short=True) == (
        f"BO-0013 has 1 output(s) still in production: Q361. {UNMADE}")


def test_a_build_with_nothing_completed_is_not_finished_short():
    assert err(v.check_build_finish, BUILD, [two_each()], [], accept_short=True) == (
        "nothing has been completed on BO-0013; cancel it in the web UI")
    assert err(v.check_build_finish, BUILD, [two_each()], []) == (
        "BO-0013 is short: 0 of 5 completed. Make what is missing (`build add-outputs`); if none "
        "of it will be made, cancel BO-0013 in the web UI")


def test_a_build_finished_short_needs_stock_for_what_was_completed():
    """And not for the unit that was never made."""
    enough = [two_each(allocated=8.0), two_each(allocated=3.0, consumed=5.0),
              two_each(allocated=0.0, consumable=True), two_each(allocated=0.0, trackable=True)]
    assert v.check_build_finish(SHORT, enough, [], accept_short=True) == []
    less = [two_each(pk=86, allocated=7.0), two_each(allocated=2.0, consumed=5.5),
            two_each(pk=88, allocated=0.0, optional=True)]
    assert err(v.check_build_finish, SHORT, less, [], accept_short=True) == (
        "lines not fully allocated for the 4 completed: line 86 Wire 7/8; line 87 Wire 7.5/8. "
        "Allocate the rest with `build allocate`")
    # the flag is for outputs: a build with all of them made needs all of its stock
    assert err(v.check_build_finish, FINISHED, [two_each(allocated=8.0)], [],
               accept_short=True) == (
        "lines not fully allocated: line 87 Wire 8/10. Allocate the rest with `build allocate`")
    # more than the server takes for the whole build is refused as before
    assert err(v.check_build_finish, SHORT, [two_each(allocated=11.0)], [],
               accept_short=True) == (
        "the server does not finish a build that has more allocated than it needs: line 87 Wire "
        "has 11 allocated and needs 10 (0 consumed of 10). Take the surplus off first with "
        "`build set-allocation` or `build unallocate`")


def test_an_optional_line_left_short_needs_no_flag_for_it():
    some = two_each(pk=88, allocated=3.0, optional=True)
    lines = [two_each(), two_each(pk=86, allocated=8.0, optional=True), some]
    left_out = v.check_build_finish(SHORT, lines, [], accept_short=True)
    # measured against the four completed as well
    assert left_out == [{**some, "quantity": 8.0}]
    assert v.build_finish_text(lines, left_out, 5) == (
        "5 allocation(s) on 3 line(s) are consumed; left short, being optional: line 88 Wire 3/8")


@pytest.mark.parametrize("bom, whole, needed", [
    ({}, 10.0, "8"),
    ({"quantity": 0.1}, 0.5, "0.4"),
    ({"piece_count": 3}, 30.0, "24"),
    ({"attrition": 2.5}, 10.25, "8.2"),
    # added once, whatever is built
    ({"setup_quantity": 3.0}, 13.0, "11"),
    # rounded up last of all
    ({"attrition": 2.5, "setup_quantity": 1.0, "rounding_multiple": 6.0}, 12.0, "12"),
    ({"rounding_multiple": 3.0}, 12.0, "9"),
    # what fewer units take is not known: the BOM line gives another figure
    # for the whole build than its line has, or was not read
    ({"quantity": 3.0}, 10.0, "10"),
    ({"quantity": None}, 10.0, "10"),
], ids=["plain", "fraction", "pieces", "attrition", "setup", "all three", "multiple",
        "another figure", "no figure"])
def test_what_the_completed_units_need_is_worked_out_as_the_server_does(bom, whole, needed):
    line = two_each(quantity=whole, allocated=0.0, bom=bom)
    assert err(v.check_build_finish, SHORT, [line], [], accept_short=True) == (
        f"lines not fully allocated for the 4 completed: line 87 Wire 0/{needed}. Allocate the "
        "rest with `build allocate`")
    bare = {k: x for k, x in line.items() if k != "bom_item_detail"}
    assert err(v.check_build_finish, SHORT, [bare], [], accept_short=True) == (
        f"lines not fully allocated for the 4 completed: line 87 Wire 0/{whole:g}. Allocate the "
        "rest with `build allocate`")


def test_stock_for_units_that_were_not_made_is_named():
    """The server consumes all that is allocated."""
    lines = [two_each(pk=85, allocated=8.0), two_each(pk=86), two_each(allocated=4.0, consumed=5.0),
             two_each(pk=88, trackable=True), two_each(pk=89, consumable=True)]
    assert v.build_surplus_text(SHORT, lines) == (
        "; consumes stock for 5; 4 were completed: line 86 Wire has 10 allocated and needs 8 (0 "
        "consumed of 8); line 87 Wire has 4 allocated and needs 3 (5 consumed of 8)")
    # enough for three of the four that were not made
    one = {**BUILD, "completed": 1}
    assert v.build_surplus_text(one, [two_each(allocated=5.0)]) == (
        "; consumes stock for 3; 1 was completed: line 87 Wire has 5 allocated and needs 2 (0 "
        "consumed of 2)")
    # what was consumed ahead of completion has gone already
    assert v.build_surplus_text(SHORT, [two_each(allocated=0.0, consumed=10.0)]) == ""
    assert v.build_surplus_text(FINISHED, lines) == ""


def test_the_server_is_told_to_accept_only_what_was_found():
    """It measures the lines against the whole build, whatever was made."""
    def accepts(build, *lines):
        told = v.build_finish_payload(build, list(lines))
        assert told.pop("accept_overallocated") == "reject"
        return told

    assert accepts(FINISHED, finish_line()) == {
        "accept_unallocated": False, "accept_incomplete": False}
    assert accepts(FINISHED, finish_line(allocated=0.0, optional=True)) == {
        "accept_unallocated": True, "accept_incomplete": False}
    assert accepts(SHORT, two_each()) == {
        "accept_unallocated": False, "accept_incomplete": True}
    assert accepts(SHORT, two_each(allocated=8.0)) == {
        "accept_unallocated": True, "accept_incomplete": True}
    assert accepts(SHORT, two_each(allocated=0.0, trackable=True),
                   two_each(allocated=0.0, consumable=True)) == {
        "accept_unallocated": False, "accept_incomplete": True}


@pytest.mark.parametrize("status, message", [
    (10, "build BO-0013 is Pending; finishing it needs Production; issue it first (`build issue`)"),
    (25, "build BO-0013 is On Hold; finishing it needs Production; it was stopped on purpose. "
         "Once that is settled, `build issue` takes it off hold"),
    (30, "build BO-0013 is Cancelled; finishing it needs Production"),
    (40, "build BO-0013 is already Complete, finished 2003-04-30; there is nothing to do"),
])
def test_a_build_is_finished_from_production(status, message):
    b = {**FINISHED, "status": status, "completion_date": "2003-04-30"}
    assert err(v.check_build_finish, b, [], []) == message


def test_an_over_allocated_line_is_not_consumed_whole():
    line = {**LINE, "quantity": 10.0, "allocated": 14.0}
    assert err(v.check_build_consume, BUILD, line) == (
        "line 86 PEG has 14 allocated and needs 10 (0 consumed of 10); the server would "
        "consume all of it. Take the surplus off first with `build set-allocation` or "
        "`build unallocate`")
    assert err(v.check_build_consume, BUILD, {**line, "allocated": 5.0, "consumed": 6.0}) == (
        "line 86 PEG has 5 allocated and needs 4 (6 consumed of 10); the server would "
        "consume all of it. Take the surplus off first with `build set-allocation` or "
        "`build unallocate`")
    for sound in ({**line, "allocated": 4.0, "consumed": 6.0},
                  {**line, "quantity": 0.3, "allocated": 0.2, "consumed": 0.1},
                  {"pk": 86, "build": 73, "allocated": 4.0}):
        assert v.check_build_consume(BUILD, sound) is True
    # nothing left to consume is no refusal: the command may have been run before
    assert v.check_build_consume(BUILD, {**line, "allocated": 0.0}) is False


def test_refusals_give_the_figures_as_they_are():
    full = {**PEGS, "quantity": 10.0, "allocated": 10.0}
    assert err(v.check_build_allocate, BUILD, LINE, full, None, None, BOM) == (
        "stock item 612 has nothing free (10 less 10 allocated)")
    part_used = {**LINE, "quantity": 10.0, "consumed": 6.0, "allocated": 2.0}
    assert err(v.check_build_allocate, BUILD, part_used, PEGS, 5.0, None, BOM) == (
        "line 86 PEG needs 2 more (2 allocated, 6 consumed of 10); cannot allocate 5")
    large = {**LINE, "quantity": 200000.0}
    assert err(v.check_build_allocate, BUILD, large, {**PEGS, "quantity": 100000.5},
               100000.7, None, BOM) == (
        "stock item 612 has 100000.5 free (100000.5 less 0 allocated); cannot allocate "
        "100000.7")
    assert err(v.check_build_allocate, BUILD, {**LINE, "quantity": 1234567.25},
               {**PEGS, "quantity": 2000000.0}, 1234567.5, None, BOM) == (
        "line 86 PEG needs 1234567.25 more (0 of 1234567.25 allocated); cannot allocate "
        "1234567.5")


TEMPLATES = [{"pk": 1, "test_name": "Look over", "enabled": True, "required": True}]
TESTED = "`test add` records the result of a test once it has been made"


def result(pk, passed, date):
    return {"pk": pk, "template": 1, "result": passed, "date": date}


@pytest.mark.parametrize("results", [
    # the clocks went back between the two: the later one has the earlier wall time
    [result(1, True, "2003-10-26T01:50:00+01:00"), result(2, False, "2003-10-26T01:10:00Z")],
    [result(2, False, "2003-10-26T01:10:00Z"), result(1, True, "2003-10-26T01:50:00+01:00")],
    # a time with no zone is the server's, read as UTC
    [result(1, True, "2003-10-26T00:55:00"), result(2, False, "2003-10-26T01:10:00Z")],
    [result(1, True, None), result(2, False, "2003-10-26")],
    # two at one moment: the one recorded second
    [result(1, True, "2003-10-26T01:10:00Z"), result(2, False, "2003-10-26T01:10:00Z")],
], ids=["offsets", "offsets, newest first", "no zone", "no date", "same moment"])
def test_the_latest_result_is_the_latest_in_time(results):
    assert err(v.check_build_complete_outputs, BUILD, [Q361], TEMPLATES, {641: results}) == (
        f"outputs not tested: Q361: no pass for Look over. {TESTED}")


def test_a_later_pass_releases_an_output():
    assert v.check_build_complete_outputs(BUILD, [Q361], TEMPLATES, {641: [
        result(2, False, "2003-10-26T01:50:00+01:00"),
        result(3, True, "2003-10-26T01:10:00Z")]}) == ""


def test_an_output_with_no_serial_is_named_by_its_pk():
    bare = {**Q361, "serial": None}
    assert err(v.check_build_output, BUILD, {**bare, "build": 79}) == (
        "stock pk 641 is not an incomplete output of build BO-0013")
    assert err(v.check_build_finish, FINISHED, [], [bare, Q361]) == (
        f"BO-0013 has 2 output(s) still in production: pk 641, Q361. {UNMADE}")
    assert err(v.check_build_complete_outputs, BUILD, [bare], TEMPLATES, {}) == (
        f"outputs not tested: pk 641: no pass for Look over. {TESTED}")


def test_a_part_that_is_not_testable_has_no_templates_to_read():
    assert v.check_build_part_testable(BUILD) is True
    # left to the read
    assert v.check_build_part_testable({"pk": 73, "reference": "BO-0013", "part": 401}) is True
    assert v.check_build_part_testable(UNTESTABLE) is False


SHAKE = {"pk": 2, "test_name": "Shake", "enabled": True, "required": False}
BAKE = {"pk": 3, "test_name": "Bake", "enabled": False, "required": True}


def test_outputs_of_a_part_with_no_required_tests_are_completed_and_it_is_said():
    assert v.check_build_complete_outputs(BUILD, [Q361], [], {}) == (
        "the part has no required tests")
    assert v.check_build_complete_outputs(BUILD, [Q361], [SHAKE, BAKE], {641: []}) == (
        "the part has no required tests; 2 template(s) are optional or disabled")
    assert err(v.check_build_complete_outputs, BUILD, [{**Q361, "is_building": False}], [], {}) == (
        "stock Q361 is not an incomplete output of build BO-0013")
    assert err(v.check_build_complete_outputs, {**BUILD, "status": 10}, [Q361], [], {}) == (
        "build BO-0013 is Pending; completing outputs needs Production; issue it first "
        "(`build issue`)")


def test_a_failed_test_that_stops_nothing_is_named():
    """It may have been made optional since it failed."""
    results = {641: [{"pk": 1, "template": 2, "result": True, "date": "2003-10-01"},
                     {"pk": 2, "template": 2, "result": False, "date": "2003-10-02"},
                     {"pk": 3, "template": 3, "result": False, "date": "2003-10-02"}],
               642: [{"pk": 4, "template": 2, "result": False, "date": "2003-10-01"},
                     {"pk": 5, "template": 2, "result": True, "date": "2003-10-02"}]}
    outputs = [Q361, {**output(642, None), "quantity": 20.0}]
    assert v.failed_tests(outputs, [*TEMPLATES, SHAKE, BAKE], results) == [
        "the latest result of Shake on output Q361 is a fail; that test is not required",
        "the latest result of Bake on output Q361 is a fail; that test is disabled"]
    assert v.failed_tests(outputs, [], {}) == []


def test_a_cancelled_build_is_not_late():
    late = {"pk": 1, "status": 40, "target_date": "2003-01-10", "completion_date": "2003-02-01"}
    assert v.build_is_late(late) is True
    assert v.build_is_late({**late, "status": 30}) is False
    assert v.build_is_late({**late, "completion_date": "2003-01-10"}) is False
    assert v.build_is_late({"pk": 2, "status": 25, "target_date": "2003-01-10",
                            "completion_date": None, "overdue": True}) is True
    assert v.build_is_late({"pk": 3, "status": 20, "target_date": None}) is False


def test_a_build_is_edited_field_by_field_while_it_is_not_closed():
    assert v.check_build_set(BUILD, " Rush ", 5, 203, "2003-07-02", TODAY, responsible=7) == {
        "title": "Rush", "priority": 5, "destination": 203, "responsible": 7,
        "target_date": "2003-07-02"}
    assert v.check_build_set({**BUILD, "title": "Rush", "status": 25}, "Rush", 0, None, None,
                             TODAY) is None
    assert err(v.check_build_set, {**BUILD, "status": 30}, "Rush", None, None, None, TODAY) == (
        "build BO-0013 is Cancelled; editing it needs Pending or Production or On Hold")
    assert err(v.check_build_set, BUILD, None, -1, None, None, TODAY) == (
        "priority must not be negative")
    # a date that is past is taken, and is no change where it is there already
    assert v.check_build_set(BUILD, None, None, None, "2003-04-28", TODAY) == {
        "target_date": "2003-04-28"}
    assert v.check_build_set({**BUILD, "target_date": "2003-04-28"}, None, None, None,
                             "2003-04-28", TODAY) is None
    assert err(v.check_build_set, BUILD, None, None, None, None, TODAY) == "nothing to set"


@pytest.mark.parametrize("given", [
    {"priority": 5}, {"destination": 203}, {"target": "2003-07-02"}, {"responsible": 7}])
def test_only_the_title_of_a_complete_build_is_changed(given):
    done = {**BUILD, "status": 40}
    nothing = {"title": None, "priority": None, "destination": None, "target": None}
    assert v.check_build_set(done, **{**nothing, "title": "Rush"}) == {"title": "Rush"}
    assert err(v.check_build_set, done, **{**nothing, "title": "Rush", **given}) == (
        "build BO-0013 is Complete; only its title can still be changed")
    assert err(v.check_build_set, done, **nothing) == "nothing to set"


def test_a_build_is_issued_once():
    v.check_build_issue({**BUILD, "status": 10})
    v.check_build_issue({**BUILD, "status": 25})
    assert err(v.check_build_issue, BUILD) == (
        "build BO-0013 is already Production; there is nothing to do")
    assert err(v.check_build_issue, {**BUILD, "status": 40}) == (
        "build BO-0013 is Complete; only a Pending or On Hold build can be issued")


def test_the_outputs_named_are_each_named_once():
    assert v.output_serials(" Q361, Q362 ,") == ["Q361", "Q362"]
    assert err(v.output_serials, " , ") == "no outputs given"
    assert err(v.output_serials, "Q361,Q362,Q361") == "output Q361 is listed more than once"


def test_what_a_line_still_needs_is_what_the_server_works_out():
    assert v.build_line_needs({"quantity": 0.8, "allocated": 0.7, "consumed": 0.1}) == 0.0
    assert v.build_line_needs({"quantity": 10.0, "allocated": 2.0, "consumed": 6.0}) == 2.0
    assert v.build_line_needs({"quantity": 10.0, "allocated": 14.0, "consumed": 0.0}) == -4.0
    # more consumed than asked for leaves nothing needed, not less than nothing
    assert v.build_line_needs({"quantity": 10.0, "allocated": 1.0, "consumed": 12.0}) == -1.0
    assert v.build_line_needs({}) == 0.0


def test_the_lines_auto_allocation_works_on():
    short = {**LINE, "quantity": 8.0}
    lines = [short, {**short, "pk": 87, "optional": True}, {**short, "pk": 88, "trackable": True},
             {**short, "pk": 89, "consumable": True}, {**short, "pk": 90, "allocated": 8.0}]
    assert [ln["pk"] for ln in v.auto_allocated_lines(lines)] == [86]
    assert [ln["pk"] for ln in v.auto_allocated_lines(lines, optional=True)] == [86, 87]


def test_auto_allocation_has_something_to_take_only_from_stock_with_some_free():
    assert v.auto_allocation_has_stock([]) is False
    assert v.auto_allocation_has_stock([{**PEGS, "allocated": 65.0}]) is False
    assert v.auto_allocation_has_stock([{**PEGS, "allocated": 65.0}, PEGS]) is True


# -- the verbs -------------------------------------------------------------

SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "structural": False}
LABEL = "build BO-0013 (WIDGET, Production)"


def server(**more):
    """What every verb reads first: the build, and a place to put things."""
    return {"build/73/": BUILD, "stock/location/203/": SHELF, **more}


class Paged(FakeClient):
    """Answers a list a page at a time, as a server does, so that the real
    client's list(), list_all() and exists() decide what is read."""

    list, list_all, exists = Client.list, Client.list_all, Client.exists

    def get(self, url, /, **params):
        limit, offset = params.pop("limit", None), params.pop("offset", 0)
        answer = super().get(url, **params)
        if limit is None:
            return answer
        rows = answer or []
        return {"count": len(rows), "results": rows[offset:offset + limit]}


class Limits(FakeClient):
    """Records how many rows each list was asked for."""

    def list(self, url, /, limit=200, **params):
        vars(self).setdefault("limits", []).append((url, limit))
        return super().list(url, limit=limit, **params)


def said(capsys) -> list[str]:
    return capsys.readouterr().out.splitlines()


# create

def test_a_new_build_is_sent_as_a_whole_number(capsys):
    data = {"part/401/": ASSEMBLY}
    argv = ["build", "create", "--part", "pk:401", "--quantity"]
    assert refusal(*argv, "2.5", data=data) == (
        "quantity must be a whole number, got 2.5: a build order is for whole units, and "
        "the server would store 2")
    run(FakeClient(**data), *argv, "2")
    assert said(capsys) == [
        "target:  new build NEXT-1: 2 x WIDGET",
        "request: POST build/",
        "payload: {",
        '  "part": 401,',
        '  "reference": "NEXT-1",',
        '  "quantity": 2,',
        '  "title": "",',
        '  "responsible": 1',
        "}",
        "dry run; re-run with --apply to send"]


CODES = [{"pk": 301, "code": "PRJ-7", "description": "Anvils"},
         {"pk": 302, "code": "PRJ-8", "description": "Rockets"}]


def test_a_new_build_takes_a_project_code_by_its_code(capsys):
    data = {"part/401/": ASSEMBLY, "project-code/": CODES, "project-code/302/": CODES[1]}
    argv = ["build", "create", "--part", "pk:401", "--quantity", "1", "--project-code"]
    assert sent(*argv, "PRJ-7", data=data)[3] == {
        "part": 401, "reference": "NEXT-1", "quantity": 1, "title": "", "responsible": 1,
        "project_code": 301}
    assert said(capsys)[0] == "target:  new build NEXT-1: 1 x WIDGET, project code PRJ-7"
    assert sent(*argv, "pk:302", data=data)[3]["project_code"] == 302
    # an inactive one is taken and said, and a policy is given the record
    policy = Recorder()
    old = {**CODES[1], "active": False}
    run(FakeClient(policy, **{**data, "project-code/302/": old}), *argv, "pk:302")
    assert policy.seen[0][1]["project_code"] == old
    assert "target:  new build NEXT-1: 1 x WIDGET, project code PRJ-8 (inactive)" in said(capsys)
    assert refusal(*argv, "PRJ-9", data=data) == "project code 'PRJ-9' not found (tried as code)"
    assert refusal(*argv, "999", data=data) == (
        "project code '999' not found (tried as code or pk)")


OWNERS = {"user/owner/": [
    {"pk": 1, "owner_model": "user", "owner_id": 1, "name": "tester"},
    {"pk": 2, "owner_model": "user", "owner_id": 2, "name": "alice"},
    {"pk": 7, "owner_model": "group", "owner_id": 4, "name": "Workshop"},
    {"pk": 8, "owner_model": "group", "owner_id": 5, "name": "Stores"}]}


def test_a_build_is_given_an_owner_as_an_order_is():
    argv = ["build", "create", "--part", "pk:401", "--quantity", "1"]
    data = {"part/401/": ASSEMBLY, **OWNERS}
    site = Config(server="https://inventree.example", token="unused", log=None,
                  responsible="workshop")
    assert sent(*argv, data=data)[3]["responsible"] == 1
    assert sent(*argv, data=data, config=site)[3]["responsible"] == 7
    assert sent(*argv, "--responsible", "user:alice", data=data, config=site)[3][
        "responsible"] == 2
    assert refusal(*argv, "--responsible", "alice", data=data) == (
        "owner group 'alice' not found; groups: 'Workshop', 'Stores'; a user is given as "
        "user:alice")


def test_an_owner_is_changed_afterwards(capsys):
    data = server(**OWNERS, **{"build/73/": {**BUILD, "responsible": 8}})
    assert sent("build", "set", "pk:73", "--responsible", "Workshop", data=data) == (
        "build.set", "PATCH", "build/73/", {"responsible": 7})
    assert said(capsys)[:2] == ["responsible: 8 -> 7", f"target:  {LABEL}: responsible"]
    run(FakeClient(**data), "build", "set", "pk:73", "--responsible", "Stores")
    assert said(capsys) == ["no change: BO-0013 already reads as given"]


def test_a_target_date_that_is_past_is_said_in_the_target(capsys):
    data = server(**{"part/401/": ASSEMBLY})
    assert sent("build", "create", "--part", "pk:401", "--quantity", "1", "--target",
                "2003-04-28", data=data)[3]["target_date"] == "2003-04-28"
    assert said(capsys)[0] == (
        "target:  new build NEXT-1: 1 x WIDGET; target date 2003-04-28 is in the past")
    assert sent("build", "set", "pk:73", "--target", "2003-04-28", data=data)[3] == {
        "target_date": "2003-04-28"}
    assert said(capsys)[1] == (
        f"target:  {LABEL}: target_date; target date 2003-04-28 is in the past")


@pytest.mark.parametrize("flag, message", [
    ("--target", "target date must be YYYY-MM-DD, got ''"),
    ("--responsible", "--responsible is empty"),
    ("--project-code", "project code reference '' is empty"),
    ("--reference", "--reference is empty; leave it out to take the next in sequence"),
])
def test_an_empty_value_does_not_make_a_build_without_it(flag, message):
    policy = Recorder()
    c = FakeClient(policy, **{"part/401/": ASSEMBLY, "project-code/": CODES})
    assert refused(c, "build", "create", "--part", "pk:401", "--quantity", "1",
                   flag, "") == message
    assert policy.seen == []


def test_asking_whether_a_reference_is_in_use_warns_of_nothing(capsys):
    c = Paged(**{"part/401/": ASSEMBLY, "build/": lambda reference=None, **_: [BUILD] * 6})
    assert refused(c, "build", "create", "--part", "pk:401", "--quantity", "1",
                   "--reference", "BO-0013") == "build reference BO-0013 already exists"
    assert capsys.readouterr().err == ""


# list

BUILDS = [
    {"pk": 71, "reference": "BO-0011", "part_name": "WIDGET", "quantity": 2, "completed": 2,
     "status": 40, "status_text": "Complete", "creation_date": "2003-03-05",
     "target_date": "2003-03-20", "completion_date": "2003-04-02", "title": "late"},
    {"pk": 72, "reference": "BO-0012", "part_name": "WIDGET", "quantity": 2, "completed": 0,
     "status": 30, "status_text": "Cancelled", "creation_date": "2003-11-20",
     "target_date": "2003-12-01", "completion_date": "2003-12-09", "title": "dropped"},
]


def test_since_is_a_date_and_not_text(capsys):
    c = FakeClient(**{"build/": BUILDS})
    for bad in ("2003-1-5", "last-week", "20030105", ""):
        assert refused(c, "build", "list", "--since", bad) == (
            f"--since must be YYYY-MM-DD, got {bad!r}")
    assert c.lists == []
    # the server's filter is "after": the day before is asked for, and the
    # answer is filtered again
    run(c, "build", "list", "--since", "2003-03-06")
    assert c.lists == [("build/", {"ordering": "-reference", "created_after": "2003-03-05"})]
    assert [line.split()[0] for line in said(capsys)] == ["pk", "72"]


def test_open_builds_are_picked_out_again_here(capsys):
    held = {**BUILDS[0], "pk": 74, "status": 25, "status_text": "On Hold"}
    c = FakeClient(**{"build/": [*BUILDS, held]})
    run(c, "build", "list", "--open")
    assert c.lists == [("build/", {"ordering": "-reference", "active": "true"})]
    assert [line.split()[0] for line in said(capsys)] == ["pk", "74"]


def test_late_builds_are_looked_for_among_every_build_with_a_target_date(capsys):
    rows = [{**BUILDS[0], "pk": 1000 + n, "completion_date": "2003-03-01"} for n in range(230)]
    rows += [{**BUILDS[0], "pk": 71 + n} for n in range(3)]
    c = Paged(**{"build/": rows})
    run(c, "build", "list", "--late", "--limit", "2")
    out, err = capsys.readouterr()
    assert [line.split()[0] for line in out.splitlines()] == ["pk", "71", "72"]
    assert err == "warning: 3 results, showing 2 (raise --limit)\n"
    asked = FakeClient(**{"build/": BUILDS})
    run(asked, "build", "list", "--late")
    assert asked.lists == [("build/", {"ordering": "-reference", "has_target_date": "true"})]
    assert refusal("build", "list", "--late", data={"build/": rows * 22}) == (
        "GET build/: the server holds 5126 records and this command reads at most 5000 before "
        "it decides. Refused, because it would decide on part of them")


def test_a_cancelled_build_is_not_listed_as_late(capsys):
    run(FakeClient(**{"build/": BUILDS}), "build", "list", "--late")
    assert said(capsys) == [
        "pk  ref      part    qty  done  status    created     target      completed   title",
        "71  BO-0011  WIDGET  2    2     Complete  2003-03-05  2003-03-20  2003-04-02  late"]


def test_an_empty_part_does_not_list_every_build():
    assert refusal("build", "list", "--part", "", data={"build/": BUILDS}) == (
        "part reference '' is empty")


# outputs

def stock_of(*items):
    """A server's stock list, which answers the filters it is given."""
    def answer(build=None, serial=None, is_building=None, **_):
        return [r for r in items
                if (build is None or r.get("build") == build)
                and (serial is None or r.get("serial") == serial)
                and (is_building is None or r.get("is_building") is (is_building == "true"))]
    return answer


def test_a_scrapped_output_can_be_replaced(capsys):
    done = [output(641 + n, f"Q36{n + 1}", is_building=False) for n in range(4)]
    scrapped = output(645, "Q365", is_building=False, status=65)
    c = FakeClient(Recorder(), **server(**{
        "build/73/": {**BUILD, "completed": 4}, "part/401/": TRACKED,
        "stock/": stock_of(*done, scrapped)}))
    run(c, "build", "add-outputs", "pk:73", "--serials", "Q369")
    assert c.lists[0] == ("stock/", {"build": 73, "is_building": "true"})
    assert c.policy.seen[0][1]["payload"] == {
        "quantity": 1, "serial_numbers": "Q369", "auto_allocate": False}
    assert said(capsys)[0] == f"target:  {LABEL}: new output(s) with 1 serial(s) Q369"


def test_a_year_and_a_number_are_one_serial(capsys):
    data = server(**{"part/401/": TRACKED})
    assert sent("build", "add-outputs", "pk:73", "--serials", "2026-0015,2026-0016",
                "--batch", " B1 ", data=data)[3] == {
        "quantity": 2, "serial_numbers": "2026-0015,2026-0016", "batch_code": "B1",
        "auto_allocate": False}
    assert said(capsys)[0] == (
        f"target:  {LABEL}: new output(s) with 2 serial(s) 2026-0015, 2026-0016, batch B1")


def test_an_output_of_several_pieces_without_serials(capsys):
    argv = ["build", "add-outputs", "pk:73", "--quantity"]
    data = server(**{"part/401/": ASSEMBLY, "build/73/": {**BUILD, "quantity": 20}})
    policy = Recorder()
    c = FakeClient(policy, **data)
    run(c, *argv, "20", "--batch", "B1")
    (event, given), = policy.seen
    assert (event, given["url"], given["payload"], given["serials"]) == (
        "build.add-outputs", "build/73/create-output/",
        {"quantity": 20, "batch_code": "B1", "auto_allocate": False}, [])
    assert c.lists == [("stock/", {"build": 73, "is_building": "true"}),
                       ("bom/", {"part": 401, "sub_part_trackable": "true",
                                 "sub_part_detail": "true"})]
    assert said(capsys)[0] == f"target:  {LABEL}: one new output of 20 piece(s), batch B1"
    # a trackable product may be followed by batch, and serialised afterwards
    assert sent(*argv, "3", data={**data, "part/401/": TRACKED})[3] == {
        "quantity": 3, "auto_allocate": False}
    assert said(capsys)[0] == (
        f"target:  {LABEL}: one new output of 3 piece(s), without serials (`stock serialise` "
        "gives them later)")
    tracked = [{"pk": 455, "sub_part_detail": {"name": "SENSOR", "trackable": True}},
               {"pk": 456, "sub_part_detail": {"name": "PEG", "trackable": False}}]
    assert refusal(*argv, "3", data={**data, "part/401/": TRACKED, "bom/": tracked}) == (
        "the BOM of WIDGET holds trackable parts (SENSOR), so each output needs a serial; give "
        "--serials in place of --quantity")
    assert refusal(*argv, "3", "--batch", "", data=data) == "--batch is empty"


@pytest.mark.parametrize("argv, message", [
    (["add-outputs", "pk:73"], "one of the arguments --serials --quantity is required"),
    (["add-outputs", "pk:73", "--serials", "Q1", "--quantity", "2"],
     "argument --quantity: not allowed with argument --serials"),
    (["auto-allocate", "pk:73", "--location", "Shelf", "--any-location"],
     "argument --any-location: not allowed with argument --location"),
])
def test_flags_that_do_not_go_together(argv, message, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(), "build", *argv)
    assert e.value.code == 2
    assert message in capsys.readouterr().err


TRAY = output(641, None, quantity=20.0, batch="B1")


def test_an_output_without_a_serial_is_named_by_its_pk(capsys):
    data = server(**{"stock/": stock_of(TRAY, Q362), "stock/641/": TRAY})
    where = ["--location", "pk:203"]
    assert sent("build", "scrap-outputs", "pk:73", "--outputs", "pk:641,Q362", *where,
                "--notes", "cracked", data=data)[3]["outputs"] == [
        {"output": 641, "quantity": 20.0}, {"output": 642, "quantity": 1.0}]
    assert said(capsys)[:2] == [
        f"target:  {LABEL}: scrap output(s) pk 641 (20 pieces, batch B1), Q362 into Stores/Shelf",
        "warning: scrapping cannot be undone; allocated stock is consumed"]
    assert sent("build", "complete-outputs", "pk:73", "--outputs", "pk:641", *where,
                data=data)[3]["outputs"] == [{"output": 641}]
    assert said(capsys)[0] == (
        f"target:  {LABEL}: complete 1 output(s) pk 641 (20 pieces, batch B1) into Stores/Shelf, "
        "status OK; the part has no required tests")


def test_room_for_outputs_is_counted_over_every_output_in_production():
    making = [output(1000 + n, f"Z{n}") for n in range(800)]
    c = Paged(**server(**{"build/73/": {**BUILD, "quantity": 800}, "part/401/": TRACKED,
                          "stock/": stock_of(*making)}))
    assert refused(c, "build", "add-outputs", "pk:73", "--serials", "Y1,Y2") == (
        "2 serials given; BO-0013 has room for 0 more output(s)")


def test_a_serial_names_an_output_of_the_build_whatever_else_carries_it(capsys):
    """Serials are unique within a part: a component may have its
    output's serial."""
    mine = output(641, "1001")
    other = {"pk": 650, "serial": "1001", "part": 421, "build": None, "is_building": False,
             "part_detail": {"name": "PEG"}}
    data = server(**{"stock/": stock_of(mine, other)})
    assert sent("build", "scrap-outputs", "pk:73", "--outputs", "1001", "--location",
                "pk:203", "--notes", "cracked", data=data) == (
        "build.scrap-outputs", "POST", "build/73/scrap-outputs/",
        {"outputs": [{"output": 641, "quantity": 1.0}], "location": 203,
         "notes": "cracked", "discard_allocations": False})
    data |= {"part/test-template/": TEMPLATES,
             "stock/test/": [result(1, True, "2003-10-26T01:10:00Z")]}
    assert sent("build", "complete-outputs", "pk:73", "--outputs", "1001", "--location",
                "pk:203", data=data)[3]["outputs"] == [{"output": 641}]


A_SERIAL = ". A bare number is a serial: an output without one is named as pk:<n>"


@pytest.mark.parametrize("serial, message", [
    ("1002", "stock 1002 is not an incomplete output of build BO-0013"),
    ("pk:651", "stock 1002 is not an incomplete output of build BO-0013"),
    ("1003", f"BO-0013 has no output with serial '1003'{A_SERIAL}"),
    ("1004", f"BO-0013 has no output with serial '1004'{A_SERIAL}"),
    ("641", f"BO-0013 has no output with serial '641'{A_SERIAL}"),
    ("Q9", "BO-0013 has no output with serial 'Q9'"),
    ("pk:999", "stock item pk 999 not found"),
    ("1001,1001", "output 1001 is listed more than once"),
    ("1001,pk:641", "output pk 641 given more than once"),
], ids=["another build's", "another build's pk", "nowhere", "on two other parts",
        "the pk of an output", "no number", "no such pk", "twice", "twice, two ways"])
def test_a_serial_that_is_not_an_output_of_the_build_is_refused(serial, message):
    elsewhere = [output(651, "1002", build=79),
                 {"pk": 652, "serial": "1004", "part": 421, "build": None},
                 {"pk": 653, "serial": "1004", "part": 422, "build": None}]
    data = server(**{"stock/": stock_of(output(641, "1001"), *elsewhere),
                     "stock/641/": output(641, "1001"), "stock/651/": elsewhere[0],
                     "part/test-template/": TEMPLATES})
    for verb, more in (("scrap-outputs", ["--notes", "cracked"]), ("complete-outputs", [])):
        assert refusal("build", verb, "pk:73", "--outputs", serial, "--location", "pk:203",
                       *more, data=data) == message


def test_an_output_is_judged_on_all_of_its_results():
    """The server lists results oldest first, so a list cut short would
    leave out the latest."""
    passed = [result(1 + n, True, f"2003-10-01T10:00:{n % 60:02d}Z") for n in range(229)]
    failed = result(900, False, "2003-10-26T01:10:00Z")
    c = Paged(**server(**{"stock/": stock_of(Q361), "part/test-template/": TEMPLATES,
                          "stock/test/": [*passed, failed]}))
    assert refused(c, "build", "complete-outputs", "pk:73", "--outputs", "Q361",
                   "--location", "pk:203") == (
        f"outputs not tested: Q361: no pass for Look over. {TESTED}")


def test_every_result_of_an_output_is_asked_for():
    c = FakeClient(Recorder(), **server(**{
        "stock/": stock_of(Q361), "part/test-template/": TEMPLATES,
        "stock/test/": [result(1, True, "2003-10-26T01:10:00Z")]}))
    run(c, "build", "complete-outputs", "pk:73", "--outputs", "Q361", "--location", "pk:203")
    assert c.lists[:3] == [
        ("stock/", {"build": 73, "serial": "Q361", "part_detail": "true"}),
        ("part/test-template/", {"part": 401}),
        ("stock/test/", {"stock_item": 641})]


def test_more_results_than_can_be_read_is_a_refusal_and_not_a_guess():
    data = server(**{"stock/": stock_of(Q361), "part/test-template/": TEMPLATES,
                     "stock/test/": [result(n, True, "2003-10-01")
                                     for n in range(5001)]})
    assert refusal("build", "complete-outputs", "pk:73", "--outputs", "Q361",
                   "--location", "pk:203", data=data) == (
        "GET stock/test/: the server holds 5001 records and this command reads at most "
        "5000 before it decides. Refused, because it would decide on part of them")


def test_outputs_are_completed_untested_where_no_test_is_required(capsys):
    argv = ["build", "complete-outputs", "pk:73", "--outputs", "Q361", "--location", "pk:203"]
    # the server answers a read of the templates of such a part with an error
    c = FakeClient(Recorder(), **server(**{"build/73/": UNTESTABLE, "stock/": stock_of(Q361)}))
    run(c, *argv)
    assert [url for url, _ in c.lists] == ["stock/", "build/item/"]
    assert c.policy.seen[0][1]["payload"]["outputs"] == [{"output": 641}]
    assert [o["pk"] for o in c.policy.seen[0][1]["untested"]] == [641]
    done = f"target:  {LABEL}: complete 1 output(s) Q361 into Stores/Shelf, status OK"
    assert said(capsys)[0] == f"{done}; the part has no required tests"
    # with none that is required, a fail is still said
    c = FakeClient(**server(**{
        "stock/": stock_of(Q361), "part/test-template/": [SHAKE, BAKE],
        "stock/test/": [{"pk": 5, "template": 2, "result": False, "date": "2003-10-26"}]}))
    run(c, *argv)
    assert said(capsys)[:2] == [
        "warning: the latest result of Shake on output Q361 is a fail; that test is not required",
        f"{done}; the part has no required tests; 2 template(s) are optional or disabled"]


def test_a_policy_is_told_of_no_untested_output_where_a_test_is_required():
    c = FakeClient(Recorder(), **server(**{
        "stock/": stock_of(Q361), "part/test-template/": [{**SHAKE, "required": True}],
        "stock/test/": [{"pk": 5, "template": SHAKE["pk"], "result": True,
                         "date": "2003-10-26"}]}))
    run(c, "build", "complete-outputs", "pk:73", "--outputs", "Q361", "--location", "pk:203")
    assert c.policy.seen[0][1]["untested"] == []


def test_completing_outputs_says_which_and_logs_each(monkeypatch, capsys):
    other = Q362
    data = server(**{"stock/": stock_of(Q361, other), "part/test-template/": TEMPLATES,
                     "stock/test/": [result(1, True, "2003-10-26T01:10:00Z")],
                     "stock/641/": Q361, "stock/642/": other})
    made = {"build/73/": {**BUILD, "completed": 2},
            "stock/641/": {**Q361, "is_building": False, "location": 203},
            "stock/642/": {**other, "is_building": False, "location": 203}}
    c = applied(monkeypatch, "build", "complete-outputs", "pk:73", "--outputs", "Q361,Q362",
                "--location", "pk:203", data=data, answer={}, after=made)
    assert c.sent == [("POST", "build/73/complete/", {
        "outputs": [{"output": 641}, {"output": 642}], "location": 203,
        "status_custom_key": 10, "accept_incomplete_allocation": False, "notes": ""}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [
        ([BUILD, Q361, other], [made["build/73/"], made["stock/641/"], made["stock/642/"]])]
    out = said(capsys)
    assert out[0] == (f"target:  {LABEL}: complete 2 output(s) Q361, Q362 into Stores/Shelf, "
                      "status OK")
    assert out[-1] == "applied: pk 73, 641, 642"


@pytest.mark.parametrize("argv, step", [
    (["complete-outputs"], "complete 2 output(s) Q361, Q362 into Stores/Shelf, status OK; 3 "
                           "allocation(s) on 2 line(s) are consumed; the part has no required "
                           "tests"),
    (["scrap-outputs", "--notes", "cracked"], "scrap output(s) Q361, Q362 into Stores/Shelf")])
def test_what_goes_into_an_output_is_counted_and_logged(argv, step, monkeypatch, capsys):
    """The server takes the allocations off the build as it closes the
    output, so the log is the only list of them."""
    into = {641: [{"pk": 96, "build_line": 86, "install_into": 641},
                  {"pk": 97, "build_line": 87, "install_into": 641}],
            642: [{"pk": 98, "build_line": 86, "install_into": 642}]}
    # one allocation of another output, from a server that ignored the filter
    stray = {"pk": 99, "build_line": 88, "install_into": 643}
    urls = {pk: f"build/item/?build=73&output={pk}&limit=5000" for pk in into}
    pages = {url: {"count": len(into[pk]), "results": into[pk]} for pk, url in urls.items()}
    data = server(**{"stock/": stock_of(Q361, Q362), "stock/641/": Q361, "stock/642/": Q362,
                     "build/item/": lambda output, **_: [*into[output], stray], **pages})
    c = applied(monkeypatch, "build", argv[0], "pk:73", "--outputs", "Q361,Q362", "--location",
                "pk:203", *argv[1:], data=data, answer={})
    first = [BUILD] if argv[0] == "complete-outputs" else []
    assert c.logged[0]["before"] == [*first, Q361, Q362, *pages.values()]
    assert said(capsys)[0] == f"target:  {LABEL}: {step}"


# allocation

SENSOR = {**LINE, "trackable": True, "bom_item": 455, "part_detail": {"name": "SENSOR"}}
S7 = {"pk": 613, "serial": "S7", "part": 421, "quantity": 1.0, "allocated": 0.0,
      "in_stock": True, "status": 10, "status_text": "OK", "batch": "",
      "part_detail": {"name": "SENSOR"}}


def allocating(line, *stock, allocations=()):
    return server(**{
        "build/line/": [line], "bom/455/": BOM,
        "build/item/": list(allocations),
        "stock/": stock_of(*stock),
        **{f"stock/{s['pk']}/": s for s in stock}})


def test_a_second_item_goes_into_an_output_until_it_has_its_bom_quantity(capsys):
    argv = ["build", "allocate", "pk:73", "--line", "86", "--stock", "S7", "--output", "Q361"]
    c = FakeClient(Recorder(), **allocating(SENSOR, S7, Q361, allocations=held(1.0)))
    run(c, *argv)
    assert ("build/item/", {"build": 73, "build_line": 86, "output": 641}) in c.lists
    assert c.policy.seen[0][1]["payload"] == {
        "items": [{"build_line": 86, "stock_item": 613, "quantity": 1.0, "output": 641}]}
    assert said(capsys)[0] == (
        f"target:  {LABEL}: line 86 SENSOR <- 1 from stock S7 (SENSOR) into output "
        "stock Q361 (WIDGET)")
    full = allocating(SENSOR, S7, Q361, allocations=held(1.0, 1.0))
    assert refusal(*argv, data=full) == (
        "output Q361 already has the 2 that line 86 SENSOR needs for it (BOM 2 per unit)")
    # what another output holds is not this one's
    others = [{**al, "install_into": 642} for al in held(1.0, 1.0)]
    assert sent(*argv, data=allocating(SENSOR, S7, Q361, allocations=others))[3] == {
        "items": [{"build_line": 86, "stock_item": 613, "quantity": 1.0, "output": 641}]}


def test_bulk_stock_is_named_by_its_pk_and_batch_in_the_target(capsys):
    lot = {**PEGS, "serial": None, "batch": "LOT-7", "quantity": 2000000.0}
    line = {**LINE, "bom_item": 455, "quantity": 1500000.0}
    run(FakeClient(**allocating(line, lot)), "build", "allocate", "pk:73", "--line", "86",
        "--stock", "pk:612", "--quantity", "1234567.25")
    assert said(capsys)[0] == (
        f"target:  {LABEL}: line 86 PEG <- 1234567.25 from stock pk 612 (PEG), batch LOT-7")


def test_an_output_with_no_serial_is_named_as_a_pk_in_the_target(capsys):
    bare = {**Q361, "serial": None}
    run(FakeClient(**allocating(SENSOR, S7, bare)), "build", "allocate", "pk:73", "--line",
        "86", "--stock", "S7", "--output", "pk:641")
    assert said(capsys)[0] == (
        f"target:  {LABEL}: line 86 SENSOR <- 1 from stock S7 (SENSOR) into output "
        "stock pk 641 (WIDGET)")


CLIPS = {**PEGS, "pk": 614, "part": 423, "part_detail": {"name": "CLIP"}}


def substituting(line, bom, *stock, parts=()):
    return {**allocating(line, *stock), "bom/455/": {**BOM, **bom},
            **{f"part/{part['pk']}/": part for part in parts}}


def test_a_substitute_the_bom_lists_is_allocated_and_named(capsys):
    argv = ["build", "allocate", "pk:73", "--line", "86", "--stock", "pk:614"]
    line = {**LINE, "bom_item": 455}
    listed = {"substitutes": [{"pk": 9, "part": 423}], "sub_part_detail": {"trackable": False}}
    clip = {"pk": 423, "name": "CLIP", "trackable": False, "variant_of": None}
    assert sent(*argv, data=substituting(line, listed, CLIPS, parts=[clip]))[3] == {
        "items": [{"build_line": 86, "stock_item": 614, "quantity": 24.0}]}
    assert said(capsys)[0] == (
        f"target:  {LABEL}: line 86 PEG <- 24 from stock pk 614 (CLIP), a substitute for part "
        "421 PEG")
    no = "stock item 614 is part CLIP, line 86 needs PEG, and CLIP is not a substitute for it"
    assert refusal(*argv, data=substituting(line, {"substitutes": []}, CLIPS, parts=[clip])) == no
    # the server's rule: a substitute is trackable or not as the line's own part is
    assert refusal(*argv, data=substituting(
        line, listed, CLIPS, parts=[{**clip, "trackable": True}])) == no


@pytest.mark.parametrize("allowed", [True, False])
def test_a_variant_of_a_substitute_counts_where_the_line_allows_variants(allowed):
    argv = ["build", "allocate", "pk:73", "--line", "86", "--stock", "pk:614"]
    data = substituting(
        {**LINE, "bom_item": 455, "allow_variants": allowed},
        {"substitutes": [{"pk": 9, "part": 422}], "allow_variants": allowed}, CLIPS,
        parts=[{"pk": 423, "name": "CLIP", "variant_of": 422}, {"pk": 422, "variant_of": None}])
    if allowed:
        assert sent(*argv, data=data)[3]["items"][0]["stock_item"] == 614
    else:
        assert refusal(*argv, data=data) == (
            "stock item 614 is part CLIP, line 86 needs PEG, and CLIP is not a substitute for it")


def test_a_substitute_goes_into_an_output(capsys):
    probe = {**S7, "pk": 615, "serial": "S8", "part": 424, "part_detail": {"name": "PROBE"}}
    data = substituting(
        SENSOR, {"substitutes": [{"pk": 9, "part": 424}], "sub_part_detail": {"trackable": True}},
        probe, Q361, parts=[{"pk": 424, "name": "PROBE", "trackable": True, "variant_of": None}])
    run(FakeClient(**data), "build", "allocate", "pk:73", "--line", "86", "--stock", "S8",
        "--output", "Q361")
    assert said(capsys)[0] == (
        f"target:  {LABEL}: line 86 SENSOR <- 1 from stock S8 (PROBE), a substitute for part 421 "
        "SENSOR, into output stock Q361 (WIDGET)")


def test_the_bom_is_asked_for_substitutes_only_where_the_part_is_another():
    asked = []
    data = {**allocating({**LINE, "bom_item": 455}, PEGS),
            "bom/455/": lambda **params: asked.append(params) or BOM}
    sent("build", "allocate", "pk:73", "--line", "86", "--stock", "pk:612", data=data)
    assert asked == [{}]


def test_stock_is_allocated_under_a_recorded_decision(capsys):
    returned = {**PEGS, "status": 85}
    argv = ["build", "allocate", "pk:73", "--line", "86", "--stock", "pk:612"]
    data = allocating({**LINE, "bom_item": 455}, returned)
    assert refusal(*argv, data=data) == (
        "stock item 612 is returned, not OK; if a recorded decision releases it, give "
        "--accept-status returned --concession <its reference>")
    assert sent(*argv, "--accept-status", "Returned", "--concession", "NCR-7",
                data=data)[3]["items"][0]["quantity"] == 24.0
    assert said(capsys)[0] == "concession: NCR-7; returned stock is allocated as if OK"
    assert refusal(*argv, "--accept-status", "returned", data=data) == (
        "--accept-status and --concession go together: the status accepted and the reference of "
        "the record that says why")
    assert sent(*argv, "--accept-status", "returned", "--concession", "NCR-7",
                data=allocating({**LINE, "bom_item": 455}, PEGS))[0] == "build.allocate"
    assert said(capsys)[0] == (
        "concession: NCR-7 is not needed: none of this stock is returned")


HELD = {**BUILD, "status": 25, "status_text": "On Hold"}


def test_the_stock_of_a_build_on_hold_can_be_moved():
    data = {**allocating({**LINE, "bom_item": 455, "allocated": 2.0}, PEGS,
                         allocations=[{"pk": 96, "build_line": 86, "stock_item": 612,
                                       "install_into": None, "quantity": 2.0}]),
            "build/73/": HELD}
    line = ["--line", "86"]
    assert sent("build", "allocate", "pk:73", *line, "--stock", "pk:612", data=data)[0] == (
        "build.allocate")
    assert sent("build", "unallocate", "pk:73", *line, data=data)[0] == "build.unallocate"
    assert sent("build", "set-allocation", "pk:73", "--allocation", "96", "--quantity", "0.2",
                data={**changing(), "build/73/": HELD})[0] == "build.set-allocation"
    # the wide one waits until the build runs again
    assert refusal("build", "auto-allocate", "pk:73",
                   data={**auto([OPEN], {421: [LOOSE]}), "build/73/": HELD}) == (
        "build BO-0013 is On Hold; auto-allocation needs Pending or Production; it was stopped "
        "on purpose. Once that is settled, `build issue` takes it off hold")


@pytest.mark.parametrize("verb, more", [
    ("allocate", ["--stock", "pk:612"]), ("unallocate", []), ("consume", [])])
@pytest.mark.parametrize("line, message", [
    ("pk:x", "build line pk must be numeric, got 'x'"),
    ("pk:", "build line reference 'pk:' is empty"),
    ("pk:a:86", "build line pk must be numeric, got 'a:86'"),
    ("pk:87", "BO-0013 has no build line with pk 87"),
    ("87", "BO-0013 has no build line with pk 87. A bare number is a line's pk: to name "
           "the line by its part, use ipn:<IPN> or name:<name>"),
])
def test_a_line_that_cannot_be_read_is_refused_and_not_a_traceback(verb, more, line, message):
    data = allocating({**LINE, "bom_item": 455}, PEGS)
    assert refusal("build", verb, "pk:73", "--line", line, *more, data=data) == message


def test_a_line_is_named_by_its_part(capsys):
    data = allocating({**LINE, "bom_item": 455, "allocated": 4.0}, PEGS)
    data |= {"part/": lambda IPN=None, search=None, **_: [
        {"pk": 421, "IPN": "PEG-01", "name": "PEG"}] if "PEG-01" in (IPN, search) else []}
    assert sent("build", "consume", "pk:73", "--line", "PEG-01", data=data)[3] == {
        "lines": [{"build_line": 86}], "notes": ""}


def test_lines_past_the_first_five_hundred_are_still_found():
    lines = [{**LINE, "pk": 1000 + n, "bom_item": 455, "allocated": 4.0} for n in range(501)]
    c = Paged(Recorder(), **{**allocating(LINE, PEGS), "build/line/": lines})
    run(c, "build", "consume", "pk:73", "--line", "1500")
    assert c.policy.seen[0][1]["payload"] == {"lines": [{"build_line": 1500}], "notes": ""}


# auto-allocation

OPEN = {**LINE, "bom_item": 455, "quantity": 8.0}
LOOSE = {"pk": 605, "part": 421, "quantity": 8.0, "allocated": 0.0, "status": 10,
         "status_text": "OK"}


def auto(lines, stock):
    return server(**{"build/line/": lines, "bom/455/": {"allow_variants": False},
                     "stock/": lambda part, **_: stock.get(part, [])})


@pytest.mark.parametrize("data", [
    auto([{**OPEN, "allocated": 8.0}], {421: [LOOSE]}),
    auto([{**OPEN, "quantity": 0.8, "allocated": 0.7, "consumed": 0.1}], {421: [LOOSE]}),
    auto([OPEN], {}),
    auto([OPEN], {421: [{**LOOSE, "allocated": 8.0}]}),
    auto([{**OPEN, "trackable": True}, {**OPEN, "pk": 87, "optional": True},
          {**OPEN, "pk": 88, "consumable": True}], {421: [LOOSE]}),
], ids=["line met", "met with what is consumed", "no stock", "stock all allocated",
        "lines the server leaves alone"])
def test_auto_allocation_that_can_change_nothing_is_not_sent(data, monkeypatch, capsys):
    c = applied(monkeypatch, "build", "auto-allocate", "pk:73", data=data)
    assert c.sent == [] and c.logged == []
    assert capsys.readouterr().out == (
        "no change: BO-0013 has no line the server would allocate to: every untracked line "
        "that is not optional is fully allocated, or has no stock free in any location\n")


def test_auto_allocation_says_no_change_before_the_policy_is_asked():
    policy = Recorder()
    run(FakeClient(policy, **auto([OPEN], {})), "build", "auto-allocate", "pk:73")
    assert policy.seen == []


def test_an_empty_location_does_not_allocate_from_everywhere():
    assert refusal("build", "auto-allocate", "pk:73", "--location", "",
                   data=auto([OPEN], {421: [LOOSE]})) == "location reference '' is empty"


def task(complete, success=True):
    return {"task_id": "555", "exists": True, "pending": not complete,
            "complete": complete, "success": success, "http_status": 200}


def test_auto_allocation_says_what_it_reads_from_and_what_moved(monkeypatch, capsys):
    lines = [OPEN, {**OPEN, "pk": 87, "part_detail": {"name": "CLIP"}}]
    data = auto(lines, {421: [LOOSE]})
    after = {"background-task/555/": task(True),
             "build/line/": [{**OPEN, "allocated": 8.0}, lines[1]]}
    c = applied(monkeypatch, "build", "auto-allocate", "pk:73", "--location", "pk:203",
                data=data, answer=task(False), after=after)
    assert c.sent == [("POST", "build/73/auto-allocate/", {
        "interchangeable": False, "substitutes": False, "optional_items": False,
        "location": 203}, {})]
    out = said(capsys)
    assert out[0] == (f"target:  {LABEL}: auto-allocate 2 untracked line(s) still short, from "
                      "1 stock item(s) with quantity free under Stores/Shelf")
    assert out[-2:] == ["applied", "line 86 PEG: allocated 0 -> 8 of 8"]


def test_auto_allocation_that_moved_nothing_says_so(monkeypatch, capsys):
    """Two items with stock free: the server passes over the line unless
    told that they are interchangeable."""
    data = auto([OPEN], {421: [LOOSE, {**LOOSE, "pk": 606}]})
    applied(monkeypatch, "build", "auto-allocate", "pk:73", data=data, answer=task(True),
            after={})
    out = said(capsys)
    assert out[0] == (f"target:  {LABEL}: auto-allocate 1 untracked line(s) still short, from "
                      "2 stock item(s) with quantity free in any location")
    # not "no change", which says that nothing was sent
    assert out[-2:] == [
        "applied",
        "note: the server allocated nothing to BO-0013. It passes over a line with "
        "stock free in more than one item unless --interchangeable is given"]


def test_nothing_moved_with_interchangeable_stock_is_not_put_down_to_that(monkeypatch, capsys):
    data = auto([OPEN], {421: [LOOSE, {**LOOSE, "pk": 606}]})
    applied(monkeypatch, "build", "auto-allocate", "pk:73", "--interchangeable", data=data,
            answer=task(True), after={})
    assert said(capsys)[-1] == "note: the server allocated nothing to BO-0013"


def test_an_auto_allocation_that_cannot_be_read_back_is_no_failure(monkeypatch, capsys):
    applied(monkeypatch, "build", "auto-allocate", "pk:73", data=auto([OPEN], {421: [LOOSE]}),
            answer=task(True), after={"build/line/": lost("build/line/")})
    out, err_ = capsys.readouterr()
    assert (out.splitlines()[-1], err_) == (
        "applied", "note: BO-0013 could not be read again (GET build/line/: HTTP 502: Bad "
        "Gateway); what was sent stands\n")


def test_a_task_still_running_is_not_reported_on(monkeypatch, capsys):
    monkeypatch.setattr(Client, "wait_seconds", 0)
    data = {**auto([OPEN], {421: [LOOSE]}), "background-task/555/": task(False)}
    applied(monkeypatch, "build", "auto-allocate", "pk:73", data=data, answer=task(False))
    assert said(capsys)[-1] == (
        "queued; no result yet: do not send it again; check build/line/?build=73")


BENCH = {"pk": 204, "name": "Bench", "pathstring": "Stores/Bench", "structural": False}
FROM_BENCH = {"build/73/": {**BUILD, "take_from": 204}, "stock/location/204/": BENCH}


@pytest.mark.parametrize("flags, location, where", [
    ([], 204, "under Stores/Bench, the build's source location (--location names another, "
              "--any-location takes from anywhere)"),
    (["--location", "pk:203"], 203, "under Stores/Shelf"),
    (["--any-location"], None, "in any location"),
], ids=["the build's own", "another", "anywhere"])
def test_auto_allocation_draws_on_the_source_location_of_the_build(flags, location, where,
                                                                   capsys):
    """The server applies only the location in the request."""
    c = FakeClient(Recorder(), **{**auto([OPEN], {421: [LOOSE]}), **FROM_BENCH})
    run(c, "build", "auto-allocate", "pk:73", *flags)
    (_, given), = c.policy.seen
    assert given["payload"].get("location") == location
    assert (given["location"] or {}).get("pk") == location
    # the stock that is checked is the stock of that place
    filters = {"location": location, "cascade": True} if location else {}
    assert c.lists[-1] == ("stock/", {"part": 421, "include_variants": False, "in_stock": True,
                                      "serialized": False, "active": True, **filters})
    assert said(capsys)[0] == (
        f"target:  {LABEL}: auto-allocate 1 untracked line(s) still short, from 1 stock item(s) "
        f"with quantity free {where}")
    empty = {**auto([OPEN], {}), **FROM_BENCH}
    run(FakeClient(**empty), "build", "auto-allocate", "pk:73", *flags)
    assert said(capsys) == [
        "no change: BO-0013 has no line the server would allocate to: every untracked line that "
        f"is not optional is fully allocated, or has no stock free {where}"]


def test_a_location_can_be_left_out_of_auto_allocation(capsys):
    """The server leaves out the place and all below it, and keeps stock
    that is in no location."""
    argv = ["build", "auto-allocate", "pk:73"]
    bad = {"status": 55, "status_text": "Damaged"}
    stock = [{**LOOSE, "location": 203}, {**LOOSE, "pk": 606, "location": 204, **bad},
             {**LOOSE, "pk": 607, "location": 205, **bad}]
    below = {"pk": 205, "name": "Bin 1", "pathstring": "Stores/Bench/Bin 1", "parent": 204}
    # a server that did not know the filter would answer with every location
    data = {**auto([OPEN], {421: stock}), "stock/location/204/": BENCH,
            "stock/location/": [below, SHELF]}
    assert refusal(*argv, data=data) == (
        "auto-allocation could take stock that is not OK: pk 606 (Damaged), pk 607 (Damaged). "
        "Allocate those lines with `build allocate` first, give --location where there is none, "
        "or leave out the place it is in with --exclude-location")
    c = FakeClient(Recorder(), **data)
    run(c, *argv, "--exclude-location", "pk:204")
    assert c.policy.seen[0][1]["payload"] == {
        "interchangeable": False, "substitutes": False, "optional_items": False,
        "exclude_location": 204}
    assert ("stock/location/", {"parent": 204, "cascade": "true"}) in c.lists
    assert said(capsys)[0] == (
        f"target:  {LABEL}: auto-allocate 1 untracked line(s) still short, from 1 stock item(s) "
        "with quantity free in any location, except Stores/Bench and below it")
    nowhere = {**data, "stock/": lambda part, **_: [{**stock[1], "location": None}]}
    assert refusal(*argv, "--exclude-location", "pk:204", data=nowhere) == (
        "auto-allocation could take stock that is not OK: pk 606 (Damaged). Allocate those lines "
        "with `build allocate` first, give --location where there is none, or leave out the place "
        "it is in with --exclude-location")


def test_optional_lines_are_allocated_when_asked(capsys):
    argv = ["build", "auto-allocate", "pk:73"]
    data = auto([OPEN, {**OPEN, "pk": 87, "optional": True}], {421: [LOOSE]})
    assert sent(*argv, data=data)[3]["optional_items"] is False
    assert said(capsys)[0] == (
        f"target:  {LABEL}: auto-allocate 1 untracked line(s) still short, from 1 stock item(s) "
        "with quantity free in any location; 1 optional line(s) are left out, which --optional "
        "takes in")
    assert sent(*argv, "--optional", data=data)[3]["optional_items"] is True
    assert said(capsys)[0] == (
        f"target:  {LABEL}: auto-allocate 2 untracked line(s) still short, from 1 stock item(s) "
        "with quantity free in any location")
    run(FakeClient(**auto([OPEN], {})), *argv, "--optional")
    assert said(capsys) == [
        "no change: BO-0013 has no line the server would allocate to: every untracked line is "
        "fully allocated, or has no stock free in any location"]


# unallocate, consume, finish

def test_an_empty_output_does_not_unallocate_the_line(capsys):
    data = allocating({**LINE, "allocated": 2.0}, Q361,
                      allocations=[{"pk": 96, "build_line": 86, "install_into": None,
                                    "quantity": 2.0}])
    assert refusal("build", "unallocate", "pk:73", "--line", "86", "--output", "",
                   data=data) == "stock item reference '' is empty"
    assert refusal("build", "allocate", "pk:73", "--line", "86", "--stock", "pk:612",
                   "--output", "", data=allocating(LINE, PEGS)) == (
        "stock item reference '' is empty")


def test_consuming_logs_the_line_and_what_was_allocated_to_it(monkeypatch, capsys):
    line = {**LINE, "allocated": 4.0}
    allocations = {"count": 1, "results": [
        {"pk": 96, "build_line": 86, "stock_item": 612, "quantity": 4.0}]}
    url = "build/item/?build=73&build_line=86&limit=5000"
    data = server(**{"build/line/": [line], "build/line/86/": line, url: allocations})
    used = {"build/line/86/": {**line, "allocated": 0.0, "consumed": 4.0},
            url: {"count": 0, "results": []}}
    c = applied(monkeypatch, "build", "consume", "pk:73", "--line", "86", data=data,
                answer={}, after=used)
    assert c.sent == [("POST", "build/73/consume/",
                       {"lines": [{"build_line": 86}], "notes": ""}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [
        ([line, allocations], [used["build/line/86/"], used[url]])]
    out = said(capsys)
    assert out[0] == f"target:  {LABEL}: consume 4 allocated to line 86 PEG"
    assert out[-1] == "applied: pk 86"


def test_consuming_again_what_is_consumed_is_no_change(capsys):
    """As after a consume whose answer was lost."""
    policy = Recorder()
    data = server(**{"build/line/": [{**LINE, "consumed": 24.0}]})
    run(FakeClient(policy, **data), "build", "consume", "pk:73", "--line", "86")
    assert policy.seen == []
    assert said(capsys) == [
        "no change: line 86 PEG has nothing allocated to consume (24 consumed of 24)"]


@pytest.mark.parametrize("argv, line, query", [
    (["consume", "pk:73", "--line", "86"], {**LINE, "allocated": 4.0},
     {"build": 73, "build_line": 86}),
    (["finish", "pk:73"], finish_line(), {"build": 73}),
])
def test_a_log_entry_that_cannot_hold_every_allocation_says_so(argv, line, query, capsys):
    """The log is the only copy of what is destroyed. The write goes
    ahead: stock that was consumed can still be found by its build. Each
    of them is still read, for the state of its stock."""
    held = [{"pk": 1000 + n} for n in range(7200)]
    asked = []
    data = server(**{"build/73/": FINISHED, "build/line/": [line],
                     "build/item/": lambda **params: asked.append(params) or held})
    c = FakeClient(Recorder(), **data)
    run(c, "build", *argv)
    assert query in asked
    assert len(c.policy.seen) == 1
    assert capsys.readouterr().err == "warning: the log holds 5000 of 7200 allocations\n"
    del held[5000:]
    run(c, "build", *argv)
    assert capsys.readouterr().err == ""


def test_more_allocations_than_an_entry_holds_are_removed_all_the_same(capsys):
    """What the request takes off the line is still read whole."""
    line = {**LINE, "allocated": 7200.0, "quantity": 7200.0}
    rows = [{"pk": 1000 + n, "build_line": 86, "install_into": None, "quantity": 1.0}
            for n in range(7200)]
    c = Paged(Recorder(), **server(**{"build/line/": [line], "build/item/": rows}))
    run(c, "build", "unallocate", "pk:73", "--line", "86")
    (_, given), = c.policy.seen
    assert len(given["allocations"]) == 7200
    out, warned = capsys.readouterr()
    assert out.splitlines()[0] == (
        f"target:  {LABEL}: remove 7200 allocation(s) totalling 7200 from line 86 PEG")
    assert warned == "warning: the log holds 5000 of 7200 allocations\n"


def test_an_over_allocated_line_is_trimmed_before_it_is_consumed():
    data = server(**{"build/line/": [{**LINE, "quantity": 10.0, "allocated": 14.0}]})
    assert refusal("build", "consume", "pk:73", "--line", "86", data=data) == (
        "line 86 PEG has 14 allocated and needs 10 (0 consumed of 10); the server would "
        "consume all of it. Take the surplus off first with `build set-allocation` or "
        "`build unallocate`")


def test_finish_reads_every_line_and_every_output_still_in_production():
    lines = [finish_line(pk=1000 + n) for n in range(501)]
    lines[-1] = finish_line(pk=1500, allocated=3.0)
    c = Paged(**server(**{"build/73/": FINISHED, "build/line/": lines}))
    assert refused(c, "build", "finish", "pk:73") == (
        "lines not fully allocated: line 1500 Wire 3/4. Allocate the rest with `build allocate`")
    making = [output(2000 + n, f"Q{n}") for n in range(501)]
    c = Paged(**server(**{"build/73/": FINISHED, "stock/": making}))
    assert refused(c, "build", "finish", "pk:73").startswith(
        "BO-0013 has 501 output(s) still in production: Q0, Q1, ")


def test_finishing_logs_the_build_and_its_allocations(monkeypatch, capsys):
    allocations = {"count": 1, "results": [
        {"pk": 96, "build_line": 87, "stock_item": 612, "quantity": 4.0}]}
    url = "build/item/?build=73&limit=5000"
    data = server(**{"build/73/": FINISHED, "build/line/": [finish_line()], url: allocations,
                     "build/item/": allocations["results"]})
    closed = {"build/73/": {**FINISHED, "status": 40, "status_text": "Complete"},
              url: {"count": 0, "results": []}}
    c = applied(monkeypatch, "build", "finish", "pk:73", data=data, answer={}, after=closed)
    assert c.sent == [("POST", "build/73/finish/", {
        "accept_unallocated": False, "accept_overallocated": "reject",
        "accept_incomplete": False}, {})]
    # logged once before the wait for the build to close, and again with the outcome
    assert [e.get("task") for e in c.logged] == ["waiting", None]
    assert (c.logged[-1]["before"], c.logged[-1]["after"]) == (
        [FINISHED, allocations], [closed["build/73/"], closed[url]])
    out = said(capsys)
    assert out[:2] == [
        f"target:  {LABEL} -> Complete; 1 allocation(s) on 1 line(s) are consumed",
        "warning: the stock allocated is consumed and the build is not opened again"]
    assert out[-1] == "applied: pk 73"


def test_an_optional_line_left_out_is_accepted_by_name(capsys):
    lines = [finish_line(pk=86), finish_line(allocated=0.0, optional=True)]
    # an allocation into an output is not one that finishing consumes
    rows = [{"pk": 96}, {"pk": 97}, {"pk": 98, "install_into": 641}]
    data = server(**{"build/73/": FINISHED, "build/line/": lines,
                     "build/item/": lambda tracked=None, **_: rows[:2] if tracked == "false"
                     else rows})
    assert sent("build", "finish", "pk:73", data=data)[3] == {
        "accept_unallocated": True, "accept_overallocated": "reject", "accept_incomplete": False}
    assert said(capsys)[0] == (
        f"target:  {LABEL} -> Complete; 2 allocation(s) on 1 line(s) are consumed; left short, "
        "being optional: line 87 Wire 0/4")


def test_a_build_is_finished_short_by_the_flag(capsys):
    lines = [two_each(pk=86, allocated=8.0), two_each(),
             two_each(pk=88, allocated=0.0, optional=True)]
    asked = []

    def read(**params):
        asked.append(params)
        return lines
    data = server(**{"build/73/": SHORT, "build/line/": read,
                     "build/item/": [{"pk": 96}, {"pk": 97}, {"pk": 98}]})
    assert sent("build", "finish", "pk:73", "--accept-short", data=data) == (
        "build.finish", "POST", "build/73/finish/",
        {"accept_unallocated": True, "accept_overallocated": "reject",
         "accept_incomplete": True})
    assert said(capsys)[:2] == [
        f"target:  {LABEL} -> Complete, short: 4 of 5 completed; 3 allocation(s) on 2 line(s) are "
        "consumed; left short, being optional: line 88 Wire 0/8; consumes stock for 5; 4 were "
        "completed: line 87 Wire has 10 allocated and needs 8 (0 consumed of 8)",
        "warning: the stock allocated is consumed and the build is not opened again"]
    assert asked == [{"build": 73, "part_detail": "true", "bom_item_detail": "true"}]


def test_the_flag_is_not_needed_for_a_build_with_all_its_outputs(capsys):
    lines = [finish_line(pk=86), finish_line(allocated=0.0, optional=True)]
    data = server(**{"build/73/": FINISHED, "build/line/": lines,
                     "build/item/": [{"pk": 96}]})
    assert sent("build", "finish", "pk:73", "--accept-short", data=data)[3] == {
        "accept_unallocated": True, "accept_overallocated": "reject", "accept_incomplete": False}
    assert said(capsys)[:2] == [
        "note: --accept-short is not needed here",
        f"target:  {LABEL} -> Complete; 1 allocation(s) on 1 line(s) are consumed; left short, "
        "being optional: line 87 Wire 0/4"]


# hold, set, set-allocation

def test_holding_a_build_that_is_on_hold_is_no_change(capsys):
    policy = Recorder()
    run(FakeClient(policy, **{"build/73/": HELD}), "build", "hold", "pk:73")
    assert policy.seen == []
    assert said(capsys) == ["no change: build BO-0013 is already On Hold"]
    assert refusal("build", "hold", "pk:73", data={"build/73/": {**BUILD, "status": 40}}) == (
        "build BO-0013 is Complete; a hold needs Pending or Production")


def test_an_empty_destination_is_refused_with_the_rest():
    assert refusal("build", "set", "pk:73", "--title", "New", "--destination", "",
                   data=server()) == (
        "destination is empty; to empty the field use --clear destination")


def test_a_build_is_edited_while_it_is_open_and_not_below_no_priority(capsys):
    assert refusal("build", "set", "pk:73", "--priority", "-1", data=server()) == (
        "priority must not be negative")
    assert refusal("build", "set", "pk:73", "--priority", "5",
                   data={"build/73/": {**BUILD, "status": 40}}) == (
        "build BO-0013 is Complete; only its title can still be changed")
    run(FakeClient(**server()), "build", "set", "pk:73", "--priority", "0")
    assert capsys.readouterr().out == "no change: BO-0013 already reads as given\n"


def test_a_complete_build_is_given_a_new_title(monkeypatch, capsys):
    """Whenever a build is saved the server works its lines out again from
    the BOM, which it otherwise leaves alone once the build is closed. So
    that is said, and the lines are logged."""
    done = {**FINISHED, "status": 40, "status_text": "Complete"}
    lines = "build/line/?build=73&limit=5000"
    held, now = ({"count": 1, "results": [finish_line(quantity=q)]} for q in (4.0, 5.0))
    data = {"build/73/": done, lines: held}
    renamed = {**done, "title": "First lot"}
    c = applied(monkeypatch, "build", "set", "pk:73", "--title", "First lot", data=data,
                answer=renamed, after={"build/73/": renamed, lines: now})
    assert c.sent == [("PATCH", "build/73/", {"title": "First lot"}, {})]
    assert [(e["before"], e["after"]) for e in c.logged] == [([done, held], [renamed, now])]
    out = said(capsys)
    assert out[1] == ("target:  build BO-0013 (WIDGET, Complete): title; the server also works "
                      "out again what its lines need, from the BOM as it is now")
    assert out[-1] == "applied: pk 73"


def changing(**item):
    line = {**LINE, "quantity": 0.3, "allocated": 0.1}
    return server(**{
        "build/item/96/": {"pk": 96, "build_line": 86, "stock_item": 612, "quantity": 0.1},
        "build/line/86/": line, "stock/612/": {**PEGS, "quantity": 0.3, "allocated": 0.1,
                                               **item}})


def test_an_allocation_is_set_in_exact_figures(capsys):
    argv = ["build", "set-allocation", "pk:73", "--allocation", "96", "--quantity"]
    assert sent(*argv, "0.3", data=changing()) == (
        "build.set-allocation", "PATCH", "build/item/96/", {"quantity": 0.3})
    assert said(capsys)[0] == f"target:  {LABEL}: allocation 96 0.1 -> 0.3"
    run(FakeClient(**changing()), *argv, "0.10")
    assert capsys.readouterr().out == "no change: allocation 96 is already 0.1\n"
    damaged = changing(status=55, status_text="Damaged")
    assert refusal(*argv, "0.3", data=damaged) == f"stock item 612 {DAMAGED}"
    under = ["--accept-status", "damaged", "--concession", "NCR-7"]
    assert sent(*argv, "0.3", *under, data=damaged)[3] == {"quantity": 0.3}
    assert said(capsys)[0] == "concession: NCR-7; damaged stock is allocated as if OK"
    # less is always given back, whatever the state: nothing is released by it
    assert sent(*argv, "0.05", *under, data=damaged)[3] == {"quantity": 0.05}
    assert said(capsys)[0] == f"target:  {LABEL}: allocation 96 0.1 -> 0.05"
    assert refusal(*argv, "0.3", data={**changing(), "build/item/96/": None}) == (
        "no allocation with pk 96")


@pytest.mark.parametrize("argv", [
    ["build", "create", "--part", "pk:401", "--quantity", "nan"],
    ["build", "allocate", "pk:73", "--line", "86", "--stock", "pk:612", "--quantity", "inf"],
    ["build", "set-allocation", "pk:73", "--allocation", "96", "--quantity", "1e999"],
])
def test_a_quantity_is_a_finite_number(argv, capsys):
    with pytest.raises(SystemExit) as e:
        run(FakeClient(), *argv)
    assert e.value.code == 2
    assert f"argument --quantity: invalid finite_number value: '{argv[-1]}'" in (
        capsys.readouterr().err)


# what a policy is told

ALLOCATION = {"pk": 96, "build_line": 86, "install_into": None, "quantity": 2.0}
TOLD = [
    (["allocate", "pk:73", "--line", "86", "--stock", "pk:612"],
     allocating({**LINE, "bom_item": 455}, PEGS),
     {"build": BUILD, "line": {**LINE, "bom_item": 455}, "item": PEGS, "outputs": []}),
    (["allocate", "pk:73", "--line", "86", "--stock", "S7", "--output", "Q361"],
     allocating(SENSOR, S7, Q361),
     {"build": BUILD, "line": SENSOR, "item": S7, "outputs": [Q361]}),
    (["unallocate", "pk:73", "--line", "86"],
     allocating({**LINE, "allocated": 2.0}, allocations=[ALLOCATION]),
     {"build": BUILD, "line": {**LINE, "allocated": 2.0}, "allocations": [ALLOCATION],
      "outputs": []}),
    (["auto-allocate", "pk:73"], auto([OPEN], {421: [LOOSE]}),
     {"build": BUILD, "location": None}),
    (["auto-allocate", "pk:73", "--location", "pk:203"], auto([OPEN], {421: [LOOSE]}),
     {"build": BUILD, "location": SHELF}),
    (["complete-outputs", "pk:73", "--outputs", "Q361", "--location", "pk:203"],
     server(**{"stock/": stock_of(Q361), "part/test-template/": TEMPLATES,
               "stock/test/": [result(1, True, "2003-10-26T01:10:00Z")]}),
     {"build": BUILD, "outputs": [Q361], "location": SHELF, "untested": []}),
    (["finish", "pk:73"], server(**{"build/73/": FINISHED}), {"build": FINISHED}),
    (["create", "--part", "pk:401", "--quantity", "1"], {"part/401/": ASSEMBLY},
     {"part": ASSEMBLY}),
    (["create", "--part", "pk:401", "--quantity", "1", "--project-code", "PRJ-7"],
     {"part/401/": ASSEMBLY, "project-code/": CODES},
     {"part": ASSEMBLY, "project_code": CODES[0]}),
    (["attach", "pk:73", __file__], server(), {"build": BUILD}),
    (["label", "pk:73", "--template", "Tag"],
     server(**{"label/template/": [{"pk": 9, "name": "Tag", "enabled": True}]}),
     {"builds": [BUILD]}),
]


@pytest.mark.parametrize("argv, data, records", TOLD, ids=[
    "allocate", "allocate into an output", "unallocate", "auto-allocate",
    "auto-allocate from a location", "complete-outputs", "finish", "create",
    "create for a project", "attach", "label"])
def test_what_a_policy_is_told_of_a_build_write(argv, data, records, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    policy = Recorder()
    run(FakeClient(policy, **data), "build", *argv)
    (event, given), = policy.seen
    assert event == f"build.{argv[0]}"
    for name in ("client", "args", "method", "url", "payload", "lifted"):
        del given[name]
    assert given == records


# reading

def test_the_read_verbs_take_the_limit_given(capsys):
    for limit, asked in ((None, 500), ("2000", 2000), ("20", 20)):
        c = Limits(**server(**{"part/401/": ASSEMBLY}))
        more = ["--limit", limit] if limit else []
        run(c, "build", "lines", "pk:73", *more)
        run(c, "build", "allocations", "pk:73", *more)
        run(c, "build", "show", "pk:73", *more)
        assert [(url, n) for url, n in c.limits if url != "note/"] == [
            ("build/line/", asked), ("build/item/", asked), ("stock/", asked)]


def test_the_help_says_what_each_verb_takes(capsys):
    from inventree_cli.__main__ import build_parser
    with pytest.raises(SystemExit):
        build_parser().parse_args(["build", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "list list build orders" in text
    assert "issue issue a Pending or On Hold build order to Production (write)" in text
    assert "set-notes replace the notes, or add to them (write)" in text
    assert ("auto-allocate let the server allocate the untracked lines still short from "
            "available stock (write)") in text
    with pytest.raises(SystemExit):
        build_parser().parse_args(["build", "create", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--target TARGET target completion date YYYY-MM-DD" in text
    assert "--project-code PROJECT_CODE project code, or its pk as pk:<n>" in text


# -- an output named by a serial that something else carries ------------------

def test_two_outputs_of_one_build_with_one_serial_are_refused():
    twins = [output(641, "1001"), output(642, "1001")]
    data = server(**{"stock/": stock_of(*twins)})
    assert refusal("build", "scrap-outputs", "pk:73", "--outputs", "1001", "--location",
                   "pk:203", "--notes", "cracked", data=data) == (
        "BO-0013 has 2 outputs with serial '1001' (pk 641, 642)")


def test_the_output_of_an_allocation_is_looked_for_among_the_builds_own():
    """Serials are unique within a part: the component may carry the
    serial of the output it goes into."""
    component = {**S7, "serial": "Q361"}
    data = allocating(SENSOR, component, Q361, allocations=held(1.0))
    assert sent("build", "allocate", "pk:73", "--line", "86", "--stock", "pk:613",
                "--output", "Q361", data=data)[3] == {
        "items": [{"build_line": 86, "stock_item": 613, "quantity": 1.0, "output": 641}]}
    c = FakeClient(Recorder(), **data)
    run(c, "build", "unallocate", "pk:73", "--line", "86", "--output", "Q361")
    assert c.policy.seen[0][1]["payload"] == {"build_line": 86, "output": 641}
    assert ("stock/", {"serial": "Q361", "part_detail": "true", "build": 73}) in c.lists


# -- expired stock ---------------------------------------------------------------

NO_EXPIRED_BUILD = {"settings/global/STOCK_ENABLE_EXPIRY/": {"value": True},
                    "settings/global/STOCK_ALLOW_EXPIRED_BUILD/": {"value": False}}
STALE = {"expiry_date": "2003-01-01"}
OFF = "expired on 2003-01-01 (STOCK_ALLOW_EXPIRED_BUILD is off)"
ALLOCATED_STALE = ("allocated stock has expired: stock item 612 expired on 2003-01-01 "
                   "(STOCK_ALLOW_EXPIRED_BUILD is off). Take it off the build before it is "
                   "consumed")


def test_expired_stock_is_allocated_only_where_the_server_allows_it():
    old = {**PEGS, **STALE}
    assert v.check_build_allocate(BUILD, LINE, old, 2.0, None, BOM) == 2.0
    # good until the end of its date
    today = {**PEGS, "expiry_date": "2003-05-01"}
    assert v.check_build_allocate(BUILD, LINE, today, 2.0, None, BOM, unexpired_on=TODAY) == 2.0
    assert err(v.check_build_allocate, BUILD, LINE, {**PEGS, "expiry_date": "2003-04-30"}, 2.0,
               None, BOM, unexpired_on=TODAY) == (
        "stock item 612 expired on 2003-04-30 (STOCK_ALLOW_EXPIRED_BUILD is off)")
    line = {**LINE, "quantity": 4.0, "allocated": 1.0}
    allocation = {"pk": 96, "quantity": 1.0}
    assert err(v.check_build_set_allocation, BUILD, line, old, allocation, 2.0,
               unexpired_on=TODAY) == f"stock item 612 {OFF}"
    # taking some of it back is always allowed
    assert v.check_build_set_allocation(BUILD, line, old, allocation, 0.5,
                                        unexpired_on=TODAY) is True
    v.check_auto_allocate([{**LOOSE, **STALE}])
    v.check_auto_allocate([{**LOOSE, **STALE, "allocated": 8.0}], unexpired_on=TODAY)
    assert err(v.check_auto_allocate, [{**LOOSE, **STALE}, LOOSE], unexpired_on=TODAY) == (
        "auto-allocation could take expired stock: pk 605 (expired on 2003-01-01); "
        "STOCK_ALLOW_EXPIRED_BUILD is off. Allocate those lines with `build allocate` first, "
        "give --location where there is none, or leave out the place it is in with "
        "--exclude-location")


def test_stock_that_expired_after_it_was_allocated_is_not_consumed():
    """The server consumes whatever is allocated."""
    rows = [{"pk": 96, "stock_item": 612, "stock_item_detail": {**PEGS, **STALE}},
            {"pk": 97, "stock_item": 613, "stock_item_detail": S7},
            {"pk": 98, "stock_item": 612, "stock_item_detail": {**PEGS, **STALE}}]
    v.check_build_stock_unexpired(rows, None)
    v.check_build_stock_unexpired(rows[1:2], TODAY)
    assert err(v.check_build_stock_unexpired, rows, TODAY) == ALLOCATED_STALE


CONSUMING = {**LINE, "allocated": 4.0}
STALE_ROW = {"pk": 96, "build_line": 86, "stock_item": 612, "install_into": None,
             "quantity": 4.0, "stock_item_detail": {**PEGS, **STALE}}


@pytest.mark.parametrize("argv, data, message", [
    (["allocate", "pk:73", "--line", "86", "--stock", "pk:612"],
     allocating({**LINE, "bom_item": 455}, {**PEGS, **STALE}), f"stock item 612 {OFF}"),
    (["set-allocation", "pk:73", "--allocation", "96", "--quantity", "0.3"],
     changing(**STALE), f"stock item 612 {OFF}"),
    (["auto-allocate", "pk:73"], auto([OPEN], {421: [{**LOOSE, **STALE}]}),
     "auto-allocation could take expired stock: pk 605 (expired on 2003-01-01); "
     "STOCK_ALLOW_EXPIRED_BUILD is off. Allocate those lines with `build allocate` first, "
     "give --location where there is none, or leave out the place it is in with "
     "--exclude-location"),
    (["consume", "pk:73", "--line", "86"],
     server(**{"build/line/": [CONSUMING], "build/item/": [STALE_ROW]}), ALLOCATED_STALE),
    (["finish", "pk:73"],
     server(**{"build/73/": FINISHED, "build/line/": [finish_line()],
               "build/item/": [STALE_ROW]}), ALLOCATED_STALE),
    (["complete-outputs", "pk:73", "--outputs", "Q361", "--location", "pk:203"],
     server(**{"stock/": stock_of(Q361), "part/test-template/": TEMPLATES,
               "stock/test/": [result(1, True, "2003-10-26T01:10:00Z")],
               "build/item/": [{**STALE_ROW, "install_into": 641}]}), ALLOCATED_STALE),
], ids=["allocate", "set-allocation", "auto-allocate", "consume", "finish",
        "complete-outputs"])
def test_the_server_setting_against_building_with_expired_stock_is_held_to(argv, data, message):
    assert sent("build", *argv, data=data)[0] == f"build.{argv[0]}"
    assert refusal("build", *argv, data={**data, **NO_EXPIRED_BUILD}) == message


# the state and the quantity of stock that was allocated some time ago

def row(pk, into=None, quantity=5.0, build_line=86, **item):
    """An allocation of `quantity` from stock item `pk`, as it is now."""
    return {"pk": 96 + pk, "build_line": build_line, "stock_item": pk, "install_into": into,
            "quantity": quantity, "stock_item_detail": {**PEGS, "pk": pk, **item}}


def using(verb, *rows):
    """A step that consumes these allocations: its command line, and what
    the server answers."""
    if verb == "complete-outputs":
        return (["complete-outputs", "pk:73", "--outputs", "Q361", "--location", "pk:203"],
                server(**{"stock/": stock_of(Q361), "build/73/": UNTESTABLE,
                          "build/item/": [{**r, "install_into": 641} for r in rows]}))
    data = {"build/item/": list(rows), "build/line/": [{**LINE, "allocated": 5.0,
                                                        "quantity": 5.0}]}
    if verb == "finish":
        return ["finish", "pk:73"], server(**{"build/73/": FINISHED, **data})
    return ["consume", "pk:73", "--line", "86"], server(**data)


STEPS = {"consume": "line 86 PEG", "finish": "this build", "complete-outputs": "these outputs"}
OFF_IT = "Take it off the build with `build unallocate`"
LOWER = f"{OFF_IT}, or lower the allocation with `build set-allocation`"


@pytest.mark.parametrize("verb", STEPS)
def test_stock_that_holds_less_than_is_allocated_is_not_consumed(verb):
    """`stock count` records what is there. The server consumes that much,
    and closes a build for good as if it had been all of it."""
    to = STEPS[verb]
    argv, data = using(verb, row(605), row(606))
    data["build/item/"][0]["stock_item_detail"]["quantity"] = 3.0
    cure = OFF_IT if verb == "complete-outputs" else LOWER
    assert refusal("build", *argv, data=data) == (
        "cannot consume the stock allocated: stock pk 605 holds 3, less than the 5 allocated to "
        f"{to}. {cure}")
    # there is nothing left to lower an allocation to
    argv, data = using(verb, row(605), row(606))
    data["build/item/"][0]["stock_item_detail"]["quantity"] = 0.0
    assert refusal("build", *argv, data=data) == (
        "cannot consume the stock allocated: stock pk 605 holds 0, less than the 5 allocated to "
        f"{to}. {OFF_IT}")
    # two allocations of one item are added up
    argv, data = using(verb, row(605, quantity=3.0), row(605, quantity=2.0))
    for held_ in data["build/item/"]:
        held_["stock_item_detail"]["quantity"] = 4.0
    assert refusal("build", *argv, data=data) == (
        "cannot consume the stock allocated: stock pk 605 holds 4, less than the 5 allocated to "
        f"{to}. {cure}")


@pytest.mark.parametrize("verb", STEPS)
@pytest.mark.parametrize("status, text", [(75, "Quarantined"), (65, "Rejected"), (70, "Lost"),
                                          (60, "Destroyed")])
def test_stock_set_aside_after_it_was_allocated_is_not_consumed(verb, status, text):
    argv, data = using(verb, row(605, status=status, status_text=text),
                       row(606, status=status, status_text=text, serial="S9"), row(607))
    assert refusal("build", *argv, data=data) == (
        f"cannot consume the stock allocated: stock pk 605 is {text}; S9 is {text}. {OFF_IT}")


def test_the_state_of_what_is_consumed_is_said_where_it_is_not_ok(capsys):
    """A concession may have released it when it was allocated, and is not
    asked for again."""
    rows = [row(605, status=55, status_text="Damaged"), row(606),
            row(607, status=50, status_text="Attention"),
            row(608, status=55, status_text="Damaged")]
    states = ", 1 of them Attention, 2 of them Damaged"
    told = {"consume": f": consume 5 allocated to line 86 PEG, 4 allocation(s){states}",
            "finish": f" -> Complete; 4 allocation(s) on 1 line(s) are consumed{states}",
            "complete-outputs": ": complete 1 output(s) Q361 into Stores/Shelf, status OK; 4 "
                                f"allocation(s) on 1 line(s) are consumed{states}; the part has no "
                                "required tests"}
    for verb, step in told.items():
        argv, data = using(verb, *rows)
        assert sent("build", *argv, data=data)[0] == f"build.{verb}"
        assert said(capsys)[0] == f"target:  {LABEL}{step}"


def test_an_output_with_rejected_stock_in_it_can_be_scrapped():
    data = using("complete-outputs", row(605, status=65, status_text="Rejected"))[1]
    assert sent("build", "scrap-outputs", "pk:73", "--outputs", "Q361", "--location", "pk:203",
                "--notes", "cracked", data=data)[2] == "build/73/scrap-outputs/"


def test_what_is_consumed_is_read_with_its_stock():
    c = FakeClient(**using("consume", row(605))[1])
    run(c, "build", "consume", "pk:73", "--line", "86")
    assert c.lists[1:] == [
        ("build/item/", {"build": 73, "build_line": 86, "stock_detail": "true"})]
    # what went into an output was consumed as that was completed
    c = FakeClient(**using("finish", row(605))[1])
    run(c, "build", "finish", "pk:73")
    assert c.lists[2:] == [
        ("build/item/", {"build": 73, "tracked": "false", "stock_detail": "true"})]


# what the server compares with the rest of the record

def test_a_variant_that_is_tracked_otherwise_is_not_allocated():
    argv = ["build", "allocate", "pk:73", "--line", "86", "--stock", "pk:614"]
    line = {**LINE, "bom_item": 455, "allow_variants": True}
    of = {"pk": 421, "name": "PEG", "variant_of": None}

    def data(trackable):
        return substituting(line, {}, CLIPS, parts=[
            {"pk": 423, "name": "CLIP", "variant_of": 421, "trackable": trackable}, of])
    assert refusal(*argv, data=data(True)) == (
        "part CLIP is trackable and PEG, of which it is a variant, is not; the server takes a "
        "variant only where the two agree")
    assert sent(*argv, data=data(False))[3]["items"][0]["stock_item"] == 614


def test_a_target_before_the_start_date_is_refused():
    started = {"build/73/": {**BUILD, "start_date": "2027-02-01", "target_date": "2027-03-01"}}
    argv = ["build", "set", "pk:73", "--target"]
    assert refusal(*argv, "2027-01-31", data=started) == (
        "target date 2027-01-31 is before the start date 2027-02-01 of BO-0013; change the start "
        "date in the web UI first")
    assert sent(*argv, "2027-02-01", data=started)[3] == {"target_date": "2027-02-01"}


def test_a_build_is_shown_with_what_its_set_verb_changes(capsys):
    shown = {**BUILD, "target_date": "2003-07-02", "priority": 3, "destination": 203,
             "responsible": 62, "responsible_detail": {"pk": 62, "name": "Assembly"}}
    run(FakeClient(**server(**{"build/73/": shown})), "build", "show", "pk:73")
    out = said(capsys)
    assert out[7:13] == [
        "created      ", "target       2003-07-02", "completion   ", "priority     3",
        "responsible  Assembly", "destination  Stores/Shelf"]
    run(FakeClient(**server()), "build", "show", "pk:73")
    assert said(capsys)[12] == "destination  "


def test_auto_allocation_with_substitutes_draws_on_their_stock_too(capsys):
    data = {**auto([OPEN], {421: [LOOSE], 423: [{**LOOSE, "pk": 606, "part": 423}]}),
            "bom/substitute/": [{"pk": 9, "bom_item": 455, "part": 423}]}
    assert sent("build", "auto-allocate", "pk:73", "--substitutes", data=data)[3] == {
        "interchangeable": False, "substitutes": True, "optional_items": False}
    assert said(capsys)[0] == (
        f"target:  {LABEL}: auto-allocate 1 untracked line(s) still short, from 2 stock item(s) "
        "with quantity free in any location")
