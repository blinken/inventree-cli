"""Tags. Adding only; removing one is a web UI matter."""

from . import common, validate
from .output import emit_json, no_change, printable, table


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
    validate.check_given("--search", a.search)
    if a.kind:
        params["model_type"] = common.KINDS[a.kind].model
    if a.search:
        params["search"] = a.search
    rows = c.list("tag/", limit=a.limit, ordering="name", **params)
    emit_json(rows) if a.json else table(rows, [("pk", "pk", 6), ("name", "name", 40)], a.wide)


def show(c, a):
    _, url, label = common.lookup(c, a.kind, a.ref)
    # tags are only returned when asked for
    tags = validate.check_tags_known(c.get(url, tags="true"), label)
    if a.json:
        return emit_json(tags)
    print(printable(f"{label}: {', '.join(tags) or 'no tags'}"))


def add(c, a):
    _, url, label = common.lookup(c, a.kind, a.ref, write=True)
    record = c.get(url, tags="true")
    tags = validate.check_tag_add(record, label, a.tags)
    if tags is None:
        no_change(f"{label} already has {', '.join(a.tags)}")
        return
    c.write("PATCH", url, {"tags": tags},
            target=f"{label}: add tag(s) {', '.join(tags[len(record['tags']):])}",
            record_url=f"{url}?tags=true", context={"record": record})


VERBS = {"list": list_, "show": show, "add": add}
