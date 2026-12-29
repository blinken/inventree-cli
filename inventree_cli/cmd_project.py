"""The `project` noun: project codes."""

from . import common as common_steps, validate
from .output import emit_json, table

COLS = [("pk", "pk", 5), ("code", "code", 50), ("description", "description", 70)]

SHOWN = 500  # by `list`, where --limit is not given


def register(sub, common):
    p = sub.add_parser("project", help="project codes")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common], help="list project codes")
    x.add_argument("--search", help="text found in the code or description")
    x = s.add_parser("create", parents=[common],
                     help="create a project code (write)")
    x.add_argument("--code", required=True)
    x.add_argument("--description")
    return s


def _sorted(codes) -> list[dict]:
    return sorted(codes, key=lambda r: (r.get("code") or "").lower())


def run(c, a):
    if a.verb == "list":
        validate.check_given("--search", a.search)
        if a.search:
            # every hit of the server's search, which also takes the words
            # of a phrase one by one
            q = a.search.lower()
            rows = c.cut(_sorted(r for r in c.list_all("project-code/", search=a.search)
                                 if q in (r.get("code") or "").lower()
                                 or q in (r.get("description") or "").lower()), SHOWN)
        else:
            rows = _sorted(c.list("project-code/", limit=common_steps.list_limit(a, SHOWN)))
        emit_json(rows) if a.json else table(rows, COLS, a.wide)
    elif a.verb == "create":
        payload = validate.check_project_create(a.code, a.description,
                                                c.list_all("project-code/"))
        c.write("POST", "project-code/", payload,
                target=f"new project code {payload['code']}"
                       + ("" if "description" in payload else ", no description"))
