from urllib.parse import urlencode

from . import CliError, resolve, validate
from . import common as common_steps
from .cmd_stock.shared import label_of
from .output import emit_json, kv, table

COLS = [("pk", "pk", 6), ("ref", "reference", 9), ("part", "part_name", 30),
        ("qty", "quantity"), ("done", "completed"), ("status", "status_text", 12),
        ("created", "creation_date"), ("completed", "completion_date"),
        ("title", "title", 40)]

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


def register(sub, common):
    p = sub.add_parser("build", help="build orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common])
    x.add_argument("--since", help="created on or after YYYY-MM-DD")
    x.add_argument("--part", help="pk, IPN or name")
    x.add_argument("--open", action="store_true")
    x.add_argument("--late", action="store_true",
                   help="completed after target, or open and past target")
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
    x.add_argument("--line", required=True, help="build line pk, or the component part")
    x.add_argument("--stock", required=True, help="stock item serial or pk")
    x.add_argument("--quantity", type=float,
                   help="default: the line's remaining requirement, capped by "
                        "what the item has free (trackable: per-unit BOM quantity)")
    x.add_argument("--output", help="build output serial or pk (required for a "
                                    "trackable line)")
    x = s.add_parser("auto-allocate", parents=[common],
                     help="let the server allocate every line from available stock (write)")
    x.add_argument("ref")
    x.add_argument("--location", help="take stock only from this location")
    x.add_argument("--interchangeable", action="store_true",
                   help="use stock from several locations for one line")
    x.add_argument("--substitutes", action="store_true",
                   help="allow BOM substitute parts")
    x = s.add_parser("unallocate", parents=[common],
                     help="remove the allocations of one line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="build line pk, or the component part")
    x.add_argument("--output", help="only allocations against this output")
    x = s.add_parser("set-notes", parents=[common],
                     help="replace a build order's notes field (write)")
    x.add_argument("ref")
    x.add_argument("--notes", required=True)
    x = s.add_parser("issue", parents=[common],
                     help="issue a Pending build order to Production (write)")
    x.add_argument("ref")
    x = s.add_parser("add-outputs", parents=[common],
                     help="create serialised outputs on an issued build (write)")
    x.add_argument("ref")
    x.add_argument("--serials", required=True,
                   help="explicit comma-separated list, no ranges")
    x = s.add_parser("complete-outputs", parents=[common],
                     help="complete tested outputs into stock (write)")
    x.add_argument("ref")
    x.add_argument("--outputs", required=True, help="comma-separated output serials")
    x.add_argument("--location", required=True)
    x = s.add_parser("finish", parents=[common],
                     help="finish a build whose outputs are all complete (write)")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[common], help="create a Pending build order (write)")
    x.add_argument("--part", required=True, help="pk, IPN or name of the assembly")
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--notes", default="",
                   help="what the build is made to and from")
    x.add_argument("--title", default="")
    x.add_argument("--target", help="target completion date")
    x.add_argument("--project-code", help="project code pk")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("hold", parents=[common], help="put a build on hold (write)")
    x.add_argument("ref")
    x = s.add_parser("set", parents=[common],
                     help="change title, target date, priority or destination (write)")
    x.add_argument("ref")
    x.add_argument("--title")
    x.add_argument("--target", help="target completion date YYYY-MM-DD")
    x.add_argument("--priority", type=int)
    x.add_argument("--destination", help="location for completed outputs")
    x = s.add_parser("set-allocation", parents=[common],
                     help="change the quantity of one allocation (write)")
    x.add_argument("ref")
    x.add_argument("--allocation", required=True, type=int,
                   help="allocation pk, from build allocations")
    x.add_argument("--quantity", required=True, type=float)
    x = s.add_parser("consume", parents=[common],
                     help="consume an untracked line's allocated stock now (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="build line pk, or the component part")
    x.add_argument("--notes", default="")
    x = s.add_parser("scrap-outputs", parents=[common],
                     help="scrap incomplete outputs as Rejected; cannot be undone (write)")
    x.add_argument("ref")
    x.add_argument("--outputs", required=True, help="comma-separated output serials")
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


def _lines(c, build):
    return c.list("build/line/", limit=500, build=build["pk"], part_detail="true")


def _label(b):
    return f"build {b['reference']} ({b.get('part_name')}, {b.get('status_text')})"


def _line(c, build, ref):
    """A build line by pk, or by its component part."""
    lines = _lines(c, build)
    if ref.isdigit() or ref.startswith("pk:"):
        pk = int(ref.split(":")[-1])
        hits = [ln for ln in lines if ln["pk"] == pk]
        if not hits:
            raise CliError(f"build line {pk} is not on {build['reference']}")
        return hits[0]
    part = resolve.part(c, ref)
    hits = [ln for ln in lines if ln["part"] == part["pk"]]
    if not hits:
        raise CliError(f"{build['reference']} has no line for part {part['pk']} "
                       f"{part.get('name')}")
    if len(hits) > 1:
        raise CliError(f"{build['reference']} has {len(hits)} lines for part "
                       f"{part.get('name')} (pk {', '.join(str(h['pk']) for h in hits)}); "
                       "use --line <pk>")
    return hits[0]


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    params = {}
    if a.part:
        params["part"] = resolve.part(c, a.part)["pk"]
    if a.open:
        params["active"] = "true"
    rows = c.list("build/", limit=a.limit, ordering="-reference", **params)
    if a.since:
        rows = [r for r in rows if (r.get("creation_date") or "") >= a.since]
    if a.late:
        rows = [r for r in rows if validate.is_late(r, "completion_date", {10, 20, 25})]
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def set_notes(c, a):
    b = resolve.build(c, a.ref)
    common_steps.set_notes(c, a, "build.build", b["pk"], f"build {b['reference']}",
                           {"build": b})


def create(c, a):
    part = resolve.part(c, a.part)
    notes = validate.check_build_create(part, a.quantity, a.target, a.notes)
    ref = a.reference
    if not ref:
        ref = (c.options("build/").get("actions", {}).get("POST", {})
               .get("reference", {}).get("default"))
        if not ref:
            raise CliError("could not determine next build reference; give --reference")
    if c.list("build/", limit=5, reference=ref):
        raise CliError(f"build reference {ref} already exists")
    # The server can be set to require a responsible owner; it is the user the
    # token belongs to, as for an order raised in the web UI.
    payload = {"part": part["pk"], "reference": ref, "quantity": a.quantity,
               "title": a.title,
               "responsible": resolve.my_owner(c)["pk"]}
    if a.target:
        payload["target_date"] = a.target
    if a.project_code:
        payload["project_code"] = int(a.project_code)
    if notes:
        common_steps.check_new_note(c, notes)
    resp = c.write("POST", "build/", payload,
                   target=f"new build {ref}: {a.quantity:g} x "
                          f"{part.get('full_name') or part.get('name')}",
                   context={"part": part})
    if notes:
        common_steps.add_note(c, "build.build", resp, notes, "build", "build set-notes")


def issue(c, a):
    b = resolve.build(c, a.ref)
    validate.check_build_issue(b)
    c.write("POST", f"build/{b['pk']}/issue/", {},
            target=f"{_label(b)} -> Production", record_url=f"build/{b['pk']}/",
            context={"build": b})


def add_outputs(c, a):
    b = resolve.build(c, a.ref)
    part = resolve.part(c, f"pk:{b['part']}")
    serials = validate.parse_serials(a.serials)
    outputs = c.list("stock/", limit=500, build=b["pk"])
    n = validate.check_build_add_outputs(b, part, serials, outputs)
    validate.check_serials_free(
        serials, resolve.serial_holders(c, serials, part["pk"]))
    c.write("POST", f"build/{b['pk']}/create-output/",
            {"quantity": n, "serial_numbers": ",".join(serials),
             "auto_allocate": False},
            target=f"{_label(b)}: {n} output(s) {', '.join(serials)}",
            record_url=f"build/{b['pk']}/",
            context={"build": b, "serials": serials})


def complete_outputs(c, a):
    b = resolve.build(c, a.ref)
    outputs = _outputs(c, a.outputs)
    templates = c.list("part/test-template/", limit=200, part=b["part"])
    results = {o["pk"]: c.list("stock/test/", limit=200, stock_item=o["pk"])
               for o in outputs}
    validate.check_build_complete_outputs(b, outputs, templates, results)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    c.write("POST", f"build/{b['pk']}/complete/",
            {"outputs": [{"output": o["pk"]} for o in outputs],
             "location": loc["pk"], "status_custom_key": 10,
             "accept_incomplete_allocation": False, "notes": ""},
            target=f"{_label(b)}: complete {len(outputs)} output(s) "
                   f"{', '.join(o.get('serial') for o in outputs)} into "
                   f"{loc.get('pathstring')}, status OK",
            record_url=f"build/{b['pk']}/")


def finish(c, a):
    b = resolve.build(c, a.ref)
    incomplete = c.list("stock/", limit=500, build=b["pk"], is_building="true")
    validate.check_build_finish(b, _lines(c, b), incomplete)
    c.write("POST", f"build/{b['pk']}/finish/",
            {"accept_unallocated": False, "accept_overallocated": "reject",
             "accept_incomplete": False},
            target=f"{_label(b)} -> Complete; allocated stock is consumed",
            record_url=f"build/{b['pk']}/",
            done=lambda: c.get(f"build/{b['pk']}/").get("status") == 40)


def lines(c, a):
    b = resolve.build(c, a.ref)
    rows = _lines(c, b)
    if a.json:
        return emit_json(rows)
    print(_label(b))
    table(rows, LINE_COLS, a.wide)


def allocations(c, a):
    b = resolve.build(c, a.ref)
    rows = c.list("build/item/", limit=500, build=b["pk"], stock_detail="true",
                  part_detail="true")
    if a.json:
        return emit_json(rows)
    print(_label(b))
    table(rows, ALLOC_COLS, a.wide)


def _candidates(c, b, location: int | None, substitutes: bool) -> list[dict]:
    """The stock the server's auto-allocation could draw on."""
    params = {"in_stock": True, "serialized": False, "active": True}
    if location:
        params |= {"location": location, "cascade": True}
    found = {}
    for line in _lines(c, b):
        have = validate.exact(line.get("allocated")) + validate.exact(line.get("consumed"))
        if (line.get("trackable") or line.get("consumable") or line.get("optional")
                or have >= validate.exact(line.get("quantity"))):
            continue
        bom = c.get(f"bom/{line['bom_item']}/")
        parts = [line["part"]]
        if substitutes:
            parts += [s["part"] for s in
                      c.list("bom/substitute/", limit=200, bom_item=line["bom_item"])]
        for part in parts:
            for item in c.list("stock/", limit=1000, part=part,
                               include_variants=bool(bom.get("allow_variants")), **params):
                found[item["pk"]] = item
    return list(found.values())


def auto_allocate(c, a):
    b = resolve.build(c, a.ref)
    validate.check_build_open(b)
    payload = {"interchangeable": a.interchangeable, "substitutes": a.substitutes,
               "optional_items": False}
    if a.location:
        payload["location"] = resolve.location(c, a.location)["pk"]
    validate.check_auto_allocate(
        _candidates(c, b, payload.get("location"), a.substitutes))
    c.write("POST", f"build/{b['pk']}/auto-allocate/", payload,
            target=f"{_label(b)}: auto-allocate all lines",
            record_url=f"build/line/?build={b['pk']}&limit=500")


def unallocate(c, a):
    b = resolve.build(c, a.ref)
    validate.check_build_open(b)
    line = _line(c, b, a.line)
    payload = {"build_line": line["pk"]}
    out = None
    if a.output:
        out = resolve.stock(c, a.output)
        validate.check_build_output(b, out)
        payload["output"] = out["pk"]
    # The line's total says nothing of which output each allocation is for,
    # so what the request would remove is read rather than assumed. The same
    # query is logged either side of the write, so the log holds those rows
    # and no others.
    query = {"build": b["pk"], "build_line": line["pk"],
             "output": out["pk"] if out else "null"}
    doomed = validate.allocations_removed(
        line, out, c.list("build/item/", limit=500, **query))
    validate.check_unallocate(line, a.output, doomed)
    name = f"line {line['pk']} {(line.get('part_detail') or {}).get('name')}"
    where = f" for output {label_of(out)}" if out else ""
    if not doomed:
        held = validate.exact(line.get("allocated"))
        if held:
            where = (where or " without an output") + \
                f"; `build allocations` shows the {held:g} it has"
        print(f"no change: {name} has nothing allocated{where}")
        return
    total = validate.exact(sum(float(al.get("quantity") or 0) for al in doomed))
    c.write("POST", f"build/{b['pk']}/unallocate/", payload,
            target=f"{_label(b)}: remove {len(doomed)} allocation(s) totalling "
                   f"{total:g} from {name}{where}",
            record_url="build/item/?" + urlencode({**query, "limit": 500}))


def show(c, a):
    b = resolve.build(c, a.ref)
    part = c.get_or_none(f"part/{b['part']}/") or {}
    # the server cannot order by serial
    outputs = sorted(c.list("stock/", limit=500, build=b["pk"], part_detail="true",
                            location_detail="true"),
                     key=lambda r: (len(r.get("serial") or ""), r.get("serial") or ""))
    b = {**b, "notes": common_steps.notes_text(c, "build.build", b["pk"])}
    if a.json:
        return emit_json({**b, "part_detail": part, "outputs": outputs})
    kv(b, [("pk", "pk"), ("reference", "reference"),
           ("part", lambda r: f"{r['part']} {part.get('IPN')} {part.get('full_name')}"),
           ("revision", lambda r: part.get("revision")),
           ("quantity", "quantity"), ("completed", "completed"),
           ("status", "status_text"), ("created", "creation_date"),
           ("completion", "completion_date"), ("batch", "batch"),
           ("title", "title"), ("notes", "notes")])
    print(f"outputs ({len(outputs)}):")
    table(outputs, [("pk", "pk", 6), ("serial", "serial", 10), ("batch", "batch", 12),
                    ("qty", "quantity"), ("status", "status_text", 16),
                    ("building", "is_building"), ("in stock", "in_stock"),
                    ("location", lambda r: (r.get("location_detail") or {}).get("pathstring"), 30)],
          a.wide)


def allocate(c, a):
    b = resolve.build(c, a.ref)
    validate.check_build_open(b)
    line = _line(c, b, a.line)
    item = resolve.stock(c, a.stock)
    output = resolve.stock(c, a.output) if a.output else None
    bom = c.get_or_none(f"bom/{line['bom_item']}/") or {}
    variant = bool(line.get("allow_variants")) and item.get("part") != line.get("part") \
        and common_steps.is_variant(c, item["part"], line["part"])
    quantity = validate.check_build_allocate(b, line, item, a.quantity, output, bom,
                                             variant=variant)
    entry = {"build_line": line["pk"], "stock_item": item["pk"], "quantity": quantity}
    if output:
        entry["output"] = output["pk"]
    pd = item.get("part_detail") or {}
    src = item.get("serial") or item.get("batch") or f"pk {item['pk']}"
    target = (f"{_label(b)}: line {line['pk']} {pd.get('name')} <- {quantity:g} "
              f"from stock {src}" + (f" into output {output.get('serial') or output['pk']}"
                                     if output else ""))
    c.write("POST", f"build/{b['pk']}/allocate/", {"items": [entry]},
            target=target, record_url=f"build/line/{line['pk']}/")


def hold(c, a):
    b = resolve.build(c, a.ref)
    common_steps.hold(c, "build/", b, {10, 20}, validate.BUILD_STATUS, "build",
                      _label(b), {"build": b})


def set_(c, a):
    b = resolve.build(c, a.ref)
    validate.check_status(b, {10, 20, 25}, validate.BUILD_STATUS, "build", "editing it")
    if a.priority is not None and a.priority < 0:
        raise CliError("priority must not be negative")
    destination = None
    if a.destination:
        loc = resolve.location(c, a.destination)
        validate.check_location(loc)
        destination = loc["pk"]
    payload = validate.check_field_changes(b, {
        "title": a.title, "priority": a.priority, "destination": destination,
        "target_date": validate.check_not_past(a.target, "target date")})
    if payload is None:
        print(f"no change: {b['reference']} already reads as given")
        return
    for k, v in payload.items():
        print(f"{k}: {b.get(k)!r} -> {v!r}")
    c.write("PATCH", f"build/{b['pk']}/", payload,
            target=f"{_label(b)}: " + ", ".join(payload),
            record_url=f"build/{b['pk']}/", context={"build": b})


def set_allocation(c, a):
    b = resolve.build(c, a.ref)
    allocation = c.get_or_none(f"build/item/{a.allocation}/")
    if allocation is None:
        raise CliError(f"no allocation with pk {a.allocation}")
    line = c.get(f"build/line/{allocation['build_line']}/")
    item = c.get(f"stock/{allocation['stock_item']}/")
    validate.check_build_set_allocation(b, line, item, allocation, a.quantity)
    if float(allocation["quantity"]) == a.quantity:
        print(f"no change: allocation {a.allocation} is already {a.quantity:g}")
        return
    c.write("PATCH", f"build/item/{a.allocation}/", {"quantity": a.quantity},
            target=f"{_label(b)}: allocation {a.allocation} "
                   f"{float(allocation['quantity']):g} -> {a.quantity:g}",
            record_url=f"build/item/{a.allocation}/",
            context={"build": b, "line": line, "item": item})


def consume(c, a):
    b = resolve.build(c, a.ref)
    line = _line(c, b, a.line)
    validate.check_build_consume(b, line)
    c.write("POST", f"build/{b['pk']}/consume/",
            {"lines": [{"build_line": line["pk"]}], "notes": a.notes},
            target=f"{_label(b)}: consume {line['allocated']:g} allocated to line "
                   f"{line['pk']} {(line.get('part_detail') or {}).get('name')}",
            record_url=f"build/line/{line['pk']}/", context={"build": b, "line": line})


def _outputs(c, spec: str) -> list[dict]:
    outputs = [resolve.stock(c, f"serial:{s.strip()}")
               for s in spec.split(",") if s.strip()]
    if len({o["pk"] for o in outputs}) != len(outputs):
        raise CliError("an output is listed twice")
    return outputs


def scrap_outputs(c, a):
    b = resolve.build(c, a.ref)
    outputs = _outputs(c, a.outputs)
    notes = validate.check_build_scrap(b, outputs, a.notes)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    names = ", ".join(str(o.get("serial")) for o in outputs)
    print("warning: scrapping cannot be undone; allocated stock is consumed")
    c.write("POST", f"build/{b['pk']}/scrap-outputs/",
            {"outputs": [{"output": o["pk"], "quantity": float(o.get("quantity") or 1)}
                         for o in outputs],
             "location": loc["pk"], "notes": notes, "discard_allocations": False},
            target=f"{_label(b)}: scrap output(s) {names} into {loc.get('pathstring')}",
            record_url=[f"stock/{o['pk']}/" for o in outputs],
            context={"build": b, "outputs": outputs, "location": loc})


def label(c, a):
    builds = [resolve.build(c, r) for r in a.refs]
    common_steps.label(c, a, "build", builds, lambda b: f"build {b['reference']}", "build")


def pdf(c, a):
    b = resolve.build(c, a.ref)
    common_steps.pdf(c, a, "build", b["pk"], "InvenTree Build Order", f"build {b['reference']}",
                     f"Build-{b['reference']}", {"build": b})


def attachments(c, a):
    b = resolve.build(c, a.ref)
    common_steps.attachments(c, a, "build", b["pk"], f"build {b['reference']}")


def attach(c, a):
    b = resolve.build(c, a.ref)
    common_steps.attach(c, a, "build", b["pk"], f"build {b['reference']}")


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
