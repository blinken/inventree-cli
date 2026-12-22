"""Purchase orders."""

import datetime as dt

from .. import CliError
from .common import check_not_past, PO_OPEN, PO_STATUS, check_quantity, parse_date
from .company import check_company_is_supplier
from .stock import check_part_for_stock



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
                 address: dict | None = None,
                 target: str | None = None) -> dict | None:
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
                        and responsible is None and address is None
                        and target is None)
    return _po_changes(po, po, {"description": description,
                                "supplier_reference": supplier_reference,
                                "order_currency": currency,
                                "responsible": responsible,
                                "address": (address or {}).get("pk"),
                                "target_date": check_not_past(target, "target date")},
                       also_complete=only_description)


def check_po_set_line(po: dict, line: dict, price: float | None,
                      currency: str | None, notes: str | None,
                      quantity: float | None = None,
                      target: str | None = None) -> dict | None:
    """Payload for one line; None when nothing changes."""
    if line.get("order") != po.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on PO {po.get('reference')}")
    if quantity is not None:
        received = float(line.get("received") or 0)
        if quantity <= 0:
            raise CliError("quantity must be positive")
        if quantity < received:
            raise CliError(f"line {line.get('pk')} has {received:g} received; its "
                           f"quantity cannot be {quantity:g}")
    return _po_changes(po, line, {"purchase_price": price,
                                  "purchase_price_currency": currency,
                                  "notes": notes, "quantity": quantity,
                                  "target_date": check_not_past(target, "target date")})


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
