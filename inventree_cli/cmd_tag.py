"""Tags. Adding only; removing one is a web UI matter."""

from . import common, validate
from .output import emit_json, table


def register(sub, flags):
    p = sub.add_parser("tag", help="tags on records")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[flags], help="tags in use")
    x.add_argument("--kind", choices=list(common.KINDS), help="only tags used on this kind")
    x.add_argument("--search")
    x = s.add_parser("show", parents=[flags], help="the tags on one record")
    x.add_argument("kind", choices=list(common.KINDS))
    x.add_argument("ref")
    x = s.add_parser("add", parents=[flags], help="add tags to a record (write)")
    x.add_argument("kind", choices=list(common.KINDS))
    x.add_argument("ref")
    x.add_argument("tags", nargs="+")
    return s


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    params = {}
    if a.kind:
        params["model_type"] = common.KINDS[a.kind].model
    if a.search:
        params["search"] = a.search
    rows = c.list("tag/", limit=a.limit, ordering="name", **params)
    emit_json(rows) if a.json else table(rows, [("pk", "pk", 6), ("name", "name", 40)], a.wide)


def show(c, a):
    _, url, label = common.lookup(c, a.kind, a.ref)
    # tags are only returned when asked for
    tags = c.get(url, tags="true").get("tags") or []
    if a.json:
        return emit_json(tags)
    print(f"{label}: {', '.join(tags) or 'no tags'}")


def add(c, a):
    _, url, label = common.lookup(c, a.kind, a.ref)
    record = c.get(url, tags="true")
    tags = validate.check_tag_add(record, label, a.tags)
    if tags is None:
        print(f"no change: {label} already has {', '.join(a.tags)}")
        return
    c.write("PATCH", url, {"tags": tags},
            target=f"{label}: add tag(s) {', '.join(tags[len(record['tags']):])}",
            record_url=f"{url}?tags=true", context={"record": record})


VERBS = {"list": list_, "show": show, "add": add}
