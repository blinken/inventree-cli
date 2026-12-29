"""Shared checks: statuses, dates, text, files and locations."""

import datetime as dt
import html
import math
import re
import string
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from .. import CliError
from ..output import plain
from ..output import quantity as _quantity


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

# From this size the target says how large a file is.
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024


def exact(x) -> float:
    """A quantity to the server's five decimal places, so that sums and
    differences of floats compare as its decimals do."""
    return round(float(x or 0), 5)


def free(item: dict) -> float:
    """The quantity of a stock item that is not allocated, to the server's
    five decimal places. One figure for every check that asks whether an
    item has enough left. It is not held at zero: a caller sees an item
    that is over-allocated."""
    return exact(exact(item.get("quantity")) - exact(item.get("allocated")))


# The states in which the server counts an item as in stock
# (AVAILABLE_CODES, 1.7.7 source, 2026-12-25).
COUNTED = {STOCK_STATUS[state] for state in ("ok", "attention", "damaged", "returned")}


def state_text(item: dict) -> str:
    """The state of a stock item as the server names it."""
    status = item.get("status")
    return item.get("status_text") or str(STOCK_STATUS_TEXT.get(status, status))


def states_note(items: list[dict]) -> str:
    """For the target of a step that uses several stock items: how many of
    them are in each state other than OK."""
    counts = Counter(state_text(item) for item in items
                     if item.get("status") not in (None, STOCK_STATUS["ok"]))
    return "".join(f", {n} of them {state}" for state, n in sorted(counts.items()))


def allocated_name(allocation: dict) -> str:
    """The stock item of an order's allocation, by serial or else by pk."""
    item = allocation.get("item_detail") or {}
    serial = allocation.get("serial") or item.get("serial")
    return str(serial) if serial else f"stock pk {item.get('pk') or allocation.get('item')}"


def short_items(allocations: list[dict], to: str) -> list[str]:
    """The stock items that hold less than is allocated of them `to` a
    shipment or a build. The server lets stock be counted or removed below
    what is allocated. Where the allocation is used it takes what the item
    holds: a shipment then adds the whole allocation to the line's shipped
    figure, and a build drops the rest (1.7.7 source, 2026-12-27). Several
    allocations may draw on one item, so they are added up. An item that
    does not say what it holds is refused as well, since whether it is
    short cannot be told; one with no detail at all is the caller's to
    refuse."""
    allocated: dict = {}
    for a in allocations:
        if a.get("item_detail"):
            allocated.setdefault(a.get("item") or a["item_detail"].get("pk"), []).append(a)
    short = []
    for of_item in allocated.values():
        held = of_item[0]["item_detail"].get("quantity")
        total = exact(sum(exact(a.get("quantity")) for a in of_item))
        if held is None:
            short.append(f"the server does not say how much {allocated_name(of_item[0])} "
                         "holds")
        elif total > exact(held):
            short.append(f"{allocated_name(of_item[0])} holds {_quantity(held)}, less than "
                         f"the {_quantity(total)} allocated to {to}")
    return short


def check_given(flag: str, value: str | None):
    """An optional flag that is given holds something. An empty value, as
    an unset shell variable leaves, would otherwise be read as the flag
    left out and dropped without a word."""
    if value is not None and not value.strip():
        raise CliError(f"{flag} is empty")


def check_utf8(text: str, what: str):
    """A command line can hold bytes that are no text in UTF-8, such as a
    file name in an older encoding. The transport fails at them in an
    upload, and writes an escape in their place in JSON."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise CliError(f"{what} is not valid UTF-8 text, so it is not sent") from None


def finite_number(text: str) -> float:
    """A number from the command line, as an argparse type in place of
    float. float() also reads nan and inf, which pass every comparison
    made of them and cannot be sent as JSON."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"not a finite number: {text!r}")
    return value


def parse_date(s: str, what: str = "date") -> dt.date:
    """A date written YYYY-MM-DD and no other way. date.fromisoformat also
    reads 20270101 and 2027-W01-5 (Python 3.11 on), which a verb would go
    on to send as typed, and to compare as text with the date on record."""
    try:
        d = dt.date.fromisoformat(s)
    except ValueError:
        d = None
    if d is None or d.isoformat() != s:
        raise CliError(f"{what} must be YYYY-MM-DD, got {s!r}")
    return d


def iso_date(value: str | None, what: str) -> str | None:
    """A date to be sent, as ISO text; None where none was given. One that
    is past is taken: see past_note."""
    return None if value is None else parse_date(value, what).isoformat()


def past_note(value: str | None, what: str = "target date",
              today: dt.date | None = None) -> str:
    """For the end of a target line: that the date about to be sent is
    past, or "". An order is often entered after it was due, and refusing
    the date would hide that it is late."""
    if not value or dt.date.fromisoformat(value) >= (today or dt.date.today()):
        return ""
    return f"; {what} {value} is in the past"


def new_target(record: dict, value: str | None) -> str | None:
    """A target date for an order or build that is there, as ISO text; None
    where none was given. The server refuses one before the start date of
    the record (1.7.7 source, 2026-12-27), which is set in the web UI and
    nowhere here."""
    date = iso_date(value, "target date")
    start = str(record.get("start_date") or "")[:10]
    if date and date < start and date != record.get("target_date"):
        raise CliError(f"target date {date} is before the start date {start} of "
                       f"{record.get('reference')}; change the start date in the web UI first")
    return date


# The longest description the server stores on an order.
_DESCRIPTION_LIMIT = 250


def check_order_description(description: str | None):
    size = len((description or "").strip())
    if size > _DESCRIPTION_LIMIT:
        raise CliError(f"description is {size} characters; InvenTree allows {_DESCRIPTION_LIMIT}")


def not_future(d: dt.date, what: str, today: dt.date | None = None):
    today = today or dt.date.today()
    if d > today:
        raise CliError(f"{what} {d.isoformat()} is in the future")


def check_expiry_enabled(value):
    """With expiry off the server ignores the filter and returns all stock."""
    if str(value).lower() == "false":
        raise CliError("stock expiry is turned off on this server (STOCK_ENABLE_EXPIRY), "
                       "so it cannot list expired stock")


def uses_expired(expiry_enabled, expired_use_allowed) -> bool:
    """Whether the server's settings let expired stock be put to a use:
    stock does not expire there (STOCK_ENABLE_EXPIRY off), or that use of
    it is allowed (STOCK_ALLOW_EXPIRED_SALE or STOCK_ALLOW_EXPIRED_BUILD
    on). The arguments are the two values as the server gives them."""
    return (str(expiry_enabled).lower() != "true"
            or str(expired_use_allowed).lower() == "true")


def expired(item: dict, unexpired_on: dt.date | None, setting: str) -> str | None:
    """Why a stock item is past its expiry date, where the server is set
    not to use such stock. The server has `setting` and enforces it
    nowhere (1.7.7 source, read 2026-12-25), so it is held to here.
    `unexpired_on` is the date the item must still be good on, None where
    expired stock may be used. An item is good to the end of its date, as
    the server counts it."""
    expiry = str(item.get("expiry_date") or "")[:10]
    if unexpired_on and expiry and dt.date.fromisoformat(expiry) < unexpired_on:
        return f"expired on {expiry} ({setting} is off)"
    return None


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


def _note_input(text: str | None) -> str:
    return (text or "").replace("\r\n", "\n").strip()


def _check_note_kept(text: str):
    check_utf8(text, "the note")
    if re.search(r"expression\s*\(", text, re.I):
        raise CliError("the server removes 'expression(' from a note; reword it")


def _note_content(content: str) -> str:
    if len(content) > NOTE_LIMIT:
        raise CliError(f"the note is longer than {NOTE_LIMIT} characters as stored")
    return content


def check_notes(current: str | None, new: str) -> str | None:
    """Replacement content for a record's note, given what it holds now.
    Returns None when the text is unchanged (no-op)."""
    text = _note_input(new)
    if not text:
        raise CliError("notes are empty; a note is replaced, never cleared, by this tool")
    if text == note_text(current):
        return None
    _check_note_kept(text)
    if "<img" in (current or "").lower():
        raise CliError("the note holds an image, which the server deletes once the note "
                       "no longer shows it; add to it with --append, or edit it in the "
                       "web UI")
    return _note_content(note_html(text))


def add_to_note(current: str | None, text: str) -> str | None:
    """A record's note with `text` as new paragraphs after it. What is
    there stays as it is, its formatting and images with it. None where
    the note already ends with that text, so that a command run again
    after a lost answer adds nothing."""
    text = _note_input(text)
    if not text:
        raise CliError("--append is empty; say what to add")
    held, new = (current or "").strip(), note_html(text)
    if held.endswith(new) or f"\n{note_text(held)}".endswith(f"\n{text}"):
        return None
    _check_note_kept(text)
    return _note_content(held + new)


def has_formatting(content: str | None) -> bool:
    """Whether a note holds more than plain paragraphs, which plain text
    put in its place would lose."""
    return bool(re.search(r"<(?!/?p>|br\s*/?>)[a-z/]", content or "", re.I))


# The columns a custom barcode and a tag's name go into: barcode_data in
# the 1.7.7 source (read 2026-12-25), and the name of a tag in
# django-taggit, which the server uses as it comes. The server's
# serialisers take more (4095 characters for a barcode, any length for a
# tag), and the database then refuses the write, or on SQLite keeps it.
BARCODE_LIMIT = 500
TAG_LIMIT = 100


def check_barcode_text(code: str):
    """A code to be linked to a record, before the server is asked what
    it identifies."""
    if not code:
        raise CliError("the barcode is empty")
    if len(code) > BARCODE_LIMIT:
        raise CliError(f"the barcode is {len(code)} characters long; the server stores at "
                       f"most {BARCODE_LIMIT} on a record")


def check_tags_known(record: dict, label: str) -> list[str]:
    """A record's tags. A server that leaves the field out has not said
    that there are none."""
    tags = record.get("tags")
    if tags is None:
        raise CliError(f"the server did not return the tags of {label}")
    return tags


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
        if len(t) > TAG_LIMIT:
            raise CliError(f"the tag {t[:20] + '…'!r} is {len(t)} characters long; the server "
                           f"stores at most {TAG_LIMIT}")
        if t.lower() not in have:
            new.append(t)
            have.add(t.lower())
    return [*current, *new] if new else None


def check_location(loc: dict):
    if loc.get("structural"):
        raise CliError(f"location {loc.get('pathstring') or loc.get('name')} "
                       "is structural; stock cannot be placed in it")


def check_quantity(quantity: float, serials: list[str] | None):
    # nan is neither above nor below zero, so no comparison refuses it
    if not math.isfinite(quantity):
        raise CliError(f"quantity must be a finite number, got {quantity}")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if serials and quantity != len(serials):
        raise CliError(f"quantity {quantity:g} does not match "
                       f"{len(serials)} serials")


def check_stored_quantity(quantity: float):
    """A quantity of an order line or an allocation, as the server will
    hold it. It keeps five decimal places: a line's quantity is rounded to
    them without a word, so that one below 0.000005 is stored as 0, and an
    allocation that has more is refused only once it is sent (1.7.7
    source, read 2026-12-25)."""
    if exact(quantity) != quantity:
        raise CliError(f"quantity {plain(quantity)} has more than five decimal places, "
                       "the most the server holds")


def check_line_quantity(quantity: float):
    """The quantity of a new or changed line, a receipt or an allocation:
    a finite number above zero that the server holds as it is."""
    check_quantity(quantity, None)
    check_stored_quantity(quantity)


def check_whole(part: dict, quantity: float):
    """Stock of a trackable part is whole, so a line for a fraction of one
    could never be allocated or shipped in full."""
    if part.get("trackable") and quantity != int(quantity):
        raise CliError(f"part {full_name(part)} is trackable; quantity must be a whole number")


# Two whole numbers, the second to be the larger, or a start and a count.
# A number with a zero in front is not one end of a range.
_RANGE = re.compile(r"(0|[1-9]\d*)\s*-\s*(0|[1-9]\d*)")
_SEQUENCE = re.compile(r"\d+\+\d*")


def _reads_as_range(text: str) -> bool:
    ends = _RANGE.fullmatch(text)
    return bool(_SEQUENCE.fullmatch(text) or (ends and int(ends[2]) > int(ends[1])))


def parse_serials(spec: str) -> list[str]:
    """Comma-separated explicit serials. The server takes each entry as it
    stands where there are as many as the quantity sent with them (1.7.7
    source, 2026-12-26), which every verb here sees to. So 2026-0015 is a
    serial; what a person would read as a range is refused, since it was
    most likely meant as one. '~' the server replaces before it counts, and
    it splits on whitespace, so a serial cannot contain either."""
    serials = [s.strip() for s in spec.split(",") if s.strip()]
    if not serials:
        raise CliError("no serials given")
    for s in serials:
        if "~" in s:
            raise CliError(f"serial {s!r}: the server puts the next serial in sequence in "
                           "place of '~'; list each serial")
        if _reads_as_range(s):
            raise CliError(f"{s!r} reads as a range, and ranges are not accepted: list each "
                           f"serial, or, if {s!r} is one serial, enter it in the web UI")
        if len(s.split()) > 1:
            raise CliError(f"serial {s!r} contains a space; the server would "
                           "read it as more than one")
    dupes = sorted({s for s in serials if serials.count(s) > 1})
    if dupes:
        raise CliError(f"duplicate serials in list: {', '.join(dupes)}")
    return serials


def serials_text(serials: list[str]) -> str:
    """Serials for a target line, with their count: it shows a list that
    was read as fewer or more than were meant."""
    return f"{len(serials)} serial(s) {', '.join(serials)}"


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
            "pricing/", "note/", "project-code/", "generic/status/", "units/",
            "attachment/", "tag/", "audit/", "data-output/", "label/template/",
            "report/template/")

# The apps of the server whose records `get` reads the history of. BOM
# lines are in "part".
_HISTORY_APPS = ("part", "stock", "order", "build", "company", "pricing")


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


def check_read_history(path: str, params: dict[str, str]):
    """audit/ is not only records: to a token with the rights for it, it
    also gives the history of users, groups, settings and plugins. So the
    type of record is asked for, under its app: the server also takes a
    bare name or a number there, which does not say what it is (1.7.7
    source, 2026-12-26). It holds a single entry to the filter as well."""
    if not path.startswith("audit/"):
        return
    app, _, model = params.get("model_type", "").partition(".")
    if app not in _HISTORY_APPS or not re.fullmatch(r"[a-z]+", model):
        *most, last = _HISTORY_APPS
        raise CliError("audit/ is read for one type of record: give --param "
                       f"model_type=<app>.<model>, with {', '.join(most)} or {last} as the "
                       "app, e.g. stock.stockitem")


# What the server takes out of an upload's name (rename_attachment in
# common/models.py, 1.7.7, read 2026-12-25).
_NAME_REMOVED = str.maketrans("", "", "'\"\\`~#|!@$%^&*()[]{}<>?;:+=,")


def stored_filename(name: str) -> str:
    """The name the server stores an upload under, which is the `filename`
    it then lists. Django reads the name out of the request (entities
    decoded, any path dropped), InvenTree removes its list of characters,
    and Django's storage turns spaces into underscores and keeps only
    letters, digits, dash, underscore and dot (read 2026-12-25 in the
    source of Django 6.1; the server runs 5.2). Empty where nothing is
    left, which the server refuses.

    Two cases are not foreseen, and both leave a second copy and never a
    wrong skip: a name too long for the server's column, which it cuts,
    and one already on its disk, to which it adds seven random
    characters."""
    name = html.unescape(name).replace("\\", "/").rsplit("/", 1)[-1]
    name = name.translate(_NAME_REMOVED).strip().replace(" ", "_")
    name = re.sub(r"[^-\w.]", "", name)
    return "" if name in (".", "..") else name


def check_local_file(path: str, exists: bool, is_file: bool, readable: bool):
    """A local file named for upload. A directory exists and has a size,
    as does a file its user may not read, so each would pass the dry run
    and fail when --apply opens it."""
    if not exists:
        raise CliError(f"attachment file {path} does not exist")
    if not is_file:
        raise CliError(f"attachment {path} is not a file")
    if not readable:
        raise CliError(f"attachment file {path} cannot be read")


def check_attachment(path_exists: bool, size: int, upload_name: str,
                     existing_names: list[str], limit_mb: int | None = None) -> bool:
    """Returns True when the upload should proceed, False when an
    attachment of that name already exists (idempotent skip): the name
    as given, or as the server would store it. `limit_mb` is the server's
    own limit (its setting INVENTREE_UPLOAD_MAX_SIZE) where that is
    known. The tool has none: size_note says that a file is large."""
    if not path_exists:
        raise CliError("attachment file does not exist")
    if limit_mb is not None and size > limit_mb * 1024 * 1024:
        raise CliError(f"attachment is {size} bytes; the server takes at most {limit_mb} MB "
                       f"({limit_mb * 1024 * 1024} bytes, its setting "
                       "INVENTREE_UPLOAD_MAX_SIZE)")
    if size == 0:
        raise CliError("attachment file is empty")
    stored = stored_filename(upload_name)
    if not stored:
        raise CliError(f"the server keeps nothing of the name {upload_name!r}, and refuses "
                       "a file without one; upload it under another name")
    return upload_name not in existing_names and stored not in existing_names


def size_note(size: int) -> str:
    """For the target of an upload: how large a large file is."""
    return f", file of {size / 1e6:.1f} MB" if size > MAX_ATTACHMENT_BYTES else ""


def check_same_file(held: list[dict], size: int, name: str, record: str) -> str:
    """An upload whose name `record` already has a file under: `held` are
    those of its attachments (at least one). Where one is of the same size
    the upload is not needed, and the text says so and that no more than
    the size was compared. Another size is another file, such as a later
    revision, and is refused: skipped without a word it would pass for
    stored. The server cleans an SVG as it stores it (1.7.7 source,
    2026-12-26), so its size says nothing."""
    def known(at):
        return (at.get("file_size") or 0) if not name.lower().endswith(".svg") else 0
    at = (next((h for h in held if known(h) == size), None)
          or next((h for h in held if not known(h)), None) or held[0])
    stored = at.get("filename")
    there = f"{name} is already attached to {record}" + (f" as {stored}" if stored != name else "")
    if known(at) and known(at) != size:
        raise CliError(f"{there} with other content (attachment {at.get('pk')} is {known(at)} "
                       f"bytes, this file {size}). Nothing is replaced: give this one another "
                       "name with --as")
    compared = (" and size; the content was not compared" if known(at) else
                "; the size could not be compared")
    return f"{there} (attachment {at.get('pk')}, same name{compared})"


def download_name(attachment: dict, output: str | None) -> Path:
    """The name an attachment is to be saved under. The default comes from
    the server, so it is reduced to a plain, visible filename."""
    pk = attachment.get("pk")
    if not attachment.get("attachment"):
        raise CliError(f"attachment {pk} is a link, not a file: {attachment.get('link')}")
    name = Path(attachment.get("filename") or "").name.lstrip(".")
    return Path(output or name or f"attachment-{pk}")


def already_saved(attachment: dict, size: int) -> bool:
    """Whether a local file of `size`, found under an attachment's own
    name, is taken to be that attachment from an earlier run. A server
    that gives no size, or 0, has not said."""
    return bool(attachment.get("file_size")) and attachment["file_size"] == size


def check_download(attachment: dict, output: str | None) -> Path:
    """Where an attachment is to be saved. Nothing is replaced there."""
    out = download_name(attachment, output)
    if out.exists():
        raise CliError(f"{out} exists; name another file with -o")
    return out


# Most file systems take a name of 255 bytes, and a download is written
# under its name with ".part" added.
OUTPUT_NAME_BYTES = 250


def label_file_name(noun: str, pks: list[int]) -> str:
    """The default name for a file of labels: every pk, as long as that
    makes a name a file system takes."""
    name = f"{noun}-labels_{'-'.join(str(p) for p in pks)}.pdf"
    if len(name) > OUTPUT_NAME_BYTES:
        name = f"{noun}-labels_{pks[0]}-and-{len(pks) - 1}-more.pdf"
    return name


def check_output(out: str, named: bool, exists: bool, is_dir: bool,
                 parent_is_dir: bool) -> bool:
    """Where a label or report PDF is to be saved, checked before the
    server is asked to render it: a save that fails leaves the render on
    the server, and with some templates a copy on the record. `named`
    says that -o gave the path; the rest is what the file system holds
    there. True when a file is there and will be replaced. Only a default
    name allows that, since a reprint has the same name again, where a
    path given with -o may be a slip that names some other file."""
    path = Path(out)
    if is_dir:
        raise CliError(f"{out} is a directory; name the file to write with -o")
    if exists and named:
        raise CliError(f"{out} exists; name another file with -o")
    if not parent_is_dir:
        raise CliError(f"{out} cannot be written: {path.parent} is not a directory")
    size = len(path.name.encode("utf-8", "surrogateescape"))
    if size > OUTPUT_NAME_BYTES:
        raise CliError(f"the file name {'given with -o' if named else path.name} is {size} "
                       f"bytes long; the most that can be saved is {OUTPUT_NAME_BYTES}")
    return exists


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


def as_pk(text: str) -> int | None:
    """The pk a bare value may stand for: its number, where it is written
    as a pk is. 0012 is a serial, a bin or a part number, and one that
    names nothing is not record 12. int() would also read 1_2 and the
    digits of other scripts."""
    return int(text) if text.isdecimal() and text == str(int(text)) else None


def _record_name(record: dict) -> str | None:
    return record.get("name")


def resolve_bare(natural: list[dict], pk_hit: dict | None, what: str, ref: str,
                 key: str, label: Callable[[dict], object] = _record_name,
                 prefixes: tuple[str, ...] = ()) -> dict:
    """Choose the record a bare reference names. The natural key (name,
    IPN, SKU, serial) is tried first; a database pk is only a fallback for
    a value that names nothing. `natural` holds the records whose natural
    key matches; `pk_hit` the record whose pk is the value, or None (also
    None when the value is not written as a pk is: see as_pk). A value
    that matches a natural key on one record and the pk of a different
    record is refused rather than guessed (supplier order codes and part
    numbers are often all digits). `prefixes` are the ways to say which is
    meant, as they are typed: "ipn:<IPN>", "name:<name>".

    Orders and builds do not come through here: a number there is never a
    pk (resolve._order)."""
    if len(natural) > 1:
        opts = "; ".join(f"pk {r['pk']}: {label(r)}" for r in natural[:10])
        raise CliError(f"{what} {ref!r} is ambiguous ({len(natural)} matches): "
                       f"{opts}. Use pk:<n>")
    if natural:
        hit = natural[0]
        if pk_hit is not None and pk_hit.get("pk") != hit.get("pk"):
            *most, last = "pk:<n>", *prefixes
            use = f"{', '.join(most)} or {last}" if most else last
            raise CliError(f"{what} {ref!r} is ambiguous: {key} matches pk "
                           f"{hit['pk']} ({label(hit)}), and pk {pk_hit['pk']} is "
                           f"{label(pk_hit)}. Use {use}")
        return hit
    if pk_hit is not None:
        return pk_hit
    tried = f"{key}" + (" or pk" if as_pk(ref.strip()) is not None else "")
    raise CliError(f"{what} {ref!r} not found (tried as {tried})")


# {ref}, {ref:d}, {ref:04d}: the number as its digits, zero-padded or not.
_AS_DIGITS = re.compile(r"(0[0-9]{0,2})?d?")


def _numbered(pattern: str, number: int) -> str | None:
    made, groups = "", 0
    for text, name, spec, conversion in string.Formatter().parse(pattern):
        # outside a group the server reads ? as any character and # as any digit
        if "?" in text or "#" in text:
            return None
        made += text
        if name is None:
            continue
        groups += 1
        if name != "ref" or conversion or not _AS_DIGITS.fullmatch(spec):
            return None
        made += format(number, spec)
    return made if groups == 1 else None


def pattern_not_filled(what: str, pattern: str) -> str:
    """Why a number is not written out to the server's pattern, for the
    refusal below and the resolver's. It says what this tool does and not
    what a number can do: the server itself fills a pattern that pads with
    spaces, pads past 99 digits or writes hexadecimal (1.7.7 source,
    2026-12-25)."""
    return (f"this tool does not fill in the server's pattern for a {what}, {pattern!r}, "
            "from a number: it fills in only fixed text around one number in digits, "
            "zero-padded to a width of 99 at most ({ref}, {ref:04d})")


def numbered_reference(pattern: str | None, number: int, what: str, ref: str) -> str | None:
    """The reference the server's pattern gives an order number: PO-0012
    for 12 under PO-{ref:04d}. None where the server names no pattern.
    A pattern may also hold a date, text for the user to fill in ({?:...},
    or the wildcards ? and #) and the number in any format (1.7.7 source,
    2026-12-24). Under a date or a wildcard the number alone does not say
    what the reference is; another number format it would, and is left
    alone all the same, sooner than copy the server's formatting. So any
    pattern but fixed text around one number in digits, zero-padded to a
    width of 99 at most, is refused. The resolver holds that refusal back
    until it has looked for the number as a reference in its own right."""
    pattern = (pattern or "").strip()
    if not pattern:
        return None
    try:
        made = _numbered(pattern, number)
    except ValueError:  # not a format string
        made = None
    if made is None:
        raise CliError(f"{what} {ref!r}: {pattern_not_filled(what, pattern)}. Give the "
                       "whole reference, or pk:<n>")
    return made


def _names(records: list[dict], most: int = 10) -> str:
    named = ", ".join(repr(r.get("name")) for r in records[:most]) or "none"
    return named + (f" and {len(records) - most} more" if len(records) > most else "")


def pick_owner(owners: list[dict], ref: str) -> dict:
    """The owner record a value names, by its whole name in either case:
    group:<name>, user:<name>, or a bare name, which is a group. A bare
    name never falls through to a person: a group's name mistyped would
    otherwise hand its orders to whoever is called that."""
    text = ref.strip()
    kind, sep, name = (part.strip() for part in text.partition(":"))
    bare = not sep or kind not in ("group", "user")
    if bare:
        kind, name = "group", text
    elif not name:
        raise CliError(f"owner {text!r} is empty")

    def called(kind):
        return [o for o in owners if o.get("owner_model") == kind
                and (o.get("name") or "").lower() == name.lower()]
    hits = called(kind)
    if len(hits) == 1:
        return hits[0]
    user = called("user") if bare and not hits else []
    raise CliError(f"owner {kind} {name!r} {'is ambiguous' if hits else 'not found'}; {kind}s: "
                   + _names([o for o in owners if o.get("owner_model") == kind])
                   + (f"; a user is given as user:{user[0].get('name')}" if user else ""))


def _so_text(so: dict) -> str:
    return SO_STATUS.get(so.get("status"), so.get("status"))


def _status_text(code) -> str:
    return STOCK_STATUS_TEXT.get(code, code)


@dataclass(frozen=True)
class Clearable:
    """A field that --clear can empty: the server's name for it, what the
    server takes there for nothing, and for the target what follows from
    its being empty, where something does."""

    field: str
    empty: str | None = ""
    then: str = ""


_DESCRIPTION, _LINK = Clearable("description"), Clearable("link")
_NOTES = Clearable("notes")
_TARGET = Clearable("target_date", None, "with no target date it is never overdue")

# What --clear empties, by verb and by the name of the verb's own flag.
# Text is sent as "", which the server takes wherever a field may be blank,
# and a date or a record as null (1.7.7 source and API 570 schema,
# 2026-12-27). Left out, though the server would take some of them empty:
# what a record is known or counted by (name, title and first line of an
# address, reference of an extra line, revision, batch, units), prices and
# currencies, the owner of an order or build, who is told of it, and the
# parent of a location or category, which --top-level moves.
CLEARABLE = {
    "location.set": {"description": _DESCRIPTION, "type": Clearable("location_type", None)},
    "category.set": {
        "description": _DESCRIPTION,
        "default-location": Clearable(
            "default_location", None, "parts without one of their own then use that of the "
            "category above, if it has one"),
        "keywords": Clearable("default_keywords")},
    "company.set": {"description": _DESCRIPTION, "website": Clearable("website"),
                    "email": Clearable("email")},
    "company.supplier-part-set": {"description": _DESCRIPTION, "link": _LINK,
                                  "note": Clearable("note")},
    "company.address-set": {
        "line2": Clearable("line2"), "postcode": Clearable("postal_code"),
        "city": Clearable("postal_city"), "province": Clearable("province"),
        "country": Clearable("country")},
    "part.set": {
        "keywords": Clearable("keywords"), "link": _LINK,
        "default-location": Clearable(
            "default_location", None,
            "the default location of its category is then used, if it has one")},
    "part.bom-set": {"note": Clearable("note"), "reference": Clearable("reference")},
    "part.template-set": {"choices": Clearable("choices", "", "any value is then accepted")},
    # The server has a setting by which the owner of stock limits who may
    # change it, and no endpoint that asks (1.7.7 source, 2026-12-27).
    "stock.set": {"expiry": Clearable("expiry_date", None, "it no longer expires"),
                  "packaging": Clearable("packaging"), "link": _LINK,
                  "owner": Clearable("owner", None)},
    "po.set": {
        "description": _DESCRIPTION, "supplier-reference": Clearable("supplier_reference"),
        "address": Clearable("address", None, "the supplier's primary address is then used"),
        "target": _TARGET},
    "po.set-line": {"notes": _NOTES, "target": _TARGET},
    "po.set-extra": {"notes": _NOTES},
    "so.set": {"description": _DESCRIPTION, "target": _TARGET,
               "customer-reference": Clearable("customer_reference")},
    "so.shipment-set": {
        "tracking": Clearable("tracking_number"),
        "delivery-date": Clearable("delivery_date", None,
                                   "the shipment then reads as not delivered"),
        "invoice": Clearable("invoice_number"), "link": _LINK,
        "address": Clearable("shipment_address", None, "the order's address is then used, or "
                             "else the customer's primary one")},
    "so.set-line": {"notes": _NOTES, "target": _TARGET},
    # an extra line is not among those the server counts as overdue
    "so.set-extra": {"notes": _NOTES, "target": Clearable("target_date", None)},
    "ro.set": {"description": _DESCRIPTION, "target": _TARGET,
               "customer-reference": Clearable("customer_reference")},
    "build.set": {
        "title": Clearable("title"), "target": _TARGET,
        "destination": Clearable("destination", None,
                                 "new outputs then go to the part's default location")},
}


def check_clear(flags: Mapping[str, Clearable], names: Collection[str],
                given: Mapping[str, object]) -> list[Clearable]:
    """The fields named with --clear, of the `flags` a verb offers there.
    `given` holds the value of each of those flags, None where it was left
    out. An empty one is refused and not read as --clear: an unset shell
    variable gives one, and a field is emptied only where it is named."""
    for flag, value in given.items():
        if value is None:
            continue
        if flag in names:
            raise CliError(f"give --{flag} or --clear {flag}, not both")
        if isinstance(value, str) and not value.strip():
            raise CliError(f"{flags[flag].field} is empty; to empty the field use --clear {flag}")
    return [flags[name] for name in dict.fromkeys(names)]


def not_emptied(field: str) -> str:
    """The refusal of an empty value for a field that --clear does not
    offer."""
    return f"{field} is empty; this field is not emptied by this tool"


def emptied(current: dict, clear: Collection[Clearable]) -> dict:
    """The part of a payload that empties the fields of `clear`: those that
    hold something."""
    return {f.field: f.empty for f in clear if current.get(f.field) not in (None, "")}


def fields_text(payload: dict, clear: Collection[Clearable] = (), verb: str = "") -> str:
    """For the target of a change: the fields that get a value, after
    `verb`, then those that are emptied, and what follows from that."""
    gone = [f for f in clear if f.field in payload]
    names = {f.field for f in gone}
    replaced = ", ".join(key for key in payload if key not in names)
    return (", ".join([*([verb + replaced] if replaced else []),
                       *(f"empty {f.field}" for f in gone)])
            + "".join(f"; {f.then}" for f in gone if f.then))


def check_field_changes(current: dict, asked: dict,
                        clear: Collection[Clearable] = ()) -> dict | None:
    """The fields of `asked` that differ from the record, and those of
    `clear` (check_clear) that hold something; None when there are none. A
    value of None was not asked for. An empty one is refused: a field is
    never cleared unless it is named with --clear."""
    asked = {k: v for k, v in asked.items() if v is not None}
    if not asked and not clear:
        raise CliError("nothing to set")
    payload = {}
    for key, value in asked.items():
        old = current.get(key)
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise CliError(not_emptied(key))
            if value == str(old or "").strip():
                continue
        elif isinstance(value, bool):
            if old is value:
                continue
        elif old is not None and float(old) == float(value):
            continue
        payload[key] = value
    payload.update(emptied(current, clear))
    return payload or None


def _same(held, asked) -> bool:
    if isinstance(asked, bool) or isinstance(held, bool):
        return held is asked
    # The server writes some decimals as text, with all their places. Two
    # texts are compared as they stand: an SKU 007 is not an SKU 7.
    number = isinstance(held, (int, float)) or isinstance(asked, (int, float))
    held, asked = ("" if v is None else str(v).strip() for v in (held, asked))
    if held == asked or not (number and held and asked):
        return held == asked
    try:
        return round(float(held), 6) == round(float(asked), 6)
    except ValueError:
        return False


def same_values(record: dict, asked: dict) -> bool:
    """Whether a record holds every value a request would give it: numbers
    to six places, text less the space around it, and nothing the same as
    an empty text. An add whose record is there with the same values has
    been made already; one that differs anywhere is another record."""
    return all(_same(record.get(key), value) for key, value in asked.items())


def already_exists(what: str, record: dict, asked: dict) -> str:
    """The refusal of a create whose record is there. It is a refusal even
    where nothing differs: what a script does next, such as booking stock
    of the new part, would otherwise be done twice."""
    there = "is already there as asked" if same_values(record, asked) else "already exists"
    return f"{what} {there} (pk {record.get('pk')})"


def check_tree_changes(record: dict, asked: dict, top_level: bool = False,
                       clear: Collection[Clearable] = ()) -> dict | None:
    """check_field_changes for a location or a category, which `top_level`
    moves out from under its parent: a parent of None reads there as one
    that was not asked for."""
    if not top_level:
        return check_field_changes(record, asked, clear)
    payload = {}
    if clear or any(value is not None for value in asked.values()):
        payload = check_field_changes(record, asked, clear) or {}
    if record.get("parent") is not None:
        payload["parent"] = None
    return payload or None


# What the server counts under a location and a category, all levels of it
# (1.7.7 source, 2026-12-26): the field, and the word for it.
LOCATION_HOLDS = (("sublocations", "sub-location(s)"), ("items", "stock item(s)"))
CATEGORY_HOLDS = (("subcategories", "sub-category(ies)"), ("part_count", "part(s)"))


def place_text(path: str | None) -> str:
    """Where a location or category stands, from the path of its parent."""
    return f"under {path}" if path else "at the top level"


def move_text(record: dict, above: str | None, to: str | None, holds=LOCATION_HOLDS) -> str:
    """For the target of a move in a tree, whose parent goes from the path
    `above` to the path `to` (None for the top level): how much goes with
    it."""
    old, new = (f"under {path}" if path else "the top level" for path in (above, to))
    counted = [f"{record[field]} {word}" for field, word in holds
               if record.get(field) is not None]
    return f"; it moves from {old} to {new}" + (f" with {' and '.join(counted)}"
                                                if counted else "")


def full_name(part: dict):
    """A part in a message: with its IPN and revision where the record
    carries the name that holds them."""
    return part.get("full_name") or part.get("name")


def flag_first(record: dict, purpose: str, flag: str, noun: str = "part") -> str:
    """For the end of a refusal of a part or company that lacks a flag. The
    flags say what a site uses a record for, so the way to set one is a
    condition, and the command is named without --apply."""
    return (f"; if it is to {purpose}, set that flag first "
            f"(`{noun} set pk:{record.get('pk')} --{flag}`)")


def not_trackable(part: dict) -> str:
    """The refusal of serials for stock of a part that is not trackable."""
    return (f"part {full_name(part)} is not trackable, so its stock carries no serials"
            + flag_first(part, "have them", "trackable"))


def inactive(what: str, command: str) -> str:
    """A refusal of something that is not active. Inactive is how a site
    retires or bars it, so the way back is a condition, and `command` is
    named without --apply."""
    return (f"{what} is inactive; if it is to be used again, make it active first "
            f"(`{command}`)")


def inactive_part(part: dict) -> str:
    return inactive(f"part {full_name(part)}", f"part set pk:{part.get('pk')} --active")


def inactive_note(part: dict) -> str:
    """For the target of a write that goes ahead on an inactive part."""
    return "; the part is inactive" if part.get("active") is False else ""


_PENDING, _ON_HOLD, _COMPLETE = 10, 25, 30  # the same in every order and build

# For Client.write(final=): the last step of an order of any kind.
ORDER_CLOSED = "a Complete order is not opened again, here or in the web UI"


def no_lines(named: str, noun: str) -> str:
    """The refusal of an order without a line of either kind. `noun` is
    that of its verbs."""
    return (f"{named} has no lines; add one first (`{noun} add-line`, or `{noun} add-extra` for "
            "what is not stock)")


def issue_first(record: dict, noun: str) -> str:
    """For the end of a refusal that asks for a running order or build:
    how one that is Pending or On Hold gets there, or "". `noun` is the
    noun of its issue verb."""
    if record.get("status") == _PENDING:
        return f"; issue it first (`{noun} issue`)"
    if record.get("status") == _ON_HOLD:
        return (f"; it was stopped on purpose. Once that is settled, `{noun} issue` takes it "
                "off hold")
    return ""


def already_done(what: str, record: dict, names: dict[int, str], done: str = "",
                 date_field: str = "") -> str:
    """The refusal of an issue, a completion or a despatch that has been
    made: `done` and `date_field` say when ("issued", "issue_date"). It is
    not a "no change", which ends in success: what a script does next, such
    as mailing the supplier, would be done twice."""
    status = record.get("status")
    date = record.get(date_field) if date_field else None
    return (f"{what} {record.get('reference')} is already {names.get(status, status)}"
            + (f", {done} {date}" if date else "") + "; there is nothing to do")


def short_line(line: dict, done, word: str, name: str | None = None) -> str:
    """A line that has less than it asks for, with its figures, for a
    refusal and a plan alike. `name` is that of its part, where the line
    does not carry the part under part_detail."""
    name = (name or (line.get("part_detail") or {}).get("name") or line.get("part")
            or "(no part)")
    return (f"line {line.get('pk')} {name} {_quantity(done or 0)} of "
            f"{_quantity(line.get('quantity') or 0)} {word}")


def short_note(short: list[str]) -> str:
    """For the target of a step that closes an order or build short."""
    return f", short: {'; '.join(short)}" if short else ""


def check_short(reference, short: list[str], accepted: bool, *, done: bool, word: str,
                rest: str, cure: str = "", close: str = "close the order",
                instead: str = "cancel it in the web UI") -> list[str]:
    """The one rule for closing an order or a build that is `short`, which
    lists what is missing. It takes --accept-short (`accepted`), since the
    rest may never come. With nothing at all done it would be a cancel, and
    is refused whatever the flag, so the flag is not named then. `word` is
    what is done to a line ("received"), `rest` what the rest will not do
    ("come"), `cure` how it still can, and `instead` what to do where the
    flag was given and nothing is done. Returns `short`."""
    if not short or (accepted and done):
        return short
    if accepted:
        raise CliError(f"nothing has been {word} on {reference}; {instead}")
    way = (f"if the rest will not {rest}, give --accept-short to {close} without it" if done
           else f"if none of it will {rest}, cancel {reference} in the web UI")
    how = f". {cure}" if cure else ""
    raise CliError(f"{reference} is short: {'; '.join(short)}{how}; {way}")


def check_status(record: dict, allowed: Collection[int], names: dict[int, str], what: str,
                 action: str, noun: str | None = None):
    """Refuse an action the record's state does not allow. With `noun` the
    refusal says how a Pending or On Hold one is started (issue_first)."""
    status = record.get("status")
    if status not in allowed:
        wanted = " or ".join(names[s] for s in sorted(allowed))
        raise CliError(f"{what} {record.get('reference')} is "
                       f"{names.get(status, status)}; {action} needs {wanted}"
                       + (issue_first(record, noun) if noun else ""))


def check_correctable(order: dict, *, names: dict[int, str], what: str,
                      open_statuses: Collection[int], setting: str, unlocked=None,
                      also: Collection[int] = (), quantities: bool = False) -> str:
    """Whether an order takes a change to its header, an extra line or a
    part line. An open one does. One in a state of `also` (Shipped) does,
    and a Complete one where the server's `setting` leaves it unlocked;
    `unlocked` is its value, None where it cannot be read. The setting is
    off as the server comes, and the server then refuses every change
    (1.7.7 source, 2026-12-26). Returns what the target adds for a closed
    order, " (Complete)", or "". `quantities` says that the change is a new
    part line or a new quantity, which only an open order takes: nothing
    more is received or shipped on a closed one."""
    status = order.get("status")
    if status in open_statuses:
        return ""
    state = names.get(status, status)
    named = f"{what} {order.get('reference')} is {state}"
    if status != _COMPLETE and status not in also:
        *most, last = (names[s] for s in sorted({*open_statuses, *(() if quantities else also)}))
        raise CliError(f"{named}; it can only be edited while {', '.join(most)} or {last}")
    if quantities:
        raise CliError(f"{named}; the quantities of a closed order are fixed, and it takes no "
                       "new part line")
    if status == _COMPLETE and str(unlocked).lower() != "true":
        if unlocked is None:
            raise CliError(f"{named}, and this server may lock a completed order: its setting "
                           f"{setting} cannot be read. Correct the order in the web UI")
        raise CliError(f"{named}, and this server locks a completed order: its setting "
                       f"{setting} is off. If the order is to be corrected, an administrator "
                       "turns that on first")
    return f" ({state})"


def further_line_note(lines: list[dict], part: int, quantity: float,
                      price: float | None = None, currency: str | None = None, *,
                      part_field: str = "part", price_field: str | None = None) -> str:
    """For the target of a new order line: which lines of the order are
    for the same part already, and which of them are the same line again.
    Two lines for one part are how a split delivery is entered, so they
    are said and not refused. `price_field` names the price of a line,
    where the order has one."""
    mine = [ln for ln in lines if ln.get(part_field) == part]
    if not mine:
        return ""

    def identical(ln):
        held = ln.get(f"{price_field}_currency")
        return exact(ln.get("quantity")) == exact(quantity) and (
            price_field is None or (_same(ln.get(price_field), price)
                                    and (price is None or not currency or currency == held)))
    same = [str(ln.get("pk")) for ln in mine if identical(ln)]
    pks, held = (", ".join(texts) for texts in (
        [str(ln.get("pk")) for ln in mine],
        [_quantity(ln.get("quantity") or 0) for ln in mine]))
    if len(mine) == 1:
        again = ", identical" if same else ""
    else:
        again = f", line{'s' if len(same) > 1 else ''} {', '.join(same)} identical" if same else ""
    return (f"; the order already has line{'s' if len(mine) > 1 else ''} {pks} for this part "
            f"({held}){again}")


def tracked_alike(own: dict | None, part: dict | None) -> bool:
    """Whether a part is trackable or not as a BOM line's own part is. The
    server takes no other in its place, be it a variant or a substitute
    (get_valid_parts_for_allocation, 1.7.7 source, 2026-12-26). A record
    that does not say is left to the server."""
    flags = [(p or {}).get("trackable") for p in (own, part)]
    return None in flags or flags[0] == flags[1]


def tracked_apart(part, own, tracked: bool) -> str:
    """Why a variant is not taken in the place of a line's own part, where
    tracked_alike says no. `tracked` is whether the variant is trackable."""
    return (f"part {part} is {'' if tracked else 'not '}trackable and {own}, of which it is a "
            f"variant, is{' not' if tracked else ''}; the server takes a variant only where the "
            "two agree")


def is_substitute(line: dict, part: dict, variant_of: Collection[int] = ()) -> bool:
    """Whether a BOM line lists `part` as a substitute, on the server's own
    rule: a variant of a substitute counts where the line allows variants,
    and the part is trackable or not as the line's own part is
    (tracked_alike). `line` is read with substitutes=true, and `variant_of`
    holds the parts that `part` is a variant of."""
    if not tracked_alike(line.get("sub_part_detail"), part):
        return False
    return any(sub.get("part") == part.get("pk")
               or (bool(line.get("allow_variants")) and sub.get("part") in variant_of)
               for sub in line.get("substitutes") or [])


def substitute_note(pk: int, name: str | None) -> str:
    """For the target of a write that uses a substitute: the part it
    stands in for."""
    return f", a substitute for part {pk} {name}"


def check_not_past(value: str | None, what: str, today: dt.date | None = None) -> str | None:
    """The date as ISO text, or None when none was given. For site policies:
    the commands here take a date that is past, and say so (past_note)."""
    if value is None:
        return None
    d = parse_date(value, what)
    if d < (today or dt.date.today()):
        raise CliError(f"{what} {d.isoformat()} is in the past")
    return d.isoformat()


def check_price(price: float | None, credit: bool = False):
    """`credit` says that the price is that of an extra line, the one kind
    the server lets go below zero (1.7.7 source, 2026-12-26)."""
    if price is not None and not math.isfinite(price):
        raise CliError(f"price must be a finite number, got {price}")
    if price is not None and price < 0 and not credit:
        raise CliError("price must not be negative")


def check_new_price(price: float | None, currency: str | None, credit: bool = False):
    """The price of a new line, which may have none yet, as one that asks
    for a quotation. `currency` is the one given on the command line, not a
    default, and `credit` as for check_price."""
    check_price(price, credit=credit)
    check_given("--currency", currency)
    if currency is not None and price is None:
        raise CliError("--currency is given without --price; a line with no price takes "
                       "no currency")


def _amount(quantity, price, discount) -> float:
    return float(quantity or 0) * float(price or 0) * (1 - float(discount or 0) / 100)


def credit_note(order: dict, price: float | None, quantity: float, currency: str | None, *,
                company: dict | None = None, line: dict | None = None) -> str:
    """For the target of an extra line: that a price below zero is a
    credit, or "". The server adds an order's lines up to a total that may
    not be negative, and checks it whenever the order itself is changed
    (1.7.7 source, 2026-12-26). So where the total is known to end up below
    zero, that is said too. The total is in the order's currency, or else
    its company's; in any other the sum is not made. `line` is the extra
    line as it stands, where one is being changed: the total holds it."""
    if price is None or price >= 0:
        return ""
    total = order.get("total_price")
    own = order.get("order_currency") or (company or {}).get("currency")
    held = line or {}
    comparable = total is not None and own and own == currency and (
        held.get("price") is None or held.get("price_currency") == own)
    if comparable:
        discount = held.get("discount")
        after = (float(total) - _amount(held.get("quantity"), held.get("price"), discount)
                 + _amount(quantity, price, discount))
        if round(after, 4) < 0:
            return (", a credit; the order's total is then below zero, and the server takes "
                    "no change to the order itself until a line is altered")
    return ", a credit"


def price_currency(given: str | None, configured: str | None, order: dict | None = None,
                   company: dict | None = None) -> str | None:
    """The currency of a price: the one given, else the order's own, else
    that of its company, else the site's. A price copied from a foreign
    quotation is in the currency of the order it goes on, whatever the
    site mostly uses. None where nothing names one: the server then puts
    the price in its default currency."""
    check_given("--currency", given)
    return (given or (order or {}).get("order_currency") or (company or {}).get("currency")
            or configured or None)


def price_text(price: float, currency: str | None) -> str:
    """A price for a target line, with its currency."""
    return f"{plain(price)} {currency or 'in the default currency of the server'}"


def cost_text(price: float | None, currency: str | None) -> str:
    """What the target of a new line says of its price."""
    return "with no price" if price is None else f"at {price_text(price, currency)}"


# The stock that may be used under a recorded decision. The server counts
# these three as available and no other state but OK (1.7.7 source,
# 2026-12-26).
CONCESSION_STATUSES = ("attention", "damaged", "returned")


def check_concession(status: str | None, ref: str | None) -> int | None:
    """The stock status code a caller may treat as releasable, or None
    when no concession is claimed. It takes a reference to the record that
    says why the stock is released; what counts as a valid one is for the
    site policy."""
    if status is None and ref is None:
        return None
    if status is None or not (ref or "").strip():
        raise CliError("--accept-status and --concession go together: the status "
                       "accepted and the reference of the record that says why")
    if ref.strip().startswith("<") and ref.strip().endswith(">"):
        # copied as it stands from the refusal of not_ok
        raise CliError("--concession is still the placeholder; give the reference of the record")
    key = status.strip().lower()
    if key not in CONCESSION_STATUSES:
        *most, last = CONCESSION_STATUSES
        raise CliError(f"status {status!r} cannot be accepted under concession; "
                       f"only {', '.join(most)} or {last} stock can be")
    return STOCK_STATUS[key]


def concession_used(items: list[dict], accepted: int | None) -> bool:
    """Whether any of the stock items is in the status accepted under a
    concession, so that the concession is what releases it."""
    return accepted is not None and any(it.get("status") == accepted for it in items)


def not_ok(name: str, item: dict, accepted: int | None = None) -> str | None:
    """Why a stock item may not be used for its state, or None where it
    may: it is OK, or in the state `accepted` under a concession
    (check_concession). Stock a concession could release is refused with
    the flags for one, as a condition. The other states have no way round:
    such stock is not used until someone has dealt with it."""
    status = item.get("status")
    if status in (STOCK_STATUS["ok"], accepted):
        return None
    text = _status_text(status)
    if accepted is not None:
        return f"{name} is {text}; only OK or {_status_text(accepted)} stock is accepted here"
    way = (f"; if a recorded decision releases it, give --accept-status {text} --concession "
           "<its reference>" if text in CONCESSION_STATUSES else "")
    return f"{name} is {text}, not OK{way}"


def lost_allocations(allocations: list[dict]) -> str | None:
    """The warning before a whole item is returned to stock, None where no
    sales order allocation is lost by it. The server deletes the item's
    allocations then, and says nothing of it (1.7.7 source, 2026-12-26).
    They are the shipment's own list of what was sent."""
    if not allocations:
        return None

    def sent_on(al):
        order = (al.get("order_detail") or {}).get("reference")
        shipment = (al.get("shipment_detail") or {}).get("reference")
        return (order or f"sales order pk {al.get('order')}") + (
            f" shipment {shipment}" if shipment else "")
    where = ", ".join(dict.fromkeys(sent_on(al) for al in allocations))
    return ("warning: the server removes this item from the record of the sales order shipment "
            f"it went out on ({where}; {len(allocations)} allocation(s)); the write log keeps "
            "them")


def consumed_note(item: dict) -> str:
    """For the target of a return: that the build which consumed the item
    goes on counting it."""
    return ("; the build's consumed quantity is not reduced" if item.get("consumed_by")
            else "")


_FIRST = dt.datetime.min.replace(tzinfo=dt.UTC)


def _recorded(result: dict) -> dt.datetime:
    """When a test result was recorded, to put results in order. The
    server writes a time in its own zone, so two results either side of a
    change of clocks carry different offsets and do not sort as text. A
    time with no zone is read as UTC, and a result with no date that can
    be read as the earliest."""
    try:
        when = dt.datetime.fromisoformat(result.get("date") or "")
    except (TypeError, ValueError):
        return _FIRST
    return when if when.tzinfo else when.replace(tzinfo=dt.UTC)


def results_of(template: dict, results: list[dict]) -> list[dict]:
    """Those of an item's results that are of one test, the latest, which
    is the one that counts, last."""
    return sorted((r for r in results if r.get("template") == template.get("pk")),
                  key=lambda r: (_recorded(r), r.get("pk") or 0))


def is_late(record: dict, done_field: str, open_statuses: Collection[int]) -> bool:
    """Finished after its target date, or still open and overdue."""
    target = record.get("target_date")
    if not target:
        return False
    if record.get(done_field):
        return record[done_field] > target
    return record.get("status") in open_statuses and bool(record.get("overdue"))
