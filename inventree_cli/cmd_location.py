from . import resolve, validate
from .output import emit_json, table

COLS = [("pk", "pk", 6), ("path", "pathstring", 60), ("description", "description", 40),
        ("structural", "structural"), ("external", "external"), ("items", "items"),
        ("type", "location_type")]


def register(sub, common):
    p = sub.add_parser("location", help="stock locations")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common], help="list stock locations")
    x.add_argument("--search", help="text found in the path")
    x = s.add_parser("create", parents=[common],
                     help="create a location modelled on an existing one (write)")
    x.add_argument("--name", required=True)
    x.add_argument("--like", required=True,
                   help="existing location whose parent, type and flags are copied")
    x.add_argument("--description",
                   help="default: the pattern location's description")
    return s


def run(c, a):
    if a.verb == "list":
        rows = c.list("stock/location/", limit=max(a.limit, 500), ordering="pathstring")
        if a.search:
            rows = [r for r in rows if a.search.lower() in (r.get("pathstring") or "").lower()]
        emit_json(rows) if a.json else table(rows, COLS, a.wide)
    elif a.verb == "create":
        like = resolve.location(c, a.like)
        siblings = c.list("stock/location/", limit=500, parent=like.get("parent"))
        payload = validate.check_location_create(a.name, a.description, like, siblings)
        parent = (like.get("pathstring") or "").rsplit("/", 1)[0] if like.get("parent") else "(top level)"
        c.write("POST", "stock/location/", payload,
                target=f"new location {payload['name']!r} under {parent}, as {like.get('name')}")
