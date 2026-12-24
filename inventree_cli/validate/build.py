"""Build orders."""

import datetime as dt

from .. import CliError
from .common import check_status, BUILD_STATUS, exact, parse_date
from .stock import check_part_for_stock


BUILD_OPEN = {10, 20}


def check_build_open(build: dict):
    status = build.get("status")
    if status not in BUILD_OPEN:
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(status, status)}; allocation needs "
                       "Pending or Production")


def check_build_output(build: dict, output: dict):
    if output.get("build") != build.get("pk") or not output.get("is_building"):
        raise CliError(f"stock {output.get('serial') or output.get('pk')} is not an "
                       f"incomplete output of build {build.get('reference')}")


def check_auto_allocate(candidates: list[dict]):
    """The server takes anything it counts as available, which includes
    Attention, Damaged and Returned stock, and does so in a background task,
    so it is checked beforehand (1.7.7 source, 2026-12-22)."""
    bad = [s for s in candidates if s.get("status") != 10
           and exact(s.get("quantity")) > exact(s.get("allocated"))]
    if bad:
        held = ", ".join(f"pk {s.get('pk')} ({s.get('status_text')})" for s in bad)
        raise CliError(f"auto-allocation could take stock that is not OK: {held}. "
                       "Allocate those lines with `build allocate` first, or give "
                       "--location where there is none")


def check_build_allocate(build: dict, line: dict, item: dict, quantity: float | None,
                         output: dict | None, bom_item: dict,
                         variant: bool = False) -> float:
    """Returns the quantity to allocate after checking the line, the stock
    item and the output against each other. Never over-allocates. `variant`
    says the item's part is a variant of the line's."""
    check_build_open(build)
    if line.get("build") != build.get("pk"):
        raise CliError(f"build line {line.get('pk')} is not on build "
                       f"{build.get('reference')}")
    if line.get("consumable"):
        raise CliError(f"line {line.get('pk')} is consumable; InvenTree does not "
                       "track allocations for it")
    part_name = (line.get("part_detail") or {}).get("name") or line.get("part")
    item_part = item.get("part")
    if item_part != line.get("part") and not (line.get("allow_variants") and variant):
        raise CliError(f"stock item {item.get('pk')} is part "
                       f"{(item.get('part_detail') or {}).get('name') or item_part}, "
                       f"line {line.get('pk')} needs {part_name}")
    if not item.get("in_stock"):
        raise CliError(f"stock item {item.get('pk')} is not in stock")
    if item.get("status") != 10:
        raise CliError(f"stock item {item.get('pk')} is {item.get('status_text')}; "
                       "only OK stock can be allocated")
    free = float(item.get("quantity") or 0) - float(item.get("allocated") or 0)
    # consumed stock leaves the allocated figure but still counts
    consumed = float(line.get("consumed") or 0)
    remaining = exact(float(line.get("quantity") or 0) - consumed
                      - float(line.get("allocated") or 0))
    if remaining <= 0:
        used = f", {consumed:g} consumed" if consumed else ""
        raise CliError(f"line {line.get('pk')} {part_name} is fully allocated "
                       f"({line.get('allocated') or 0:g}{used} of {line.get('quantity'):g})")
    if line.get("trackable"):
        if output is None:
            raise CliError(f"line {line.get('pk')} {part_name} is trackable; "
                           "give --output (the build output the item goes into)")
        check_build_output(build, output)
        # a BOM line's quantity is per piece, and it may need several
        pieces = int(bom_item.get("piece_count") or 1)
        per_unit = exact(float(bom_item.get("quantity") or 0) * pieces
                         * float(output.get("quantity") or 1))
        if quantity is None:
            quantity = per_unit
        elif exact(quantity) != per_unit:
            each = f"{pieces} x " if pieces != 1 else ""
            raise CliError(f"trackable line: quantity must be {per_unit:g} for this "
                           f"output (BOM {each}{bom_item.get('quantity')} per unit)")
    elif output is not None:
        raise CliError(f"line {line.get('pk')} {part_name} is not trackable; "
                       "allocate without --output")
    if quantity is None:
        quantity = min(remaining, free)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity > free:
        raise CliError(f"stock item {item.get('pk')} has {free:g} free "
                       f"({item.get('quantity'):g} less {item.get('allocated'):g} "
                       f"allocated); cannot allocate {quantity:g}")
    if quantity > remaining:
        raise CliError(f"line {line.get('pk')} {part_name} needs {remaining:g} more "
                       f"({line.get('allocated'):g} of {line.get('quantity'):g} "
                       f"allocated); cannot allocate {quantity:g}")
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
    """A new build order. Returns the notes text, which may be empty."""
    today = today or dt.date.today()
    name = part.get("full_name") or part.get("name")
    check_part_for_stock(part, serialised=False)
    if not part.get("assembly"):
        raise CliError(f"part {name} is not an assembly; a build order needs one")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if part.get("trackable") and quantity != int(quantity):
        raise CliError(f"part {name} is trackable; quantity must be a whole number")
    if target and parse_date(target, "target date") < today:
        raise CliError(f"target date {target} is in the past")
    return (notes or "").strip()


def check_build_issue(build: dict):
    status = build.get("status")
    if status not in (10, 25):
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(status, status)}; only a Pending or "
                       "On Hold build can be issued")


def check_build_add_outputs(build: dict, part: dict, serials: list[str],
                            outputs: list[dict]) -> int:
    """Returns the number of outputs to create. `outputs` are the build's
    existing output stock items, complete or not."""
    if build.get("status") != 20:
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(build.get('status'), build.get('status'))}; "
                       "outputs are created on an issued (Production) build")
    if not part.get("trackable"):
        raise CliError(f"part {part.get('name')} is not trackable; this verb creates "
                       "serialised outputs only")
    existing = {o.get("serial") for o in outputs}
    clash = [s for s in serials if s in existing]
    if clash:
        raise CliError(f"already an output of {build.get('reference')}: "
                       + ", ".join(clash))
    room = int(build.get("quantity") or 0) - len(outputs)
    if len(serials) > room:
        raise CliError(f"{len(serials)} serials given; {build.get('reference')} "
                       f"has room for {room} more output(s)")
    return len(serials)


def _passes(template: dict, results: list[dict]) -> bool:
    mine = [r for r in results if r.get("template") == template.get("pk")]
    if not mine:
        return False
    latest = max(mine, key=lambda r: (r.get("date") or "", r.get("pk") or 0))
    return bool(latest.get("result"))


def check_build_complete_outputs(build: dict, outputs: list[dict],
                                 templates: list[dict],
                                 results: dict[int, list[dict]]):
    """Each output is an incomplete output of the build, and its latest
    result for every enabled, required test template is a pass: an
    output is released only on test. The server enforces this only if set
    to, so this check is the guard. A failed output stays in production until someone decides what
    becomes of it."""
    if build.get("status") != 20:
        raise CliError(f"build {build.get('reference')} is not in Production")
    if not outputs:
        raise CliError("no outputs given")
    required = [t for t in templates if t.get("enabled", True) and t.get("required")]
    if not required:
        raise CliError("the part has no required test templates; outputs are "
                       "completed on recorded test results")
    problems = []
    for o in outputs:
        check_build_output(build, o)
        mine = results.get(o.get("pk"), [])
        name = o.get("serial") or o.get("pk")
        failed = [t.get("test_name") for t in required if not _passes(t, mine)]
        if failed:
            problems.append(f"{name}: no pass for " + ", ".join(failed))
    if problems:
        raise CliError("outputs not tested: " + "; ".join(problems))


def check_build_finish(build: dict, lines: list[dict], incomplete: list[dict]):
    if build.get("status") != 20:
        raise CliError(f"build {build.get('reference')} is not in Production")
    if incomplete:
        raise CliError(f"{len(incomplete)} output(s) still in production: "
                       + ", ".join(str(o.get("serial") or o.get("pk")) for o in incomplete))
    if (build.get("completed") or 0) < (build.get("quantity") or 0):
        raise CliError(f"{build.get('completed')} of {build.get('quantity')} completed; "
                       "finishing short is a web-UI decision")
    short = [f"line {ln.get('pk')} {(ln.get('part_detail') or {}).get('name')} "
             f"{ln.get('allocated', 0) + ln.get('consumed', 0):g}/{ln.get('quantity'):g}"
             for ln in lines
             if not ln.get("consumable") and not ln.get("optional")
             and (ln.get("allocated") or 0) + (ln.get("consumed") or 0)
             < (ln.get("quantity") or 0)]
    if short:
        raise CliError("lines not fully allocated: " + "; ".join(short))


def check_build_set_allocation(build: dict, line: dict, item: dict, allocation: dict,
                               quantity: float):
    """A new quantity for an existing allocation."""
    check_build_open(build)
    if line.get("build") != build.get("pk"):
        raise CliError(f"allocation {allocation.get('pk')} is not on build "
                       f"{build.get('reference')}")
    if line.get("trackable"):
        raise CliError("a trackable line allocates by output; unallocate and "
                       "allocate again")
    old = float(allocation.get("quantity") or 0)
    free = (float(item.get("quantity") or 0) - float(item.get("allocated") or 0)) + old
    need = (float(line.get("quantity") or 0) - float(line.get("consumed") or 0)
            - float(line.get("allocated") or 0)) + old
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity > free:
        raise CliError(f"stock item {item.get('pk')} has {free:g} free for this "
                       f"allocation; cannot allocate {quantity:g}")
    if quantity > need:
        raise CliError(f"line {line.get('pk')} needs {need:g} from this allocation; "
                       f"cannot allocate {quantity:g}")


def check_build_consume(build: dict, line: dict):
    """Consuming an untracked line's allocations ahead of completion."""
    check_status(build, {20}, BUILD_STATUS, "build", "consuming stock")
    if line.get("build") != build.get("pk"):
        raise CliError(f"build line {line.get('pk')} is not on build "
                       f"{build.get('reference')}")
    if line.get("trackable"):
        raise CliError(f"line {line.get('pk')} is trackable; it is consumed as "
                       "outputs are completed")
    if not line.get("allocated"):
        raise CliError(f"line {line.get('pk')} has nothing allocated to consume")


def check_build_scrap(build: dict, outputs: list[dict], notes: str) -> str:
    check_status(build, {20}, BUILD_STATUS, "build", "scrapping outputs")
    if not outputs:
        raise CliError("no outputs given")
    for output in outputs:
        check_build_output(build, output)
    text = (notes or "").strip()
    if not text:
        raise CliError("--notes is empty; say why the outputs are scrapped")
    return text
