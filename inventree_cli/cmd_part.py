from . import resolve, validate
from .output import emit_json, kv, table


def register(sub, common):
    p = sub.add_parser("part", help="parts")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("show", parents=[common], help="one part by pk, IPN or name")
    x.add_argument("ref")
    x = s.add_parser("list", parents=[common], help="list parts")
    x.add_argument("--category", help="category pk")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--active", action="store_true")
    g.add_argument("--inactive", action="store_true")
    x.add_argument("--since", help="created on or after YYYY-MM-DD")
    x.add_argument("--search")
    x = s.add_parser("templates", parents=[common], help="test templates of a part")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[common],
                     help="create a part modelled on an existing one (write)")
    x.add_argument("--name", required=True)
    x.add_argument("--description", required=True)
    x.add_argument("--like", required=True,
                   help="existing part whose category and flags are copied")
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
    x.add_argument("--name", required=True, help="test name, e.g. '02 Leak test'")
    x.add_argument("--description", default="")
    _template_flags(x)
    x = s.add_parser("template-set", parents=[common],
                     help="change fields of a test template (write; no rename)")
    x.add_argument("ref", help="part")
    x.add_argument("template", help="template pk, key or name")
    x.add_argument("--description")
    _template_flags(x)
    return s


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
    if a.verb == "show":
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
    elif a.verb == "list":
        params = {}
        if a.category:
            params["category"] = a.category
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
    elif a.verb == "create":
        like = resolve.part(c, a.like)
        # the server's name filter is not exact, so match client-side
        same = [r for r in c.list("part/", limit=100, search=a.name.strip())
                if (r.get("name") or "").lower() == a.name.strip().lower()]
        payload = validate.check_part_create(a.name, a.description, like, same,
                                             testable=a.testable)
        c.write("POST", "part/", payload,
                target=f"new part {payload['name']!r} in category "
                       f"{like.get('category_name')}, flags as {like.get('name')}"
                       + (", testable" if a.testable else ""))
    elif a.verb == "bom":
        p = resolve.part(c, a.ref)
        rows = c.list("bom/", limit=a.limit, part=p["pk"], sub_part_detail="true")
        if a.json:
            return emit_json(rows)
        for r in rows:
            r["sub_name"] = (r.get("sub_part_detail") or {}).get("name")
            r["sub_units"] = (r.get("sub_part_detail") or {}).get("units")
        print(f"part {p['pk']} {p.get('name')} rev {p.get('revision')}")
        table(rows, [("pk", "pk", 6), ("part", "sub_part", 6), ("name", "sub_name", 32),
                     ("qty", "quantity"), ("units", "sub_units"),
                     ("note", "note", 40)], a.wide)
    elif a.verb == "bom-add":
        p = resolve.part(c, a.ref)
        sub = resolve.part(c, a.part)
        existing = c.list("bom/", limit=500, part=p["pk"])
        payload = validate.check_bom_add(p, sub, a.quantity, a.note, existing)
        c.write("POST", "bom/", payload,
                target=f"BOM of {p['pk']} {p.get('name')}: {a.quantity:g} "
                       f"{sub.get('units') or 'off'} of {sub.get('name')}")
    elif a.verb == "templates":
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
    elif a.verb == "params":
        p = resolve.part(c, a.ref)
        # InvenTree 1.x holds parameters in one generic table keyed by model.
        rows = c.list("parameter/", limit=200, model_type="part.part",
                      model_id=p["pk"], template_detail="true")
        for r in rows:
            r["name"] = (r.get("template_detail") or {}).get("name")
        emit_json(rows) if a.json else table(
            rows, [("pk", "pk", 6), ("template", "template"), ("name", "name", 30),
                   ("value", "data", 60)], a.wide)
    elif a.verb == "set-description":
        p = resolve.part(c, a.ref)
        text = validate.check_part_description(p, a.description)
        if text is None:
            print(f"no change: part {p['pk']} description already reads as given")
            return
        print(f"current: {p.get('description') or ''}")
        c.write("PATCH", f"part/{p['pk']}/", {"description": text},
                target=f"part {p['pk']} {p.get('name')}: description replaced",
                record_url=f"part/{p['pk']}/")
    elif a.verb == "set-ipn":
        p = resolve.part(c, a.ref)
        holders = c.list("part/", limit=50, IPN=a.ipn.strip())
        ipn = validate.check_part_ipn(p, a.ipn, holders)
        if ipn is None:
            print(f"no change: part {p['pk']} IPN is already {a.ipn.strip()!r}")
            return
        c.write("PATCH", f"part/{p['pk']}/", {"IPN": ipn},
                target=f"part {p['pk']} {p.get('name')}: IPN '' -> {ipn!r}",
                record_url=f"part/{p['pk']}/")
    elif a.verb == "param-set":
        p = resolve.part(c, a.ref)
        templates = c.list("parameter/template/", limit=500)
        existing = c.list("parameter/", limit=200, model_type="part.part",
                          model_id=p["pk"])
        method, tpl, current = validate.check_param_set(a.name, a.value, templates,
                                                        existing)
        value = a.value.strip()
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
    elif a.verb == "set-testable":
        p = resolve.part(c, a.ref)
        if not validate.check_set_testable(p):
            print(f"no change: part {p['pk']} {p.get('name')} is already testable")
            return
        c.write("PATCH", f"part/{p['pk']}/", {"testable": True},
                target=f"part {p['pk']} {p.get('name')}: testable no -> yes",
                record_url=f"part/{p['pk']}/")
    elif a.verb == "template-add":
        p = resolve.part(c, a.ref)
        existing = c.list("part/test-template/", limit=200, part=p["pk"])
        payload = validate.check_template_add(p, a.name, a.description,
                                              _flag_values(a), a.choices, existing)
        c.write("POST", "part/test-template/", payload,
                target=f"part {p['pk']} {p.get('IPN') or ''} {p.get('name')}: "
                       f"new template {a.name.strip()!r}")
    elif a.verb == "template-set":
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
