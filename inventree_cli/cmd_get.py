"""Read an endpoint that has no verb of its own."""

from . import validate
from .output import emit_json, tell


def register(sub, flags):
    p = sub.add_parser("get", parents=[flags],
                       help="read an endpoint that has no verb, as JSON")
    p.add_argument("path", help="under api/, e.g. part/category/tree")
    p.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                   help="query filter; repeat for more")


def run(c, a):
    path = validate.check_read_path(a.path)
    params = validate.check_read_params(a.param)
    validate.check_read_history(path, params)
    # without a limit the server returns every record
    params.setdefault("limit", a.limit)
    out = c.get(path, **params)
    if isinstance(out, dict) and len(out.get("results") or []) < (out.get("count") or 0):
        tell(f"warning: {out['count']} results, showing {len(out['results'])} "
             "(raise --limit, or --param offset=N)")
    emit_json(out)
