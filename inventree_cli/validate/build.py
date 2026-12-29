"""Build orders."""

import datetime as dt
import math
from bisect import bisect_left
from collections.abc import Collection
from decimal import Decimal
from functools import partial

from .. import CliError
from ..output import plain
from ..output import quantity as qty
from .common import (BUILD_STATUS, COUNTED, STOCK_STATUS, Clearable, allocated_name,
                     already_done, check_field_changes, check_line_quantity, check_short,
                     check_status, check_whole, exact, expired, flag_first, free, full_name,
                     inactive_part, is_late, iso_date, issue_first, not_ok, results_of,
                     new_target, short_items, state_text, tracked_alike, tracked_apart)


# The codes of BUILD_STATUS, and the sets of them a verb asks for.
BUILD_PENDING, BUILD_PRODUCTION, BUILD_ON_HOLD, BUILD_CANCELLED, BUILD_COMPLETE = (
    10, 20, 25, 30, 40)
BUILD_OPEN = {BUILD_PENDING, BUILD_PRODUCTION}  # not closed and not on hold
BUILD_ISSUABLE = {BUILD_PENDING, BUILD_ON_HOLD}
BUILD_ACTIVE = {BUILD_PENDING, BUILD_PRODUCTION, BUILD_ON_HOLD}  # not closed

_OK = STOCK_STATUS["ok"]

# The server's setting against building with expired stock. The checks
# that take `unexpired_on` hold to it: the date stock must still be good
# on, None where expired stock may be built with.
EXPIRED_BUILD = "STOCK_ALLOW_EXPIRED_BUILD"


def _output_name(output: dict) -> str:
    """An output by its serial. One without is named as a pk: a bare
    number would read as a serial."""
    return str(output.get("serial") or f"pk {output.get('pk')}")


def output_text(output: dict) -> str:
    """An output for a target line: by its serial, or where it has none by
    its pk and what it is, since one record may be a whole tray."""
    if output.get("serial"):
        return str(output["serial"])
    pieces = qty(output.get("quantity") or 1)
    batch = f", batch {output['batch']}" if output.get("batch") else ""
    return f"pk {output.get('pk')} ({pieces} piece{'' if pieces == '1' else 's'}{batch})"


def _part_name(line: dict):
    return (line.get("part_detail") or {}).get("name") or line.get("part")


def _line_name(line: dict) -> str:
    return f"line {line.get('pk')} {_part_name(line)}"


def _filled(line: dict) -> float:
    """What a line has, allocated or consumed."""
    return exact(exact(line.get("allocated")) + exact(line.get("consumed")))


def _line_filled(line: dict) -> str:
    """A line with what it has of what it needs."""
    return f"{_line_name(line)} {qty(_filled(line))}/{qty(line.get('quantity') or 0)}"


def build_line_needs(line: dict) -> float:
    """What a build line still needs allocated, as the server works it
    out: its quantity less what is consumed, never below nothing, less
    what is allocated (1.7.7 source, 2026-12-25). Below zero on a line
    allocated beyond its need."""
    required = max(exact(exact(line.get("quantity")) - exact(line.get("consumed"))), 0.0)
    return exact(required - exact(line.get("allocated")))


def check_build_variant(line: dict, part: dict):
    """`part` is a variant of the line's part, on a line that allows them."""
    if not tracked_alike(line, part):
        raise CliError(tracked_apart(full_name(part), _part_name(line), bool(part["trackable"])))


def _surplus(line: dict) -> str | None:
    """How a line has more allocated than it needs, or None."""
    surplus = -build_line_needs(line)
    if surplus <= 0:
        return None
    allocated = exact(line.get("allocated"))
    return (f"{_line_name(line)} has {qty(allocated)} allocated and needs "
            f"{qty(exact(allocated - surplus))} ({qty(line.get('consumed') or 0)} consumed of "
            f"{qty(line.get('quantity') or 0)})")


_TRIM = "Take the surplus off first with `build set-allocation` or `build unallocate`"


def build_is_late(build: dict) -> bool:
    """Finished after its target date, or still open and overdue. The
    server dates a build when it is cancelled as well (1.7.7 source,
    2026-12-25), and a cancelled build was not finished late."""
    return (build.get("status") != BUILD_CANCELLED
            and is_late(build, "completion_date", BUILD_ACTIVE))


def check_build_open(build: dict):
    """Before stock is allocated to a build line by line, or taken off it.
    A build on hold is open to it: it is often held for want of parts, and
    what it has is then wanted elsewhere. The server asks nothing of the
    state here (1.7.7 source, 2026-12-27)."""
    check_status(build, BUILD_ACTIVE, BUILD_STATUS, "build", "allocation")


def check_build_output(build: dict, output: dict):
    if output.get("build") != build.get("pk") or not output.get("is_building"):
        raise CliError(f"stock {_output_name(output)} is not an "
                       f"incomplete output of build {build.get('reference')}")


def output_serials(spec: str) -> list[str]:
    """The outputs a verb is given, each once: serials, or pk:<n> for one
    that has none."""
    serials = [s.strip() for s in spec.split(",") if s.strip()]
    if not serials:
        raise CliError("no outputs given")
    twice = sorted({s for s in serials if serials.count(s) > 1})
    if twice:
        raise CliError(f"output {', '.join(twice)} is listed more than once")
    return serials


def check_auto_allocate(candidates: list[dict], unexpired_on: dt.date | None = None):
    """The server takes anything it counts as available, which includes
    Attention, Damaged and Returned stock, and expired stock whatever its
    setting says, and does so in a background task, so it is checked
    beforehand (1.7.7 source, 2026-12-22)."""
    cure = ("Allocate those lines with `build allocate` first, give --location where there is "
            "none, or leave out the place it is in with --exclude-location")
    bad = [s for s in candidates if s.get("status") != _OK and free(s) > 0]
    if bad:
        held = ", ".join(f"pk {s.get('pk')} ({s.get('status_text')})" for s in bad)
        raise CliError(f"auto-allocation could take stock that is not OK: {held}. {cure}")
    old = [s for s in candidates if free(s) > 0 and expired(s, unexpired_on, EXPIRED_BUILD)]
    if old:
        held = ", ".join(f"pk {s.get('pk')} (expired on {str(s.get('expiry_date'))[:10]})"
                         for s in old)
        raise CliError(f"auto-allocation could take expired stock: {held}; {EXPIRED_BUILD} "
                       f"is off. {cure}")


def auto_allocated_lines(lines: list[dict], optional: bool = False) -> list[dict]:
    """The lines the server's auto-allocation works on: those still short
    that are neither trackable nor consumable, and the optional ones among
    them where it is asked to."""
    return [ln for ln in lines
            if not ln.get("trackable") and not ln.get("consumable")
            and (optional or not ln.get("optional")) and build_line_needs(ln) > 0]


def auto_allocation_has_stock(candidates: list[dict]) -> bool:
    """Whether the server's auto-allocation could take anything: it
    allocates only what an item has free. `candidates` is the stock it
    could draw on for the lines still short."""
    return any(free(s) > 0 for s in candidates)


def _check_allocatable(item: dict, unexpired_on: dt.date | None = None,
                       accepted: int | None = None):
    name = f"stock item {item.get('pk')}"
    # The state is asked before in_stock, which the server also leaves
    # false for stock held in a state such as Quarantined.
    why = not_ok(name, item, accepted)
    if why:
        raise CliError(why)
    if not item.get("in_stock"):
        raise CliError(f"{name} is not in stock")
    why = expired(item, unexpired_on, EXPIRED_BUILD)
    if why:
        raise CliError(f"{name} {why}")


def check_build_stock_unexpired(allocations: list[dict], unexpired_on: dt.date | None):
    """Before allocated stock is consumed. Stock that was good when it was
    allocated may have expired since, and the server consumes whatever is
    allocated. Each allocation carries its stock item (stock_detail)."""
    old = {}
    for al in allocations:
        why = expired(al.get("stock_item_detail") or {}, unexpired_on, EXPIRED_BUILD)
        if why:
            old[al.get("stock_item")] = why
    if old:
        raise CliError("allocated stock has expired: "
                       + "; ".join(f"stock item {pk} {why}" for pk, why in old.items())
                       + ". Take it off the build before it is consumed")


def check_build_stock(allocations: list[dict], to: str):
    """Before allocated stock is consumed, which is final. It may have been
    quarantined, rejected or counted below what is allocated since, and the
    server looks at neither: it consumes what the item holds, in any state,
    and leaves the line short of the rest (1.7.7 source, 2026-12-27).
    `allocations` are those the step consumes, with their stock, and `to`
    names what they are for. A state that a concession may release is only
    said (states_note), as it was released when it was allocated."""
    rows = [{"item": al.get("stock_item"), "quantity": al.get("quantity"),
             "item_detail": {"pk": al.get("stock_item"), **al["stock_item_detail"]},
             "output": al.get("install_into")}
            for al in allocations if al.get("stock_item_detail")]
    unusable = dict.fromkeys(
        f"{allocated_name(row)} is {state_text(row['item_detail'])}" for row in rows
        if row["item_detail"].get("status") not in (None, *COUNTED))
    short = short_items(rows, to)
    if not unusable and not short:
        return
    # An allocation can be lowered to what the item holds, unless that is
    # nothing or the allocation goes into an output.
    lower = short and any(row["output"] is None and exact(row["item_detail"].get("quantity")) > 0
                          and short_items([r for r in rows if r["item"] == row["item"]], to)
                          for row in rows)
    raise CliError(f"cannot consume the stock allocated: {'; '.join([*unusable, *short])}. Take "
                   "it off the build with `build unallocate`"
                   + (", or lower the allocation with `build set-allocation`" if lower else ""))


def check_build_allocate(build: dict, line: dict, item: dict, quantity: float | None,
                         output: dict | None, bom_item: dict,
                         variant: bool = False, held: list[dict] | None = None,
                         unexpired_on: dt.date | None = None, substitute: bool = False,
                         accepted: int | None = None) -> float:
    """Returns the quantity to allocate after checking the line, the stock
    item and the output against each other. Never over-allocates. `variant`
    says the item's part is a variant of the line's, and `substitute` that
    the BOM lists it as a substitute (is_substitute). `held` is what a
    trackable line already has allocated for the output. `unexpired_on` is
    today where the server is set not to build with expired stock, and
    `accepted` the stock status released under a concession
    (check_concession).

    The server puts no limit on what one output is allocated, and installs
    all of it when the output is completed, which leaves another output
    short (1.7.7 source, 2026-12-25). So an output takes its BOM quantity
    and no more. It may take it from several items: a line that needs two
    serialised parts per unit has no single item to give it both."""
    check_build_open(build)
    if line.get("build") != build.get("pk"):
        raise CliError(f"build line {line.get('pk')} is not on build "
                       f"{build.get('reference')}")
    if line.get("consumable"):
        raise CliError(f"line {line.get('pk')} is consumable; InvenTree does not "
                       "track allocations for it")
    name = _line_name(line)
    item_part = item.get("part")
    if not (item_part == line.get("part") or substitute
            or (line.get("allow_variants") and variant)):
        other = (item.get("part_detail") or {}).get("name") or item_part
        raise CliError(f"stock item {item.get('pk')} is part {other}, line {line.get('pk')} "
                       f"needs {_part_name(line)}, and {other} is not a substitute for it")
    _check_allocatable(item, unexpired_on, accepted)
    spare = free(item)
    # consumed stock leaves the allocated figure but still counts
    consumed = exact(line.get("consumed"))
    remaining = build_line_needs(line)
    if remaining <= 0:
        used = f", {qty(consumed)} consumed" if consumed else ""
        raise CliError(f"{name} is fully allocated "
                       f"({qty(line.get('allocated') or 0)}{used} of "
                       f"{qty(line.get('quantity') or 0)})")
    room = None
    if line.get("trackable"):
        if output is None:
            raise CliError(f"{name} is trackable; "
                           "give --output (the build output the item goes into)")
        check_build_output(build, output)
        # a BOM line's quantity is per piece, and it may need several
        pieces = int(bom_item.get("piece_count") or 1)
        per_unit = exact(exact(bom_item.get("quantity")) * pieces
                         * float(output.get("quantity") or 1))
        got = exact(sum(exact(al.get("quantity")) for al in held or []))
        room = exact(per_unit - got)
        each = f"{pieces} x " if pieces != 1 else ""
        bom = f"BOM {each}{qty(bom_item.get('quantity') or 0)} per unit"
        if room <= 0:
            raise CliError(f"output {_output_name(output)} already has the {qty(per_unit)} "
                           f"that {name} needs for it ({bom})")
    elif output is not None:
        raise CliError(f"{name} is not trackable; "
                       "allocate without --output")
    held_text = (f"({qty(item.get('quantity') or 0)} less {qty(item.get('allocated') or 0)} "
                 "allocated)")
    if quantity is None:
        if spare <= 0:
            raise CliError(f"stock item {item.get('pk')} has nothing free {held_text}")
        quantity = min(remaining, spare, *([room] if room is not None else []))
    else:
        check_line_quantity(quantity)
    if quantity > spare:
        raise CliError(f"stock item {item.get('pk')} has {qty(max(spare, 0))} free "
                       f"{held_text}; cannot allocate {qty(quantity)}")
    if room is not None and quantity > room:
        raise CliError(f"output {_output_name(output)} takes {qty(room)} more on {name} "
                       f"({qty(got)} of {qty(per_unit)} allocated, {bom}); cannot allocate "
                       f"{qty(quantity)}")
    if quantity > remaining:
        has = (f"{qty(line.get('allocated') or 0)} allocated, {qty(consumed)} consumed of "
               f"{qty(line.get('quantity') or 0)}" if consumed else
               f"{qty(line.get('allocated') or 0)} of {qty(line.get('quantity') or 0)} "
               "allocated")
        raise CliError(f"{name} needs {qty(remaining)} more ({has}); cannot allocate "
                       f"{qty(quantity)}")
    return quantity


def check_unallocate(line: dict, output: str | None,
                     removed: list[dict] | None = None):
    """Without an output the server removes only allocations that have
    none. A trackable line is allocated by output, so it has none unless
    they were made before its part became trackable (1.7.7 source,
    2026-12-24). `removed` is what the request would take off the line,
    where that has been read; without any, the output was left out by
    mistake."""
    if line.get("trackable") and not output and not removed:
        raise CliError(f"line {line.get('pk')} is trackable; give --output, or nothing "
                       "is removed")


def allocations_removed(line: dict, output: dict | None,
                        allocations: list[dict]) -> list[dict]:
    """The allocations an unallocate request takes off a line. The server
    removes those made against the output given, or against none when none
    is given, and removing nothing is not an error to it (1.7.7 source,
    2026-12-24)."""
    into = output.get("pk") if output else None
    return [al for al in allocations
            if al.get("build_line") == line.get("pk") and al.get("install_into") == into]


def check_build_create(part: dict, quantity: float, target: str | None,
                       notes: str | None, today: dt.date | None = None) -> str:
    """A new build order. Returns the notes text, which may be empty.
    `today` is not used: a target date that is past is taken (past_note).

    The server takes any number for the quantity and stores its whole
    part: the column is an integer for every part, trackable or not (1.7.7
    source, 2026-12-25)."""
    name = full_name(part)
    if not part.get("active"):
        raise CliError(inactive_part(part))
    if part.get("is_template"):
        raise CliError(f"part {name} is a template; build one of its variants")
    if part.get("virtual"):
        raise CliError(f"part {name} is virtual")
    if not part.get("assembly"):
        raise CliError(f"part {name} is not an assembly, which a build order needs"
                       + flag_first(part, "be built from other parts", "assembly"))
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity != int(quantity):
        check_whole(part, quantity)
        stored = f", and the server would store {int(quantity)}" if quantity > 1 else ""
        raise CliError(f"quantity must be a whole number, got {qty(quantity)}: a build order "
                       f"is for whole units{stored}")
    iso_date(target, "target date")
    return (notes or "").strip()


def check_build_issue(build: dict):
    status = build.get("status")
    if status == BUILD_PRODUCTION:
        raise CliError(already_done("build", build, BUILD_STATUS))
    if status not in BUILD_ISSUABLE:
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(status, status)}; only a Pending or "
                       "On Hold build can be issued")


def _check_serialised_outputs(build: dict, part: dict, serials: list[str],
                              outputs: list[dict]):
    if not part.get("trackable"):
        raise CliError(f"part {part.get('name')} is not trackable, so its outputs carry no "
                       "serials; give --quantity in place of --serials, or if each unit is to "
                       "have a serial, set that flag first (`part set "
                       f"pk:{part.get('pk')} --trackable`)")
    existing = {o.get("serial") for o in outputs}
    clash = [s for s in serials if s in existing]
    if clash:
        raise CliError(f"already an output of {build.get('reference')}: "
                       + ", ".join(clash))


def _check_bulk_output(part: dict, quantity: float, tracked: list[str]):
    """One output of several pieces, without serials. The server asks for
    serials only where the BOM holds a trackable part. The build's count of
    what is completed is a whole number, to which it adds the quantity of
    the output (1.7.7 source, 2026-12-27)."""
    if quantity < 1 or quantity != int(quantity):
        raise CliError(f"--quantity must be a whole number, 1 or more, got {plain(quantity)}")
    if tracked:
        first = "" if part.get("trackable") else (
            f", once {part.get('name')} is itself flagged trackable (`part set "
            f"pk:{part.get('pk')} --trackable`)")
        raise CliError(f"the BOM of {part.get('name')} holds trackable parts "
                       f"({', '.join(tracked)}), so each output needs a serial; give --serials in "
                       f"place of --quantity{first}")


def check_build_add_outputs(build: dict, part: dict, serials: list[str],
                            outputs: list[dict], quantity: float | None = None,
                            tracked: list[str] | None = None) -> int:
    """New outputs: one for each of `serials`, or with `quantity` a single
    one of that many pieces and no serial. Returns the quantity to send.
    `tracked` names the trackable parts on the BOM.

    `outputs` are the build's output stock items. One still in production
    takes room for its quantity, as do those the build counts as completed.
    A scrapped output does neither, so it can be replaced: it has left
    production and the server does not count it as completed (1.7.7 source,
    2026-12-25). An output that does not say whether it is in production
    is counted as if it were."""
    if build.get("status") != BUILD_PRODUCTION:
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(build.get('status'), build.get('status'))}; "
                       "outputs are created on an issued (Production) build"
                       + issue_first(build, "build"))
    if quantity is None:
        _check_serialised_outputs(build, part, serials, outputs)
        asked, given, unit = len(serials), f"{len(serials)} serials", "output(s)"
    else:
        _check_bulk_output(part, quantity, tracked or [])
        asked, unit = int(quantity), "piece(s)"
        given = f"quantity {asked}"
    making = sum(exact(o.get("quantity", 1)) for o in outputs if o.get("is_building", True))
    room = exact(int(build.get("quantity") or 0) - int(build.get("completed") or 0) - making)
    if asked > room:
        raise CliError(f"{given} given; {build.get('reference')} has room for "
                       f"{qty(max(room, 0))} more {unit}")
    return asked


def _latest(template: dict, results: list[dict]) -> dict | None:
    return next(reversed(results_of(template, results)), None)


def _is_required(template: dict) -> bool:
    return bool(template.get("enabled", True) and template.get("required"))


def check_build_part_testable(build: dict) -> bool:
    """Whether the test templates of a build's part are to be read. The
    server takes only a testable part in that filter and answers any other
    with an error (1.7.7 source, 2026-12-25). Where the build does not say
    whether its part is testable, that is left to the read."""
    return (build.get("part_detail") or {}).get("testable") is not False


def check_build_complete_outputs(build: dict, outputs: list[dict],
                                 templates: list[dict],
                                 results: dict[int, list[dict]]) -> str:
    """Each output is an incomplete output of the build, and its latest
    result for every enabled, required test template is a pass. The server
    enforces this only if set to, so this check is the guard. A failed
    output stays in production until someone decides what becomes of it.
    `results` holds every result of each output: one left out could be the
    latest.

    Returns what the target says of a part without a required test, or "":
    whether everything is released on test is for the site's policy."""
    check_status(build, {BUILD_PRODUCTION}, BUILD_STATUS, "build", "completing outputs", "build")
    if not outputs:
        raise CliError("no outputs given")
    required = [t for t in templates if _is_required(t)]
    problems = []
    for o in outputs:
        check_build_output(build, o)
        mine = results.get(o.get("pk"), [])
        failed = [t.get("test_name") for t in required
                  if not (_latest(t, mine) or {}).get("result")]
        if failed:
            problems.append(f"{_output_name(o)}: no pass for " + ", ".join(failed))
    if problems:
        raise CliError("outputs not tested: " + "; ".join(problems) + ". `test add` records the "
                       "result of a test once it has been made")
    if required:
        return ""
    return "the part has no required tests" + (
        f"; {len(templates)} template(s) are optional or disabled" if templates else "")


def failed_tests(outputs: list[dict], templates: list[dict],
                 results: dict[int, list[dict]]) -> list[str]:
    """The outputs whose latest result is a fail on a test that does not
    stop their completion, for a warning: the test may have been made
    optional, or disabled, since it failed."""
    found = []
    for o in outputs:
        for t in templates:
            latest = _latest(t, results.get(o.get("pk"), []))
            if latest and not latest.get("result") and not _is_required(t):
                state = "not required" if t.get("enabled", True) else "disabled"
                found.append(f"the latest result of {t.get('test_name')} on output "
                             f"{_output_name(o)} is a fail; that test is {state}")
    return found


def _units(build: dict) -> tuple[int, int]:
    """How many a build has completed, and how many it is for."""
    return int(build.get("completed") or 0), int(build.get("quantity") or 0)


def build_short(build: dict) -> list[str]:
    """What a build is short of, for short_note and check_short."""
    completed, whole = _units(build)
    return [f"{completed} of {whole} completed"] if completed < whole else []


def _bom_needs(bom_line: dict, units: int) -> float:
    """What a BOM line asks for `units` of the assembly, as the server
    works out the quantity of a build line (get_required_quantity, 1.7.7
    source, 2026-12-27): attrition is a percentage, the setup quantity is
    added once, and the sum is rounded up to a multiple."""
    each, attrition, setup, multiple = (Decimal(str(bom_line.get(k) or 0)) for k in (
        "quantity", "attrition", "setup_quantity", "rounding_multiple"))
    needed = (each * int(bom_line.get("piece_count") or 1) * units * (1 + attrition / 100)
              + setup)
    if multiple > 0:
        needed = math.ceil(needed / multiple) * multiple
    return exact(needed)


def _for_completed(build: dict, line: dict) -> dict:
    """A build line as if the build were for the units it has completed.
    Its quantity is for the whole build, and one unit of ten that failed
    needs no stock. The BOM line comes with it as bom_item_detail; where
    that does not give the line's own quantity for the whole build, what
    fewer units need is not known, and all of it is asked for."""
    completed, whole = _units(build)
    bom_line = line.get("bom_item_detail") or {}
    if completed >= whole or _bom_needs(bom_line, whole) != exact(line.get("quantity")):
        return line
    return {**line, "quantity": _bom_needs(bom_line, completed)}


def _needs_stock(line: dict) -> bool:
    """Whether the server counts what is allocated to a line before it
    finishes a build."""
    return not line.get("trackable") and not line.get("consumable")


def check_build_finish(build: dict, lines: list[dict], incomplete: list[dict],
                       accept_short: bool = False) -> list[dict]:
    """The server asks whether stock is allocated of the untracked lines
    alone, optional ones among them, and then says only that something is
    short; it asks of every line whether it has more than it needs. A
    trackable line is settled as each output is completed: its quantity
    also holds attrition and a setup quantity, which no output takes (1.7.7
    source, 2026-12-25).

    Under `accept_short` a build with only some of its units completed is
    finished (check_short). Its lines then need stock for those units; a
    line with less than that is refused all the same, since it was used.

    Returns the optional lines that are short. The BOM says that they may
    be left out, so they stop nothing here, but the server has to be told
    to accept them."""
    if build.get("status") == BUILD_COMPLETE:
        raise CliError(already_done("build", build, BUILD_STATUS, "finished", "completion_date"))
    check_status(build, {BUILD_PRODUCTION}, BUILD_STATUS, "build", "finishing it", "build")
    if incomplete:
        raise CliError(f"{build.get('reference')} has {len(incomplete)} output(s) still in "
                       f"production: {', '.join(_output_name(o) for o in incomplete)}. One that is "
                       "made is completed (`build complete-outputs`), one that failed is scrapped "
                       "(`build scrap-outputs`), and one that was never made is deleted in the "
                       "web UI")
    completed, _ = _units(build)
    fewer = check_short(build.get("reference"), build_short(build), accept_short,
                        done=completed > 0, word="completed", rest="be made",
                        cure="Make what is missing (`build add-outputs`)",
                        close="finish the build")
    asked = [_for_completed(build, ln) for ln in lines if _needs_stock(ln)]
    short = [ln for ln in asked if build_line_needs(ln) > 0]
    needed = [_line_filled(ln) for ln in short if not ln.get("optional")]
    if needed:
        units = f" for the {completed} completed" if fewer else ""
        raise CliError(f"lines not fully allocated{units}: {'; '.join(needed)}. Allocate the "
                       "rest with `build allocate`")
    over = [text for text in (_surplus(ln) for ln in lines if not ln.get("consumable")) if text]
    if over:
        raise CliError("the server does not finish a build that has more allocated than it "
                       f"needs: {'; '.join(over)}. {_TRIM}")
    return short


def build_finish_payload(build: dict, lines: list[dict]) -> dict:
    """What the server is told to accept as it finishes a build that
    check_build_finish has let through: each kind of shortfall only where
    there is one. It measures the lines against the whole build, whatever
    was completed."""
    return {"accept_unallocated": any(_needs_stock(ln) and build_line_needs(ln) > 0
                                      for ln in lines),
            "accept_overallocated": "reject", "accept_incomplete": bool(build_short(build))}


def build_surplus_text(build: dict, lines: list[dict]) -> str:
    """For the target of a build finished short: the lines that hold more
    than the completed units need, all of which the server consumes, and
    how many units the most of them is stock for."""
    completed, whole = _units(build)
    over = {ln["pk"]: _surplus(_for_completed(build, ln)) for ln in lines if _needs_stock(ln)}
    named = [text for text in over.values() if text]
    if completed >= whole or not named:
        return ""
    units = max(bisect_left(range(whole), _filled(ln),
                            key=partial(_bom_needs, ln.get("bom_item_detail") or {}))
                for ln in lines if over.get(ln["pk"]))
    return (f"; consumes stock for {units}; {completed} {'was' if completed == 1 else 'were'} "
            f"completed: {'; '.join(named)}")


def consumed_text(allocations: int, lines: int) -> str:
    return f"{allocations} allocation(s) on {lines} line(s) are consumed"


def build_finish_text(lines: list[dict], left_out: list[dict], allocations: int,
                      states: str = "") -> str:
    """What finishing a build takes, for its target. The server consumes
    what is allocated to every untracked line, a consumable one included
    (1.7.7 source, 2026-12-27). `left_out` are the optional lines that are
    short, and `states` what states_note says of the stock."""
    used = [ln for ln in lines if not ln.get("trackable") and exact(ln.get("allocated")) > 0]
    return consumed_text(allocations, len(used)) + states + (
        f"; left short, being optional: {', '.join(map(_line_filled, left_out))}"
        if left_out else "")


def check_build_set(build: dict, title: str | None, priority: int | None,
                    destination: int | None, target: str | None,
                    today: dt.date | None = None, responsible: int | None = None,
                    clear: Collection[Clearable] = ()) -> dict | None:
    """The fields of a build that the values given would change, or None
    when it reads so already. `destination` is a location's pk and
    `responsible` an owner's; `clear` is as for check_field_changes.
    `today` is not used: a target date that is past is taken (past_note).
    The title of a Complete build is changed and nothing else; the server
    has no lock for it."""
    asked = {"title": title, "priority": priority, "destination": destination,
             "responsible": responsible, "target_date": new_target(build, target)}
    if build.get("status") != BUILD_COMPLETE:
        check_status(build, BUILD_ACTIVE, BUILD_STATUS, "build", "editing it")
    elif {*(key for key, value in asked.items() if value is not None),
          *(f.field for f in clear)} - {"title"}:
        raise CliError(f"build {build.get('reference')} is Complete; only its title can still "
                       "be changed")
    if priority is not None and priority < 0:
        raise CliError("priority must not be negative")
    return check_field_changes(build, asked, clear)


def check_build_set_allocation(build: dict, line: dict, item: dict, allocation: dict,
                               quantity: float,
                               unexpired_on: dt.date | None = None,
                               accepted: int | None = None) -> bool:
    """A new quantity for an existing allocation. False when it has that
    quantity already. More may be taken only from stock that could be
    allocated afresh, `unexpired_on` and `accepted` as for
    check_build_allocate; the server looks at the quantities alone (1.7.7
    source, 2026-12-25)."""
    check_build_open(build)
    if line.get("build") != build.get("pk"):
        raise CliError(f"allocation {allocation.get('pk')} is not on build "
                       f"{build.get('reference')}")
    if line.get("trackable"):
        raise CliError("a trackable line allocates by output; unallocate and "
                       "allocate again")
    check_line_quantity(quantity)
    old = exact(allocation.get("quantity"))
    spare = exact(free(item) + old)
    need = exact(build_line_needs(line) + old)
    if quantity > old:
        _check_allocatable(item, unexpired_on, accepted)
    if quantity > spare:
        raise CliError(f"stock item {item.get('pk')} has {qty(max(spare, 0))} free for this "
                       f"allocation; cannot allocate {qty(quantity)}")
    if quantity > need:
        raise CliError(f"line {line.get('pk')} needs {qty(max(need, 0))} from this "
                       f"allocation; cannot allocate {qty(quantity)}")
    return quantity != old


def check_build_consume(build: dict, line: dict) -> bool:
    """Consuming an untracked line's allocations ahead of completion. False
    where nothing is allocated, as after a consume that went through. The
    server consumes each allocation whole, whatever the line needs, and a
    line consumed beyond its need no longer reads as over-allocated when
    the build is finished (1.7.7 source, 2026-12-25). A line that does not
    say what it needs is not judged on it."""
    check_status(build, {BUILD_PRODUCTION}, BUILD_STATUS, "build", "consuming stock", "build")
    if line.get("build") != build.get("pk"):
        raise CliError(f"build line {line.get('pk')} is not on build "
                       f"{build.get('reference')}")
    if line.get("trackable"):
        raise CliError(f"line {line.get('pk')} is trackable; it is consumed as "
                       "outputs are completed")
    if not line.get("allocated"):
        return False
    surplus = _surplus(line) if line.get("quantity") is not None else None
    if surplus:
        raise CliError(f"{surplus}; the server would consume all of it. {_TRIM}")
    return True


def check_build_scrap(build: dict, outputs: list[dict], notes: str) -> str:
    check_status(build, {BUILD_PRODUCTION}, BUILD_STATUS, "build", "scrapping outputs", "build")
    if not outputs:
        raise CliError("no outputs given")
    for output in outputs:
        check_build_output(build, output)
    text = (notes or "").strip()
    if not text:
        raise CliError("--notes is empty; say why the outputs are scrapped")
    return text
