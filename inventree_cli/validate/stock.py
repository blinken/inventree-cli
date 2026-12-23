"""Stock items."""

import re

from .. import CliError
from .common import STOCK_STATUS, batch_text, exact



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
    free = exact(held - _allocated(item))
    if exact(quantity) > free:
        raise CliError(f"stock pk {item.get('pk')} has {max(free, 0):g} free "
                       f"({_allocated(item):g} allocated); cannot split off {quantity:g}")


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


def check_held(item: dict):
    """The item is still ours to work on: not sent, installed, consumed or
    in production. The server's in_stock flag is not used, as it is also
    false for stock held in a status such as Quarantined."""
    where = {"customer": "with a customer", "sales_order": "on a sales order",
             "belongs_to": "installed in another item",
             "consumed_by": "consumed by a build", "is_building": "in production"}
    for key, text in where.items():
        if item.get(key):
            raise CliError(f"stock pk {item.get('pk')} is {text}, not in stock")


def _check_bulk(item: dict, quantity: float):
    if item.get("serial"):
        # The server answers success and changes nothing (1.7.7 source,
        # 2026-12-22).
        raise CliError(f"stock pk {item.get('pk')} is serialised; its quantity "
                       "cannot be changed")
    if (item.get("part_detail") or {}).get("trackable") and quantity != int(quantity):
        raise CliError(f"stock pk {item.get('pk')} is a trackable part; quantity "
                       "must be a whole number")


def _allocated(item: dict) -> float:
    return float(item.get("allocated") or 0)


def check_stock_add(item: dict, quantity: float):
    check_held(item)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    _check_bulk(item, quantity)


def check_stock_remove(item: dict, quantity: float) -> float:
    """Returns the quantity the item is left with."""
    check_stock_add(item, quantity)
    held = float(item.get("quantity") or 0)
    free = exact(held - _allocated(item))
    if quantity > free:
        raise CliError(f"stock pk {item.get('pk')} has {free:g} free ({held:g} less "
                       f"{_allocated(item):g} allocated); cannot remove {quantity:g}")
    return exact(held - quantity)


def check_stock_count(item: dict, quantity: float) -> float:
    check_held(item)
    if quantity < 0:
        raise CliError("quantity must not be negative")
    if item.get("serial"):
        if quantity != 1:
            raise CliError(f"stock pk {item.get('pk')} is serialised; it counts as 1. "
                           "Use stock status for an item that is lost or destroyed")
        return quantity
    _check_bulk(item, quantity)
    if quantity < _allocated(item):
        raise CliError(f"stock pk {item.get('pk')} has {_allocated(item):g} "
                       f"allocated; a count of {quantity:g} is below that")
    return quantity


def check_serialise(item: dict, part: dict, serials: list[str]) -> float:
    """Returns the quantity left on the item once the serials are split off."""
    check_held(item)
    if item.get("serial"):
        raise CliError(f"stock pk {item.get('pk')} is already serialised")
    check_part_for_stock(part, serialised=True)
    held = float(item.get("quantity") or 0)
    free = held - _allocated(item)
    if len(serials) > free:
        raise CliError(f"stock pk {item.get('pk')} has {free:g} free; "
                       f"{len(serials)} serials given")
    return held - len(serials)


def would_delete(item: dict, resulting: float) -> bool:
    """Whether the server deletes the item when its quantity falls to
    `resulting` (1.7.7 source, 2026-12-22). A field the record does not
    carry is read the cautious way, and so are the other things that make
    the server keep an item, such as a return order line."""
    return (exact(resulting) <= 0 and bool(item.get("delete_on_deplete", True))
            and not item.get("sales_order") and not item.get("installed_items"))


def check_deletion(item: dict, resulting: float, allow_delete: bool) -> bool:
    """True when this change deletes the item and the caller has said so.
    Refused otherwise: a deletion cannot be undone from the write log."""
    if not would_delete(item, resulting):
        return False
    if not allow_delete:
        pk = item.get("pk")
        raise CliError(
            f"stock pk {pk} has delete_on_deplete set: taking it to zero makes the "
            "server delete it, and its notes, test results and attachments are removed "
            "with it. Its history can then no longer be read from the item. Either:\n"
            "  1. re-run with --allow-delete, to delete the item and lose those; or\n"
            f"  2. first run `stock set pk:{pk} --keep-when-empty --apply`, then "
            "re-run: the item stays at zero with its history.")
    return True


def check_install(parent: dict, child: dict, quantity: float, bom: list[dict]):
    """`bom` is the parent part's bill of materials."""
    check_held(parent)
    check_held(child)
    if child.get("pk") == parent.get("pk"):
        raise CliError("an item cannot be installed in itself")
    if child.get("status") != STOCK_STATUS["ok"]:
        raise CliError(f"stock pk {child.get('pk')} is {child.get('status_text')}; "
                       "only OK stock is installed")
    if not any(line.get("sub_part") == child.get("part") for line in bom):
        raise CliError(f"part {child.get('part')} is not on the BOM of part "
                       f"{parent.get('part')}")
    free = float(child.get("quantity") or 0) - _allocated(child)
    if quantity < 1 or quantity != int(quantity):
        raise CliError("quantity must be a whole number of 1 or more")
    if quantity > free:
        raise CliError(f"stock pk {child.get('pk')} has {free:g} free; cannot "
                       f"install {quantity:g}")


def check_uninstall(item: dict):
    if not item.get("belongs_to"):
        raise CliError(f"stock pk {item.get('pk')} is not installed in anything")


def check_convert(item: dict, part: dict, options: list[dict]):
    check_held(item)
    if part.get("pk") == item.get("part"):
        raise CliError(f"stock pk {item.get('pk')} is already part {part.get('name')}")
    if item.get("supplier_part"):
        raise CliError(f"stock pk {item.get('pk')} links a supplier part; the server "
                       "does not convert it")
    if not any(option.get("pk") == part.get("pk") for option in options):
        raise CliError(f"part {part.get('name')} is not a variant this item can be "
                       "converted to")


def check_stock_return(item: dict, quantity: float | None) -> float:
    """Stock coming back from a customer, a sales order or a build that
    consumed it. Returns the quantity to return."""
    pk = item.get("pk")
    if item.get("belongs_to"):
        raise CliError(f"stock pk {pk} is installed in another item; use stock "
                       "uninstall")
    if not (item.get("customer") or item.get("consumed_by") or item.get("sales_order")):
        raise CliError(f"stock pk {pk} is not with a customer or consumed by a build")
    held = float(item.get("quantity") or 0)
    if quantity is None:
        return held
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity > held:
        raise CliError(f"stock pk {pk} holds {held:g}; cannot return {quantity:g}")
    if item.get("serial") and quantity != held:
        raise CliError(f"stock pk {pk} is serialised; it is returned whole")
    return quantity
