"""Command steps that several nouns share."""

import time
from pathlib import Path

from . import CliError, validate
from .output import emit_json, table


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
