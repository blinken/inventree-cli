"""The `part` noun: parts, their BOMs, parameters, test templates, price
breaks and stocktakes."""

import argparse
import datetime as dt

from . import CliError, common as common_steps, output, resolve, validate
from .output import emit_json, kv, no_change, printable, table
from .output import quantity as qty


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
    x.add_argument("--description")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--like", help="existing part whose category and flags are copied")
    g.add_argument("--category", help="category, with the server's default flags")
    g.add_argument("--variant-of", help="template part the new part is a variant of")
    g.add_argument("--revision-of", help="part the new part is a revision of")
    x.add_argument("--revision", help="revision code, with --revision-of")
    x.add_argument("--ipn", help="internal part number; a part with one of its own may share "
                                 "its name")
    x.add_argument("--testable", action="store_true",
                   help="make the part testable even where the pattern part is not")
    x = s.add_parser("bom", parents=[common], help="bill of materials of an assembly")
    x.add_argument("ref")
    x = s.add_parser("bom-add", parents=[common],
                     help="add one line to an assembly's bill of materials (write)")
    x.add_argument("ref", help="assembly")
    x.add_argument("--part", required=True, help="component part")
    x.add_argument("--quantity", required=True, type=validate.finite_number,
                   help="per assembly, in the component's own units")
    x.add_argument("--note", default="")
    x.add_argument("--again", action="store_true",
                   help="add another line for a component that is on the BOM already")
    x = s.add_parser("params", parents=[common], help="a part's parameters")
    x.add_argument("ref")
    x = s.add_parser("set-description", parents=[common],
                     help="replace a part's description (write)")
    x.add_argument("ref")
    x.add_argument("--description", required=True)
    x = s.add_parser("set-ipn", parents=[common],
                     help="give a part its IPN (write)")
    x.add_argument("ref")
    x.add_argument("--ipn", required=True)
    x.add_argument("--replace", action="store_true",
                   help="put it in the place of the IPN the part has")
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
    x.add_argument("--description", required=True,
                   help="what the test checks; the server requires one")
    _template_flags(x)
    x = s.add_parser("template-set", parents=[common],
                     help="change fields of a test template (write; no rename)")
    x.add_argument("ref", help="part")
    x.add_argument("template", help="template pk, key or name")
    x.add_argument("--description")
    _template_flags(x)
    common_steps.clear_arg(x, "part.template-set")
    x = s.add_parser("set", parents=[common],
                     help="change a part's fields or flags (write)")
    x.add_argument("ref")
    for flag in ("name", "revision", "keywords", "units", "link"):
        x.add_argument(f"--{flag}")
    x.add_argument("--minimum-stock", type=validate.finite_number)
    x.add_argument("--default-location", help="pk, name or path")
    x.add_argument("--category", help="pk, name or path")
    for flag, on, off in (("active", "--active", "--inactive"),
                          ("locked", "--locked", "--unlocked")):
        g = x.add_mutually_exclusive_group()
        g.add_argument(on, dest=flag, action="store_true", default=None)
        g.add_argument(off, dest=flag, action="store_false", default=None)
    for flag in FLAGS:
        x.add_argument(f"--{flag}", action=argparse.BooleanOptionalAction, default=None)
    common_steps.clear_arg(x, "part.set")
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
    x.add_argument("--quantity", type=validate.finite_number)
    x.add_argument("--note")
    x.add_argument("--reference")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--optional", dest="optional", action="store_true", default=None)
    g.add_argument("--not-optional", dest="optional", action="store_false", default=None)
    common_steps.clear_arg(x, "part.bom-set")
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
    x.add_argument("--quantity", required=True, type=validate.finite_number)
    x.add_argument("--price", required=True, type=validate.finite_number)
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
                     help="record the stock level and value of a part, and of each "
                          "active variant under it (write)")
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


FLAGS = ("trackable", "assembly", "component", "purchaseable", "salable", "consumable",
         "testable")


def _template_flags(x):
    for field, on, off in (("required", "--required", "--not-required"),
                           ("requires_value", "--requires-value", "--no-value"),
                           ("requires_attachment", "--requires-attachment", "--no-attachment"),
                           ("enabled", "--enabled", "--disabled")):
        g = x.add_mutually_exclusive_group()
        g.add_argument(on, dest=field, action="store_true", default=None)
        g.add_argument(off, dest=field, action="store_false", default=None)
    x.add_argument("--choices", help="comma-separated, e.g. pass,fail")


def _flag_values(a) -> dict:
    return {k: getattr(a, k) for k in
            ("required", "requires_value", "requires_attachment", "enabled")
            if getattr(a, k) is not None}


COLS = [("pk", "pk", 6), ("IPN", "IPN", 14), ("name", "name", 32),
        ("rev", "revision", 6), ("active", "active"), ("stock", "total_in_stock"),
        ("category", "category_name", 24)]


def run(c, a):
    VERBS[a.verb](c, a)


def _label(p: dict) -> str:
    return f"part {p['pk']} {p.get('name')}"


def attach(c, a):
    p = resolve.part(c, a.ref)
    common_steps.attach(c, a, "part", p["pk"], _label(p), p.get("name"),
                        context={"part": p})


def set_notes(c, a):
    p = resolve.part(c, a.ref)
    common_steps.set_notes(c, a, validate.PART_MODEL, p["pk"], _label(p), {"part": p})


def attachments(c, a):
    p = resolve.part(c, a.ref)
    common_steps.attachments(c, a, "part", p["pk"], _label(p))


def label(c, a):
    parts = [resolve.part(c, r) for r in a.refs]
    common_steps.label(c, a, "part", parts, _label, "part", context={"items": parts})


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
    if a.category is not None:
        # Resolved even when numeric: the server lists every part for a
        # category pk it does not have (1.7.7 source, 2026-12-24).
        params["category"] = resolve.category(c, a.category)["pk"]
    if a.active:
        params["active"] = "true"
    if a.inactive:
        params["active"] = "false"
    validate.check_given("--search", a.search)
    if a.search:
        params["search"] = a.search
    since = common_steps.created_since(a.since, params)
    # newest first with --since, so that --limit keeps the latest
    rows = c.list("part/", limit=a.limit, ordering="-creation_date" if since else "IPN", **params)
    if since:
        rows = [r for r in rows if (r.get("creation_date") or "") >= since]
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def _same_name(c, name: str) -> list[dict]:
    """The parts with this name, as create stores one: in either case, and
    however the white space in it is written. The server has no filter
    for a whole name, so what its search finds is compared here."""
    name = validate.part_name(name)
    if not name:  # an empty search finds every part
        return []
    return [r for r in c.list_all("part/", search=name)
            if validate.part_name(r.get("name")).lower() == name.lower()]


def _family(c, p: dict) -> list[dict]:
    """The part's original and the other revisions of it."""
    family = validate.part_family(p)
    members = c.list_all("part/", revision_of=family)
    if family != p["pk"]:
        members.append(c.get(f"part/{family}/"))
    # compared again here: a server that did not know the filter would
    # answer with every part
    return [m for m in members if m and m.get("pk") != p["pk"]
            and family in (m.get("pk"), m.get("revision_of"))]


def _holders(c, ipn: str) -> list[dict]:
    """The parts with this IPN, in either case. An empty filter would list
    every part; the checks refuse an empty IPN."""
    return c.list_all("part/", IPN=ipn.strip()) if ipn.strip() else []


def _duplicates(c, others: list[dict]):
    """The server's PART_ALLOW_DUPLICATE_IPN, asked for only where another
    part has the IPN."""
    return common_steps.setting(c, "PART_ALLOW_DUPLICATE_IPN") if others else None


def create(c, a):
    if a.revision is not None and a.revision_of is None:
        raise CliError("--revision goes with --revision-of")
    same = _same_name(c, a.name)
    holders = [] if a.ipn is None else _holders(c, a.ipn)
    given = {"testable": a.testable, "ipn": a.ipn, "holders": holders}
    family = None
    if a.like is not None:
        like = resolve.part(c, a.like)
        payload = validate.check_part_create(a.name, a.description, like, same, **given)
        place = (f"category {like.get('category_name')}" if like.get("category") is not None
                 else "no category")
        retired = "the inactive part " if like.get("active") is False else ""
        where = f" in {place}, flags as {retired}{like.get('name')}"
        context = {"like": like}
    elif a.category is not None:
        category = resolve.category(c, a.category)
        payload = validate.check_part_in_category(a.name, a.description, category, same,
                                                  **given)
        where = f" in category {category.get('pathstring')}"
        context = {"category": category}
    elif a.variant_of is not None:
        template = resolve.part(c, a.variant_of)
        payload = validate.check_part_variant(a.name, a.description, template, same, **given)
        where = f", a variant of {template.get('name')}"
        context = {"like": template}
    else:
        original = resolve.part(c, a.revision_of)
        payload = validate.check_part_revision(a.name, a.description, a.revision,
                                               original, same, **given,
                                               duplicates=_duplicates(c, holders))
        family = original.get("pk")
        where = f", revision {payload['revision']} of part {family}"
        context = {"like": original}
    if "description" not in payload:
        where += ", no description"
    if a.testable:
        where += ", testable"
    if "IPN" in payload:
        where += (f", IPN {payload['IPN']!r}"
                  + validate.shared_ipn_note(payload["IPN"], holders))
    c.write("POST", "part/", payload, context=context,
            target=f"new part {payload['name']!r}{where}"
                   + validate.shared_name_note(same, family))


def bom(c, a):
    p = resolve.part(c, a.ref)
    rows = c.list("bom/", limit=a.limit, part=p["pk"], sub_part_detail="true")
    if a.json:
        return emit_json(rows)
    for r in rows:
        r["sub_name"] = (r.get("sub_part_detail") or {}).get("name")
        r["sub_units"] = (r.get("sub_part_detail") or {}).get("units")
    print(printable(f"{_label(p)} rev {p.get('revision')}"))
    table(rows, [("pk", "pk", 6), ("part", "sub_part", 6), ("name", "sub_name", 32),
                 ("qty", "quantity"), ("pieces", "piece_count"), ("units", "sub_units"),
                 ("note", "note", 40)], a.wide)


def _locking(c, p: dict):
    """The server's PART_ENABLE_LOCKING, asked for only where it matters."""
    return common_steps.setting(c, "PART_ENABLE_LOCKING") if p.get("locked") else None


def _bom_of(p: dict) -> str:
    """An assembly's BOM, for a target."""
    return (f"BOM of {p['pk']} {p.get('name')}"
            + (" (inactive)" if p.get("active") is False else ""))


def bom_add(c, a):
    p = resolve.part(c, a.ref)
    sub = resolve.part(c, a.part)
    existing = c.list_all("bom/", part=p["pk"])
    payload = validate.check_bom_add(p, sub, a.quantity, a.note, existing, a.again,
                                     _locking(c, p))
    held = None if a.again else validate.as_asked(existing, payload)
    if held:
        no_change(f"{sub.get('name')} is already on the BOM of {p.get('name')} as asked "
                  f"(line {held['pk']})")
        return
    c.write("POST", "bom/", payload,
            target=f"{_bom_of(p)}: {qty(a.quantity)} {sub.get('units') or 'off'} of "
                   f"{sub.get('name')}" + validate.bom_lines_note(existing, sub),
            context={"part": p, "child": sub})


def templates(c, a):
    p = resolve.part(c, a.ref)
    validate.check_testable(p)
    rows = c.list("part/test-template/", limit=a.limit, part=p["pk"],
                  ordering="test_name")
    if a.json:
        return emit_json(rows)
    print(printable(f"part {p['pk']} {p.get('IPN')} {p.get('name')} rev {p.get('revision')}"))
    table(rows, [("pk", "pk", 6), ("key", "key", 36), ("name", "test_name", 40),
                 ("enabled", "enabled"), ("required", "required"),
                 ("value", "requires_value"), ("attach", "requires_attachment"),
                 ("choices", "choices", 20), ("results", "results")], a.wide)


def params(c, a):
    p = resolve.part(c, a.ref)
    # InvenTree 1.x holds parameters in one generic table keyed by model.
    rows = c.list("parameter/", limit=a.limit, model_type=validate.PART_MODEL,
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
        no_change(f"part {p['pk']} description already reads as given")
        return
    print(printable(f"current: {p.get('description') or ''}"))
    c.write("PATCH", f"part/{p['pk']}/", {"description": text},
            target=f"{_label(p)}: description replaced",
            record_url=f"part/{p['pk']}/", context={"part": p})


def set_ipn(c, a):
    p = resolve.part(c, a.ref)
    holders = _holders(c, a.ipn)
    editable = (common_steps.setting(c, "PART_ALLOW_EDIT_IPN") if a.replace and p.get("IPN")
                else None)
    ipn = validate.check_part_ipn(p, a.ipn, holders, a.replace, editable,
                                  _duplicates(c, [h for h in holders if h["pk"] != p["pk"]]))
    if ipn is None:
        no_change(f"part {p['pk']} IPN is already {a.ipn.strip()!r}")
        return
    c.write("PATCH", f"part/{p['pk']}/", {"IPN": ipn},
            target=f"{_label(p)}: IPN {p.get('IPN') or ''!r} -> {ipn!r}"
                   + validate.shared_ipn_note(ipn, holders, p["pk"]),
            record_url=f"part/{p['pk']}/", context={"part": p})


def param_set(c, a):
    p = resolve.part(c, a.ref)
    # the server's filter is for the whole name, as the check is
    templates = c.list_all("parameter/template/", name=a.name)
    existing = c.list_all("parameter/", model_type=validate.PART_MODEL, model_id=p["pk"])
    method, tpl, current = validate.check_param_set(a.name, a.value, templates, existing,
                                                    part=p, locking=_locking(c, p))
    value = validate.param_value(tpl, a.value)
    if not method:
        no_change(f"{a.name} already reads {value!r}")
        return
    target = f"{_label(p)}: {a.name} {(current or {}).get('data')!r} -> {value!r}"
    if method == "POST":
        c.write("POST", "parameter/", {"model_type": validate.PART_MODEL,
                                       "model_id": p["pk"], "template": tpl["pk"],
                                       "data": value},
                target=target, context={"part": p})
    else:
        c.write("PATCH", f"parameter/{current['pk']}/", {"data": value},
                target=target, record_url=f"parameter/{current['pk']}/",
                context={"part": p})


def set_testable(c, a):
    p = resolve.part(c, a.ref)
    if not validate.check_set_testable(p):
        no_change(f"{_label(p)} is already testable")
        return
    c.write("PATCH", f"part/{p['pk']}/", {"testable": True},
            target=f"{_label(p)}: testable no -> yes",
            record_url=f"part/{p['pk']}/", context={"part": p})


def _variants(c, p: dict, **which) -> int:
    """How many variants there are under a part, at any depth."""
    return len(c.list_all("part/", ancestor=p["pk"], **which))


def _applies_to(c, p: dict) -> str:
    """For the target of a test template: on a template part it holds for
    every variant."""
    n = _variants(c, p) if p.get("is_template") else 0
    return f"; applies to its {n} variant(s)" if n else ""


def _inherited(c, p: dict, line: dict) -> str:
    """Checks a change to a BOM line that variants have too, and returns
    what its target says of them."""
    if not line.get("inherited"):
        return ""
    variants = c.list_all("part/", ancestor=p["pk"])
    locked = [v for v in variants if v.get("locked")]
    if locked:
        validate.check_inherited_lock(locked, _locking(c, locked[0]))
    return f"; its {len(variants)} variant(s) inherit the line" if variants else ""


def template_add(c, a):
    p = resolve.part(c, a.ref)
    validate.check_testable(p)
    # with those of the parts above it, among which the server wants the
    # key unique as well
    existing = c.list_all("part/test-template/", part=p["pk"])
    payload = validate.check_template_add(p, a.name, a.description,
                                          _flag_values(a), a.choices, existing)
    c.write("POST", "part/test-template/", payload,
            target=f"part {p['pk']} {p.get('IPN') or ''} {p.get('name')}: "
                   f"new template {a.name.strip()!r}" + _applies_to(c, p),
            context={"part": p})


def template_set(c, a):
    clear = common_steps.cleared(a)
    p = resolve.part(c, a.ref)
    validate.check_testable(p)
    tpl = resolve.template(c, p["pk"], a.template)
    validate.check_template_own(p, tpl)
    changes = validate.check_template_set(tpl, a.description, _flag_values(a),
                                          a.choices, clear)
    if not changes:
        no_change(f"template {tpl['pk']} {tpl['test_name']!r} already has these values")
        return
    output.changes(tpl, changes)
    if tpl.get("results"):
        print(f"note: {tpl['results']} existing result(s) are unaffected")
    reaches = _applies_to(c, p)
    if validate.lifts_test(tpl, changes):
        # the server lists the stock of the variants with that of the part
        outputs = [r for r in c.list_all("stock/", part=p["pk"], is_building="true")
                   if r.get("is_building")]
        if outputs:
            reaches += f"; {len(outputs)} output(s) in production no longer need to pass it"
    c.write("PATCH", f"part/test-template/{tpl['pk']}/", changes,
            target=f"{_label(p)}, template {tpl['pk']} {tpl['test_name']!r}: "
                   + validate.fields_text(changes, clear) + reaches,
            record_url=f"part/test-template/{tpl['pk']}/",
            context={"part": p, "template": tpl})


def _full(c, ref: str) -> dict:
    return c.get(f"part/{resolve.part(c, ref)['pk']}/")


def set_(c, a):
    clear = common_steps.cleared(a)
    p = _full(c, a.ref)
    pk = p["pk"]
    asked = {k: getattr(a, k) for k in
             ("name", "revision", "keywords", "units", "link", "minimum_stock",
              "active", "locked", *FLAGS)}
    if a.name is not None:
        asked["name"] = validate.part_name(a.name)  # as create stores one
    if a.category is not None:
        category = resolve.category(c, a.category)
        validate.check_part_category(category)
        asked["category"] = category["pk"]
    if a.default_location is not None:
        location = resolve.location(c, a.default_location)
        validate.check_location(location)
        asked["default_location"] = location["pk"]
    payload = validate.check_field_changes(p, asked, clear)
    if payload is None:
        no_change(f"{_label(p)} already reads as given")
        return

    facts = {}
    if "name" in payload:
        facts["same_name"] = [r for r in _same_name(c, payload["name"]) if r["pk"] != pk]
    if "revision" in payload:
        facts["family"] = _family(c, p)
    if "units" in payload:
        facts["stock"] = c.exists("stock/", part=pk)
        facts["supplier_parts"] = c.exists("company/part/", part=pk)
    if "units" in payload or payload.get("assembly") is False:
        facts["bom"] = c.exists("bom/", part=pk)
    if ("units" in payload or payload.get("trackable") is not None
            or payload.get("component") is False):
        facts["used_in"] = c.list_all("bom/", uses=pk, part_detail="true")
    if payload.get("trackable") is True:
        # variants of an assembly use its inherited lines too
        for line in [ln for ln in facts["used_in"] if ln.get("inherited")]:
            facts["used_in"] += [
                {"part": v["pk"], "part_detail": v}
                for v in c.list_all("part/", ancestor=line["part"])]
    if payload.get("trackable") is False:
        facts["serialised"] = c.exists("stock/", part=pk, serialized="true")
        # A line whose component the answer shows as not trackable is
        # dropped: a server that did not know the filter would answer
        # with the whole BOM.
        facts["trackable_components"] = [
            ln for ln in c.list_all("bom/", part=pk, sub_part_trackable="true",
                                    sub_part_detail="true")
            if (ln.get("sub_part_detail") or {}).get("trackable", True)]
    if payload.get("testable") is False:
        facts["test_templates"] = c.exists("part/test-template/", part=pk)
        # those of the parts above are listed for a variant too, so its own
        # are asked for only where there are none above
        facts["tested_variant"] = None if facts["test_templates"] else next(
            (v for v in c.list_all("part/", ancestor=pk, testable="true")
             if c.exists("part/test-template/", part=v["pk"])), None)
        facts["test_results"] = c.exists("stock/test/", part=pk)
    validate.check_part_set(p, payload, **facts)
    output.changes(p, payload)
    if payload.get("trackable") and c.exists("stock/", part=pk):
        print("note: existing stock is not serialised by this; `stock serialise` "
              "gives it serials")
    c.write("PATCH", f"part/{pk}/", payload,
            target=f"{_label(p)}: " + validate.fields_text(payload, clear)
                   + validate.shared_name_note(facts.get("same_name", ()),
                                               validate.part_family(p)),
            record_url=f"part/{pk}/", context={"part": p})


def used_in(c, a):
    p = resolve.part(c, a.ref)
    rows = c.list("bom/", limit=a.limit, uses=p["pk"], part_detail="true")
    if a.json:
        return emit_json(rows)
    print(printable(_label(p)))
    table(rows, [("line", "pk", 6), ("assembly", "part", 8),
                 ("name", lambda r: (r.get("part_detail") or {}).get("name"), 32),
                 ("qty", "quantity"), ("pieces", "piece_count")], a.wide)


def _report(c, a, url: str):
    p = resolve.part(c, a.ref)
    data = c.get(url.format(p["pk"]))
    if a.json:
        return emit_json(data)
    print(printable(_label(p)))
    kv(data, [(k.replace("_", " "), k) for k in data])


def requirements(c, a):
    _report(c, a, "part/{}/requirements/")


def pricing(c, a):
    _report(c, a, "pricing/part/{}/")


def _bom_line(c, assembly: dict, ref: str) -> dict:
    """A BOM line of an assembly, by its pk or by its component part. The
    server lists the lines the assembly inherits among them."""
    lines = c.list_all("bom/", part=assembly["pk"], sub_part_detail="true")
    return resolve.line(c, lines, ref, "BOM line", _label(assembly), part_field="sub_part")


def _component(line: dict) -> dict:
    """The component of a BOM line, as the line carries it."""
    return line.get("sub_part_detail") or {}


def bom_set(c, a):
    clear = common_steps.cleared(a)
    p = resolve.part(c, a.ref)
    line = _bom_line(c, p, a.line)
    validate.check_bom_line(p, line, _locking(c, p))
    if a.quantity is not None:
        validate.check_bom_quantity(a.quantity, _component(line))
    payload = validate.check_field_changes(line, {
        "quantity": a.quantity, "note": a.note, "reference": a.reference,
        "optional": a.optional}, clear)
    if payload is None:
        no_change(f"BOM line {line['pk']} already reads as given")
        return
    output.changes(line, payload)
    c.write("PATCH", f"bom/{line['pk']}/",
            {"part": line["part"], "sub_part": line["sub_part"], **payload},
            target=f"{_bom_of(p)}, line {line['pk']}: " + validate.fields_text(payload, clear)
                   + _inherited(c, p, line),
            record_url=f"bom/{line['pk']}/", context={"part": p, "line": line})


def substitute_add(c, a):
    p = resolve.part(c, a.ref)
    line = _bom_line(c, p, a.line)
    other = resolve.part(c, a.substitute)
    existing = c.list_all("bom/substitute/", bom_item=line["pk"])
    payload = validate.check_substitute_add(p, line, other, existing, _locking(c, p))
    held = validate.as_asked(existing, payload)
    if held:
        no_change(f"{other.get('name')} is already a substitute on line {line['pk']} "
                  f"(pk {held['pk']})")
        return
    replaced = " ".join(str(x) for x in (line["sub_part"], _component(line).get("name"))
                        if x is not None)
    c.write("POST", "bom/substitute/", payload,
            target=f"{_bom_of(p)}: {other.get('name')} may replace part {replaced} on line "
                   f"{line['pk']}" + _inherited(c, p, line),
            context={"part": p, "line": line, "substitute": other})


def related_add(c, a):
    p = resolve.part(c, a.ref)
    other = resolve.part(c, a.other)
    existing = c.list_all("part/related/", part=p["pk"])
    payload = validate.check_related_add(p, other, existing, a.note)
    held = validate.as_asked(existing, payload)
    if held:
        no_change(f"parts {p.get('name')} and {other.get('name')} are already related as asked "
                  f"(pk {held['pk']})")
        return
    c.write("POST", "part/related/", payload,
            target=f"relate part {p['pk']} {p.get('name')} and {other['pk']} "
                   f"{other.get('name')}",
            context={"part": p, "other": other})


def bom_copy(c, a):
    target = resolve.part(c, a.ref)
    source = resolve.part(c, a.source)
    mine = c.list_all("bom/", part=target["pk"])
    # Inherited lines are listed too, but only the source's own are copied
    theirs = [line for line in c.list_all("bom/", part=source["pk"],
                                          sub_part_detail="true")
              if line.get("part") == source["pk"]]
    payload = validate.check_bom_copy(target, source, mine, theirs, _locking(c, target))
    note = validate.inactive_on_bom(theirs)
    if note:
        print(printable(note))
    c.write("POST", f"part/{target['pk']}/bom-copy/", payload,
            target=f"{_bom_of(target)}: add {len(theirs)} line(s) from {source['pk']} "
                   f"{source.get('name')}",
            created=lambda: c.list_all("bom/", part=target["pk"]),
            context={"part": target, "source": source})


def bom_validate(c, a):
    p = resolve.part(c, a.ref)
    lines = c.list_all("bom/", part=p["pk"])
    validate.check_bom_validate(p, lines)
    url = f"part/{p['pk']}/bom-validate/"
    if c.get(url).get("bom_validated"):
        no_change(f"the BOM of {p.get('name')} is already validated")
        return
    c.write("PATCH", url, {"valid": True},
            target=f"{_bom_of(p)}: {len(lines)} line(s) recorded as checked by you",
            record_url=url, context={"part": p})


def price_break_add(c, a):
    p = resolve.part(c, a.ref)
    url = f"pricing/{a.kind}-price/"
    existing = c.list_all(url, part=p["pk"])
    fields = common_steps.price_fields(c, a, "price")
    validate.check_price_break(p, a.kind, a.quantity, a.price, existing,
                               fields.get("price_currency"))
    payload = {"part": p["pk"], "quantity": a.quantity, **fields}
    held = validate.as_asked(existing, payload)
    if held:
        there = validate.price_text(a.price, held.get("price_currency"))
        no_change(f"{validate.price_break_text(p, a.kind, a.quantity)} as asked, {there} "
                  f"(pk {held['pk']})")
        return
    price = validate.price_text(a.price, payload.get("price_currency"))
    c.write("POST", url, payload,
            target=f"{_label(p)}: {a.kind} price {price} from {qty(a.quantity)}",
            context={"part": p})


def param_template_add(c, a):
    existing = c.list_all("parameter/template/")
    payload = validate.check_param_template_add(a.name, a.units, a.description,
                                                a.choices, a.checkbox, existing)
    c.write("POST", "parameter/template/", payload,
            target=f"new part parameter template {payload['name']!r}")


def stocktake(c, a):
    """The server dates an entry by its own clock, and skips a part that
    has one dated its own today (1.7.7 source, 2026-12-25). It does not
    say what its date is, so the date here stands in for it: an entry
    dated today or later is taken as today's there. Where the server's
    day is still the one before, it skips a request that was sent; the
    note at the end says so, since the wait then finds nothing new."""
    p = resolve.part(c, a.ref)
    validate.check_stocktake_part(p)
    setting = c.get_or_none("settings/global/STOCKTAKE_ENABLE/") or {}
    validate.check_stocktake_enabled(setting.get("value"))
    today = dt.date.today()

    def entries():
        return c.list_all("part/stocktake/", part=p["pk"])

    have = entries()
    latest = max((r.get("date") or "" for r in have), default="")
    if latest >= today.isoformat():
        no_change(f"{_label(p)} already has a stocktake entry dated {latest}; the server "
                  "records one a day")
        return
    held = {h.get("pk") for h in have}

    def added():
        return any(r.get("pk") not in held for r in entries())

    # the server takes stock of the part and of every active part under it
    variants = _variants(c, p, active="true")
    sent = c.write("POST", "part/stocktake/generate/",
                   {"part": p["pk"], "generate_entry": True, "generate_report": False},
                   target=f"{_label(p)}: stocktake entry"
                          + (f" for the part and its {variants} active variant(s)"
                             if variants else ""),
                   context={"part": p}, done=added)
    if sent is None or latest < (today - dt.timedelta(days=1)).isoformat():
        return
    if common_steps.read_again(added, f"the stocktakes of {_label(p)}") is False:
        print(printable(f"note: no entry was added. The server holds one dated {latest} and "
                        "records one a day by its own date, which may still be that day"))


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
