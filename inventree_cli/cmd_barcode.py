"""Barcodes: what a code identifies, and giving a record a custom one."""

from . import CliError, common, validate
from .output import emit_json


def register(sub, flags):
    p = sub.add_parser("barcode", help="scan and link barcodes")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("scan", parents=[flags], help="what a barcode identifies")
    x.add_argument("code")
    x = s.add_parser("link", parents=[flags],
                     help="give a record a custom barcode, such as a maker's (write)")
    x.add_argument("kind", choices=[n for n, k in common.KINDS.items() if k.barcode])
    x.add_argument("ref")
    x.add_argument("code")
    return s


def run(c, a):
    VERBS[a.verb](c, a)


def scan(c, a):
    found = c.scan(a.code)
    if found is None:
        raise CliError(f"no record has the barcode {a.code!r}")
    if a.json:
        return emit_json(found)
    for model, hit in found.items():
        if isinstance(hit, dict) and hit.get("pk") is not None:
            print(common.describe(model, {**(hit.get("instance") or {}), "pk": hit["pk"]}))


def link(c, a):
    kind, url, label = common.lookup(c, a.kind, a.ref)
    record = c.get(url)
    if not validate.check_barcode_link(record, label, kind.model, c.scan(a.code)):
        print(f"no change: {label} already answers to that barcode")
        return
    c.write("POST", "barcode/link/", {"barcode": a.code, kind.model: record["pk"]},
            target=f"{label}: custom barcode {a.code!r}", record_url=url,
            context={"record": record})


VERBS = {"scan": scan, "link": link}
