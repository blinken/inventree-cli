import argparse
import datetime as dt

from . import CliError, common as common_steps, resolve, validate
from .output import emit_json, kv, table


def register(sub, common):
    p = sub.add_parser("part", help="parts")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("show", parents=[common], help="one part by pk, IPN or name")
    x.add_argument("ref")
    x = s.add_parser("list", parents=[common], help="list parts")
    x.add_argument("--category", help="pk, name or path")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--active", action="store_true")
    g.add_argument("--inactive", action="store_true")
    x.add_argument("--since", help="created on or after YYYY-MM-DD")
    x.add_argument("--search")
    x = s.add_parser("templates", parents=[common], help="test templates of a part")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[common],
                     help="create a part (write)")
    x.add_argument("--name", required=True)
    x.add_argument("--description", required=True)
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--like", help="existing part whose category and flags are copied")
    g.add_argument("--category", help="category, with the server's default flags")
    g.add_argument("--variant-of", help="template part the new part is a variant of")
    g.add_argument("--revision-of", help="part the new part is a revision of")
    x.add_argument("--revision", help="revision code, with --revision-of")
    x.add_argument("--testable", action="store_true",
                   help="make the part testable even where the pattern part is not")
    x = s.add_parser("bom", parents=[common], help="bill of materials of an assembly")
    x.add_argument("ref")
    x = s.add_parser("bom-add", parents=[common],
                     help="add one line to an assembly's bill of materials (write)")
    x.add_argument("ref", help="assembly")
    x.add_argument("--part", required=True, help="component part")
    x.add_argument("--quantity", required=True, type=float,
                   help="per assembly, in the component's own units")
    x.add_argument("--note", default="")
    x = s.add_parser("params", parents=[common], help="a part's parameters")
    x.add_argument("ref")
    x = s.add_parser("set-description", parents=[common],
                     help="replace a part's description (write)")
    x.add_argument("ref")
    x.add_argument("--description", required=True)
    x = s.add_parser("set-ipn", parents=[common],
                     help="give a part with no IPN one (write)")
    x.add_argument("ref")
    x.add_argument("--ipn", required=True)
    x = s.add_parser("param-set", parents=[common],
                     help="set a parameter on a part (write)")
    x.add_argument("ref")
    x.add_argument("--name", required=True, help="parameter template name")
    x.add_argument("--value", required=True)
    x = s.add_parser("set-testable", parents=[common],
                     help="turn on a part's testable flag so it can carry test templates (write)")
    x.add_argument("ref", help="part")
    x = s.add_parser("template-add", parents=[common],
                     help="add a test template to a part (write)")
    x.add_argument("ref", help="part")
    x.add_argument("--name", required=True, help="test name, e.g. 'Leak test'")
    x.add_argument("--description", default="")
    _template_flags(x)
    x = s.add_parser("template-set", parents=[common],
                     help="change fields of a test template (write; no rename)")
    x.add_argument("ref", help="part")
    x.add_argument("template", help="template pk, key or name")
    x.add_argument("--description")
    _template_flags(x)
    x = s.add_parser("set", parents=[common],
                     help="change a part's fields or flags (write)")
    x.add_argument("ref")
    for flag in ("name", "revision", "keywords", "units", "link"):
        x.add_argument(f"--{flag}")
    x.add_argument("--minimum-stock", type=float)
    x.add_argument("--default-location", help="pk, name or path")
    x.add_argument("--category", help="pk, name or path")
    for flag, on, off in (("active", "--active", "--inactive"),
                          ("locked", "--locked", "--unlocked")):
        g = x.add_mutually_exclusive_group()
        g.add_argument(on, dest=flag, action="store_true", default=None)
        g.add_argument(off, dest=flag, action="store_false", default=None)
    for flag in FLAGS:
        x.add_argument(f"--{flag}", action=argparse.BooleanOptionalAction, default=None)
    x = s.add_parser("used-in", parents=[common], help="assemblies that use a part")
    x.add_argument("ref")
    x = s.add_parser("requirements", parents=[common],
                     help="what builds and sales orders need of a part")
    x.add_argument("ref")
    x = s.add_parser("pricing", parents=[common], help="a part's price range")
    x.add_argument("ref")
    x = s.add_parser("bom-set", parents=[common], help="change one BOM line (write)")
    x.add_argument("ref", help="assembly")
    x.add_argument("--line", required=True, help="BOM line pk, or the component part")
    x.add_argument("--quantity", type=float)
    x.add_argument("--note")
    x.add_argument("--reference")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--optional", dest="optional", action="store_true", default=None)
    g.add_argument("--not-optional", dest="optional", action="store_false", default=None)
    x = s.add_parser("substitute-add", parents=[common],
                     help="allow another part on a BOM line (write)")
    x.add_argument("ref", help="assembly")
    x.add_argument("--line", required=True, help="BOM line pk, or the component part")
    x.add_argument("--substitute", required=True, help="the part allowed instead")
    x = s.add_parser("related-add", parents=[common], help="link two parts (write)")
    x.add_argument("ref")
    x.add_argument("--other", required=True, help="the related part")
    x.add_argument("--note", default="")
    x = s.add_parser("bom-copy", parents=[common],
                     help="add another assembly's BOM to this one (write)")
    x.add_argument("ref", help="assembly to add to")
    x.add_argument("--from", dest="source", required=True, help="assembly to copy")
    x = s.add_parser("bom-validate", parents=[common],
                     help="record that you have checked a BOM (write)")
    x.add_argument("ref", help="assembly")
    x = s.add_parser("price-break-add", parents=[common],
                     help="add a sale or internal price break (write)")
    x.add_argument("ref")
    x.add_argument("--kind", required=True, choices=("sale", "internal"))
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--price", required=True, type=float)
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    x = s.add_parser("param-template-add", parents=[common],
                     help="create a part parameter template (write)")
    x.add_argument("--name", required=True)
    x.add_argument("--units", default="")
    x.add_argument("--description", default="")
    x.add_argument("--choices", help="comma-separated")
    x.add_argument("--checkbox", action="store_true")
    x = s.add_parser("stocktake", parents=[common],
                     help="record today's stock level and value of a part (write)")
    x.add_argument("ref")
    x = s.add_parser("attach", parents=[common], help="upload a file to a part (write)")
    x.add_argument("ref")
    common_steps.attach_parser(x)
    common_steps.attachments_parser(s, common)
    common_steps.notes_parser(s, common)
    x = s.add_parser("label", parents=[common],
                     help="render labels and optionally print them (write)")
    x.add_argument("refs", nargs="+", help="one label each")
    common_steps.label_parser(x)
    return s


FLAGS = ("trackable", "assembly", "component", "purchaseable", "salable", "consumable")


def _template_flags(x):
    for field, on, off in (("required", "--required", "--not-required"),
                           ("requires_value", "--requires-value", "--no-value"),
                           ("requires_attachment", "--requires-attachment", "--no-attachment"),
                           ("enabled", "--enabled", "--disabled")):
        g = x.add_mutually_exclusive_group()
        g.add_argument(on, dest=field, action="store_true", default=None)
        g.add_argument(off, dest=field, action="store_false", default=None)
    x.add_argument("--choices", help="comma-separated, e.g. pass,fail; '' to clear")


def _flag_values(a) -> dict:
    return {k: getattr(a, k) for k in
            ("required", "requires_value", "requires_attachment", "enabled")
            if getattr(a, k) is not None}


COLS = [("pk", "pk", 6), ("IPN", "IPN", 14), ("name", "name", 32),
        ("rev", "revision", 6), ("active", "active"), ("stock", "total_in_stock"),
        ("category", "category_name", 24)]


def run(c, a):
    VERBS[a.verb](c, a)


def attach(c, a):
    p = resolve.part(c, a.ref)
    common_steps.attach(c, a, "part", p["pk"], f"part {p['pk']} {p.get('name')}", p.get("name"))


def set_notes(c, a):
    p = resolve.part(c, a.ref)
    common_steps.set_notes(c, a, "part.part", p["pk"], f"part {p['pk']} {p.get('name')}",
                           {"part": p})


def attachments(c, a):
    p = resolve.part(c, a.ref)
    common_steps.attachments(c, a, "part", p["pk"], f"part {p['pk']} {p.get('name')}")


def label(c, a):
    parts = [resolve.part(c, r) for r in a.refs]
    common_steps.label(c, a, "part", parts, lambda p: f"part {p['pk']} {p.get('name')}", "part")


def show(c, a):
    obj = resolve.part(c, a.ref)
    if a.json:
        return emit_json(obj)
    kv(obj, [("pk", "pk"), ("IPN", "IPN"), ("name", "name"),
             ("revision", "revision"), ("revision of", "revision_of"),
             ("description", "description"), ("category", "category_name"),
             ("active", "active"), ("trackable", "trackable"),
             ("testable", "testable"), ("assembly", "assembly"),
             ("default location", "default_location"),
             ("in stock", "total_in_stock"), ("stock items", "stock_item_count"),
             ("created", "creation_date")])


def list_(c, a):
    params = {}
    if a.category:
        # Resolved even when numeric: the server lists every part for a
        # category pk it does not have (1.7.7 source, 2026-12-24).
        params["category"] = resolve.category(c, a.category)["pk"]
    if a.active:
        params["active"] = "true"
    if a.inactive:
        params["active"] = "false"
    if a.search:
        params["search"] = a.search
    if a.since:
        # newest first so the date cut-off is never beyond the page cap
        rows = c.list("part/", limit=1000, ordering="-creation_date", **params)
        rows = [r for r in rows if (r.get("creation_date") or "") >= a.since]
    else:
        rows = c.list("part/", limit=a.limit, ordering="IPN", **params)
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def _same_name(c, name: str) -> list[dict]:
    # the server's name filter is not exact, so match client-side
    return [r for r in c.list("part/", limit=100, search=name.strip())
            if (r.get("name") or "").lower() == name.strip().lower()]


def create(c, a):
    if a.revision is not None and not a.revision_of:
        raise CliError("--revision goes with --revision-of")
    if a.testable and not a.like:
        raise CliError("--testable goes with --like")
    same = _same_name(c, a.name)
    if a.like:
        like = resolve.part(c, a.like)
        payload = validate.check_part_create(a.name, a.description, like, same,
                                             testable=a.testable)
        where = (f" in category {like.get('category_name')}, flags as "
                 f"{like.get('name')}" + (", testable" if a.testable else ""))
        context = {"like": like}
    elif a.category:
        category = resolve.category(c, a.category)
        payload = validate.check_part_in_category(a.name, a.description, category, same)
        where = f" in category {category.get('pathstring')}"
        context = {"category": category}
    elif a.variant_of:
        template = resolve.part(c, a.variant_of)
        payload = validate.check_part_variant(a.name, a.description, template, same)
        where = f", a variant of {template.get('name')}"
        context = {"like": template}
    else:
        original = resolve.part(c, a.revision_of)
        payload = validate.check_part_revision(a.name, a.description, a.revision,
                                               original, same)
        where = f", revision {payload['revision']} of part {original.get('pk')}"
        context = {"like": original}
    c.write("POST", "part/", payload, target=f"new part {payload['name']!r}{where}",
            context=context)


def bom(c, a):
    p = resolve.part(c, a.ref)
    rows = c.list("bom/", limit=a.limit, part=p["pk"], sub_part_detail="true")
    if a.json:
        return emit_json(rows)
    for r in rows:
        r["sub_name"] = (r.get("sub_part_detail") or {}).get("name")
        r["sub_units"] = (r.get("sub_part_detail") or {}).get("units")
    print(f"part {p['pk']} {p.get('name')} rev {p.get('revision')}")
    table(rows, [("pk", "pk", 6), ("part", "sub_part", 6), ("name", "sub_name", 32),
                 ("qty", "quantity"), ("pieces", "piece_count"), ("units", "sub_units"),
                 ("note", "note", 40)], a.wide)


def bom_add(c, a):
    p = resolve.part(c, a.ref)
    sub = resolve.part(c, a.part)
    existing = c.list("bom/", limit=500, part=p["pk"])
    payload = validate.check_bom_add(p, sub, a.quantity, a.note, existing)
    c.write("POST", "bom/", payload,
            target=f"BOM of {p['pk']} {p.get('name')}: {a.quantity:g} "
                   f"{sub.get('units') or 'off'} of {sub.get('name')}")


def templates(c, a):
    p = resolve.part(c, a.ref)
    rows = c.list("part/test-template/", limit=a.limit, part=p["pk"],
                  ordering="test_name")
    if a.json:
        return emit_json(rows)
    print(f"part {p['pk']} {p.get('IPN')} {p.get('name')} rev {p.get('revision')}")
    table(rows, [("pk", "pk", 6), ("key", "key", 36), ("name", "test_name", 40),
                 ("enabled", "enabled"), ("required", "required"),
                 ("value", "requires_value"), ("attach", "requires_attachment"),
                 ("choices", "choices", 20), ("results", "results")], a.wide)


def params(c, a):
    p = resolve.part(c, a.ref)
    # InvenTree 1.x holds parameters in one generic table keyed by model.
    rows = c.list("parameter/", limit=200, model_type="part.part",
                  model_id=p["pk"], template_detail="true")
    for r in rows:
        r["name"] = (r.get("template_detail") or {}).get("name")
    emit_json(rows) if a.json else table(
        rows, [("pk", "pk", 6), ("template", "template"), ("name", "name", 30),
               ("value", "data", 60)], a.wide)


def set_description(c, a):
    p = resolve.part(c, a.ref)
    text = validate.check_part_description(p, a.description)
    if text is None:
        print(f"no change: part {p['pk']} description already reads as given")
        return
    print(f"current: {p.get('description') or ''}")
    c.write("PATCH", f"part/{p['pk']}/", {"description": text},
            target=f"part {p['pk']} {p.get('name')}: description replaced",
            record_url=f"part/{p['pk']}/")


def set_ipn(c, a):
    p = resolve.part(c, a.ref)
    holders = c.list("part/", limit=50, IPN=a.ipn.strip())
    ipn = validate.check_part_ipn(p, a.ipn, holders)
    if ipn is None:
        print(f"no change: part {p['pk']} IPN is already {a.ipn.strip()!r}")
        return
    c.write("PATCH", f"part/{p['pk']}/", {"IPN": ipn},
            target=f"part {p['pk']} {p.get('name')}: IPN '' -> {ipn!r}",
            record_url=f"part/{p['pk']}/")


def param_set(c, a):
    p = resolve.part(c, a.ref)
    templates = c.list("parameter/template/", limit=500)
    existing = c.list("parameter/", limit=200, model_type="part.part",
                      model_id=p["pk"])
    method, tpl, current = validate.check_param_set(a.name, a.value, templates,
                                                    existing)
    value = validate.param_value(tpl, a.value)
    if not method:
        print(f"no change: {a.name} already reads {value!r}")
        return
    target = (f"part {p['pk']} {p.get('name')}: {a.name} "
              f"{(current or {}).get('data')!r} -> {value!r}")
    if method == "POST":
        c.write("POST", "parameter/", {"model_type": "part.part", "model_id": p["pk"],
                                       "template": tpl["pk"], "data": value},
                target=target, context={"part": p})
    else:
        c.write("PATCH", f"parameter/{current['pk']}/", {"data": value},
                target=target, record_url=f"parameter/{current['pk']}/",
                context={"part": p})


def set_testable(c, a):
    p = resolve.part(c, a.ref)
    if not validate.check_set_testable(p):
        print(f"no change: part {p['pk']} {p.get('name')} is already testable")
        return
    c.write("PATCH", f"part/{p['pk']}/", {"testable": True},
            target=f"part {p['pk']} {p.get('name')}: testable no -> yes",
            record_url=f"part/{p['pk']}/")


def template_add(c, a):
    p = resolve.part(c, a.ref)
    existing = c.list("part/test-template/", limit=200, part=p["pk"])
    payload = validate.check_template_add(p, a.name, a.description,
                                          _flag_values(a), a.choices, existing)
    c.write("POST", "part/test-template/", payload,
            target=f"part {p['pk']} {p.get('IPN') or ''} {p.get('name')}: "
                   f"new template {a.name.strip()!r}")


def template_set(c, a):
    p = resolve.part(c, a.ref)
    tpl = resolve.template(c, p["pk"], a.template)
    changes = validate.check_template_set(tpl, a.description, _flag_values(a),
                                          a.choices)
    if not changes:
        print(f"no change: template {tpl['pk']} {tpl['test_name']!r} already "
              "has these values")
        return
    for k, v in changes.items():
        print(f"{k}: {tpl.get(k)!r} -> {v!r}")
    if tpl.get("results"):
        print(f"note: {tpl['results']} existing result(s) are unaffected")
    c.write("PATCH", f"part/test-template/{tpl['pk']}/", changes,
            target=f"part {p['pk']} {p.get('name')}: template {tpl['pk']} "
                   f"{tpl['test_name']!r}",
            record_url=f"part/test-template/{tpl['pk']}/")


def _full(c, ref: str) -> dict:
    return c.get(f"part/{resolve.part(c, ref)['pk']}/")


def set_(c, a):
    p = _full(c, a.ref)
    pk = p["pk"]
    asked = {k: getattr(a, k) for k in
             ("name", "revision", "keywords", "units", "link", "minimum_stock",
              "active", "locked", *FLAGS)}
    if a.category:
        category = resolve.category(c, a.category)
        if category.get("structural"):
            raise CliError(f"category {category.get('pathstring')} is structural; "
                           "parts cannot be placed in it")
        asked["category"] = category["pk"]
    if a.default_location:
        location = resolve.location(c, a.default_location)
        validate.check_location(location)
        asked["default_location"] = location["pk"]
    payload = validate.check_field_changes(p, asked)
    if payload is None:
        print(f"no change: part {pk} {p.get('name')} already reads as given")
        return

    def used_in():
        return c.list("bom/", limit=500, uses=pk, part_detail="true")
    facts = {}
    if "name" in payload:
        facts["same_name"] = [r for r in _same_name(c, payload["name"]) if r["pk"] != pk]
    if "units" in payload:
        facts["stock"] = c.list("stock/", limit=1, part=pk)
        facts["supplier_parts"] = c.list("company/part/", limit=1, part=pk)
        facts["bom"] = c.list("bom/", limit=1, part=pk)
        facts["used_in"] = used_in()
    if payload.get("trackable") is not None or payload.get("component") is False:
        facts["used_in"] = used_in()
    if payload.get("trackable") is True:
        # variants of an assembly use its inherited lines too
        for line in [ln for ln in facts["used_in"] if ln.get("inherited")]:
            facts["used_in"] += [
                {"part": v["pk"], "part_detail": v}
                for v in c.list("part/", limit=500, ancestor=line["part"])]
    if payload.get("trackable") is False:
        facts["serialised"] = c.list("stock/", limit=1, part=pk, serialized="true")
    if payload.get("assembly") is False:
        facts["bom"] = c.list("bom/", limit=1, part=pk)
    validate.check_part_set(p, payload, **facts)
    for k, v in payload.items():
        print(f"{k}: {p.get(k)!r} -> {v!r}")
    if payload.get("trackable") and c.list("stock/", limit=1, part=pk):
        print("note: existing stock is not serialised by this; stock serialise "
              "gives it serials")
    c.write("PATCH", f"part/{pk}/", payload,
            target=f"part {pk} {p.get('name')}: " + ", ".join(payload),
            record_url=f"part/{pk}/", context={"part": p})


def used_in(c, a):
    p = resolve.part(c, a.ref)
    rows = c.list("bom/", limit=a.limit, uses=p["pk"], part_detail="true")
    if a.json:
        return emit_json(rows)
    print(f"part {p['pk']} {p.get('name')}")
    table(rows, [("line", "pk", 6), ("assembly", "part", 8),
                 ("name", lambda r: (r.get("part_detail") or {}).get("name"), 32),
                 ("qty", "quantity"), ("pieces", "piece_count")], a.wide)


def _report(c, a, url: str):
    p = resolve.part(c, a.ref)
    data = c.get(url.format(p["pk"]))
    if a.json:
        return emit_json(data)
    print(f"part {p['pk']} {p.get('name')}")
    kv(data, [(k.replace("_", " "), k) for k in data])


def requirements(c, a):
    _report(c, a, "part/{}/requirements/")


def pricing(c, a):
    _report(c, a, "pricing/part/{}/")


def _bom_line(c, assembly: dict, ref: str) -> dict:
    """A BOM line by pk, or by its component part."""
    lines = c.list("bom/", limit=1000, part=assembly["pk"])
    if ref.isdigit() or ref.startswith("pk:"):
        hits = [ln for ln in lines if ln["pk"] == int(ref.split(":")[-1])]
    else:
        component = resolve.part(c, ref)
        hits = [ln for ln in lines if ln["sub_part"] == component["pk"]]
    if len(hits) != 1:
        raise CliError(f"{len(hits)} BOM lines of {assembly.get('name')} match {ref!r}")
    return hits[0]


def bom_set(c, a):
    p = resolve.part(c, a.ref)
    line = _bom_line(c, p, a.line)
    validate.check_bom_line(p, line)
    if a.quantity is not None and a.quantity <= 0:
        raise CliError("quantity must be positive")
    payload = validate.check_field_changes(line, {
        "quantity": a.quantity, "note": a.note, "reference": a.reference,
        "optional": a.optional})
    if payload is None:
        print(f"no change: BOM line {line['pk']} already reads as given")
        return
    for k, v in payload.items():
        print(f"{k}: {line.get(k)!r} -> {v!r}")
    c.write("PATCH", f"bom/{line['pk']}/",
            {"part": line["part"], "sub_part": line["sub_part"], **payload},
            target=f"BOM of {p['pk']} {p.get('name')}: line {line['pk']}",
            record_url=f"bom/{line['pk']}/", context={"part": p, "line": line})


def substitute_add(c, a):
    p = resolve.part(c, a.ref)
    line = _bom_line(c, p, a.line)
    other = resolve.part(c, a.substitute)
    existing = c.list("bom/substitute/", limit=200, bom_item=line["pk"])
    payload = validate.check_substitute_add(p, line, other, existing)
    c.write("POST", "bom/substitute/", payload,
            target=f"BOM of {p['pk']} {p.get('name')}: {other.get('name')} may "
                   f"replace part {line['sub_part']} on line {line['pk']}",
            context={"part": p, "line": line, "substitute": other})


def related_add(c, a):
    p = resolve.part(c, a.ref)
    other = resolve.part(c, a.other)
    existing = c.list("part/related/", limit=500, part=p["pk"])
    payload = validate.check_related_add(p, other, existing)
    if a.note:
        payload["note"] = a.note
    c.write("POST", "part/related/", payload,
            target=f"relate part {p['pk']} {p.get('name')} and {other['pk']} "
                   f"{other.get('name')}",
            context={"part": p, "other": other})


def bom_copy(c, a):
    target = resolve.part(c, a.ref)
    source = resolve.part(c, a.source)
    mine = c.list("bom/", limit=1000, part=target["pk"])
    # Inherited lines are listed too, but only the source's own are copied
    theirs = [line for line in c.list("bom/", limit=1000, part=source["pk"],
                                      sub_part_detail=True)
              if line.get("part") == source["pk"]]
    payload = validate.check_bom_copy(target, source, mine, theirs)
    c.write("POST", f"part/{target['pk']}/bom-copy/", payload,
            target=f"BOM of {target['pk']} {target.get('name')}: add "
                   f"{len(theirs)} line(s) from {source['pk']} {source.get('name')}",
            created=lambda: c.list("bom/", limit=1000, part=target["pk"]),
            context={"part": target, "source": source})


def bom_validate(c, a):
    p = resolve.part(c, a.ref)
    validate.check_bom_open(p)
    lines = c.list("bom/", limit=1000, part=p["pk"])
    if not lines:
        raise CliError(f"part {p.get('name')} has no BOM")
    url = f"part/{p['pk']}/bom-validate/"
    if c.get(url).get("bom_validated"):
        print(f"no change: the BOM of {p.get('name')} is already validated")
        return
    c.write("PATCH", url, {"valid": True},
            target=f"BOM of {p['pk']} {p.get('name')}: {len(lines)} line(s) recorded "
                   "as checked by you",
            record_url=url, context={"part": p})


def price_break_add(c, a):
    p = resolve.part(c, a.ref)
    url = f"pricing/{a.kind}-price/"
    existing = c.list(url, limit=200, part=p["pk"])
    validate.check_price_break(p, a.kind, a.quantity, a.price, existing)
    payload = {"part": p["pk"], "quantity": a.quantity, "price": a.price}
    currency = a.currency or c.config.currency
    if currency:
        payload["price_currency"] = currency
    c.write("POST", url, payload,
            target=f"part {p['pk']} {p.get('name')}: {a.kind} price {a.price:g} "
                   f"{currency or ''} from {a.quantity:g}".rstrip(),
            context={"part": p})


def param_template_add(c, a):
    existing = c.list("parameter/template/", limit=1000)
    payload = validate.check_param_template_add(a.name, a.units, a.description,
                                                a.choices, a.checkbox, existing)
    c.write("POST", "parameter/template/", payload,
            target=f"new part parameter template {payload['name']!r}")


def stocktake(c, a):
    p = resolve.part(c, a.ref)
    if not p.get("active"):
        raise CliError(f"part {p.get('name')} is inactive; the server skips it")
    setting = c.get_or_none("settings/global/STOCKTAKE_ENABLE/") or {}
    validate.check_stocktake_enabled(setting.get("value"))
    today = dt.date.today().isoformat()

    def entries():  # newest first
        return c.list("part/stocktake/", limit=200, part=p["pk"])

    have = entries()
    if any((r.get("date") or "") >= today for r in have):
        print(f"no change: part {p['pk']} already has a stocktake entry today")
        return
    c.write("POST", "part/stocktake/generate/",
            {"part": p["pk"], "generate_entry": True, "generate_report": False},
            target=f"part {p['pk']} {p.get('name')}: stocktake entry for {today}",
            context={"part": p},
            done=lambda: any(r.get("pk") not in {h.get("pk") for h in have}
                             for r in entries()))



VERBS = {
    "attach": attach, "attachments": attachments,
    "set-notes": set_notes, "label": label,
    "show": show,
    "list": list_,
    "create": create,
    "bom": bom,
    "bom-add": bom_add,
    "templates": templates,
    "params": params,
    "set-description": set_description,
    "set-ipn": set_ipn,
    "param-set": param_set,
    "set-testable": set_testable,
    "template-add": template_add,
    "template-set": template_set,
    "set": set_,
    "used-in": used_in,
    "requirements": requirements,
    "pricing": pricing,
    "bom-set": bom_set,
    "substitute-add": substitute_add,
    "related-add": related_add,
    "bom-copy": bom_copy,
    "bom-validate": bom_validate,
    "price-break-add": price_break_add,
    "param-template-add": param_template_add,
    "stocktake": stocktake,
}
