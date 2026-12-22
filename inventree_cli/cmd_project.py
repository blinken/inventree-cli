from . import validate
from .output import emit_json, table

COLS = [("pk", "pk", 5), ("code", "code", 50), ("description", "description", 70)]


def register(sub, common):
    p = sub.add_parser("project", help="project codes")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common], help="list project codes")
    x.add_argument("--search", help="text found in the code or description")
    x = s.add_parser("create", parents=[common],
                     help="create a project code (write)")
    x.add_argument("--code", required=True)
    x.add_argument("--description", required=True)
    return s


def run(c, a):
    codes = c.list("project-code/", limit=max(a.limit, 500))
    if a.verb == "list":
        rows = sorted(codes, key=lambda r: (r.get("code") or "").lower())
        if a.search:
            q = a.search.lower()
            rows = [r for r in rows if q in (r.get("code") or "").lower()
                    or q in (r.get("description") or "").lower()]
        emit_json(rows) if a.json else table(rows, COLS, a.wide)
    elif a.verb == "create":
        payload = validate.check_project_create(a.code, a.description, codes)
        c.write("POST", "project-code/", payload,
                target=f"new project code {payload['code']}")
