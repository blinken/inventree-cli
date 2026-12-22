"""Part categories."""

from . import resolve, validate
from .output import emit_json, kv, table

COLS = [("pk", "pk", 6), ("path", "pathstring", 60), ("description", "description", 40),
        ("structural", "structural"), ("parts", "part_count")]


def register(sub, flags):
    p = sub.add_parser("category", help="part categories")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[flags], help="list part categories")
    x.add_argument("--search", help="text found in the path")
    x = s.add_parser("show", parents=[flags], help="one category")
    x.add_argument("ref", help="pk, name or path")
    x = s.add_parser("create", parents=[flags], help="create a category (write)")
    x.add_argument("--name", required=True)
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--like", help="existing category whose parent and settings "
                                  "are copied")
    g.add_argument("--parent", help="category to create it under")
    x.add_argument("--description")
    x = s.add_parser("set", parents=[flags],
                     help="rename, describe or move a category (write)")
    x.add_argument("ref", help="pk, name or path")
    x.add_argument("--name")
    x.add_argument("--description")
    x.add_argument("--parent", help="category to move it under")
    x.add_argument("--default-location", help="location for its parts")
    x.add_argument("--keywords", help="default keywords for its parts")
    return s


def run(c, a):
    VERBS[a.verb](c, a)


def _under(c, parent: int | None) -> list[dict]:
    # filtered here: a parent of None would be left out of the query
    return [r for r in c.list("part/category/", limit=1000)
            if r.get("parent") == parent]


def list_(c, a):
    rows = c.list("part/category/", limit=max(a.limit, 500), ordering="pathstring")
    if a.search:
        rows = [r for r in rows if a.search.lower() in (r.get("pathstring") or "").lower()]
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def show(c, a):
    cat = resolve.category(c, a.ref)
    if a.json:
        return emit_json(cat)
    kv(cat, [("pk", "pk"), ("path", "pathstring"), ("description", "description"),
             ("structural", "structural"), ("default location", "default_location"),
             ("keywords", "default_keywords"), ("parts", "part_count"),
             ("subcategories", "subcategories")])


def create(c, a):
    like = resolve.category(c, a.like) if a.like else {}
    parent = resolve.category(c, a.parent)["pk"] if a.parent else like.get("parent")
    payload = validate.check_category_create(a.name, a.description, parent, like,
                                             _under(c, parent))
    c.write("POST", "part/category/", payload,
            target=f"new category {payload['name']!r}"
                   + (f" under pk {parent}" if parent else " at the top level"))


def set_(c, a):
    cat = resolve.category(c, a.ref)
    parent = resolve.category(c, a.parent) if a.parent else None
    under = parent["pk"] if parent else cat.get("parent")
    validate.check_location_set(cat, a.name, parent, _under(c, under), "category")
    location = None
    if a.default_location:
        loc = resolve.location(c, a.default_location)
        validate.check_location(loc)
        location = loc["pk"]
    payload = validate.check_field_changes(cat, {
        "name": a.name, "description": a.description,
        "parent": parent["pk"] if parent else None,
        "default_location": location, "default_keywords": a.keywords})
    if payload is None:
        print(f"no change: category {cat.get('pathstring')} already reads as given")
        return
    for k, v in payload.items():
        print(f"{k}: {cat.get(k)!r} -> {v!r}")
    c.write("PATCH", f"part/category/{cat['pk']}/", payload,
            target=f"category {cat.get('pathstring')}: " + ", ".join(payload),
            record_url=f"part/category/{cat['pk']}/", context={"category": cat})


VERBS = {"list": list_, "show": show, "create": create, "set": set_}
