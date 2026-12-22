"""Stock items."""

import re

from .. import CliError
from .common import batch_text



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
