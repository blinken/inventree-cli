"""The `category` noun: part categories."""

from . import common, resolve, validate
from .output import changes, emit_json, kv, no_change, table

COLS = [("pk", "pk", 6), ("path", "pathstring", 60), ("description", "description", 40),
        ("structural", "structural"), ("parts", "part_count")]

URL = "part/category/"
SHOWN = 500  # by `list`, where --limit is not given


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
    g.add_argument("--like", help="existing category to create it beside; its settings are "
                                  "copied, its description is not")
    g.add_argument("--parent", help="category to create it under: pk, name or path")
    g.add_argument("--top-level", action="store_true", help="create it under no other")
    x.add_argument("--description")
    x = s.add_parser("set", parents=[flags],
                     help="rename, describe or move a category, or set the defaults "
                          "for its parts (write)")
    x.add_argument("ref", help="pk, name or path")
    x.add_argument("--name")
    x.add_argument("--description")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--parent", help="category to move it under: pk, name or path")
    g.add_argument("--top-level", action="store_true", help="move it out to the top level")
    x.add_argument("--default-location", help="location for its parts")
    x.add_argument("--keywords", help="default keywords for its parts")
    common.clear_arg(x, "category.set")
    return s


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    rows = common.places(c, a, URL, SHOWN)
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
    like, context, pattern = {}, {}, ""
    if a.like is not None:
        like = resolve.category(c, a.like)
        parent, path = like.get("parent"), common.above(like)
        context, pattern = {"like": like}, f", as {like.get('name')}"
    elif a.parent is not None:
        over = resolve.category(c, a.parent)
        parent, path = over["pk"], over.get("pathstring")
        context = {"category": over}
    else:
        parent, path = None, None
    payload = validate.check_category_create(a.name, a.description, parent, like,
                                             common.under(c, URL, parent))
    c.write("POST", URL, payload, context=context,
            target=f"new category {payload['name']!r} {validate.place_text(path)}{pattern}")


def set_(c, a):
    clear = common.cleared(a)
    cat = resolve.category(c, a.ref)
    parent = resolve.category(c, a.parent) if a.parent is not None else None
    if a.name is not None or parent is not None or a.top_level:
        to = parent["pk"] if parent else None if a.top_level else cat.get("parent")
        validate.check_category_set(cat, a.name, parent, common.under(c, URL, to), a.top_level)
    location = None
    if a.default_location is not None:
        loc = resolve.location(c, a.default_location)
        validate.check_location(loc)
        location = loc["pk"]
    payload = validate.check_tree_changes(cat, {
        "name": a.name, "description": a.description,
        "parent": parent["pk"] if parent else None,
        "default_location": location, "default_keywords": a.keywords}, a.top_level, clear)
    if payload is None:
        no_change(f"category {cat.get('pathstring')} already reads as given")
        return
    changes(cat, payload)
    moved = (validate.move_text(cat, common.above(cat),
                                parent.get("pathstring") if parent else None,
                                validate.CATEGORY_HOLDS)
             if "parent" in payload else "")
    c.write("PATCH", f"{URL}{cat['pk']}/", payload,
            target=f"category {cat.get('pathstring')}: "
                   + validate.fields_text(payload, clear) + moved,
            record_url=f"{URL}{cat['pk']}/", context={"category": cat})


VERBS = {"list": list_, "show": show, "create": create, "set": set_}
