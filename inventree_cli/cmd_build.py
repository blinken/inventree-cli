"""`build`: build orders, allocation of stock to their lines, and outputs."""

from urllib.parse import urlencode

from . import CliError, resolve, validate
from . import common as common_steps
from .api import LIST_ALL
from .cmd_stock.shared import label_of
from .output import changes, emit_json, kv, no_change, printable, table, tell
from .output import quantity as qty

COLS = [("pk", "pk", 6), ("ref", "reference", 9), ("part", "part_name", 30),
        ("qty", "quantity"), ("done", "completed"), ("status", "status_text", 12),
        ("created", "creation_date"), ("target", "target_date"),
        ("completed", "completion_date"), ("title", "title", 40)]

LINE_COLS = [("line", "pk", 6),
             ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
             ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
             ("ref", "reference", 16), ("required", "quantity"),
             ("allocated", "allocated"), ("consumed", "consumed"),
             ("available", "available_stock"), ("trackable", "trackable"),
             ("consumable", "consumable"), ("optional", "optional")]

ALLOC_COLS = [("pk", "pk", 6), ("line", "build_line"),
              ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
              ("stock", "stock_item"),
              ("serial", lambda r: (r.get("stock_item_detail") or {}).get("serial"), 10),
              ("batch", lambda r: (r.get("stock_item_detail") or {}).get("batch"), 12),
              ("qty", "quantity"), ("into output", "install_into")]

# The rows a verb that shows a build's lines, allocations or outputs reads
# where --limit is not given.
SHOWN = 500
# The most rows of a list that one entry of the write log holds.
LOGGED = LIST_ALL

LINE_HELP = ("build line pk, or its component part by IPN or name (a bare number is "
             "a line pk)")
OUTPUTS_HELP = "comma-separated output serials, or pk:<n> for an output without one"


def register(sub, common):
    p = sub.add_parser("build", help="build orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common], help="list build orders")
    x.add_argument("--since", help="created on or after YYYY-MM-DD")
    x.add_argument("--part", help="pk, IPN or name")
    x.add_argument("--open", action="store_true", help="Pending, Production or On Hold")
    x.add_argument("--late", action="store_true",
                   help="completed after target, or open and past target; every build with a "
                        "target date is searched, and --limit cuts what is shown")
    x = s.add_parser("show", parents=[common], help="one build with its outputs")
    x.add_argument("ref")
    x = s.add_parser("lines", parents=[common],
                     help="BOM lines: required, allocated, consumed, available")
    x.add_argument("ref")
    x = s.add_parser("allocations", parents=[common],
                     help="stock allocated to the build, by line")
    x.add_argument("ref")
    x = s.add_parser("allocate", parents=[common],
                     help="allocate one stock item to one BOM line (write)")
    x.add_argument("ref", help="build order")
    x.add_argument("--line", required=True, help=LINE_HELP)
    x.add_argument("--stock", required=True, help="stock item serial or pk")
    x.add_argument("--quantity", type=validate.finite_number,
                   help="default: the line's remaining requirement, capped by what the "
                        "item has free (trackable: by what the output still takes)")
    x.add_argument("--output", help="build output serial or pk (required for a "
                                    "trackable line)")
    common_steps.concession_args(x)
    x = s.add_parser("auto-allocate", parents=[common],
                     help="let the server allocate the untracked lines still short from "
                          "available stock (write)")
    x.add_argument("ref")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--location", help="take stock only from this location and those under it "
                                      "(default: the build's source location, where it has one)")
    g.add_argument("--any-location", action="store_true",
                   help="take stock from anywhere, whatever source location the build has")
    x.add_argument("--exclude-location",
                   help="take no stock from this location or those under it")
    x.add_argument("--optional", action="store_true", help="allocate the optional lines too")
    x.add_argument("--interchangeable", action="store_true",
                   help="use stock from several locations for one line")
    x.add_argument("--substitutes", action="store_true",
                   help="allow BOM substitute parts")
    x = s.add_parser("unallocate", parents=[common],
                     help="remove the allocations of one line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help=LINE_HELP)
    x.add_argument("--output", help="only allocations against this output")
    common_steps.notes_parser(s, common)
    x = s.add_parser("issue", parents=[common],
                     help="issue a Pending or On Hold build order to Production (write)")
    x.add_argument("ref")
    x = s.add_parser("add-outputs", parents=[common],
                     help="create the outputs of an issued build, with serials or as one "
                          "quantity (write)")
    x.add_argument("ref")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--serials", help="one output for each: an explicit comma-separated list, "
                                     "no ranges")
    g.add_argument("--quantity", type=validate.finite_number,
                   help="one output of this many pieces, without serials")
    x.add_argument("--batch", help="batch code of the new outputs")
    x = s.add_parser("complete-outputs", parents=[common],
                     help="complete outputs into stock, once they have passed the tests that "
                          "their part requires (write)")
    x.add_argument("ref")
    x.add_argument("--outputs", required=True, help=OUTPUTS_HELP)
    x.add_argument("--location", required=True)
    x = s.add_parser("finish", parents=[common],
                     help="finish a build whose outputs are all complete (write)")
    x.add_argument("ref")
    common_steps.accept_short_arg(x, "completed", "finish the build")
    x = s.add_parser("create", parents=[common], help="create a Pending build order (write)")
    x.add_argument("--part", required=True, help="pk, IPN or name of the assembly")
    x.add_argument("--quantity", required=True, type=validate.finite_number,
                   help="a whole number of units")
    x.add_argument("--notes", default="",
                   help="what the build is made to and from")
    x.add_argument("--title", default="")
    x.add_argument("--target", help="target completion date YYYY-MM-DD")
    x.add_argument("--project-code", help="project code, or its pk as pk:<n>")
    x.add_argument("--responsible", help="owner of the build: a group by name, or user:<name>; "
                                         "default: the configured one, else the token's user")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("hold", parents=[common], help="put a build on hold (write)")
    x.add_argument("ref")
    x = s.add_parser("set", parents=[common],
                     help="change title, target date, priority, destination or owner; the "
                          "title of a Complete build too (write)")
    x.add_argument("ref")
    x.add_argument("--title")
    x.add_argument("--target", help="target completion date YYYY-MM-DD")
    x.add_argument("--priority", type=int)
    x.add_argument("--destination", help="location for completed outputs")
    x.add_argument("--responsible", help="owner of the build: a group by name, or user:<name>")
    common_steps.clear_arg(x, "build.set")
    x = s.add_parser("set-allocation", parents=[common],
                     help="change the quantity of one allocation (write)")
    x.add_argument("ref")
    x.add_argument("--allocation", required=True, type=int,
                   help="allocation pk, from build allocations")
    x.add_argument("--quantity", required=True, type=validate.finite_number)
    common_steps.concession_args(x)
    x = s.add_parser("consume", parents=[common],
                     help="consume an untracked line's allocated stock now (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help=LINE_HELP)
    x.add_argument("--notes", default="")
    x = s.add_parser("scrap-outputs", parents=[common],
                     help="scrap incomplete outputs as Rejected; cannot be undone (write)")
    x.add_argument("ref")
    x.add_argument("--outputs", required=True, help=OUTPUTS_HELP)
    x.add_argument("--location", required=True, help="where the scrap goes")
    x.add_argument("--notes", required=True, help="why")
    x = s.add_parser("attach", parents=[common], help="upload a file to a build (write)")
    x.add_argument("ref")
    common_steps.attach_parser(x)
    common_steps.attachments_parser(s, common)
    x = s.add_parser("label", parents=[common],
                     help="render labels and optionally print them (write)")
    x.add_argument("refs", nargs="+", help="one label each")
    common_steps.label_parser(x)
    x = s.add_parser("pdf", parents=[common], help="save the build order PDF (write)")
    x.add_argument("ref")
    common_steps.pdf_parser(x)
    return s


def _lines(c, build, **detail) -> list[dict]:
    """Every line of a build, for a check or a reference to decide on."""
    return c.list_all("build/line/", build=build["pk"], part_detail="true", **detail)


def _label(b):
    return f"build {b['reference']} ({b.get('part_name')}, {b.get('status_text')})"


def _line_name(line) -> str:
    return f"line {line['pk']} {(line.get('part_detail') or {}).get('name')}"


def _line(c, build, ref):
    """A build line by pk, or by its component part."""
    return resolve.line(c, _lines(c, build), ref, "build line", build["reference"],
                        part_field="part")


def _unexpired_on(c):
    """Today where the server is set not to build with expired stock, else
    None."""
    return common_steps.unexpired_on(c, validate.EXPIRED_BUILD)


def _stock_note(allocations: list[dict]) -> str:
    return validate.states_note([al.get("stock_item_detail") or {} for al in allocations])


def _check_consumed(c, allocations: list[dict], to: str) -> str:
    """Checks the stock that a step is about to consume, which cannot be
    undone, and returns what the target says of its state."""
    validate.check_build_stock_unexpired(allocations, _unexpired_on(c))
    validate.check_build_stock(allocations, to)
    return _stock_note(allocations)


def _with_stock(c, total: int, **query) -> list[dict]:
    """Allocations with their stock items, read whole. There are at most
    `total` of them, and more than list_all() reads for other checks is no
    reason to stop here."""
    return c.list_all("build/item/", limit=max(LIST_ALL, total), stock_detail="true", **query)


def _logged_allocations(total: int, **query) -> str:
    """The URL that puts the `total` allocations a write destroys in the
    log. The log is the only copy of them, so it is said where one entry
    does not hold them all. That stops nothing: what is consumed can still
    be found by its build."""
    if total > LOGGED:
        tell(f"warning: the log holds {LOGGED} of {total} allocations")
    return "build/item/?" + urlencode({**query, "limit": LOGGED})


def _into_outputs(c, b, outputs: list[dict]) -> tuple[list[dict], list[str]]:
    """What is allocated to go into these outputs, with its stock, and the
    URLs that log it. The server consumes it as it closes an output,
    completed or scrapped, and deletes the allocations (1.7.7 source,
    2026-12-27)."""
    every, urls = [], []
    for o in outputs:
        query = {"build": b["pk"], "output": o["pk"]}
        rows = [al for al in c.list_all("build/item/", stock_detail="true", **query)
                if al.get("install_into") == o["pk"]]
        if rows:
            every += rows
            urls.append(_logged_allocations(len(rows), **query))
    return every, urls


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    params = {}
    since = common_steps.created_since(a.since, params)
    if a.part is not None:
        params["part"] = resolve.part(c, a.part)["pk"]
    if a.open:
        params["active"] = "true"
    if a.late:
        # The server has no filter for "completed after its target date"
        # (API 570 schema, read 2026-12-27), so every build that has one is
        # read, and --limit cuts what is shown.
        rows = c.list_all("build/", ordering="-reference", has_target_date="true", **params)
    else:
        rows = c.list("build/", limit=a.limit, ordering="-reference", **params)
    # The answer is filtered again here: a server ignores a filter it does
    # not know and returns every build.
    if a.open:
        rows = [r for r in rows if r.get("status") in validate.BUILD_ACTIVE]
    if since:
        rows = [r for r in rows if (r.get("creation_date") or "") >= since]
    if a.late:
        rows = c.cut([r for r in rows if validate.build_is_late(r)])
    if a.json:
        return emit_json(rows)
    table(rows, COLS, a.wide)


def set_notes(c, a):
    b = resolve.build(c, a.ref)
    common_steps.set_notes(c, a, "build.build", b["pk"], f"build {b['reference']}",
                           {"build": b})


def create(c, a):
    common_steps.check_enabled(c, "BUILDORDER_ENABLED", "build orders")
    part = resolve.part(c, a.part)
    notes = validate.check_build_create(part, a.quantity, a.target, a.notes)
    ref = common_steps.next_reference(c, "build/", a.reference, "build")
    payload = {"part": part["pk"], "reference": ref, "quantity": int(a.quantity),
               "title": a.title,
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if a.target is not None:
        payload["target_date"] = a.target
    code, project = common_steps.project_code(c, a.project_code)
    if code:
        payload["project_code"] = code["pk"]
    if notes:
        common_steps.check_new_note(c, notes)
    resp = c.write("POST", "build/", payload,
                   target=f"new build {ref}: {qty(payload['quantity'])} x "
                          f"{part.get('full_name') or part.get('name')}{project}"
                          f"{validate.past_note(a.target)}",
                   context={"part": part, **({"project_code": code} if code else {})})
    if notes:
        common_steps.add_note(c, "build.build", resp, notes, "build", "build set-notes")


def issue(c, a):
    b = resolve.build(c, a.ref)
    validate.check_build_issue(b)
    c.write("POST", f"build/{b['pk']}/issue/", {},
            target=f"{_label(b)} -> Production", record_url=f"build/{b['pk']}/",
            context={"build": b})


def _trackable_on_bom(c, part_pk: int) -> list[str]:
    """The trackable parts on the BOM of a part, by name."""
    parts = [ln.get("sub_part_detail") or {} for ln in c.list_all(
        "bom/", part=part_pk, sub_part_trackable="true", sub_part_detail="true")]
    return [str(p.get("name")) for p in parts if p.get("trackable")]


def add_outputs(c, a):
    b = resolve.build(c, a.ref)
    part = resolve.part(c, f"pk:{b['part']}")
    validate.check_given("--batch", a.batch)
    batch = validate.batch_text(a.batch, None)
    serials = [] if a.serials is None else validate.parse_serials(a.serials)
    # only an output still in production takes room beside those completed
    making = c.list_all("stock/", build=b["pk"], is_building="true")
    tracked = [] if a.quantity is None else _trackable_on_bom(c, part["pk"])
    n = validate.check_build_add_outputs(b, part, serials, making, a.quantity, tracked)
    validate.check_serials_free(
        serials, resolve.serial_holders(c, serials, part["pk"]))
    payload = {"quantity": n, "auto_allocate": False}
    if serials:
        payload["serial_numbers"] = ",".join(serials)
        what = f"new output(s) with {validate.serials_text(serials)}"
    else:
        what = f"one new output of {n} piece(s)"
    if batch:
        payload["batch_code"] = batch
        what += f", batch {batch}"
    if not serials and part.get("trackable"):
        what += ", without serials (`stock serialise` gives them later)"
    c.write("POST", f"build/{b['pk']}/create-output/", payload,
            target=f"{_label(b)}: {what}",
            record_url=f"build/{b['pk']}/",
            context={"build": b, "serials": serials})


def _output(c, build, ref: str) -> dict:
    """An output of the build by its serial, or as pk:<n>, which is the way
    to name one without a serial. A bare number is never a pk here. A serial
    is unique within a part and not across parts, so it is looked for among
    this build's outputs: a component may carry the serial of the output it
    goes into."""
    if ref.startswith("pk:"):
        return resolve.stock(c, ref)
    none = CliError(f"{build['reference']} has no output with serial {ref!r}"
                    + (". A bare number is a serial: an output without one is named as pk:<n>"
                       if ref.isdecimal() else ""))
    try:
        # Where the serial names one stock item that is not the build's,
        # the checks that follow say that it is not an output of it.
        return resolve.stock(c, f"serial:{ref}", build=build["pk"])
    except resolve.AmbiguousError as several:
        mine = [r for r in several.matches if r.get("build") == build["pk"]]
        if not mine:
            raise none from None
        raise CliError(f"{build['reference']} has {len(mine)} outputs with serial {ref!r} "
                       f"(pk {', '.join(str(r['pk']) for r in mine)})") from None
    except CliError:
        raise none from None


def _outputs(c, build, spec: str) -> list[dict]:
    outputs = [_output(c, build, ref) for ref in validate.output_serials(spec)]
    # one may be given by its serial and again by its pk
    validate.unique_pks([o["pk"] for o in outputs], "output")
    return outputs


def _names(outputs) -> str:
    return ", ".join(validate.output_text(o) for o in outputs)


def complete_outputs(c, a):
    b = resolve.build(c, a.ref)
    outputs = _outputs(c, b, a.outputs)
    templates = (c.list_all("part/test-template/", part=b["part"])
                 if validate.check_build_part_testable(b) else [])
    # Every result or none: the server lists results oldest first, so a list
    # cut short would leave out the latest. Those of a test that is optional
    # or disabled are read as well, for the warning.
    results = {o["pk"]: c.list_all("stock/test/", stock_item=o["pk"])
               for o in outputs} if templates else {}
    untested = validate.check_build_complete_outputs(b, outputs, templates, results)
    allocated, logged = _into_outputs(c, b, outputs)
    states = _check_consumed(c, allocated, "these outputs")
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    for failed in validate.failed_tests(outputs, templates, results):
        print(printable(f"warning: {failed}"))
    lines_used = len({al.get("build_line") for al in allocated})
    used = (f"; {validate.consumed_text(len(allocated), lines_used)}{states}" if allocated
            else "")
    c.write("POST", f"build/{b['pk']}/complete/",
            {"outputs": [{"output": o["pk"]} for o in outputs],
             "location": loc["pk"], "status_custom_key": validate.STOCK_STATUS["ok"],
             "accept_incomplete_allocation": False, "notes": ""},
            target=f"{_label(b)}: complete {len(outputs)} output(s) {_names(outputs)} "
                   f"into {loc.get('pathstring')}, status OK{used}"
                   + (f"; {untested}" if untested else ""),
            record_url=[f"build/{b['pk']}/", *(f"stock/{o['pk']}/" for o in outputs), *logged],
            context={"build": b, "outputs": outputs, "location": loc,
                     # which no required test has released: all or none, as
                     # the tests are those of the part
                     "untested": outputs if untested else []})


def finish(c, a):
    b = resolve.build(c, a.ref)
    incomplete = c.list_all("stock/", build=b["pk"], is_building="true")
    # what fewer units than ordered need is worked out from the BOM lines
    every = _lines(c, b, **({"bom_item_detail": "true"} if a.accept_short else {}))
    left_out = validate.check_build_finish(b, every, incomplete, a.accept_short)
    short = validate.build_short(b)
    common_steps.say_short(a, short)
    # the allocations are logged with the build: finishing consumes them
    total = c.count("build/item/", build=b["pk"])
    allocations = _logged_allocations(total, build=b["pk"])
    # those into an output were consumed as it was completed
    consumed = _with_stock(c, total, build=b["pk"], tracked="false")
    states = _check_consumed(c, consumed, "this build")
    used = validate.build_finish_text(every, left_out, len(consumed), states)
    c.write("POST", f"build/{b['pk']}/finish/", validate.build_finish_payload(b, every),
            target=f"{_label(b)} -> Complete{validate.short_note(short)}; {used}"
                   + validate.build_surplus_text(b, every),
            final="the stock allocated is consumed and the build is not opened again",
            record_url=[f"build/{b['pk']}/", allocations],
            context={"build": b},
            done=lambda: c.get(f"build/{b['pk']}/").get("status") == validate.BUILD_COMPLETE)


def lines(c, a):
    b = resolve.build(c, a.ref)
    rows = c.list("build/line/", limit=common_steps.list_limit(a, SHOWN), build=b["pk"],
                  part_detail="true")
    if a.json:
        return emit_json(rows)
    print(printable(_label(b)))
    table(rows, LINE_COLS, a.wide)


def allocations(c, a):
    b = resolve.build(c, a.ref)
    rows = c.list("build/item/", limit=common_steps.list_limit(a, SHOWN), build=b["pk"],
                  stock_detail="true", part_detail="true")
    if a.json:
        return emit_json(rows)
    print(printable(_label(b)))
    table(rows, ALLOC_COLS, a.wide)


def _candidates(c, lines: list[dict], location: int | None, substitutes: bool,
                excluded: set[int]) -> list[dict]:
    """The stock the server's auto-allocation could draw on for `lines`.
    `excluded` holds the locations it is to leave out. It keeps stock that
    is in no location (1.7.7 source, 2026-12-27), so that is kept here."""
    params = {"in_stock": True, "serialized": False, "active": True}
    if location:
        params |= {"location": location, "cascade": True}
    found = {}
    for line in lines:
        bom = c.get(f"bom/{line['bom_item']}/")
        parts = [line["part"]]
        if substitutes:
            parts += [s["part"] for s in
                      c.list_all("bom/substitute/", bom_item=line["bom_item"])]
        for part in parts:
            for item in c.list_all("stock/", part=part,
                                   include_variants=bool(bom.get("allow_variants")),
                                   **params):
                if item.get("location") not in excluded:
                    found[item["pk"]] = item
    return list(found.values())


def _source(c, a, b) -> tuple[dict | None, str]:
    """Where auto-allocation takes stock from, None for anywhere, and how
    the target says so. The build may name a source location, which the
    server leaves to whoever sends the request (1.7.7 source, 2026-12-27)."""
    if a.location is not None:
        loc = resolve.location(c, a.location)
        return loc, f"under {loc.get('pathstring')}"
    if b.get("take_from") and not a.any_location:
        loc = resolve.location(c, f"pk:{b['take_from']}")
        return loc, (f"under {loc.get('pathstring')}, the build's source location (--location "
                     "names another, --any-location takes from anywhere)")
    return None, "in any location"


def _with_those_under(c, location: dict) -> set[int]:
    """A location and every one below it. The answer is compared again
    here: a server that did not know the filter would answer with every
    location, and nothing would be checked."""
    below = c.list_all("stock/location/", parent=location["pk"], cascade="true")
    return {location["pk"],
            *(r["pk"] for r in below if validate.location_under(r, location))}


def auto_allocate(c, a):
    b = resolve.build(c, a.ref)
    # not for a build on hold, as the verbs for a single line are: this one
    # may take stock for every line at once
    validate.check_status(b, validate.BUILD_OPEN, validate.BUILD_STATUS, "build",
                          "auto-allocation", "build")
    payload = {"interchangeable": a.interchangeable, "substitutes": a.substitutes,
               "optional_items": a.optional}
    loc, where = _source(c, a, b)
    if loc:
        payload["location"] = loc["pk"]
    excluded = set()
    if a.exclude_location is not None:
        out = resolve.location(c, a.exclude_location)
        payload["exclude_location"] = out["pk"]
        excluded = _with_those_under(c, out)
        where += f", except {out.get('pathstring')} and below it"
    before = _lines(c, b)
    short = validate.auto_allocated_lines(before, a.optional)
    candidates = _candidates(c, short, payload.get("location"), a.substitutes, excluded)
    validate.check_auto_allocate(candidates, _unexpired_on(c))
    if not validate.auto_allocation_has_stock(candidates):
        no_change(f"{b['reference']} has no line the server would allocate to: every "
                  f"untracked line {'' if a.optional else 'that is not optional '}is fully "
                  f"allocated, or has no stock free {where}")
        return
    usable = sum(validate.free(item) > 0 for item in candidates)
    passed = len(validate.auto_allocated_lines(before, optional=True)) - len(short)
    c.write("POST", f"build/{b['pk']}/auto-allocate/", payload,
            target=f"{_label(b)}: auto-allocate {len(short)} untracked line(s) still short, "
                   f"from {usable} stock item(s) with quantity free {where}"
                   + (f"; {passed} optional line(s) are left out, which --optional takes in"
                      if passed else ""),
            record_url=f"build/line/?build={b['pk']}&limit={LOGGED}",
            context={"build": b, "location": loc})
    if c.requests[-1]["outcome"] != "applied":
        return
    # The server skips a line without saying so, so what moved is read back.
    after = common_steps.read_again(lambda: _lines(c, b), b["reference"])
    if after is None:
        return
    held = {ln["pk"]: validate.exact(ln.get("allocated")) for ln in before}
    moved = [ln for ln in after if validate.exact(ln.get("allocated")) != held.get(ln["pk"])]
    for ln in moved:
        print(printable(f"{_line_name(ln)}: allocated {qty(held.get(ln['pk'], 0))} -> "
                        f"{qty(ln.get('allocated') or 0)} of {qty(ln.get('quantity') or 0)}"))
    if not moved:
        why = "" if a.interchangeable else (
            ". It passes over a line with stock free in more than one item unless "
            "--interchangeable is given")
        print(printable(f"note: the server allocated nothing to {b['reference']}{why}"))


def unallocate(c, a):
    b = resolve.build(c, a.ref)
    validate.check_build_open(b)
    line = _line(c, b, a.line)
    payload = {"build_line": line["pk"]}
    out = None
    if a.output is not None:
        out = resolve.stock(c, a.output, build=b["pk"])
        validate.check_build_output(b, out)
        payload["output"] = out["pk"]
    # The line's total says nothing of which output each allocation is for,
    # so what the request would remove is read rather than assumed. The same
    # query is logged either side of the write, so the log holds those rows
    # and no others.
    query = {"build": b["pk"], "build_line": line["pk"],
             "output": out["pk"] if out else "null"}
    held_there = c.count("build/item/", **query)
    doomed = validate.allocations_removed(
        line, out, c.list_all("build/item/", limit=max(LIST_ALL, held_there), **query))
    validate.check_unallocate(line, a.output, doomed)
    name = _line_name(line)
    where = f" for output {label_of(out)}" if out else ""
    if not doomed:
        held = validate.exact(line.get("allocated"))
        if held:
            where = (where or " without an output") + \
                f"; `build allocations` shows the {qty(held)} it has"
        no_change(f"{name} has nothing allocated{where}")
        return
    total = sum(validate.exact(al.get("quantity")) for al in doomed)
    c.write("POST", f"build/{b['pk']}/unallocate/", payload,
            target=f"{_label(b)}: remove {len(doomed)} allocation(s) totalling "
                   f"{qty(total)} from {name}{where}",
            record_url=_logged_allocations(len(doomed), **query),
            context={"build": b, "line": line, "allocations": doomed,
                     "outputs": [out] if out else []})


def show(c, a):
    b = resolve.build(c, a.ref)
    part = c.get_or_none(f"part/{b['part']}/") or {}
    # the server cannot order by serial
    outputs = sorted(c.list("stock/", limit=common_steps.list_limit(a, SHOWN), build=b["pk"],
                            part_detail="true", location_detail="true"),
                     key=lambda r: (len(r.get("serial") or ""), r.get("serial") or ""))
    b = {**b, "notes": common_steps.notes_text(c, "build.build", b["pk"])}
    if a.json:
        return emit_json({**b, "part_detail": part, "outputs": outputs})
    into = common_steps.place_path(c, b.get("destination"))
    kv(b, [("pk", "pk"), ("reference", "reference"),
           ("part", lambda r: f"{r['part']} {part.get('IPN')} {part.get('full_name')}"),
           ("revision", lambda r: part.get("revision")),
           ("quantity", "quantity"), ("completed", "completed"),
           ("status", "status_text"), ("created", "creation_date"),
           ("target", "target_date"), ("completion", "completion_date"),
           ("priority", "priority"),
           ("responsible", lambda r: (r.get("responsible_detail") or {}).get("name")),
           ("destination", lambda r: into), ("batch", "batch"),
           ("title", "title"), ("notes", "notes")])
    print(f"outputs ({len(outputs)}):")
    table(outputs, [("pk", "pk", 6), ("serial", "serial", 10), ("batch", "batch", 12),
                    ("qty", "quantity"), ("status", "status_text", 16),
                    ("building", "is_building"), ("in stock", "in_stock"),
                    ("location", lambda r: (r.get("location_detail") or {}).get("pathstring"), 30)],
          a.wide)


def _stands_in(c, line: dict, item: dict) -> tuple[dict, bool, bool]:
    """For stock of another part than the line's: the BOM line, and whether
    the part is a variant of the line's part or a substitute for it."""
    bom = c.get(f"bom/{line['bom_item']}/", substitutes="true", sub_part_detail="true") or {}
    variants = bool(line.get("allow_variants"))
    if variants and common_steps.is_variant(c, item["part"], line["part"]):
        validate.check_build_variant(line, c.get(f"part/{item['part']}/"))
        return bom, True, False
    if not bom.get("substitutes"):
        return bom, False, False
    above = common_steps.variant_of(c, item["part"]) if variants else set()
    return bom, False, validate.is_substitute(bom, c.get(f"part/{item['part']}/"), above)


def allocate(c, a):
    b = resolve.build(c, a.ref)
    validate.check_build_open(b)
    line = _line(c, b, a.line)
    item = resolve.stock(c, a.stock)
    output = resolve.stock(c, a.output, build=b["pk"]) if a.output is not None else None
    variant = substitute = False
    if item.get("part") == line.get("part"):
        bom = c.get_or_none(f"bom/{line['bom_item']}/") or {}
    else:
        bom, variant, substitute = _stands_in(c, line, item)
    held = []
    if output is not None and line.get("trackable"):
        # what the output already has of this line counts against its BOM quantity
        held = validate.allocations_removed(line, output, c.list_all(
            "build/item/", build=b["pk"], build_line=line["pk"], output=output["pk"]))
    accepted = common_steps.accepted_status(a)
    quantity = validate.check_build_allocate(b, line, item, a.quantity, output, bom,
                                             variant=variant, held=held,
                                             unexpired_on=_unexpired_on(c),
                                             substitute=substitute, accepted=accepted)
    common_steps.say_concession(a, accepted, [item], "allocated")
    entry = {"build_line": line["pk"], "stock_item": item["pk"], "quantity": quantity}
    if output:
        entry["output"] = output["pk"]
    source = label_of(item)
    if item.get("batch") and not item.get("serial"):
        source += f", batch {item['batch']}"
    if substitute:
        source += validate.substitute_note(line["part"],
                                           (line.get("part_detail") or {}).get("name"))
    into = f"{',' if substitute else ''} into output {label_of(output)}" if output else ""
    c.write("POST", f"build/{b['pk']}/allocate/", {"items": [entry]},
            target=f"{_label(b)}: {_line_name(line)} <- {qty(quantity)} from {source}{into}",
            record_url=f"build/line/{line['pk']}/",
            context={"build": b, "line": line, "item": item,
                     "outputs": [output] if output else []})


def hold(c, a):
    b = resolve.build(c, a.ref)
    common_steps.hold(c, "build/", b, validate.BUILD_OPEN, validate.BUILD_STATUS, "build",
                      _label(b), {"build": b})


def set_(c, a):
    clear = common_steps.cleared(a)
    b = resolve.build(c, a.ref)
    destination = None
    if a.destination is not None:
        loc = resolve.location(c, a.destination)
        validate.check_location(loc)
        destination = loc["pk"]
    owner = (resolve.group_owner(c, a.responsible)["pk"]
             if a.responsible is not None else None)
    payload = validate.check_build_set(b, a.title, a.priority, destination, a.target,
                                       responsible=owner, clear=clear)
    if payload is None:
        no_change(f"{b['reference']} already reads as given")
        return
    changes(b, payload)
    url, lines_too = f"build/{b['pk']}/", ""
    if b.get("status") == validate.BUILD_COMPLETE:
        # The server does so whenever a build is saved, though it leaves the
        # lines of a closed build alone when its BOM changes (1.7.7 source,
        # 2026-12-27). The log holds them either side.
        lines_too = ("; the server also works out again what its lines need, from the BOM as "
                     "it is now")
        url = [url, f"build/line/?build={b['pk']}&limit={LOGGED}"]
    c.write("PATCH", f"build/{b['pk']}/", payload,
            target=f"{_label(b)}: " + validate.fields_text(payload, clear)
                   + validate.past_note(payload.get("target_date")) + lines_too,
            record_url=url, context={"build": b})


def set_allocation(c, a):
    b = resolve.build(c, a.ref)
    allocation = c.get_or_none(f"build/item/{a.allocation}/")
    if allocation is None:
        raise CliError(f"no allocation with pk {a.allocation}")
    line = c.get(f"build/line/{allocation['build_line']}/")
    item = c.get(f"stock/{allocation['stock_item']}/")
    accepted = common_steps.accepted_status(a)
    if not validate.check_build_set_allocation(b, line, item, allocation, a.quantity,
                                               _unexpired_on(c), accepted):
        no_change(f"allocation {a.allocation} is already {qty(a.quantity)}")
        return
    if a.quantity > validate.exact(allocation["quantity"]):
        common_steps.say_concession(a, accepted, [item], "allocated")
    c.write("PATCH", f"build/item/{a.allocation}/", {"quantity": a.quantity},
            target=f"{_label(b)}: allocation {a.allocation} "
                   f"{qty(allocation['quantity'])} -> {qty(a.quantity)}",
            record_url=f"build/item/{a.allocation}/",
            context={"build": b, "line": line, "item": item})


def consume(c, a):
    b = resolve.build(c, a.ref)
    line = _line(c, b, a.line)
    if not validate.check_build_consume(b, line):
        no_change(f"{_line_name(line)} has nothing allocated to consume "
                  f"({qty(line.get('consumed') or 0)} consumed of "
                  f"{qty(line.get('quantity') or 0)})")
        return
    # the allocations are logged with the line: consuming removes them
    query = {"build": b["pk"], "build_line": line["pk"]}
    total = c.count("build/item/", **query)
    allocations = _logged_allocations(total, **query)
    consumed = _with_stock(c, total, **query)
    states = _check_consumed(c, consumed, _line_name(line))
    c.write("POST", f"build/{b['pk']}/consume/",
            {"lines": [{"build_line": line["pk"]}], "notes": a.notes},
            target=f"{_label(b)}: consume {qty(line['allocated'])} allocated to "
                   f"{_line_name(line)}"
                   + (f", {len(consumed)} allocation(s){states}" if states else ""),
            record_url=[f"build/line/{line['pk']}/", allocations],
            context={"build": b, "line": line})


def scrap_outputs(c, a):
    b = resolve.build(c, a.ref)
    outputs = _outputs(c, b, a.outputs)
    notes = validate.check_build_scrap(b, outputs, a.notes)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    _, logged = _into_outputs(c, b, outputs)
    c.write("POST", f"build/{b['pk']}/scrap-outputs/",
            {"outputs": [{"output": o["pk"], "quantity": float(o.get("quantity") or 1)}
                         for o in outputs],
             "location": loc["pk"], "notes": notes, "discard_allocations": False},
            target=f"{_label(b)}: scrap output(s) {_names(outputs)} into "
                   f"{loc.get('pathstring')}",
            final="scrapping cannot be undone; allocated stock is consumed",
            record_url=[*(f"stock/{o['pk']}/" for o in outputs), *logged],
            context={"build": b, "outputs": outputs, "location": loc})


def label(c, a):
    builds = [resolve.build(c, r) for r in a.refs]
    common_steps.label(c, a, "build", builds, lambda b: f"build {b['reference']}", "build",
                       context={"builds": builds})


def pdf(c, a):
    b = resolve.build(c, a.ref)
    common_steps.pdf(c, a, "build", b["pk"], "InvenTree Build Order", f"build {b['reference']}",
                     f"Build-{b['reference']}", {"build": b}, name=b["reference"])


def attachments(c, a):
    b = resolve.build(c, a.ref)
    common_steps.attachments(c, a, "build", b["pk"], f"build {b['reference']}")


def attach(c, a):
    b = resolve.build(c, a.ref)
    common_steps.attach(c, a, "build", b["pk"], f"build {b['reference']}",
                        context={"build": b})


VERBS = {
    "list": list_,
    "show": show,
    "set-notes": set_notes,
    "create": create,
    "issue": issue,
    "add-outputs": add_outputs,
    "complete-outputs": complete_outputs,
    "finish": finish,
    "lines": lines,
    "allocations": allocations,
    "allocate": allocate,
    "auto-allocate": auto_allocate,
    "unallocate": unallocate,
    "hold": hold,
    "set": set_,
    "set-allocation": set_allocation,
    "consume": consume,
    "scrap-outputs": scrap_outputs,
    "attach": attach,
    "attachments": attachments,
    "label": label,
    "pdf": pdf,
}
