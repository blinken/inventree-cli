from . import CliError, common as common_steps, resolve, validate
from .output import emit_json, kv, table

COLS = [("pk", "pk", 6), ("path", "pathstring", 60), ("description", "description", 40),
        ("structural", "structural"), ("external", "external"), ("items", "items"),
        ("type", "location_type")]


def register(sub, common):
    p = sub.add_parser("location", help="stock locations")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common], help="list stock locations")
    x.add_argument("--search", help="text found in the path")
    x = s.add_parser("show", parents=[common], help="one location")
    x.add_argument("ref", help="pk, name or path")
    x = s.add_parser("create", parents=[common],
                     help="create a location modelled on an existing one (write)")
    x.add_argument("--name", required=True)
    x.add_argument("--like", required=True,
                   help="existing location whose parent, type and flags are copied")
    x.add_argument("--description",
                   help="default: the pattern location's description")
    x = s.add_parser("set", parents=[common],
                     help="rename, describe, move or type a location (write)")
    x.add_argument("ref", help="pk, name or path")
    x.add_argument("--name")
    x.add_argument("--description")
    x.add_argument("--parent", help="location to move it under: pk, name or path")
    x.add_argument("--type", help="location type, by name")
    x = s.add_parser("label", parents=[common],
                     help="render labels and optionally print them (write)")
    x.add_argument("refs", nargs="+", help="one label each")
    common_steps.label_parser(x)
    return s


def run(c, a):
    VERBS[a.verb](c, a)


def _under(c, parent: int | None) -> list[dict]:
    # filtered here: a parent of None would be left out of the query
    return [r for r in c.list("stock/location/", limit=1000)
            if r.get("parent") == parent]


def list_(c, a):
    rows = c.list("stock/location/", limit=max(a.limit, 500), ordering="pathstring")
    if a.search:
        rows = [r for r in rows if a.search.lower() in (r.get("pathstring") or "").lower()]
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
    like = resolve.location(c, a.like)
    siblings = _under(c, like.get("parent"))
    payload = validate.check_location_create(a.name, a.description, like, siblings)
    parent = (like.get("pathstring") or "").rsplit("/", 1)[0] if like.get("parent") else "(top level)"
    c.write("POST", "stock/location/", payload,
            target=f"new location {payload['name']!r} under {parent}, as {like.get('name')}")


def set_(c, a):
    loc = resolve.location(c, a.ref)
    parent = resolve.location(c, a.parent) if a.parent else None
    under = parent["pk"] if parent else loc.get("parent")
    siblings = _under(c, under)
    validate.check_location_set(loc, a.name, parent, siblings)
    kind = None
    if a.type:
        types = c.list("stock/location-type/", limit=200)
        hits = [t for t in types if (t.get("name") or "").lower() == a.type.lower()]
        if len(hits) != 1:
            raise CliError(f"location type {a.type!r} matches {len(hits)} types")
        kind = hits[0]["pk"]
    payload = validate.check_field_changes(loc, {
        "name": a.name, "description": a.description, "location_type": kind,
        "parent": parent["pk"] if parent else None})
    if payload is None:
        print(f"no change: location {loc.get('pathstring')} already reads as given")
        return
    for k, v in payload.items():
        print(f"{k}: {loc.get(k)!r} -> {v!r}")
    c.write("PATCH", f"stock/location/{loc['pk']}/", payload,
            target=f"location {loc.get('pathstring')}: " + ", ".join(payload),
            record_url=f"stock/location/{loc['pk']}/", context={"location": loc})


VERBS = {"list": list_, "show": show, "create": create, "set": set_, "label": label}
