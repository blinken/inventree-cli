"""Shared checks: statuses, dates, text, files and locations."""

import datetime as dt
import html
import re
from pathlib import Path

from .. import CliError



STOCK_STATUS = {
    "ok": 10, "attention": 50, "damaged": 55, "destroyed": 60,
    "rejected": 65, "lost": 70, "quarantined": 75, "returned": 85,
}

STOCK_STATUS_TEXT = {v: k for k, v in STOCK_STATUS.items()}


def add_stock_status(extra: dict[str, int]):
    """Stock states an instance has defined for itself (Config.stock_status)."""
    for name, code in extra.items():
        STOCK_STATUS[name.lower()] = code
        STOCK_STATUS_TEXT[code] = name.lower()


PO_STATUS = {10: "Pending", 20: "Placed", 25: "On Hold", 30: "Complete",
             40: "Cancelled", 50: "Lost", 60: "Returned"}


SO_STATUS = {10: "Pending", 15: "In Progress", 20: "Shipped", 25: "On Hold",
             30: "Complete", 40: "Cancelled", 50: "Lost", 60: "Returned"}


BUILD_STATUS = {10: "Pending", 20: "Production", 25: "On Hold",
                30: "Cancelled", 40: "Complete"}

PO_OPEN = {10, 20, 25}

MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024


def exact(x) -> float:
    """A quantity to the server's five decimal places, so that sums and
    differences of floats compare as its decimals do."""
    return round(float(x or 0), 5)


def parse_date(s: str, what: str = "date") -> dt.date:
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise CliError(f"{what} must be YYYY-MM-DD, got {s!r}")


def not_future(d: dt.date, what: str, today: dt.date | None = None):
    today = today or dt.date.today()
    if d > today:
        raise CliError(f"{what} {d.isoformat()} is in the future")


def check_expiry_enabled(value):
    """With expiry off the server ignores the filter and returns all stock."""
    if str(value).lower() == "false":
        raise CliError("stock expiry is turned off on this server (STOCK_ENABLE_EXPIRY), "
                       "so it cannot list expired stock")


def batch_text(batch: str | None, lot: str | None) -> str:
    """The text for a stock item's batch field, or "" when neither is
    given. --batch is the site's own code and --lot the maker's marking.
    InvenTree has one field for both; they are separate flags so that a
    site policy can hold each to its own rule."""
    if batch and lot:
        raise CliError("give --batch or --lot, not both")
    code = " ".join((batch or lot or "").split())
    if len(code) > 100:
        raise CliError("batch code is longer than 100 characters")
    return code


# The note an action records in history, as the server limits it.
HISTORY_NOTE_LIMIT = 512


def check_history_note(text: str | None):
    if len(text or "") > HISTORY_NOTE_LIMIT:
        raise CliError(f"notes are longer than {HISTORY_NOTE_LIMIT} characters, the most "
                       "the server records in history")


# A note is HTML, which the server cleans and limits to this length.
NOTE_LIMIT = 50000

_BREAK = re.compile(r"<br\s*/?>|(?:</(?:p|div|li|h[1-6]|tr|pre|blockquote)>)+", re.I)


def note_html(text: str) -> str:
    """Plain text as a note is stored: a paragraph per line."""
    return "".join(f"<p>{html.escape(line, quote=False)}</p>" for line in text.split("\n"))


def note_text(content: str | None) -> str:
    """A stored note as plain text, for showing and comparing."""
    s = re.sub(r">\s*\n\s*<", "><", content or "")
    s = re.sub(r"<[^>]*>", "", _BREAK.sub("\n", s))
    return html.unescape(s).replace("\xa0", " ").strip()


def check_notes(current: str | None, new: str) -> str | None:
    """Replacement content for a record's note, given what it holds now.
    Returns None when the text is unchanged (no-op)."""
    text = (new or "").replace("\r\n", "\n").strip()
    if not text:
        raise CliError("notes are empty; a note is replaced, never cleared, by this tool")
    if text == note_text(current):
        return None
    if re.search(r"expression\s*\(", text, re.I):
        raise CliError("the server removes 'expression(' from a note; reword it")
    if "<img" in (current or "").lower():
        raise CliError("the note holds an image, which the server deletes once the note "
                       "no longer shows it; edit the note in the web UI")
    content = note_html(text)
    if len(content) > NOTE_LIMIT:
        raise CliError(f"the note is longer than {NOTE_LIMIT} characters as stored")
    return content


def check_barcode_link(record: dict, label: str, model: str, found: dict | None) -> bool:
    """False when the code already identifies the record. The server
    replaces a record's custom barcode without saying so, so a record
    that has one is refused."""
    if found and found.get("plugin") == "InvenTreeBarcode":
        hits = {k: v["pk"] for k, v in found.items()
                if isinstance(v, dict) and v.get("pk") is not None}
        if hits.get(model) == record.get("pk"):
            return False
        raise CliError("that barcode already identifies "
                       + ", ".join(f"{k} pk {v}" for k, v in hits.items()))
    if "barcode_hash" not in record:
        raise CliError(f"the server does not say whether {label} has a barcode; "
                       "linking could replace one")
    if record["barcode_hash"]:
        raise CliError(f"{label} already has a custom barcode, which linking would "
                       "replace; unlink it in the web UI first")
    return True


def check_tag_add(record: dict, label: str, tags: list[str]) -> list[str] | None:
    """The record's tags with the new ones added, or None when it has them
    all. The server replaces the whole set, so the current one must be
    known."""
    current = record.get("tags")
    if current is None:
        raise CliError(f"the server did not return the tags of {label}; adding one "
                       "could remove the rest")
    have = {t.lower() for t in current}
    new = []
    for tag in tags:
        t = " ".join(tag.split())
        if not t:
            raise CliError("a tag is empty")
        if t.lower() not in have:
            new.append(t)
            have.add(t.lower())
    return [*current, *new] if new else None


def check_location(loc: dict):
    if loc.get("structural"):
        raise CliError(f"location {loc.get('pathstring') or loc.get('name')} "
                       "is structural; stock cannot be placed in it")


def check_quantity(quantity: float, serials: list[str] | None):
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if serials and quantity != len(serials):
        raise CliError(f"quantity {quantity:g} does not match "
                       f"{len(serials)} serials")


def stock_status_code(name: str) -> int:
    key = name.strip().lower()
    if key not in STOCK_STATUS:
        raise CliError(f"unknown stock status {name!r}; one of "
                       + ", ".join(STOCK_STATUS))
    return STOCK_STATUS[key]


def custom_stock_states(classes: dict | None) -> dict[str, int]:
    """The stock states an instance has defined, from generic/status/."""
    values = ((classes or {}).get("StockStatus") or {}).get("values") or {}
    return {v["name"]: v["key"] for v in values.values() if v.get("custom")}


READABLE = ("part/", "stock/", "order/", "build/", "company/", "bom/", "parameter/",
            "pricing/", "note/", "project-code/", "generic/status/", "units/")


def check_read_path(path: str) -> str:
    """A path for `get`: records only, never users, settings or plugins.
    No dots or escapes, so the prefix cannot be walked out of."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*/?", path):
        raise CliError(f"{path!r} is not a path under api/; give filters with --param")
    p = path.rstrip("/") + "/"
    if not p.startswith(READABLE):
        raise CliError(f"{p} is not readable by this command; it covers "
                       + ", ".join(READABLE))
    return p


def check_read_params(given: list[str]) -> dict[str, str]:
    params = {}
    for item in given:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise CliError(f"--param takes NAME=VALUE, got {item!r}")
        # an export is a GET that makes a record on the server
        if name == "format" or name.startswith("export"):
            raise CliError(f"--param {name} is not allowed")
        if name in params:
            raise CliError(f"--param {name} is given twice")
        params[name] = value
    return params


def check_attachment(path_exists: bool, size: int, upload_name: str,
                     existing_names: list[str]) -> bool:
    """Returns True when the upload should proceed, False when an
    attachment of that name already exists (idempotent skip)."""
    if not path_exists:
        raise CliError("attachment file does not exist")
    if size > MAX_ATTACHMENT_BYTES:
        raise CliError(f"attachment is {size / 1e6:.1f} MB; limit is 50 MB")
    if size == 0:
        raise CliError("attachment file is empty")
    return upload_name not in existing_names


def check_download(attachment: dict, output: str | None) -> Path:
    """Where an attachment is to be saved. The default name comes from the
    server, so it is reduced to a plain, visible filename."""
    pk = attachment.get("pk")
    if not attachment.get("attachment"):
        raise CliError(f"attachment {pk} is a link, not a file: {attachment.get('link')}")
    name = Path(attachment.get("filename") or "").name.lstrip(".")
    out = Path(output or name or f"attachment-{pk}")
    if out.exists():
        raise CliError(f"{out} exists; name another file with -o")
    return out


def pick_label_template(templates: list[dict], ref: str, kind: str = "label") -> dict:
    """An exact pk or name (case-insensitive) among the enabled templates;
    never a partial match, so the label printed is the one asked for.
    Report templates are picked the same way (`kind`)."""
    ref = ref.strip()
    enabled = [t for t in templates if t.get("enabled")]
    hits = [t for t in enabled
            if str(t.get("pk")) == ref or (t.get("name") or "").lower() == ref.lower()]
    if len(hits) != 1:
        names = ", ".join(repr(t.get("name")) for t in enabled) or "none"
        raise CliError(f"{kind} template {ref!r} "
                       f"{'is ambiguous' if hits else 'not found'}; enabled: {names}")
    return hits[0]


def check_printer(printer: str | None, queues: list[str]):
    if printer and printer not in queues:
        raise CliError(f"printer {printer!r} is not a CUPS queue; "
                       f"available: {', '.join(queues) or 'none'}")


def unique_pks(pks: list[int], what: str = "stock") -> list[int]:
    dup = sorted({p for p in pks if pks.count(p) > 1})
    if dup:
        raise CliError(f"{what} pk {', '.join(str(p) for p in dup)} given more than once")
    return pks


def resolve_bare(natural: list[dict], pk_hit: dict | None, what: str, ref: str,
                 key: str, label=lambda r: r.get("name")) -> dict:
    """Choose the record a bare reference names. The natural key (name,
    IPN, SKU, serial, order reference) is tried first; a database pk is
    only a fallback for a value that names nothing. `natural` holds the
    records whose natural key matches; `pk_hit` the record whose pk is
    the value, or None (also None when the value is not all digits).
    A value that matches a natural key on one record and the pk of a
    different record is refused rather than guessed (supplier order codes
    and part numbers are often all digits)."""
    if len(natural) > 1:
        opts = "; ".join(f"pk {r['pk']}: {label(r)}" for r in natural[:10])
        raise CliError(f"{what} {ref!r} is ambiguous ({len(natural)} matches): "
                       f"{opts}. Use pk:<n>")
    if natural:
        hit = natural[0]
        if pk_hit is not None and pk_hit.get("pk") != hit.get("pk"):
            raise CliError(f"{what} {ref!r} is ambiguous: {key} matches pk "
                           f"{hit['pk']} ({label(hit)}), and pk {pk_hit['pk']} is "
                           f"{label(pk_hit)}. Use pk:<n> or a {key} prefix")
        return hit
    if pk_hit is not None:
        return pk_hit
    tried = f"{key}" + (" or pk" if ref.strip().isdigit() else "")
    raise CliError(f"{what} {ref!r} not found (tried as {tried})")


def _so_text(so: dict) -> str:
    return SO_STATUS.get(so.get("status"), so.get("status"))


def _status_text(code) -> str:
    return STOCK_STATUS_TEXT.get(code, code)


def check_field_changes(current: dict, asked: dict) -> dict | None:
    """The fields of `asked` that differ from the record; None when none
    do. A value of None was not asked for. A field is replaced, never
    cleared."""
    asked = {k: v for k, v in asked.items() if v is not None}
    if not asked:
        raise CliError("nothing to set")
    payload = {}
    for key, value in asked.items():
        old = current.get(key)
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise CliError(f"{key} is empty; a field is replaced, never "
                               "cleared, by this tool")
            if value == str(old or "").strip():
                continue
        elif isinstance(value, bool):
            if old is value:
                continue
        elif old is not None and float(old) == float(value):
            continue
        payload[key] = value
    return payload or None


def check_status(record: dict, allowed, names: dict, what: str, action: str):
    """Refuse an action the record's state does not allow."""
    status = record.get("status")
    if status not in allowed:
        wanted = " or ".join(names[s] for s in sorted(allowed))
        raise CliError(f"{what} {record.get('reference')} is "
                       f"{names.get(status, status)}; {action} needs {wanted}")


def check_not_past(value: str | None, what: str, today: dt.date | None = None) -> str | None:
    """The date as ISO text, or None when none was given."""
    if value is None:
        return None
    d = parse_date(value, what)
    if d < (today or dt.date.today()):
        raise CliError(f"{what} {d.isoformat()} is in the past")
    return d.isoformat()


def check_price(price: float | None):
    if price is not None and price < 0:
        raise CliError("price must not be negative")


def is_late(record: dict, done_field: str, open_statuses) -> bool:
    """Finished after its target date, or still open and overdue."""
    target = record.get("target_date")
    if not target:
        return False
    if record.get(done_field):
        return record[done_field] > target
    return record.get("status") in open_statuses and bool(record.get("overdue"))
