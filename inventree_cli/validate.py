"""Validation rules as pure functions over already-fetched objects.

No network access here: every function takes plain dicts or strings and
raises CliError with a message naming the rule, so the rules can be unit
tested offline (tests/test_validate.py).
"""

import datetime as dt
import re

from . import CliError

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


def parse_date(s: str, what: str = "date") -> dt.date:
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise CliError(f"{what} must be YYYY-MM-DD, got {s!r}")


def not_future(d: dt.date, what: str, today: dt.date | None = None):
    today = today or dt.date.today()
    if d > today:
        raise CliError(f"{what} {d.isoformat()} is in the future")


# -- serials and batch codes ---------------------------------------------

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


def check_notes(current: str | None, new: str) -> str | None:
    """Replacement text for a stock item's notes field. Returns None when
    the text is unchanged (no-op)."""
    text = (new or "").strip()
    if not text:
        raise CliError("notes are empty; a note is replaced, never cleared, by this tool")
    if text == (current or "").strip():
        return None
    return text


def check_batch_assign(item: dict, batch: str) -> str | None:
    """Batch code for an existing stock item that has none. Returns None
    when the item already carries that code (no-op)."""
    code = batch_text(batch, None)
    if not code:
        raise CliError("batch code is empty")
    current = (item.get("batch") or "").strip()
    if current == code:
        return None
    if current:
        raise CliError(f"stock pk {item['pk']} already carries batch {current!r}; "
                       "an existing batch code is not overwritten")
    return code


SERIAL_RANGE = re.compile(r"^\d+\s*-\s*\d+$|^\d+\+\d*$")


def parse_serials(spec: str) -> list[str]:
    """Comma-separated explicit serials. The server would turn '1-10',
    '5+3' or '~' into serials of its own choosing, which hides what is
    created, so those forms are refused. It also splits on whitespace, so
    a serial cannot contain any."""
    serials = [s.strip() for s in spec.split(",") if s.strip()]
    if not serials:
        raise CliError("no serials given")
    for s in serials:
        if SERIAL_RANGE.match(s) or "~" in s:
            raise CliError("serials must be an explicit comma-separated list; "
                           "ranges are not accepted")
        if len(s.split()) > 1:
            raise CliError(f"serial {s!r} contains a space; the server would "
                           "read it as more than one")
    dupes = sorted({s for s in serials if serials.count(s) > 1})
    if dupes:
        raise CliError(f"duplicate serials in list: {', '.join(dupes)}")
    return serials


def check_serials_free(serials: list[str], taken: dict[str, list[dict]]):
    """`taken` maps serial -> the stock items already carrying it: on the
    same part, or on every part where the site policy asks for that."""
    clashes = []
    for s in serials:
        for item in taken.get(s) or []:
            part = (item.get("part_detail") or {}).get("name") or item.get("part")
            clashes.append(f"{s} (stock pk {item.get('pk')}, part {part})")
    if clashes:
        raise CliError("serial already in use: " + "; ".join(clashes))


def check_part_for_stock(part: dict, serialised: bool):
    name = part.get("full_name") or part.get("name")
    if not part.get("active"):
        raise CliError(f"part {name} is inactive")
    if part.get("is_template"):
        raise CliError(f"part {name} is a template; create stock on a variant")
    if part.get("virtual"):
        raise CliError(f"part {name} is virtual")
    if serialised and not part.get("trackable"):
        raise CliError(f"part {name} is not trackable; serialised stock needs "
                       "a trackable part")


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


# -- test results --------------------------------------------------------

def check_test_add(template: dict, item: dict, value: str | None,
                   attachment: str | None, existing: list[dict], again: bool):
    name = template.get("test_name")
    if template.get("part") != item.get("part"):
        raise CliError(f"template {name!r} belongs to part {template.get('part')}, "
                       f"stock item is part {item.get('part')}")
    if not template.get("enabled", True):
        raise CliError(f"template {name!r} is disabled")
    if template.get("requires_value") and not value:
        raise CliError(f"template {name!r} requires --value")
    if template.get("requires_attachment") and not attachment:
        raise CliError(f"template {name!r} requires --attach")
    choices = [c.strip() for c in (template.get("choices") or "").split(",")
               if c.strip()]
    if choices and value and value not in choices:
        raise CliError(f"value {value!r} is not one of {', '.join(choices)}")
    prior = [r for r in existing if r.get("template") == template.get("pk")]
    if prior and not again:
        raise CliError(f"template {name!r} already has {len(prior)} result(s) "
                       f"on this item (pk {', '.join(str(r['pk']) for r in prior)}); "
                       "use --again to add another")


# -- test templates ------------------------------------------------------

def _choices(spec: str | None) -> str | None:
    if spec is None:
        return None
    if spec.strip() == "":
        return ""
    items = [s.strip() for s in spec.split(",")]
    if any(not s for s in items):
        raise CliError("choices must be a comma-separated list without empty entries")
    if len(set(items)) != len(items):
        raise CliError("choices contains duplicates")
    return ",".join(items)


def template_key(name: str) -> str:
    """InvenTree derives the template key from the name this way."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


TEMPLATE_DESCRIPTION_MAX = 100  # server limit, seen 2026-11-07


def _template_description(text: str) -> str:
    text = text.strip()
    if len(text) > TEMPLATE_DESCRIPTION_MAX:
        raise CliError(f"description is {len(text)} characters; the server limit "
                       f"is {TEMPLATE_DESCRIPTION_MAX}")
    if "<" in text and ">" in text:
        raise CliError("description must not contain <…>; the server rejects it "
                       "as an HTML tag")
    return text


def check_template_add(part: dict, name: str, description: str, flags: dict,
                       choices: str | None, existing: list[dict]) -> dict:
    name = name.strip()
    if not name:
        raise CliError("test name is required")
    if not part.get("testable"):
        raise CliError(f"part {part.get('name')} is not flagged testable")
    key = template_key(name)
    for t in existing:
        if t.get("test_name", "").strip().lower() == name.lower() or t.get("key") == key:
            raise CliError(f"part already has template {t.get('test_name')!r} "
                           f"(pk {t.get('pk')}, key {t.get('key')})")
    payload = {"part": part["pk"], "test_name": name,
               "description": _template_description(description), "enabled": True,
               "required": True, "requires_value": False,
               "requires_attachment": False}
    payload.update(flags)
    ch = _choices(choices)
    if ch:
        payload["choices"] = ch
    return payload


def check_template_set(template: dict, description: str | None, flags: dict,
                       choices: str | None) -> dict:
    """Return only the fields that actually change. Renaming is not
    offered: the key derives from the name and records cite the key."""
    if description is None and not flags and choices is None:
        raise CliError("nothing to change; give --description, a flag or --choices")
    changes = {}
    if description is not None:
        description = _template_description(description)
        if description != (template.get("description") or ""):
            changes["description"] = description
    for k, v in flags.items():
        if bool(template.get(k)) != v:
            changes[k] = v
    ch = _choices(choices)
    if ch is not None and ch != (template.get("choices") or ""):
        changes["choices"] = ch
    return changes


# -- build allocation ------------------------------------------------------

BUILD_OPEN = {10, 20}


def check_build_open(build: dict):
    status = build.get("status")
    if status not in BUILD_OPEN:
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(status, status)}; allocation needs "
                       "Pending or Production")


def check_build_output(build: dict, output: dict):
    if output.get("build") != build.get("pk") or not output.get("is_building"):
        raise CliError(f"stock {output.get('serial') or output.get('pk')} is not an "
                       f"incomplete output of build {build.get('reference')}")


def check_build_allocate(build: dict, line: dict, item: dict, quantity: float | None,
                         output: dict | None, bom_item: dict) -> float:
    """Returns the quantity to allocate after checking the line, the stock
    item and the output against each other. Never over-allocates."""
    check_build_open(build)
    if line.get("build") != build.get("pk"):
        raise CliError(f"build line {line.get('pk')} is not on build "
                       f"{build.get('reference')}")
    if line.get("consumable"):
        raise CliError(f"line {line.get('pk')} is consumable; InvenTree does not "
                       "track allocations for it")
    part_name = (line.get("part_detail") or {}).get("name") or line.get("part")
    item_part = item.get("part")
    variant_of = (item.get("part_detail") or {}).get("variant_of")
    if item_part != line.get("part") and not (
            line.get("allow_variants") and variant_of == line.get("part")):
        raise CliError(f"stock item {item.get('pk')} is part "
                       f"{(item.get('part_detail') or {}).get('name') or item_part}, "
                       f"line {line.get('pk')} needs {part_name}")
    if not item.get("in_stock"):
        raise CliError(f"stock item {item.get('pk')} is not in stock")
    if item.get("status") != 10:
        raise CliError(f"stock item {item.get('pk')} is {item.get('status_text')}; "
                       "only OK stock can be allocated")
    free = float(item.get("quantity") or 0) - float(item.get("allocated") or 0)
    remaining = float(line.get("quantity") or 0) - float(line.get("allocated") or 0)
    if remaining <= 0:
        raise CliError(f"line {line.get('pk')} {part_name} is fully allocated "
                       f"({line.get('allocated'):g} of {line.get('quantity'):g})")
    if line.get("trackable"):
        if output is None:
            raise CliError(f"line {line.get('pk')} {part_name} is trackable; "
                           "give --output (the build output the item goes into)")
        check_build_output(build, output)
        per_unit = float(bom_item.get("quantity") or 0) * float(output.get("quantity") or 1)
        if quantity is None:
            quantity = per_unit
        elif quantity != per_unit:
            raise CliError(f"trackable line: quantity must be {per_unit:g} for this "
                           f"output (BOM {bom_item.get('quantity')} per unit)")
    elif output is not None:
        raise CliError(f"line {line.get('pk')} {part_name} is not trackable; "
                       "allocate without --output")
    if quantity is None:
        quantity = min(remaining, free)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity > free:
        raise CliError(f"stock item {item.get('pk')} has {free:g} free "
                       f"({item.get('quantity'):g} less {item.get('allocated'):g} "
                       f"allocated); cannot allocate {quantity:g}")
    if quantity > remaining:
        raise CliError(f"line {line.get('pk')} {part_name} needs {remaining:g} more "
                       f"({line.get('allocated'):g} of {line.get('quantity'):g} "
                       f"allocated); cannot allocate {quantity:g}")
    return quantity


# -- attachments ---------------------------------------------------------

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


# -- labels --------------------------------------------------------------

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


def unique_pks(pks: list[int]) -> list[int]:
    dup = sorted({p for p in pks if pks.count(p) > 1})
    if dup:
        raise CliError(f"stock pk {', '.join(str(p) for p in dup)} given more than once")
    return pks


# -- companies ------------------------------------------------------------

def check_company_create(name: str, existing: list[dict]) -> str:
    """A new supplier record. Returns the stripped name."""
    n = " ".join(name.split())
    if not n:
        raise CliError("company name is required")
    for co in existing:
        if (co.get("name") or "").strip().lower() == n.lower():
            raise CliError(f"company {co.get('name')!r} already exists "
                           f"(pk {co.get('pk')})")
    return n


def check_address_add(co: dict, existing: list[dict], title: str, line1: str,
                      postcode: str, city: str, primary: bool) -> str:
    """A postal address on a company record, the one the purchase order
    prints. Returns the stripped title.

    An address already on the record is never changed or demoted here, so
    a new primary address is refused while another one holds the flag.
    """
    t = " ".join(title.split())
    for label, value in (("title", t), ("line 1", line1.strip()),
                         ("postcode", postcode.strip()), ("town or city", city.strip())):
        if not value:
            raise CliError(f"address {label} is required")
    for ad in existing:
        if (ad.get("title") or "").strip().lower() == t.lower():
            raise CliError(f"{co.get('name')!r} already has an address titled "
                           f"{ad.get('title')!r} (pk {ad.get('pk')})")
        if ((ad.get("line1") or "").strip().lower() == line1.strip().lower()
                and (ad.get("postal_code") or "").replace(" ", "").lower()
                == postcode.replace(" ", "").lower()):
            raise CliError(f"{co.get('name')!r} already has this address "
                           f"(pk {ad.get('pk')})")
    if primary:
        held = [ad for ad in existing if ad.get("primary")]
        if held:
            raise CliError(f"{co.get('name')!r} already has a primary address "
                           f"(pk {held[0].get('pk')}); change it in the web UI")
    return t


def check_company_is_supplier(company: dict):
    if not company.get("is_supplier"):
        raise CliError(f"company {company.get('name')!r} is not flagged as a "
                       "supplier")


# -- purchase orders -----------------------------------------------------

def check_po_create(supplier: dict, target: str | None,
                    today: dt.date | None = None):
    today = today or dt.date.today()
    check_company_is_supplier(supplier)
    if not supplier.get("active", True):
        raise CliError(f"supplier {supplier.get('name')!r} is inactive")
    if not target:
        return None
    d = parse_date(target, "target date")
    if d < today:
        raise CliError(f"target date {d.isoformat()} is in the past")
    return d


def check_po_add_line(po: dict, supplier_part: dict | None, quantity: float):
    status = po.get("status")
    if status not in (10, 20, 25):
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       "lines can only be added while Pending, Placed or On Hold")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if supplier_part is not None:
        if supplier_part.get("supplier") != po.get("supplier"):
            raise CliError(f"supplier part {supplier_part.get('SKU')!r} belongs to "
                           f"company {supplier_part.get('supplier')}, PO supplier is "
                           f"{po.get('supplier')}")
        if not supplier_part.get("active", True):
            raise CliError(f"supplier part {supplier_part.get('SKU')!r} is inactive")


def _po_changes(po: dict, current: dict, changes: dict,
                also_complete: bool = False) -> dict | None:
    """Fields that differ from `current`. A field is replaced, never
    cleared; None means the caller did not ask to change it."""
    status = po.get("status")
    if also_complete and status == 30:
        pass
    elif status not in PO_OPEN:
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       "it can only be edited while Pending, Placed or On Hold")
    asked = {k: v for k, v in changes.items() if v is not None}
    if not asked:
        raise CliError("nothing to set")
    payload = {}
    for key, value in asked.items():
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise CliError(f"{key} is empty; a field is replaced, never "
                               "cleared, by this tool")
            if value != (current.get(key) or "").strip():
                payload[key] = value
        else:
            if value < 0:
                raise CliError(f"{key} must not be negative")
            old = current.get(key)
            if old is None or float(old) != float(value):
                payload[key] = value
    return payload or None


def pick_group_owner(owners: list[dict], name: str) -> dict:
    """The owner record of a group, by exact name (case-insensitive). An
    order is the company's, so its responsible owner is the company
    group, not the person who happened to raise it."""
    hits = [o for o in owners if o.get("owner_model") == "group"
            and (o.get("name") or "").lower() == name.strip().lower()]
    if len(hits) != 1:
        groups = ", ".join(repr(o.get("name")) for o in owners
                           if o.get("owner_model") == "group") or "none"
        raise CliError(f"owner group {name.strip()!r} "
                       f"{'is ambiguous' if hits else 'not found'}; groups: {groups}")
    return hits[0]


def check_po_set(po: dict, description: str | None, supplier_reference: str | None,
                 currency: str | None, responsible: int | None = None,
                 address: dict | None = None) -> dict | None:
    """Payload for an order's header fields; None when nothing changes.
    `responsible` is an owner pk; `address` is a company address record,
    which must belong to the order's supplier."""
    if address is not None and address.get("company") != po.get("supplier"):
        raise CliError(f"address {address.get('pk')} is not an address of this "
                       "order's supplier")
    if description and len(description.strip()) > 250:
        raise CliError(f"description is {len(description.strip())} characters; "
                       "InvenTree allows 250")
    # The invoice often arrives after the order is completed, and the
    # description is where its number is noted, so the description alone
    # stays editable on a Complete order.
    only_description = (supplier_reference is None and currency is None
                        and responsible is None and address is None)
    return _po_changes(po, po, {"description": description,
                                "supplier_reference": supplier_reference,
                                "order_currency": currency,
                                "responsible": responsible,
                                "address": (address or {}).get("pk")},
                       also_complete=only_description)


def check_po_set_line(po: dict, line: dict, price: float | None,
                      currency: str | None, notes: str | None) -> dict | None:
    """Payload for one line's price and notes; None when nothing changes."""
    if line.get("order") != po.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on PO {po.get('reference')}")
    return _po_changes(po, line, {"purchase_price": price,
                                  "purchase_price_currency": currency,
                                  "notes": notes})


def check_po_issue(po: dict, lines: list[dict], extra_lines: list[dict]):
    status = po.get("status")
    if status not in (10, 25):
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       "only a Pending or On Hold order can be issued")
    if not lines and not extra_lines:
        raise CliError(f"PO {po.get('reference')} has no lines")


def check_po_complete(po: dict, lines: list[dict]):
    status = po.get("status")
    if status != 20:
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       "only a Placed order can be completed")
    short = [f"line {ln.get('pk')} {ln.get('sku') or ln.get('part')}: "
             f"{ln.get('received', 0):g} of {ln.get('quantity', 0):g} received"
             for ln in lines
             if float(ln.get("received") or 0) < float(ln.get("quantity") or 0)]
    if short:
        raise CliError("PO has unreceived lines; receive them, or complete in "
                       "the web UI if the shortfall is intended:\n  "
                       + "\n  ".join(short))


def check_po_receive(po: dict, line: dict, part: dict, quantity: float,
                     serials: list[str] | None = None):
    """Receipt of one stock item against one order line, or of one
    serialised item per serial for a trackable part. `quantity` is in the
    line's own units (packs, where the supplier part has a pack
    quantity). The caller checks the serials for prior use."""
    status = po.get("status")
    if status != 20:
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       "stock is received only against a Placed order")
    if line.get("order") != po.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on PO {po.get('reference')}")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    ordered = float(line.get("quantity") or 0)
    received = float(line.get("received") or 0)
    if received + quantity > ordered + 1e-9:
        raise CliError(f"line {line.get('pk')} {line.get('sku')}: {received:g} of "
                       f"{ordered:g} received; {quantity:g} more would over-receive")
    check_part_for_stock(part, serialised=bool(serials))
    if part.get("trackable") and not serials:
        raise CliError(f"part {part.get('name')} is trackable; give --serials, "
                       "one per unit")
    if serials:
        check_quantity(quantity, serials)


def check_stock_split(item: dict, quantity: float):
    """Part of a bulk item's quantity moved into a new item, for stock
    held in more than one packaging unit."""
    # The server's in_stock flag is false for stock held in a status such
    # as Quarantined, which is often the stock being split into bags on
    # receipt, so presence is judged by where the item has gone instead.
    gone = [k for k in ("customer", "sales_order", "belongs_to", "consumed_by")
            if item.get(k)]
    if gone or item.get("is_building"):
        raise CliError(f"stock pk {item.get('pk')} is not in stock")
    if item.get("serial"):
        raise CliError(f"stock pk {item.get('pk')} is serialised; a serialised "
                       "item cannot be split")
    if item.get("location") is None:
        raise CliError(f"stock pk {item.get('pk')} has no location")
    held = float(item.get("quantity") or 0)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity >= held:
        raise CliError(f"stock pk {item.get('pk')} holds {held:g}; a split moves "
                       "less than the whole quantity")


def check_stock_move(item: dict, location: dict) -> bool:
    """True when the whole item should be transferred, False when it is
    already there. The item's status is not looked at."""
    gone = [k for k in ("customer", "sales_order", "belongs_to", "consumed_by")
            if item.get(k)]
    if gone or item.get("is_building"):
        raise CliError(f"stock pk {item.get('pk')} is not in stock")
    if float(item.get("quantity") or 0) <= 0:
        raise CliError(f"stock pk {item.get('pk')} holds nothing to move")
    return item.get("location") != location.get("pk")


def check_build_create(part: dict, quantity: float, target: str | None,
                       notes: str | None, today: dt.date | None = None) -> str:
    """A new build order. Returns the notes text, which may be empty."""
    today = today or dt.date.today()
    name = part.get("full_name") or part.get("name")
    check_part_for_stock(part, serialised=False)
    if not part.get("assembly"):
        raise CliError(f"part {name} is not an assembly; a build order needs one")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if part.get("trackable") and quantity != int(quantity):
        raise CliError(f"part {name} is trackable; quantity must be a whole number")
    if target and parse_date(target, "target date") < today:
        raise CliError(f"target date {target} is in the past")
    return (notes or "").strip()


PART_COPIED = ("category", "component", "purchaseable", "salable", "trackable",
               "testable", "assembly", "units")


def check_part_create(name: str, description: str, like: dict,
                      same_name: list[dict], testable: bool = False) -> dict:
    """Payload for a new part that takes its category and flags from an
    existing part of the same kind, so a product family is recorded
    consistently. `same_name` are existing parts with this name.
    `testable` turns that one flag on where the pattern lacks it, for a
    tested part in a category whose other parts are not."""
    n = " ".join((name or "").split())
    d = " ".join((description or "").split())
    if not n:
        raise CliError("part name is empty")
    if len(n) > 100:
        raise CliError("part name is longer than 100 characters")
    if not d:
        raise CliError("part description is empty")
    if len(d) > 250:
        raise CliError(f"description is {len(d)} characters; InvenTree allows 250")
    if same_name:
        raise CliError(f"part {n!r} already exists (pk {same_name[0].get('pk')})")
    if not like.get("active"):
        raise CliError(f"pattern part {like.get('name')} is inactive")
    if like.get("is_template") or like.get("virtual"):
        raise CliError(f"pattern part {like.get('name')} is a template or virtual part")
    if like.get("category") is None:
        raise CliError(f"pattern part {like.get('name')} has no category")
    payload = {"name": n, "description": d, **{k: like.get(k) for k in PART_COPIED}}
    if testable:
        payload["testable"] = True
    return payload


def check_bom_add(assembly: dict, sub: dict, quantity: float, note: str,
                  existing: list[dict]) -> dict:
    """Payload for one new BOM line. `existing` are the assembly's BOM
    lines. Quantity is per assembly in the component's own units. A
    locked assembly is a released design, so its BOM is not changed here."""
    name = assembly.get("name")
    if not assembly.get("active"):
        raise CliError(f"part {name} is inactive")
    if not assembly.get("assembly"):
        raise CliError(f"part {name} is not an assembly")
    if assembly.get("locked"):
        raise CliError(f"part {name} is locked; its BOM cannot be changed")
    if not sub.get("active"):
        raise CliError(f"part {sub.get('name')} is inactive")
    if not sub.get("component"):
        raise CliError(f"part {sub.get('name')} is not flagged as a component")
    if sub.get("pk") == assembly.get("pk"):
        raise CliError("an assembly cannot be on its own BOM")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    for e in existing:
        if e.get("sub_part") == sub.get("pk"):
            raise CliError(f"{sub.get('name')} is already on the BOM of {name} "
                           f"(line {e.get('pk')}, quantity {e.get('quantity')})")
    payload = {"part": assembly.get("pk"), "sub_part": sub.get("pk"),
               "quantity": quantity}
    n = " ".join((note or "").split())
    if n:
        payload["note"] = n
    return payload


def check_supplier_part_add(company: dict, part: dict, sku: str | None,
                            existing: list[dict], maker: bool = False) -> str:
    """Supplier part number for a new supplier-part record. `existing`
    are the company's supplier parts. Returns the SKU."""
    name = company.get("name")
    if not company.get("is_supplier"):
        raise CliError(f"{name} is not flagged as a supplier")
    if not company.get("active", True):
        raise CliError(f"{name} is inactive")
    if maker and not company.get("is_manufacturer"):
        raise CliError(f"{name} is not flagged as a manufacturer")
    if not part.get("active"):
        raise CliError(f"part {part.get('name')} is inactive")
    if not part.get("purchaseable"):
        raise CliError(f"part {part.get('name')} is not purchaseable")
    s = " ".join((sku or part.get("name") or "").split())
    if not s:
        raise CliError("supplier part number is empty")
    for e in existing:
        if e.get("part") == part.get("pk"):
            raise CliError(f"{name} already supplies {part.get('name')} "
                           f"(supplier part {e.get('pk')}, {e.get('SKU')!r})")
        if (e.get("SKU") or "").lower() == s.lower():
            raise CliError(f"{name} already has a supplier part {s!r} "
                           f"(pk {e.get('pk')}, part {e.get('part')})")
    return s


LOCATION_COPIED = ("parent", "structural", "external", "location_type")


def check_location_create(name: str, description: str | None, like: dict,
                          siblings: list[dict]) -> dict:
    """Payload for a new stock location beside an existing one: same
    parent, type and flags. `siblings` are the locations under that
    parent."""
    n = " ".join((name or "").split())
    if not n:
        raise CliError("location name is empty")
    if len(n) > 100:
        raise CliError("location name is longer than 100 characters")
    if "/" in n:
        raise CliError("location name must not contain '/'; it separates the path")
    for s in siblings:
        if (s.get("name") or "").lower() == n.lower():
            raise CliError(f"location {s.get('pathstring') or n} already exists "
                           f"(pk {s.get('pk')})")
    d = like.get("description") if description is None else description
    return {"name": n, "description": " ".join((d or "").split()),
            **{k: like.get(k) for k in LOCATION_COPIED}}


def check_supplier_part_assign(item: dict, supplier_part: dict) -> int | None:
    """Supplier part for an existing stock item that has none. Returns
    None when the item already links it (no-op)."""
    if supplier_part.get("part") != item.get("part"):
        raise CliError(f"supplier part {supplier_part.get('SKU')!r} is for part "
                       f"{supplier_part.get('part')}, not {item.get('part')}")
    current = item.get("supplier_part")
    if current == supplier_part.get("pk"):
        return None
    if current:
        raise CliError(f"stock pk {item.get('pk')} already links supplier part "
                       f"{current}; an existing link is not overwritten")
    if item.get("purchase_order"):
        raise CliError(f"stock pk {item.get('pk')} was received on a purchase "
                       "order; its supplier part comes from the order line")
    return supplier_part["pk"]


PACK_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:\s*([A-Za-zµ]+))?$")


def check_pack_quantity(pack: str) -> str:
    """Pack quantity of a supplier part: a positive number, optionally
    followed by a unit the server converts to the part's own (e.g. '1 m'
    for a part stocked in mm). The server rejects a unit it cannot
    convert."""
    s = " ".join((pack or "").split())
    m = PACK_RE.match(s)
    if not m or float(m[1]) <= 0:
        raise CliError(f"pack quantity {pack!r} is not a positive number with an "
                       "optional unit, e.g. '100' or '1 m'")
    return f"{m[1]} {m[2]}" if m[2] else m[1]


# -- part flags -----------------------------------------------------------

def check_set_testable(part: dict) -> bool:
    """True when the flag needs setting. Test templates can only be added
    to a testable part."""
    name = part.get("full_name") or part.get("name")
    if not part.get("active", True):
        raise CliError(f"part {name} is inactive")
    if part.get("is_template") or part.get("virtual"):
        raise CliError(f"part {name} is a template or virtual part")
    return not part.get("testable")


# -- sales orders ---------------------------------------------------------

SO_EDITABLE = {10, 15, 25}


def check_so_set(so: dict, description: str | None, target: str | None,
                 customer_reference: str | None,
                 today: dt.date | None = None) -> dict | None:
    """Payload for a sales order's header fields; None when nothing
    changes. A field is replaced, never cleared."""
    today = today or dt.date.today()
    status = so.get("status")
    if status not in SO_EDITABLE:
        raise CliError(f"SO {so.get('reference')} is {SO_STATUS.get(status, status)}; "
                       "it can only be edited while Pending, In Progress or On Hold")
    if description and len(description.strip()) > 250:
        raise CliError(f"description is {len(description.strip())} characters; "
                       "InvenTree allows 250")
    if target and parse_date(target, "target date") < today:
        raise CliError(f"target date {target} is in the past")
    asked = {"description": description, "target_date": target,
             "customer_reference": customer_reference}
    asked = {k: v for k, v in asked.items() if v is not None}
    if not asked:
        raise CliError("nothing to set")
    payload = {}
    for key, value in asked.items():
        value = value.strip()
        if not value:
            raise CliError(f"{key} is empty; a field is replaced, never cleared, "
                           "by this tool")
        if value != (so.get(key) or "").strip():
            payload[key] = value
    return payload or None


# -- build order life cycle ----------------------------------------------

def check_build_issue(build: dict):
    status = build.get("status")
    if status not in (10, 25):
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(status, status)}; only a Pending or "
                       "On Hold build can be issued")


def check_build_add_outputs(build: dict, part: dict, serials: list[str],
                            outputs: list[dict]) -> int:
    """Returns the number of outputs to create. `outputs` are the build's
    existing output stock items, complete or not."""
    if build.get("status") != 20:
        raise CliError(f"build {build.get('reference')} is "
                       f"{BUILD_STATUS.get(build.get('status'), build.get('status'))}; "
                       "outputs are created on an issued (Production) build")
    if not part.get("trackable"):
        raise CliError(f"part {part.get('name')} is not trackable; this verb creates "
                       "serialised outputs only")
    existing = {o.get("serial") for o in outputs}
    clash = [s for s in serials if s in existing]
    if clash:
        raise CliError(f"already an output of {build.get('reference')}: "
                       + ", ".join(clash))
    room = int(build.get("quantity") or 0) - len(outputs)
    if len(serials) > room:
        raise CliError(f"{len(serials)} serials given; {build.get('reference')} "
                       f"has room for {room} more output(s)")
    return len(serials)


def _passes(template: dict, results: list[dict]) -> bool:
    mine = [r for r in results if r.get("template") == template.get("pk")]
    if not mine:
        return False
    latest = max(mine, key=lambda r: (r.get("date") or "", r.get("pk") or 0))
    return bool(latest.get("result"))


def check_build_complete_outputs(build: dict, outputs: list[dict],
                                 templates: list[dict],
                                 results: dict[int, list[dict]]):
    """Each output is an incomplete output of the build, and its latest
    result for every enabled, required test template is a pass: an
    output is released only on test. The server enforces the same rule;
    a failed output stays in production until someone decides what
    becomes of it."""
    if build.get("status") != 20:
        raise CliError(f"build {build.get('reference')} is not in Production")
    if not outputs:
        raise CliError("no outputs given")
    required = [t for t in templates if t.get("enabled", True) and t.get("required")]
    if not required:
        raise CliError("the part has no required test templates; outputs are "
                       "completed on recorded test results")
    problems = []
    for o in outputs:
        check_build_output(build, o)
        mine = results.get(o.get("pk"), [])
        name = o.get("serial") or o.get("pk")
        failed = [t.get("test_name") for t in required if not _passes(t, mine)]
        if failed:
            problems.append(f"{name}: no pass for " + ", ".join(failed))
    if problems:
        raise CliError("outputs not tested: " + "; ".join(problems))


def check_build_finish(build: dict, lines: list[dict], incomplete: list[dict]):
    if build.get("status") != 20:
        raise CliError(f"build {build.get('reference')} is not in Production")
    if incomplete:
        raise CliError(f"{len(incomplete)} output(s) still in production: "
                       + ", ".join(str(o.get("serial") or o.get("pk")) for o in incomplete))
    if (build.get("completed") or 0) < (build.get("quantity") or 0):
        raise CliError(f"{build.get('completed')} of {build.get('quantity')} completed; "
                       "finishing short is a web-UI decision")
    short = [f"line {ln.get('pk')} {(ln.get('part_detail') or {}).get('name')} "
             f"{ln.get('allocated', 0) + ln.get('consumed', 0):g}/{ln.get('quantity'):g}"
             for ln in lines
             if not ln.get("consumable") and not ln.get("optional")
             and (ln.get("allocated") or 0) + (ln.get("consumed") or 0)
             < (ln.get("quantity") or 0)]
    if short:
        raise CliError("lines not fully allocated: " + "; ".join(short))


# -- part fields ----------------------------------------------------------

def check_part_ipn(part: dict, ipn: str, holders: list[dict]) -> str | None:
    """Set once, never overwritten; unique across parts."""
    ipn = (ipn or "").strip()
    if not ipn:
        raise CliError("IPN is empty")
    current = (part.get("IPN") or "").strip()
    if current == ipn:
        return None
    if current:
        raise CliError(f"part {part.get('name')} already has IPN {current!r}; "
                       "an IPN is not overwritten by this tool")
    others = [h for h in holders if h.get("pk") != part.get("pk")
              and (h.get("IPN") or "").strip().lower() == ipn.lower()]
    if others:
        raise CliError(f"IPN {ipn!r} is already used by part {others[0].get('pk')} "
                       f"{others[0].get('name')}")
    return ipn


def check_param_set(name: str, value: str, templates: list[dict],
                    existing: list[dict]) -> tuple[str, dict, dict | None]:
    """Returns (method, template, existing parameter or None) for setting
    one parameter on a part. The parameter template must already exist."""
    value = (value or "").strip()
    if not value:
        raise CliError("value is empty; a parameter is replaced, never cleared, "
                       "by this tool")
    tpl = [t for t in templates if t.get("name") == name]
    if len(tpl) != 1:
        raise CliError(f"parameter template {name!r} found {len(tpl)} times")
    mine = [p for p in existing if p.get("template") == tpl[0].get("pk")]
    if not mine:
        return "POST", tpl[0], None
    if (mine[0].get("data") or "").strip() == value:
        return "", tpl[0], mine[0]
    return "PATCH", tpl[0], mine[0]


def check_shipment_notes(so: dict, shipment: dict, notes: str) -> str | None:
    """Replacement text for a shipment's notes. Paperwork printed from
    the note is produced after the shipment is sent, so the note stays
    editable until the order is complete."""
    if shipment.get("order") != so.get("pk"):
        raise CliError(f"shipment {shipment.get('reference')} is not on "
                       f"{so.get('reference')}")
    if so.get("status") not in (10, 15, 20, 25):
        raise CliError(f"{so.get('reference')} is "
                       f"{SO_STATUS.get(so.get('status'), so.get('status'))}; "
                       "its shipment notes are fixed")
    text = check_notes(shipment.get("notes"), notes)
    return text


# -- reference resolution --------------------------------------------------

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


# -- sales orders: create, lines, allocation ------------------------------

def check_so_create(customer: dict, target: str | None,
                    today: dt.date | None = None):
    today = today or dt.date.today()
    if not customer.get("is_customer"):
        raise CliError(f"company {customer.get('name')} is not flagged as a customer")
    if not customer.get("active", True):
        raise CliError(f"company {customer.get('name')} is inactive")
    if target and parse_date(target, "target date") < today:
        raise CliError(f"target date {target} is in the past")


def check_so_add_line(so: dict, part: dict, quantity: float):
    status = so.get("status")
    if status not in SO_EDITABLE:
        raise CliError(f"SO {so.get('reference')} is {SO_STATUS.get(status, status)}; "
                       "lines are added while Pending, In Progress or On Hold")
    name = part.get("full_name") or part.get("name")
    if not part.get("active", True):
        raise CliError(f"part {name} is inactive")
    if not part.get("salable"):
        raise CliError(f"part {name} is not salable")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if part.get("trackable") and quantity != int(quantity):
        raise CliError(f"part {name} is trackable; quantity must be a whole number")


def check_so_issue(so: dict, lines: list[dict]):
    if so.get("status") not in (10, 25):
        raise CliError(f"SO {so.get('reference')} is "
                       f"{SO_STATUS.get(so.get('status'), so.get('status'))}; "
                       "only a Pending or On Hold order can be issued")
    if not lines:
        raise CliError(f"SO {so.get('reference')} has no lines")


def check_so_allocate(so: dict, line: dict, shipment: dict, items: list[dict],
                      accepted: int | None = None):
    """Serialised stock items onto one line, into one open shipment. Each
    item is the line's part, in stock, status OK and not allocated; the
    total never exceeds what the line still needs. `accepted` is the one
    other stock status the caller has put under a recorded concession
    (check_concession); items in it are allocated like OK stock."""
    if so.get("status") not in (10, 15, 25):
        raise CliError(f"SO {so.get('reference')} is not open for allocation")
    if line.get("order") != so.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {so.get('reference')}")
    if shipment.get("order") != so.get("pk"):
        raise CliError(f"shipment {shipment.get('reference')} is not on {so.get('reference')}")
    if shipment.get("shipment_date"):
        raise CliError(f"shipment {shipment.get('reference')} has already been sent")
    if shipment.get("checked_by"):
        raise CliError(f"shipment {shipment.get('reference')} has been checked, and "
                       "this allocation would change what was checked; withdraw the "
                       "check (so shipment-check --uncheck), allocate, then check it again")
    if not items:
        raise CliError("no stock items given")
    problems = []
    for it in items:
        name = it.get("serial") or it.get("pk")
        if it.get("part") != line.get("part"):
            problems.append(f"{name} is part {it.get('part')}, line is part {line.get('part')}")
        elif not it.get("in_stock", True):
            problems.append(f"{name} is not in stock")
        elif it.get("status") != STOCK_STATUS["ok"] and it.get("status") != accepted:
            problems.append(_not_releasable(name, it.get("status"), accepted))
        elif (it.get("allocated") or 0) > 0:
            problems.append(f"{name} is already allocated")
    if problems:
        raise CliError("cannot allocate: " + "; ".join(problems))
    remaining = (line.get("quantity") or 0) - (line.get("allocated") or 0) - (line.get("shipped") or 0)
    if len(items) > remaining:
        raise CliError(f"{len(items)} item(s) given; line {line.get('pk')} needs {remaining:g} more")


def check_part_description(part: dict, text: str) -> str | None:
    """Returns the new text, or None when unchanged."""
    text = (text or "").strip()
    if not text:
        raise CliError("description is empty; it is replaced, never cleared, by this tool")
    if len(text) > 250:
        raise CliError(f"description is {len(text)} characters; InvenTree allows 250")
    if text == (part.get("description") or "").strip():
        return None
    return text


def check_project_create(code: str, description: str, existing: list[dict]) -> dict:
    """Payload for a new project code."""
    c = (code or "").strip()
    if not c:
        raise CliError("project code is empty")
    if len(c) > 50:
        raise CliError(f"project code is {len(c)} characters; InvenTree allows 50")
    for p in existing:
        if (p.get("code") or "").lower() == c.lower():
            raise CliError(f"project code {p.get('code')} already exists (pk {p.get('pk')})")
    d = " ".join((description or "").split())
    if not d:
        raise CliError("description is empty")
    if len(d) > 200:
        raise CliError(f"description is {len(d)} characters; InvenTree allows 200")
    return {"code": c, "description": d}


# -- shipments: tracking, check, send; order completion; concession ---------

TRACKING_MAX = 100  # server field length
TRACKING_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
CONCESSION_STATUSES = ("attention", "damaged")
SHIPMENT_RECORDABLE = {15, 20, 25, 30}  # issued orders, until they close


def _so_text(so: dict) -> str:
    return SO_STATUS.get(so.get("status"), so.get("status"))


def _status_text(code) -> str:
    return STOCK_STATUS_TEXT.get(code, code)


def _not_releasable(name, status, accepted: int | None) -> str:
    if accepted is None:
        return f"{name} is {_status_text(status)}, not OK"
    return (f"{name} is {_status_text(status)}; only OK or "
            f"{_status_text(accepted)} stock is accepted here")


def shipment_state(shipment: dict) -> str:
    """pending -> checked -> shipped -> delivered, from the fields the
    server holds. A delivery date with no shipment date is not a state
    the server should produce; it is reported, not guessed at."""
    sent = bool(shipment.get("shipment_date"))
    delivered = bool(shipment.get("delivery_date"))
    if delivered and not sent:
        return "inconsistent"
    if delivered:
        return "delivered"
    if sent:
        return "shipped"
    if shipment.get("checked_by"):
        return "checked"
    return "pending"


def _on_order(so: dict, shipment: dict):
    if shipment.get("order") != so.get("pk"):
        raise CliError(f"shipment {shipment.get('reference')} is not on {so.get('reference')}")
    if shipment_state(shipment) == "inconsistent":
        raise CliError(f"shipment {shipment.get('reference')} has a delivery date but no "
                       "shipment date; correct it in the web UI first")


def _date_on_or_after(d: dt.date, floor, what: str, floor_what: str):
    if floor and d < dt.date.fromisoformat(str(floor)[:10]):
        raise CliError(f"{what} {d.isoformat()} is before the {floor_what} {str(floor)[:10]}")


def check_tracking(text: str | None) -> str:
    t = (text or "").strip()
    if not t:
        raise CliError("tracking number is empty; it is replaced, never cleared, by this tool")
    if len(t) > TRACKING_MAX:
        raise CliError(f"tracking number is {len(t)} characters; InvenTree allows {TRACKING_MAX}")
    if not TRACKING_RE.match(t):
        raise CliError(f"tracking number {t!r} may hold letters, digits, '.', '_', '/' "
                       "and '-' only, with no spaces")
    return t


def check_concession(status: str | None, ref: str | None) -> int | None:
    """The stock status code a caller may treat as releasable, or None
    when no concession is claimed. Only Attention or Damaged stock can be
    released this way, and only with a reference to the record that
    says why. What counts as a valid reference is for the site policy."""
    if status is None and ref is None:
        return None
    if status is None or not (ref or "").strip():
        raise CliError("--accept-status and --concession go together: the status "
                       "accepted and the reference of the record that says why")
    key = status.strip().lower()
    if key not in CONCESSION_STATUSES:
        raise CliError(f"status {status!r} cannot be accepted under concession; "
                       f"only {' or '.join(CONCESSION_STATUSES)} stock can be")
    return STOCK_STATUS[key]


def check_shipment_set(so: dict, shipment: dict, tracking: str | None,
                       delivery_date: str | None,
                       today: dt.date | None = None) -> dict | None:
    """Payload recording a tracking number or a delivery date; None when
    nothing changes. The tracking number may be replaced until the
    shipment is sent, and added after; a number recorded on a sent
    shipment, and any recorded delivery date, are corrected in the web UI.
    The shipment date is never set here: only the send verb sets it."""
    today = today or dt.date.today()
    _on_order(so, shipment)
    if so.get("status") not in SHIPMENT_RECORDABLE:
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; shipment details are "
                       "recorded on an issued order, until it closes")
    if tracking is None and delivery_date is None:
        raise CliError("nothing to set")
    ref = shipment.get("reference")
    sent = shipment.get("shipment_date")
    payload = {}
    if tracking is not None:
        t = check_tracking(tracking)
        current = (shipment.get("tracking_number") or "").strip()
        if t != current:
            if current and sent:
                raise CliError(f"shipment {ref} was sent with tracking number {current!r}; "
                               "correct a recorded tracking number in the web UI")
            payload["tracking_number"] = t
    if delivery_date is not None:
        d = parse_date(delivery_date, "delivery date")
        not_future(d, "delivery date", today)
        if not sent:
            raise CliError(f"shipment {ref} has not been sent; a delivery date is "
                           "recorded after despatch")
        _date_on_or_after(d, sent, "delivery date", "shipment date")
        current = shipment.get("delivery_date")
        if current and str(current)[:10] != d.isoformat():
            raise CliError(f"shipment {ref} records delivery on {str(current)[:10]}; "
                           "correct a recorded delivery date in the web UI")
        if not current:
            payload["delivery_date"] = d.isoformat()
    return payload or None


def check_shipment_check(so: dict, shipment: dict, user: dict,
                         uncheck: bool = False) -> dict | None:
    """Payload marking a shipment checked by the user, or withdrawing the
    check; None when it already is as asked. Only an unsent shipment of an
    In Progress order with stock allocated is checked."""
    _on_order(so, shipment)
    ref = shipment.get("reference")
    if so.get("status") != 15:
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; only the shipment of "
                       "an In Progress order is checked")
    if shipment.get("shipment_date"):
        raise CliError(f"shipment {ref} has already been sent")
    checked = shipment.get("checked_by")
    if uncheck:
        return {"checked_by": None} if checked else None
    if not (shipment.get("allocated_items") or 0):
        raise CliError(f"shipment {ref} has no stock allocated; there is nothing to check")
    if checked:
        if checked == user.get("pk"):
            return None
        who = (shipment.get("checked_by_detail") or {}).get("username") or checked
        raise CliError(f"shipment {ref} was checked by {who}; withdraw that check "
                       "first (--uncheck) to check it as yourself")
    return {"checked_by": user.get("pk")}


def summarise_allocations(allocations: list[dict]) -> str:
    """'31 OK, 4 Damaged' from the stock items on a shipment."""
    counts: dict[str, int] = {}
    for a in allocations:
        text = str(_status_text((a.get("item_detail") or {}).get("status")))
        label = "OK" if text == "ok" else text.capitalize()
        counts[label] = counts.get(label, 0) + 1
    return ", ".join(f"{counts[k]} {k}" for k in sorted(counts, key=lambda k: (k != "OK", k)))


def check_shipment_ship(so: dict, shipment: dict, allocations: list[dict],
                        date: str, tracking: str | None, no_tracking: bool,
                        delivery_date: str | None, accepted: int | None = None,
                        today: dt.date | None = None) -> dict:
    """Payload sending a shipment. Sending moves the allocated stock to
    the customer, and this tool cannot undo it, so everything is checked
    first: the order is In Progress, the shipment is checked and not
    already sent, the allocation records read match what the server
    counts, every item is in stock, finished and OK (or in the status
    accepted under a recorded concession), the date is a real past
    despatch date, and a tracking number is on record unless the caller
    says there is none."""
    today = today or dt.date.today()
    _on_order(so, shipment)
    ref = shipment.get("reference")
    if so.get("status") != 15:
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; only the shipment of "
                       "an In Progress order is sent")
    if shipment.get("shipment_date"):
        raise CliError(f"shipment {ref} has already been sent")
    if not shipment.get("checked_by"):
        raise CliError(f"shipment {ref} has not been checked; run so shipment-check first")
    expected = shipment.get("allocated_items") or 0
    if expected == 0 or not allocations:
        raise CliError(f"shipment {ref} has no stock allocated")
    if len(allocations) != expected:
        raise CliError(f"shipment {ref}: the server counts {expected} allocated item(s) "
                       f"but {len(allocations)} allocation record(s) were read")
    if tracking is not None and no_tracking:
        raise CliError("--tracking and --no-tracking contradict each other")
    payload = {}
    current = (shipment.get("tracking_number") or "").strip()
    if tracking is not None:
        t = check_tracking(tracking)
        if t != current:
            payload["tracking_number"] = t
        current = t
    if not current and not no_tracking:
        raise CliError(f"shipment {ref} has no tracking number; give --tracking, "
                       "or --no-tracking if there is none")
    d = parse_date(date, "shipment date")
    not_future(d, "shipment date", today)
    _date_on_or_after(d, so.get("issue_date"), "shipment date", "date the order was issued")
    payload = {"shipment_date": d.isoformat(), **payload}
    if delivery_date is not None:
        dd = parse_date(delivery_date, "delivery date")
        not_future(dd, "delivery date", today)
        _date_on_or_after(dd, d.isoformat(), "delivery date", "shipment date")
        payload["delivery_date"] = dd.isoformat()
    problems = []
    for a in allocations:
        it = a.get("item_detail") or {}
        name = a.get("serial") or it.get("serial") or it.get("pk") or a.get("item")
        if not it:
            problems.append(f"{name} has no stock item detail")
        elif it.get("is_building"):
            problems.append(f"{name} is still in production")
        elif not it.get("in_stock", True):
            problems.append(f"{name} is not in stock")
        elif it.get("status") != STOCK_STATUS["ok"] and it.get("status") != accepted:
            problems.append(_not_releasable(name, it.get("status"), accepted))
    if problems:
        raise CliError("cannot send: " + "; ".join(problems))
    return payload


def check_so_complete(so: dict, lines: list[dict], shipments: list[dict]) -> dict:
    """Payload completing an order whose shipments have all been sent and
    whose lines have all shipped in full. Completing short is done in the
    web UI, not here."""
    if so.get("status") not in (15, 20):
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; only an In Progress or "
                       "Shipped order is completed")
    if not shipments:
        raise CliError(f"{so.get('reference')} has no shipments")
    unsent = [str(s.get("reference")) for s in shipments if not s.get("shipment_date")]
    if unsent:
        raise CliError(f"shipment(s) {', '.join(unsent)} not sent; send them, or remove "
                       "an unused shipment in the web UI")
    short = [f"line {ln.get('pk')} {(ln.get('part_detail') or {}).get('name') or ln.get('part')} "
             f"{ln.get('shipped') or 0:g}/{ln.get('quantity') or 0:g}"
             for ln in lines
             if not (ln.get("part_detail") or {}).get("virtual")
             and (ln.get("shipped") or 0) < (ln.get("quantity") or 0)]
    if short:
        raise CliError("lines not shipped in full: " + "; ".join(short))
    if not lines:
        raise CliError(f"{so.get('reference')} has no lines")
    return {"accept_incomplete": False}
