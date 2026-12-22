"""Command steps that several nouns share."""

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import CliError, resolve, validate
from .output import emit_json, table


@dataclass(frozen=True)
class Kind:
    """A record type named on the command line, for the verbs that apply
    to several."""

    find: Callable
    url: str
    model: str  # the server's name for it
    barcode: bool = True


KINDS = {
    "part": Kind(resolve.part, "part/{}/", "part"),
    "stock": Kind(resolve.stock, "stock/{}/", "stockitem"),
    "location": Kind(resolve.location, "stock/location/{}/", "stocklocation"),
    "company": Kind(resolve.company, "company/{}/", "company", barcode=False),
    "po": Kind(resolve.po, "order/po/{}/", "purchaseorder"),
    "so": Kind(resolve.so, "order/so/{}/", "salesorder"),
    "ro": Kind(resolve.ro, "order/ro/{}/", "returnorder"),
    "to": Kind(resolve.to, "order/transfer-order/{}/", "transferorder"),
    "build": Kind(resolve.build, "build/{}/", "build"),
}


def lookup(c, kind: str, ref: str) -> tuple[Kind, str, str]:
    """The kind, the record's URL and a label for it."""
    k = KINDS[kind]
    record = k.find(c, ref)
    return k, k.url.format(record["pk"]), describe(kind, record)


def describe(kind: str, record: dict) -> str:
    what = next((record[f] for f in ("reference", "pathstring", "full_name", "name", "SKU",
                                     "serial") if record.get(f)), None)
    return f"{kind} {what} (pk {record['pk']})" if what else f"{kind} pk {record['pk']}"


def set_notes(c, a, url: str, label: str, context: dict):
    """Replace a record's notes. The record is read from its own URL: the
    server leaves notes out of a list, which is how most references are
    resolved (read from 1.4.1 source 2026-12-22)."""
    current = c.get(url).get("notes")
    text = validate.check_notes(current, a.notes)
    if text is None:
        print(f"no change: {label} notes already read as given")
        return
    print(f"current: {current or ''}")
    c.write("PATCH", url, {"notes": text}, target=f"{label}: notes replaced",
            record_url=url, context=context)


def notes_parser(s, flags):
    x = s.add_parser("set-notes", parents=[flags], help="replace the notes (write)")
    x.add_argument("ref")
    x.add_argument("--notes", required=True)


def deletion(c, a, item: dict, resulting: float) -> dict:
    """Checks a change that may empty a stock item. Where the server will
    delete it, says so, and reads what goes with it for the write log."""
    if not validate.check_deletion(item, resulting, a.allow_delete):
        return {}
    pk = item["pk"]
    print(f"warning: this deletes stock pk {pk}; its history, test results and "
          "attachments are removed")
    if not c.apply:
        return {}
    return {"snapshot": {
        "history": c.list("stock/track/", limit=1000, item=pk),
        "tests": c.list("stock/test/", limit=1000, stock_item=pk),
        "attachments": c.list("attachment/", limit=200, model_type="stockitem",
                              model_id=pk)}}


def check_enabled(c, key: str, what: str):
    setting = c.get_or_none(f"settings/global/{key}/") or {}
    validate.check_enabled(setting.get("value"), key, what)


def stock_status_code(c, name: str) -> int:
    """A stock status by name. The instance's own states are read from
    the server, only when the name is not a standard one."""
    if name.strip().lower() not in validate.STOCK_STATUS:
        validate.add_stock_status(validate.custom_stock_states(c.get("generic/status/")))
    return validate.stock_status_code(name)


def attach(c, a, model_type: str, pk: int, target: str, name_in_skip: str | None = None):
    """Upload a.file to a record, unless a file of that name is there."""
    path = Path(a.file)
    name = a.upload_name or path.name
    existing = c.list("attachment/", limit=200, model_type=model_type, model_id=pk)
    size = path.stat().st_size if path.exists() else 0
    if not validate.check_attachment(path.exists(), size, name,
                                     [e.get("filename") for e in existing]):
        print(f"skip: {name} already attached to {name_in_skip or target}")
        return
    payload = {"model_type": model_type, "model_id": pk, "comment": a.comment}
    if not c.apply:
        c.write("POST", "attachment/", payload, target=target,
                files={"attachment": (name, None)})
        return
    with path.open("rb") as fo:
        c.write("POST", "attachment/", payload, target=target,
                files={"attachment": (name, fo)})


def attach_parser(x):
    x.add_argument("file")
    x.add_argument("--comment", default="")
    x.add_argument("--as", dest="upload_name", help="filename to store under")


def attachments_parser(s, flags):
    x = s.add_parser("attachments", parents=[flags], help="files and links on a record")
    x.add_argument("ref")


def attachments(c, a, model_type: str, pk: int, header: str):
    rows = c.list("attachment/", limit=a.limit, model_type=model_type, model_id=pk)
    if a.json:
        return emit_json(rows)
    print(header)
    table(rows, [("pk", "pk", 6), ("file or link", lambda r: r.get("filename") or r.get("link"), 50),
                 ("bytes", "file_size"), ("uploaded", "upload_date"),
                 ("comment", "comment", 50)], a.wide)


def label_parser(x):
    x.add_argument("--template", help="label template name or pk; omit to list them")
    x.add_argument("--printer", help="CUPS queue to send the PDF to")
    x.add_argument("-o", "--output", help="PDF to write (default: <noun>-labels_<pks>.pdf)")


def label(c, a, model_type: str, records: list[dict], describe, noun: str):
    """The server renders the label from its own template, so the QR code
    and layout are the ones the web UI prints. The PDF is kept locally and
    only goes to a printer when one is named."""
    templates = c.list("label/template/", limit=200, model_type=model_type)
    if not a.template:
        table(templates, [("pk", "pk", 4), ("name", "name", 40),
                          ("enabled", lambda r: "yes" if r.get("enabled") else "no"),
                          ("width", "width"), ("height", "height")])
        return
    tpl = validate.pick_label_template(templates, a.template)
    queues = subprocess.run(["lpstat", "-e"], capture_output=True,
                            text=True).stdout.split() if a.printer else []
    validate.check_printer(a.printer, queues)
    pks = validate.unique_pks([r["pk"] for r in records], noun)
    payload = {"template": tpl["pk"], "plugin": "inventreelabel", "items": pks}
    target = (f"{len(pks)} label(s), template {tpl['name']!r}: "
              + "; ".join(describe(r) for r in records)
              + (f"; print on {a.printer}" if a.printer else "; PDF only"))
    resp = c.write("POST", "label/print/", payload, target=target)
    if resp is None:
        return
    out = Path(a.output or f"{noun}-labels_{'-'.join(str(p) for p in pks)}.pdf")
    fetch_output(c, resp, out, "label")
    if a.printer:
        subprocess.run(["lp", "-d", a.printer, str(out)], check=True)


def pdf_parser(x, template: str | None = None):
    x.add_argument("--template", default=template, help="report template name or pk")
    x.add_argument("-o", "--output", help="PDF to write (default: named after the record)")


def pdf(c, a, model_type: str, pk: int, template: str, label: str, stem: str,
        context: dict):
    """The server renders the record on a report template, and keeps a
    copy on the record if the template says so; hence a write."""
    templates = c.list("report/template/", limit=200, model_type=model_type)
    tpl = validate.pick_label_template(templates, a.template or template, "report")
    resp = c.write("POST", "report/print/", {"template": tpl["pk"], "items": [pk]},
                   target=f"{label}: PDF on template {tpl['name']!r}", context=context)
    if resp is None:
        return
    out = Path(a.output or f"{stem.replace('/', '-')}.pdf")
    fetch_output(c, resp, out, "report")


def fetch_output(c, resp: dict, out: Path, what: str):
    """Wait for the server to render a label or report, and save it."""
    for _ in range(30):
        if resp.get("complete") or resp.get("output"):
            break
        time.sleep(1)
        resp = c.get(f"data-output/{resp['pk']}/")
    if not resp.get("output"):
        raise CliError(f"{what} output {resp.get('pk')} has no file: "
                       f"{resp.get('errors') or 'not complete after 30 s'}")
    c.download(resp["output"], out)
    print(f"wrote {out}")


def hold(c, url: str, record: dict, allowed, names: dict, what: str, label: str,
         context: dict):
    """Put an order or build on hold. Its issue verb takes it off again."""
    validate.check_status(record, allowed, names, what, "a hold")
    c.write("POST", f"{url}{record['pk']}/hold/", {}, target=f"{label} -> On Hold",
            record_url=f"{url}{record['pk']}/", context=context)
