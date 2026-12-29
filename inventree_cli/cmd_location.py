"""The `location` noun: stock locations."""

import argparse

from . import CliError, common as common_steps, resolve, validate
from .output import changes, emit_json, kv, no_change, table

COLS = [("pk", "pk", 6), ("path", "pathstring", 60), ("description", "description", 40),
        ("structural", "structural"), ("external", "external"), ("items", "items"),
        ("type", "location_type")]

URL = "stock/location/"
SHOWN = 500  # by `list`, where --limit is not given


def register(sub, common):
    p = sub.add_parser("location", help="stock locations")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common], help="list stock locations")
    x.add_argument("--search", help="text found in the path")
    x = s.add_parser("show", parents=[common], help="one location")
    x.add_argument("ref", help="pk, name or path")
    x = s.add_parser("create", parents=[common], help="create a location (write)")
    x.add_argument("--name", required=True)
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--like", help="existing location to create it beside; its type and "
                                  "flags are copied, its description is not")
    g.add_argument("--parent", help="location to create it under: pk, name or path")
    g.add_argument("--top-level", action="store_true", help="create it under no other")
    x.add_argument("--description")
    x.add_argument("--type", help="location type, by name")
    x.add_argument("--structural", action=argparse.BooleanOptionalAction, default=None,
                   help="a location that only groups others and holds no stock")
    x.add_argument("--external", action=argparse.BooleanOptionalAction, default=None,
                   help="a location that is not on the site")
    x = s.add_parser("set", parents=[common],
                     help="rename, describe, move or type a location (write)")
    x.add_argument("ref", help="pk, name or path")
    x.add_argument("--name")
    x.add_argument("--description")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--parent", help="location to move it under: pk, name or path")
    g.add_argument("--top-level", action="store_true", help="move it out to the top level")
    x.add_argument("--type", help="location type, by name")
    common_steps.clear_arg(x, "location.set")
    x = s.add_parser("label", parents=[common],
                     help="render labels and optionally print them (write)")
    x.add_argument("refs", nargs="+", help="one label each")
    common_steps.label_parser(x)
    return s


def run(c, a):
    VERBS[a.verb](c, a)


def _type(c, name: str | None) -> int | None:
    """The pk of a location type, by its whole name in either case."""
    validate.check_given("--type", name)
    if name is None:
        return None
    hits = [t for t in c.list_all("stock/location-type/")
            if (t.get("name") or "").lower() == name.lower()]
    if len(hits) != 1:
        raise CliError(f"location type {name!r} matches {len(hits)} types")
    return hits[0]["pk"]


def list_(c, a):
    rows = common_steps.places(c, a, URL, SHOWN)
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def show(c, a):
    loc = resolve.location(c, a.ref)
    if a.json:
        return emit_json(loc)
    kv(loc, [("pk", "pk"), ("path", "pathstring"), ("description", "description"),
             ("structural", "structural"), ("external", "external"),
             ("type", "location_type"), ("items", "items"),
             ("sublocations", "sublocations")])


def label(c, a):
    places = [resolve.location(c, r) for r in a.refs]
    common_steps.label(c, a, "stocklocation", places,
                       lambda p: p.get("pathstring") or p.get("name"), "location")


def create(c, a):
    like, context, pattern = None, {}, ""
    if a.like is not None:
        like = resolve.location(c, a.like)
        parent, path = like.get("parent"), common_steps.above(like)
        context, pattern = {"like": like}, f", as {like.get('name')}"
    elif a.parent is not None:
        over = resolve.location(c, a.parent)
        parent, path = over["pk"], over.get("pathstring")
        context = {"location": over}
    else:
        parent, path = None, None
    payload = validate.check_location_create(
        a.name, a.description, like, common_steps.under(c, URL, parent), parent=parent,
        settings={"structural": a.structural, "external": a.external,
                  "location_type": _type(c, a.type)})
    c.write("POST", URL, payload, context=context,
            target=f"new location {payload['name']!r} {validate.place_text(path)}{pattern}")


def set_(c, a):
    clear = common_steps.cleared(a)
    loc = resolve.location(c, a.ref)
    parent = resolve.location(c, a.parent) if a.parent is not None else None
    if a.name is not None or parent is not None or a.top_level:
        to = parent["pk"] if parent else None if a.top_level else loc.get("parent")
        validate.check_location_set(loc, a.name, parent, common_steps.under(c, URL, to))
    payload = validate.check_tree_changes(loc, {
        "name": a.name, "description": a.description, "location_type": _type(c, a.type),
        "parent": parent["pk"] if parent else None}, a.top_level, clear)
    if payload is None:
        no_change(f"location {loc.get('pathstring')} already reads as given")
        return
    changes(loc, payload)
    moved = (validate.move_text(loc, common_steps.above(loc),
                                parent.get("pathstring") if parent else None)
             if "parent" in payload else "")
    c.write("PATCH", f"{URL}{loc['pk']}/", payload,
            target=f"location {loc.get('pathstring')}: "
                   + validate.fields_text(payload, clear) + moved,
            record_url=f"{URL}{loc['pk']}/", context={"location": loc})


VERBS = {"list": list_, "show": show, "create": create, "set": set_, "label": label}
