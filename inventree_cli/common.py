"""Command steps that several nouns share."""

import datetime as dt
import os
import subprocess
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import ApiError, CliError, SentError, resolve, validate
from .output import emit_json, no_change, printable, table, tell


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


def lookup(c, kind: str, ref: str, *, write: bool = False) -> tuple[Kind, str, str]:
    """The kind, the record's URL and a label for it. For a `write` a
    company is named in full (resolve.company)."""
    k = KINDS[kind]
    record = (resolve.company(c, ref, whole=True) if write and kind == "company"
              else k.find(c, ref))
    return k, k.url.format(record["pk"]), describe(kind, record)


def describe(kind: str, record: dict) -> str:
    # A stock item carries the SKU of the supplier part it came as, which
    # names what was ordered and not the item.
    fields = ("serial",) if kind in ("stock", "stockitem") else (
        "reference", "pathstring", "full_name", "name", "SKU", "serial")
    what = next((record[f] for f in fields if record.get(f)), None)
    return f"{kind} {what} (pk {record['pk']})" if what else f"{kind} pk {record['pk']}"


def note_of(c, model_type: str, pk: int) -> dict | None:
    """A record's note: its primary one, or the first where none is marked.
    Since InvenTree 1.7 notes are records of their own, and `model_type` is
    the server's "app.model" name."""
    # without template=false the server also returns templates for the type
    rows = c.list_all("note/", model_type=model_type, model_id=pk, template="false")
    mine = [n for n in rows if n.get("model_id") == pk]
    return next((n for n in mine if n.get("primary")), mine[0] if mine else None)


def notes_text(c, model_type: str, pk: int) -> str:
    return validate.note_text((note_of(c, model_type, pk) or {}).get("content"))


def write_note(c, note: dict | None, model_type: str, pk, content: str, **kw):
    """Replace a record's note, or give it its first one."""
    if note:
        url = f"note/{note['pk']}/"
        return c.write("PATCH", url, {"content": content}, record_url=url, **kw)
    return c.write("POST", "note/", {"model_type": model_type, "model_id": pk,
                                     "title": "Note", "content": content}, **kw)


def set_notes(c, a, model_type: str, pk: int, label: str, context: dict):
    """Replace a record's note, or add to it with --append, which leaves
    a.notes None. The policy reads the whole of the new note in the
    payload either way."""
    note = note_of(c, model_type, pk)
    current = (note or {}).get("content")
    added = getattr(a, "append", None)
    content = (validate.check_notes(current, a.notes) if added is None
               else validate.add_to_note(current, added))
    if content is None:
        no_change(f"{label} notes already " + ("read as given" if added is None
                                               else "end with that text"))
        return
    print(printable(f"current: {validate.note_text(current)}"))
    if added is not None:
        done = "text added to the notes"
    else:
        done = "notes replaced" + ("; the formatting of the old note is dropped"
                                   if validate.has_formatting(current) else "")
    write_note(c, note, model_type, pk, content, target=f"{label}: {done}", context=context)


def check_new_note(c, text: str):
    """Before creating a record that is to carry a note: a text the server
    would not take, or a server without the note API, would leave the record
    made and the note lost."""
    validate.check_notes(None, text)
    c.exists("note/")


def read_again(read: Callable, what: str):
    """What `read` gives, for what a verb says of a record once its write
    has gone; None where it cannot be read. That decides nothing, so it is
    a note and no error: a script takes an error for a write that failed,
    and sends it again."""
    try:
        return read()
    except CliError as e:
        tell(f"note: {what} could not be read again ({e}); what was sent stands")
        return None


def add_note(c, model_type: str, created, text: str, what: str, verb: str):
    """The note of records just created, which the server takes as a second
    request. `created` is the create's response, None on a dry run. The
    policy saw the create, with the text in its args."""
    content = validate.check_notes(None, text)
    if created is None:
        pks = [f"<pk of the new {what}>"]
    else:
        rows = created if isinstance(created, list) else [created]
        pks = [r["pk"] for r in rows if r.get("pk") is not None]
        if not pks:
            raise SentError(f"the {what} was created, but the server did not say which "
                            f"it is; its notes are not stored. Add them with `{verb}`")
    for i, pk in enumerate(pks):
        try:
            write_note(c, None, model_type, pk, content, target=f"{what} {pk}: notes",
                       check=False, aside=True, add_with=verb)
        except ApiError as e:
            left = ", ".join(str(p) for p in pks[i:])
            raise SentError(f"{what} pk {left} created, but the notes are not stored "
                            f"({e}). Add them with `{verb}`; do not re-run the create")


def next_reference(c, url: str, given: str | None, what: str) -> str:
    """The reference of a new order or build: the one given, else the next
    in the server's sequence, which it offers as the default of the field.
    One that is taken is refused, since the server would only say that the
    reference must be unique."""
    ref = given
    if ref is None:
        ref = (c.options(url).get("actions", {}).get("POST", {})
               .get("reference", {}).get("default"))
        if not ref:
            raise CliError(f"could not determine next {what} reference; give --reference")
    elif not ref.strip():
        raise CliError("--reference is empty; leave it out to take the next in sequence")
    if c.exists(url, reference=ref):
        raise CliError(f"{what} reference {ref} already exists")
    return ref


def line_currency(c, a, order: dict | None = None, company: dict | None = None) -> str | None:
    """The currency of a price that goes on an order, or on a supplier
    part of `company` (validate.price_currency). The company of an order
    is read only where neither the command line nor the order says."""
    if company is None and order and not a.currency and not order.get("order_currency"):
        pk = order.get("supplier") or order.get("customer")
        company = c.get_or_none(f"company/{pk}/") if pk else None
    return validate.price_currency(a.currency, c.config.currency, order, company)


def changed_currency(c, a, order: dict, line: dict, field: str) -> str | None:
    """The currency to send with a change to a line of an order, `field`
    being its price. A line that has a price keeps the currency of it. One
    that has none holds the server's default currency, and a price sent
    alone would be taken to be in that (1.7.7 source, 2026-12-26)."""
    if a.price is None or line.get(field) is not None:
        validate.check_given("--currency", a.currency)
        return a.currency
    return line_currency(c, a, order)


def credited(c, order: dict, price: float | None) -> dict | None:
    """The company of an order, where an extra line is a credit on one that
    names no currency: the total it is held against is then in that
    company's (validate.credit_note)."""
    pk = order.get("supplier") or order.get("customer")
    if price is None or price >= 0 or order.get("order_currency") or not pk:
        return None
    return c.get_or_none(f"company/{pk}/")


def price_fields(c, a, field: str, order: dict | None = None,
                 company: dict | None = None) -> dict:
    """The price of a new line or price break, as the fields to send:
    `field` and its currency. The currency is the one given, else that of
    the `order` or `company` the price belongs to, else the site's, else
    left to the server. Nothing where no price is given, and no currency
    is looked for then."""
    validate.check_given("--currency", a.currency)
    if a.price is None:
        return {}
    currency = line_currency(c, a, order, company)
    return {field: a.price, **({f"{field}_currency": currency} if currency else {})}


def project_code(c, ref: str | None) -> tuple[dict | None, str]:
    """The project code of a new order or build, and what the target says
    of it. The record goes to the policy as `project_code`: a site that
    wants an inactive one refused does so there."""
    if ref is None:
        return None, ""
    code = resolve.project_code(c, ref)
    return code, validate.project_code_text(code)


def list_limit(a, default: int) -> int:
    """--limit where it was given, else a list's own default."""
    return a.limit if getattr(a, "limit_given", True) else default


def extra_lines(rows: list[dict], wide: bool):
    """The extra lines of an order, under its show verb; nothing where it
    has none."""
    if rows:
        print("extra lines:")
        table(rows, [("pk", "pk", 6), ("reference", "reference", 40), ("qty", "quantity"),
                     ("price", "price"), ("currency", "price_currency")], wide)


def created_since(text: str | None, params: dict) -> str | None:
    """--since of a list, as the ISO text to compare dates of creation
    with; None where it is not given. The server's filter is for records
    created after a day (1.7.7 source, 2026-12-25), so `params` asks for
    the day before. Its answer is compared again by the caller."""
    if text is None:
        return None
    since = validate.parse_date(text, "--since")
    if since > dt.date.min:
        params["created_after"] = (since - dt.timedelta(days=1)).isoformat()
    return since.isoformat()


def places(c, a, url: str, shown: int) -> list[dict]:
    """The locations or categories of a list verb, `shown` of them unless
    --limit says otherwise. The server's search takes in descriptions, and
    the words of a phrase one by one, so every hit of it is read and its
    path compared here."""
    validate.check_given("--search", a.search)
    if not a.search:
        return c.list(url, limit=list_limit(a, shown), ordering="pathstring")
    text = a.search.lower()
    return c.cut([r for r in c.list_all(url, search=a.search, ordering="pathstring")
                  if text in (r.get("pathstring") or "").lower()], shown)


def under(c, url: str, parent: int | None) -> list[dict]:
    """The locations or categories directly under one, or at the top. The
    answer is compared again here: a server that did not know the filter
    would answer with every one."""
    asked = {"top_level": "true"} if parent is None else {"parent": parent}
    return [r for r in c.list_all(url, **asked) if r.get("parent") == parent]


def above(place: dict) -> str | None:
    """The path of the parent of a location or category: its own less its
    name, which may hold a "/". None at the top level. A parent whose path
    is not to be had that way is named by its pk."""
    if place.get("parent") is None:
        return None
    path, name = place.get("pathstring") or "", f"/{place.get('name')}"
    path = path.removesuffix(name) if path.endswith(name) else path.rpartition("/")[0]
    return path or f"pk {place['parent']}"


def is_variant(c, part: int, of: int) -> bool:
    """Whether a part is another or a variant under it, at any depth."""
    seen = set()
    while part and part not in seen:
        if part == of:
            return True
        seen.add(part)
        part = c.get(f"part/{part}/").get("variant_of")
    return False


def variant_of(c, part: int) -> set[int]:
    """The parts that a part is a variant of, at any depth."""
    above = set()
    while (part := c.get(f"part/{part}/").get("variant_of")) and part not in above:
        above.add(part)
    return above


def line_variants(c, line: dict, items: list[dict]) -> set[int]:
    """The parts of these stock items that are a variant of the part of an
    order line."""
    parts = {item.get("part") for item in items} - {line.get("part")}
    return {pk for pk in parts if is_variant(c, pk, line.get("part"))}


def line_serial(c, line: dict, serial: str) -> dict:
    """The stock item that one value of --serials names for an order line:
    a serial, on the line's part or a variant of it before any other part,
    or pk:<n>. A serial that several of those carry is refused, since any
    of them fills the line."""
    if serial.startswith("pk:"):
        return resolve.stock(c, serial)
    try:
        return resolve.stock(c, f"serial:{serial}", part=line["part"])
    except resolve.AmbiguousError as several:
        return validate.check_so_serial(line, serial, several.matches,
                                        line_variants(c, line, several.matches))


def place_path(c, pk: int | None) -> str:
    """Where a location stands, for a `show` verb: its path, or "" where
    the record names none."""
    location = (c.get_or_none(f"stock/location/{pk}/") or {"pathstring": f"pk {pk}"}) if pk else {}
    return location.get("pathstring") or location.get("name") or ""


def customer_of(c, order: dict) -> dict:
    return (c.get_or_none(f"company/{order['customer']}/") or {}) if order.get("customer") else {}


def reissued(order: dict) -> str:
    """For the target of an issue. The server sets the issue date of an
    order anew each time it comes off hold, and it cannot be put back
    through the API (1.7.7 source, 2026-12-25)."""
    if not order.get("issue_date"):
        return ""
    return f"; the server replaces its issue date, {order['issue_date']}, with today's"


# A stock item's history, without the entries of records under it.
_HISTORY = {"model_type": "stock.stockitem", "include_children": "false"}


def audit_entries(c, pk: int, limit: int) -> list[dict]:
    """A stock item's history, for display."""
    return c.list("audit/", limit=limit, model_id=pk, **_HISTORY)


def split_from(c, pk: int) -> list[dict]:
    """The stock items split from one. The answer is filtered again here:
    a server ignores a filter it does not know and returns all stock."""
    return [r for r in c.list_all("stock/", parent=pk) if r.get("parent") == pk]


def notes_args(x):
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--notes", help="the whole note, as plain text")
    g.add_argument("--append", help="text to add after the note as it stands")


def notes_parser(s, flags):
    x = s.add_parser("set-notes", parents=[flags],
                     help="replace the notes, or add to them (write)")
    x.add_argument("ref")
    notes_args(x)


def deletion(c, a, item: dict, resulting: float) -> dict:
    """Checks a change that may empty a stock item. Where the server will
    delete it, says so, and reads what goes with it for the write log.
    Each list is read whole or the command is refused: the log is the
    only copy there will be, and one cut short would pass for all of it."""
    if not validate.check_deletion(item, resulting, a.allow_delete):
        return {}
    pk = item["pk"]
    print(f"warning: this deletes stock pk {pk}; its notes, test results and "
          "attachments are removed, and `stock history` can no longer read it")
    if not c.apply:
        return {}
    return {"snapshot": {
        "history": c.list_all("audit/", model_id=pk, **_HISTORY),
        "notes": c.list_all("note/", model_type="stock.stockitem", model_id=pk,
                            template="false"),
        "tests": c.list_all("stock/test/", stock_item=pk),
        "attachments": c.list_all("attachment/", model_type="stockitem", model_id=pk)}}


def returned_allocations(c, item: dict, quantity: float) -> dict:
    """Before stock goes back into stock, off an order or not: the sales
    order allocations the server deletes with it, as the `snapshot` of
    write(), and a warning that names their shipments. Only a whole item
    loses any: for less the server splits off a new item, which has none
    (1.7.7 source, 2026-12-26). Compared by item again here, since a
    server that did not know the filter would name other shipments."""
    if validate.exact(quantity) < validate.exact(item.get("quantity")):
        return {}
    lost = [al for al in c.list_all("order/so-allocation/", item=item["pk"], order_detail="true")
            if al.get("item") == item["pk"]]
    warning = validate.lost_allocations(lost)
    if warning is None:
        return {}
    print(printable(warning))
    return {"snapshot": {"allocations": lost}}


def clear_arg(x, event: str):
    """--clear, for the fields that `event`, a set verb, offers."""
    flags = validate.CLEARABLE[event]
    x.add_argument("--clear", action="append", default=[], choices=[*flags], metavar="FIELD",
                   help=f"empty a field, named as its flag is: {', '.join(flags)}; may be given "
                        "again")


def cleared(a) -> list[validate.Clearable]:
    """The fields that --clear names on this command (validate.check_clear)."""
    flags = validate.CLEARABLE[f"{a.noun}.{a.verb}"]
    return validate.check_clear(flags, a.clear,
                                {flag: getattr(a, flag.replace("-", "_")) for flag in flags})


def accept_short_arg(x, word: str, close: str = "close the order"):
    x.add_argument("--accept-short", action="store_true",
                   help=f"{close} although not all of it was {word}; the plan lists what is "
                        f"missing. Refused where nothing at all was {word}")


def say_short(a, short: list[str]):
    """Say that --accept-short was not needed, where nothing is short."""
    if a.accept_short and not short:
        print("note: --accept-short is not needed here")


def concession_args(x):
    x.add_argument("--accept-status", help="use stock in this status (attention, damaged or "
                   "returned) under a recorded decision; needs --concession")
    x.add_argument("--concession", help="reference of the record that says why the "
                   "stock is released")


def accepted_status(a) -> int | None:
    """The stock status code released under a concession, or None."""
    return validate.check_concession(a.accept_status, a.concession)


def say_concession(a, accepted: int | None, items: list[dict], done: str):
    """Say what the concession releases, or that nothing here needed it:
    the reference goes in the write log either way."""
    if accepted is None:
        return
    status = a.accept_status.strip().lower()
    if validate.concession_used(items, accepted):
        print(printable(f"concession: {a.concession.strip()}; {status} stock is {done} "
                        "as if OK"))
    else:
        print(printable(f"concession: {a.concession.strip()} is not needed: none of this "
                        f"stock is {status}"))


def setting(c, key: str):
    """The value of a setting of the server, None where it cannot be read.
    A verb that asks here holds to the stricter reading of None."""
    try:
        return (c.get_or_none(f"settings/global/{key}/") or {}).get("value")
    except ApiError:
        return None


_CORRECTABLE = {"po": validate.PO_CORRECTABLE, "so": validate.SO_CORRECTABLE,
                "ro": validate.RO_CORRECTABLE}


def check_correctable(c, noun: str, order: dict, quantities: bool = False) -> str:
    """Whether a `po`, `so` or `ro` takes a change to its header or lines,
    and what the target adds for a closed one: validate.check_correctable.
    The server's setting is read only for a Complete order."""
    kind = _CORRECTABLE[noun]
    complete = kind["names"].get(order.get("status")) == "Complete"
    return validate.check_correctable(
        order, **kind, quantities=quantities,
        unlocked=setting(c, kind["setting"]) if complete and not quantities else None)


def check_enabled(c, key: str, what: str):
    setting = c.get_or_none(f"settings/global/{key}/") or {}
    validate.check_enabled(setting.get("value"), key, what)


def unexpired_on(c, allowed: str) -> dt.date | None:
    """Today where the server is set not to put expired stock to the use
    that its setting `allowed` names (STOCK_ALLOW_EXPIRED_SALE,
    STOCK_ALLOW_EXPIRED_BUILD), else None."""
    enabled, allowed = ((c.get_or_none(f"settings/global/{key}/") or {}).get("value")
                        for key in ("STOCK_ENABLE_EXPIRY", allowed))
    return None if validate.uses_expired(enabled, allowed) else dt.date.today()


def stock_status_code(c, name: str) -> int:
    """A stock status by name. The instance's own states are read from
    the server, only when the name is not a standard one."""
    if name.strip().lower() not in validate.STOCK_STATUS:
        validate.add_stock_status(validate.custom_stock_states(c.get("generic/status/")))
    return validate.stock_status_code(name)


def upload_limit(c) -> int | None:
    """The most the server takes in one upload, in MB, where it says."""
    setting = c.get_or_none("settings/global/INVENTREE_UPLOAD_MAX_SIZE/") or {}
    try:
        return int(setting.get("value"))
    except (TypeError, ValueError):
        return None


def check_upload(c, path: Path, name: str, existing_names: list | None = None,
                 limited: bool = True) -> bool:
    """The checks on a local file before it is uploaded as `name`. False
    when a file of that name is among `existing_names`. `limited` says
    that the server holds the upload to its own size limit, as it does an
    attachment and not the file of a test result (1.7.7 source,
    2026-12-25). For the target of either see validate.size_note."""
    is_file = path.is_file()
    validate.check_local_file(str(path), path.exists(), is_file,
                              is_file and os.access(path, os.R_OK))
    return validate.check_attachment(True, path.stat().st_size, name, existing_names or [],
                                     upload_limit(c) if limited else None)


@contextmanager
def opened(path: Path, so_far: str = "nothing was sent"):
    """A local file, open to be uploaded. One that will not open is a
    refusal: the request that would carry it has not gone. `so_far` says
    what an earlier request of the same command has done."""
    try:
        fo = path.open("rb")
    except OSError as e:
        raise CliError(f"cannot read {path}: {e.strerror or e}; {so_far}") from e
    with fo:
        yield fo


def attach(c, a, model_type: str, pk: int, target: str, name_in_skip: str | None = None,
           context: dict | None = None):
    """Upload a.file to a record, unless that file is there: see
    validate.check_same_file."""
    validate.check_given("--as", a.upload_name)
    path = Path(a.file)
    name = a.upload_name or path.name
    held = c.list_all("attachment/", model_type=model_type, model_id=pk)
    stored = validate.stored_filename(name)
    if not check_upload(c, path, name, [e.get("filename") for e in held]):
        there = [e for e in held if e.get("filename") in (name, stored)]
        no_change(validate.check_same_file(there, path.stat().st_size, name,
                                           name_in_skip or target))
        return
    payload = {"model_type": model_type, "model_id": pk, "comment": a.comment}
    target = (f"{target}: attach {name}" + (f", stored as {stored}" if stored != name else "")
              + validate.size_note(path.stat().st_size))
    if not c.apply:
        c.write("POST", "attachment/", payload, target=target, context=context,
                files={"attachment": (name, None)})
        return
    with opened(path) as fo:
        resp = c.write("POST", "attachment/", payload, target=target, context=context,
                       files={"attachment": (name, fo)})
    got = resp.get("filename") if isinstance(resp, dict) else None
    if got and got != stored:
        tell(f"warning: the server stored it as {got}, not {stored}, so a re-run will not find "
             "it and will upload it again")


def attach_parser(x):
    x.add_argument("file")
    x.add_argument("--comment", default="")
    x.add_argument("--as", dest="upload_name", help="filename to store under")


def attachments_parser(s, flags):
    x = s.add_parser("attachments", parents=[flags], help="files and links on a record")
    x.add_argument("ref")


def attachment_lines(atts: list[dict]):
    """The files and links on a record, a line each, under a show verb."""
    print(f"attachments ({len(atts)}):")
    for at in atts:
        print(printable(f"  {at.get('pk')}  {at.get('filename') or at.get('link')}  "
                        f"{at.get('comment') or ''}"))


def attachments(c, a, model_type: str, pk: int, header: str):
    rows = c.list("attachment/", limit=a.limit, model_type=model_type, model_id=pk)
    if a.json:
        return emit_json(rows)
    print(printable(header))
    table(rows, [("pk", "pk", 6),
                 ("file or link", lambda r: r.get("filename") or r.get("link"), 50),
                 ("bytes", "file_size"), ("uploaded", "upload_date"),
                 ("comment", "comment", 50)], a.wide)


def label_parser(x):
    x.add_argument("--template", help="label template name or pk; omit to list them")
    x.add_argument("--printer", help="CUPS queue to send the PDF to")
    x.add_argument("-o", "--output",
                   help="PDF to write (default: <noun>-labels_<pks>.pdf, or "
                        "<noun>-labels_<first pk>-and-<n>-more.pdf where that is too long)")


def output_path(given: str | None, default: str) -> tuple[Path, str]:
    """Where a label or report is to be saved, checked before anything is
    sent, and how the target says so."""
    validate.check_given("--output", given)
    out = Path(given or default)
    replaced = validate.check_output(str(out), bool(given), os.path.lexists(out), out.is_dir(),
                                     out.parent.is_dir())
    return out, f"{'replaces' if replaced else 'saved as'} {out}"


def _queues(printer: str) -> list[str]:
    """The print queues of CUPS, the Unix printing system, on this machine."""
    try:
        found = subprocess.run(["lpstat", "-e"], capture_output=True, text=True, check=False)
    except OSError as e:
        raise CliError("--printer needs the CUPS commands lpstat and lp on this machine, and "
                       f"lpstat cannot be run ({e.strerror or e})") from e
    if found.returncode:
        raise CliError(f"cannot tell whether {printer!r} is a print queue: lpstat failed "
                       f"({found.stderr.strip() or f'exit status {found.returncode}'})")
    return found.stdout.split()


def _print(printer: str, out: Path):
    """Send a saved label to a queue. The label is rendered and saved by
    now, so a failure is not a refusal and says where the file is."""
    try:
        job = subprocess.run(["lp", "-d", printer, "--", str(out)], check=True,
                             stdout=subprocess.PIPE, text=True)
    except (OSError, subprocess.CalledProcessError) as e:
        reason = (f"exit status {e.returncode}" if isinstance(e, subprocess.CalledProcessError)
                  else e.strerror or str(e))
        raise SentError(f"the label is saved as {out} but was not printed: lp failed "
                        f"({reason}). Print that file by hand; do not render it again") from e
    # what lp says of its job, which is not for a stdout that holds JSON
    if job.stdout:
        tell(job.stdout.rstrip("\n"))


def label(c, a, model_type: str, records: list[dict], describe, noun: str,
          context: dict | None = None):
    """The server renders the label from its own template, so the QR code
    and layout are the ones the web UI prints. The PDF is kept locally and
    only goes to a printer when one is named."""
    for flag, given in (("--template", a.template), ("--printer", a.printer)):
        validate.check_given(flag, given)
    pks = validate.unique_pks([r["pk"] for r in records], noun)
    # Given `items`, the server leaves out a template whose filters exclude
    # one of the records, as it does for the web UI. Its print endpoints
    # check no filter (1.7.7 source, 2026-12-25).
    templates = c.list_all("label/template/", model_type=model_type,
                           items=",".join(str(pk) for pk in pks))
    if not a.template:
        given = [flag for flag, value in (("--printer", a.printer), ("--output", a.output))
                 if value]
        if given:
            raise CliError(f"{' and '.join(given)} given without --template, which names the "
                           "label to render; without it the templates are only listed")
        if a.json:
            return emit_json(templates)
        table(templates, [("pk", "pk", 4), ("name", "name", 40),
                          ("enabled", lambda r: "yes" if r.get("enabled") else "no"),
                          ("width", "width"), ("height", "height")], a.wide)
        return
    tpl = validate.pick_label_template(templates, a.template)
    validate.check_printer(a.printer, _queues(a.printer) if a.printer else [])
    out, where = output_path(a.output, validate.label_file_name(noun, pks))
    payload = {"template": tpl["pk"], "plugin": "inventreelabel", "items": pks}
    target = (f"{len(pks)} label(s), template {tpl['name']!r}: "
              + "; ".join(describe(r) for r in records)
              + (f"; print on {a.printer}" if a.printer else "; PDF only") + f"; {where}")
    resp = c.write("POST", "label/print/", payload, target=target, context=context)
    if resp is None:
        return
    fetch_output(c, resp, out, "label")
    if a.printer:
        _print(a.printer, out)


def pdf_parser(x, template: str | None = None):
    x.add_argument("--template", default=template, help="report template name or pk")
    x.add_argument("-o", "--output", help="PDF to write (default: named after the record)")
    x.add_argument("--attach", action="store_true",
                   help="attach a copy to the record, where the template does not have the "
                        "server do so")


def report_template(c, a, model_type: str, pk: int, template: str) -> dict:
    """The report template a record is rendered on: the one named on the
    command line, else `template`."""
    validate.check_given("--template", a.template)
    # `items`: as for a label
    templates = c.list_all("report/template/", model_type=model_type, items=str(pk))
    return validate.pick_label_template(templates, a.template or template, "report")


def pdf(c, a, model_type: str, pk: int, template: str, label: str, stem: str,
        context: dict, tpl: dict | None = None, name: str | None = None) -> Path | None:
    """The server renders the record on a report template; hence a write.
    Returns where the PDF was saved, None on a dry run. The template
    decides whether the server puts a copy on the record. Where it does
    not, --attach uploads the saved file, and without that the user is
    told that there is no copy. `name` is the record in that note
    (default: `label`).

    `tpl` is the template, where the caller has picked it already
    (report_template). Such a caller sees to the copy itself: --attach is
    not read, and nothing is said of a copy."""
    sees_to_copy = tpl is None
    tpl = tpl or report_template(c, a, model_type, pk, template)
    stem = stem.replace("/", "-")
    out, where = output_path(a.output, f"{stem}.pdf")
    kind = {"salesordershipment": "shipment", "build": "build"}.get(model_type, "order")
    attach_it = sees_to_copy and a.attach
    copy = (f"; not attached to the {kind}"
            if sees_to_copy and not attach_it and not tpl.get("attach_to_model") else "")

    def attached():
        return c.list_all("attachment/", model_type=model_type, model_id=pk)
    before = {x["pk"] for x in attached()} if c.apply and sees_to_copy else set()
    resp = c.write("POST", "report/print/", {"template": tpl["pk"], "items": [pk]},
                   target=f"{label}: PDF on template {tpl['name']!r}{copy}; {where}",
                   context=context, created=attached)
    stamp = dt.date.today().isoformat()
    file = f"{stem}_{stamp}.pdf"
    upload = {"model_type": model_type, "model_id": pk,
              "comment": f"{kind.capitalize()} as rendered {stamp}"}
    target = f"{label}: attach the PDF as {file}"
    # none for a shipment, whose files no verb of its own takes
    by_itself = next((f"{noun} attach" for noun, k in KINDS.items() if k.model == model_type),
                     None)
    side = {"context": context, "aside": True, "add_with": by_itself}
    if resp is None:
        # The plan shows the second request where the template says the
        # server will not attach. What the server did is what counts once
        # applied: it also leaves the copy out in its report debug mode
        # (1.7.7 source, 2026-12-25).
        if attach_it and not tpl.get("attach_to_model"):
            c.write("POST", "attachment/", upload, **side,
                    target=f"{target}, unless the server has attached a copy itself",
                    files={"attachment": (file, None)})
        return None
    fetch_output(c, resp, out, "report")
    if not sees_to_copy:
        return out
    # Whether there is a copy decides on the upload, and otherwise on a note.
    there = attached() if attach_it else read_again(
        attached, f"the attachments of {name or label}")
    if there is None:
        return out
    new = sorted({x["pk"] for x in there} - before)
    if new and attach_it:
        print(printable(f"attached to {name or label} by the server: attachment "
                        f"{', '.join(str(n) for n in new)}"))
    elif attach_it:
        with opened(out, f"the {kind} is rendered, but no copy is attached to it") as fo:
            c.write("POST", "attachment/", upload, target=target, **side,
                    files={"attachment": (file, fo)})
    elif not new:
        tell(f"note: no copy is attached to {name or label}; --attach adds one")
    return out


def fetch_output(c, resp: dict, out: Path, what: str):
    """Save a label or report. write() has waited for the server to render
    it; its answer may still be the one from before the wait."""
    if not resp.get("output"):
        resp = c.get(f"data-output/{resp['pk']}/")
    if not resp.get("output"):
        unfinished = (f"the server has not finished it; look at `get data-output/{resp.get('pk')}` "
                      "before printing again")
        raise SentError(f"{what} output {resp.get('pk')} has no file: "
                        f"{resp.get('errors') or unfinished}")
    c.download(resp["output"], out)
    print(f"wrote {out}")


def hold(c, url: str, record: dict, allowed, names: dict, what: str, label: str,
         context: dict):
    """Put an order or build on hold. Its issue verb takes it off again.
    One that is on hold already is as asked, so a command run again after
    a lost answer does not read as a refusal."""
    if names.get(record.get("status")) == "On Hold":
        return no_change(f"{what} {record.get('reference')} is already On Hold")
    validate.check_status(record, allowed, names, what, "a hold")
    c.write("POST", f"{url}{record['pk']}/hold/", {}, target=f"{label} -> On Hold",
            record_url=f"{url}{record['pk']}/", context=context)
