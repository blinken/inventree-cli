from . import CliError, resolve, validate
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
    if a.verb == "list":
        params = {}
        if a.part:
            params["part"] = resolve.part(c, a.part)["pk"]
        if a.open:
            params["active"] = "true"
        rows = c.list("build/", limit=a.limit, ordering="-reference", **params)
        if a.since:
            rows = [r for r in rows if (r.get("creation_date") or "") >= a.since]
        emit_json(rows) if a.json else table(rows, COLS, a.wide)
    elif a.verb == "show":
        show(c, a)
    elif a.verb == "set-notes":
        b = resolve.build(c, a.ref)
        text = validate.check_notes(b.get("notes"), a.notes)
        if text is None:
            print(f"no change: {b['reference']} notes already read as given")
            return
        print(f"current: {b.get('notes') or ''}")
        c.write("PATCH", f"build/{b['pk']}/", {"notes": text},
                target=f"build {b['reference']}: notes replaced",
                record_url=f"build/{b['pk']}/")
    elif a.verb == "create":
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
        # The server requires a responsible owner; it is the user the
        # token belongs to, as for an order raised in the web UI.
        payload = {"part": part["pk"], "reference": ref, "quantity": a.quantity,
                   "title": a.title, "notes": notes,
                   "responsible": resolve.my_owner(c)["pk"]}
        if a.target:
            payload["target_date"] = a.target
        if a.project_code:
            payload["project_code"] = int(a.project_code)
        c.write("POST", "build/", payload,
                target=f"new build {ref}: {a.quantity:g} x {part.get('full_name') or part.get('name')}",
                context={"part": part})
    elif a.verb == "issue":
        b = resolve.build(c, a.ref)
        validate.check_build_issue(b)
        c.write("POST", f"build/{b['pk']}/issue/", {},
                target=f"{_label(b)} -> Production", record_url=f"build/{b['pk']}/",
                context={"build": b})
    elif a.verb == "add-outputs":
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
    elif a.verb == "complete-outputs":
        b = resolve.build(c, a.ref)
        outputs = [resolve.stock(c, f"serial:{s.strip()}")
                   for s in a.outputs.split(",") if s.strip()]
        if len({o["pk"] for o in outputs}) != len(outputs):
            raise CliError("an output is listed twice")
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
    elif a.verb == "finish":
        b = resolve.build(c, a.ref)
        incomplete = c.list("stock/", limit=500, build=b["pk"], is_building="true")
        validate.check_build_finish(b, _lines(c, b), incomplete)
        c.write("POST", f"build/{b['pk']}/finish/",
                {"accept_unallocated": False, "accept_overallocated": "reject",
                 "accept_incomplete": False},
                target=f"{_label(b)} -> Complete; allocated stock is consumed",
                record_url=f"build/{b['pk']}/")
    elif a.verb == "lines":
        b = resolve.build(c, a.ref)
        rows = _lines(c, b)
        if a.json:
            return emit_json(rows)
        print(_label(b))
        table(rows, LINE_COLS, a.wide)
    elif a.verb == "allocations":
        b = resolve.build(c, a.ref)
        rows = c.list("build/item/", limit=500, build=b["pk"], stock_detail="true",
                      part_detail="true")
        if a.json:
            return emit_json(rows)
        print(_label(b))
        table(rows, ALLOC_COLS, a.wide)
    elif a.verb == "allocate":
        allocate(c, a)
    elif a.verb == "auto-allocate":
        b = resolve.build(c, a.ref)
        validate.check_build_open(b)
        payload = {"interchangeable": a.interchangeable, "substitutes": a.substitutes,
                   "optional_items": False}
        if a.location:
            payload["location"] = resolve.location(c, a.location)["pk"]
        c.write("POST", f"build/{b['pk']}/auto-allocate/", payload,
                target=f"{_label(b)}: auto-allocate all lines",
                record_url=f"build/line/?build={b['pk']}&limit=500")
    elif a.verb == "unallocate":
        b = resolve.build(c, a.ref)
        validate.check_build_open(b)
        line = _line(c, b, a.line)
        payload = {"build_line": line["pk"]}
        if a.output:
            out = resolve.stock(c, a.output)
            validate.check_build_output(b, out)
            payload["output"] = out["pk"]
        if not line.get("allocated"):
            print(f"no change: line {line['pk']} has nothing allocated")
            return
        c.write("POST", f"build/{b['pk']}/unallocate/", payload,
                target=f"{_label(b)}: remove {line['allocated']:g} allocated to line "
                       f"{line['pk']} {(line.get('part_detail') or {}).get('name')}",
                record_url=f"build/item/?build={b['pk']}&limit=500")


def show(c, a):
    b = resolve.build(c, a.ref)
    part = c.get_or_none(f"part/{b['part']}/") or {}
    outputs = c.list("stock/", limit=500, build=b["pk"], part_detail="true",
                     ordering="serial")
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
    quantity = validate.check_build_allocate(b, line, item, a.quantity, output, bom)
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
