"""Purchase orders."""

import datetime as dt
from collections.abc import Collection

from .. import CliError
from ..output import quantity as _quantity
from .common import (PO_OPEN, PO_STATUS, Clearable, already_done, check_correctable,
                     check_field_changes, check_given, check_line_quantity, check_new_price,
                     check_order_description, check_price, check_quantity, check_short, exact,
                     full_name, inactive, iso_date, issue_first, new_target, no_lines,
                     not_trackable, parse_date, pick_owner, price_currency, short_line)
from .company import check_company_active, check_company_role

PO_PENDING, PO_PLACED, PO_ON_HOLD, PO_COMPLETE = 10, 20, 25, 30

# The states the server's hold action starts from (1.7.7 source, 2026-12-25).
PO_HOLDABLE = {PO_PENDING, PO_PLACED}

# What check_correctable is told of a purchase order.
PO_CORRECTABLE = {"names": PO_STATUS, "what": "PO", "open_statuses": PO_OPEN,
                  "setting": "PURCHASEORDER_EDIT_COMPLETED_ORDERS"}


def check_po_create(supplier: dict, target: str | None,
                    today: dt.date | None = None, *, currency: str | None = None,
                    reference: str | None = None, responsible: str | None = None,
                    description: str | None = None):
    """The target date as a date, or None where none was given. One that
    is past is taken (past_note), so `today` is not looked at. Of the flags
    named after it, a reference, currency or owner that is given is not
    empty."""
    check_company_role(supplier, "supplier")
    check_company_active(supplier, "supplier")
    check_given("--reference", reference)
    check_given("--currency", currency)
    check_given("--responsible", responsible)
    check_order_description(description)
    return None if target is None else parse_date(target, "target date")


def _check_state(po: dict, quantities: bool = False):
    """The state of the order alone. Whether the server leaves a Complete
    one unlocked is a setting, which the command reads once it knows that
    something changes (common.check_correctable)."""
    check_correctable(po, **PO_CORRECTABLE, unlocked=True, quantities=quantities)


def check_po_add_line(po: dict, supplier_part: dict | None, quantity: float,
                      price: float | None = None, currency: str | None = None):
    _check_state(po, quantities=True)
    check_line_quantity(quantity)
    if supplier_part is not None:
        sku, supplier = supplier_part.get("SKU"), supplier_part.get("supplier")
        if supplier != po.get("supplier"):
            raise CliError(f"supplier part {sku!r} belongs to company {supplier}, PO "
                           f"supplier is {po.get('supplier')}")
        if not supplier_part.get("active", True):
            raise CliError(inactive(
                f"supplier part {sku!r}", f"company supplier-part-set pk:{supplier} "
                f"--supplier-part pk:{supplier_part.get('pk')} --active"))
    check_new_price(price, currency)


def check_po_add_extra(po: dict, reference: str, quantity: float, price: float | None = None,
                       currency: str | None = None):
    """A line for something that is not stock: carriage, tooling, a fee,
    or a discount, whose price is below zero."""
    _check_state(po)
    check_line_quantity(quantity)
    check_new_price(price, currency, credit=True)
    check_given("--reference", reference)


def po_price_currency(given: str | None, configured: str | None, po: dict,
                      supplier: dict | None) -> str | None:
    """The currency of a price on a line of the order (price_currency)."""
    return price_currency(given, configured, po, supplier)


def unpriced_note(lines: list[dict], extra_lines: list[dict]) -> str:
    """For the target of an issue: how many lines go to the supplier with
    no price, or ""."""
    count = (sum(ln.get("purchase_price") is None for ln in lines)
             + sum(ln.get("price") is None for ln in extra_lines))
    return f"; {count} line(s) have no price" if count else ""


def _po_changes(po: dict, current: dict, changes: dict,
                clear: Collection[Clearable] = ()) -> dict | None:
    """Fields that differ from `current`, and those of `clear`. None means
    the caller did not ask to change it."""
    _check_state(po)
    for key, value in changes.items():
        if value is not None and not isinstance(value, str) and value < 0:
            raise CliError(f"{key} must not be negative")
    payload = check_field_changes(current, changes, clear)
    if "quantity" in (payload or {}):
        _check_state(po, quantities=True)
    return payload


def pick_group_owner(owners: list[dict], name: str) -> dict:
    """The owner record of a group, by exact name (case-insensitive). For a
    site policy that takes no user: the commands here do (pick_owner)."""
    return pick_owner(owners, f"group:{name}")


def check_po_set(po: dict, description: str | None, supplier_reference: str | None,
                 currency: str | None, responsible: int | None = None,
                 address: dict | None = None, target: str | None = None,
                 clear: Collection[Clearable] = ()) -> dict | None:
    """Payload for an order's header fields; None when nothing changes.
    `responsible` is an owner pk; `address` is a company address record,
    which must belong to the order's supplier. `clear` is as for
    check_field_changes."""
    if address is not None and address.get("company") != po.get("supplier"):
        raise CliError(f"address {address.get('pk')} is not an address of this "
                       "order's supplier")
    check_order_description(description)
    return _po_changes(po, po, {"description": description,
                                "supplier_reference": supplier_reference,
                                "order_currency": currency,
                                "responsible": responsible,
                                "address": (address or {}).get("pk"),
                                "target_date": new_target(po, target)}, clear)


def check_po_unlocked(po: dict, unlocked):
    """The server refuses every change to a Complete order while its
    setting PURCHASEORDER_EDIT_COMPLETED_ORDERS is off, which is how it
    comes (1.7.7 source, 2026-12-25). `unlocked` is the value of the
    setting; one that cannot be read refuses nothing. For site policies:
    the commands here hold to check_correctable, which refuses then."""
    if po.get("status") == PO_COMPLETE and str(unlocked).lower() == "false":
        raise CliError(f"PO {po.get('reference')} is Complete, and this server locks a "
                       "completed order (its setting PURCHASEORDER_EDIT_COMPLETED_ORDERS "
                       "is off), so nothing on it can be changed")


def check_po_line_part(po: dict, line: dict):
    """The server lets a supplier part be deleted from under an order
    line, which is then left without one. Such a line cannot be received,
    and the server refuses an edit that does not name its part."""
    if line.get("part") is None:
        raise CliError(f"line {line.get('pk')} of {po.get('reference')} has no supplier "
                       "part: it was deleted after the line was made. Give the line one "
                       "in the web UI")


def check_po_set_line(po: dict, line: dict, price: float | None,
                      currency: str | None, notes: str | None,
                      quantity: float | None = None, target: str | None = None,
                      clear: Collection[Clearable] = ()) -> dict | None:
    """Payload for one line; None when nothing changes."""
    if line.get("order") != po.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on PO {po.get('reference')}")
    if quantity is not None:
        received = float(line.get("received") or 0)
        check_line_quantity(quantity)
        if quantity < received:
            raise CliError(f"line {line.get('pk')} has {_quantity(received)} received; "
                           f"its quantity cannot be {_quantity(quantity)}")
    return _po_changes(po, line, {"purchase_price": price,
                                  "purchase_price_currency": currency,
                                  "notes": notes, "quantity": quantity,
                                  "target_date": iso_date(target, "target date")}, clear)


def check_po_set_extra(po: dict, line: dict, reference: str | None = None,
                       quantity: float | None = None, price: float | None = None,
                       currency: str | None = None, notes: str | None = None,
                       clear: Collection[Clearable] = ()) -> dict | None:
    """Payload for one extra line; None when nothing changes."""
    if line.get("order") != po.get("pk"):
        raise CliError(f"extra line {line.get('pk')} is not on PO {po.get('reference')}")
    _check_state(po)
    check_price(price, credit=True)
    if quantity is not None:
        check_line_quantity(quantity)
    return check_field_changes(line, {
        "reference": reference, "quantity": quantity, "price": price,
        "price_currency": currency, "notes": notes}, clear)


def check_po_issue(po: dict, lines: list[dict], extra_lines: list[dict]):
    status = po.get("status")
    if status == PO_PLACED:
        raise CliError(already_done("PO", po, PO_STATUS, "issued", "issue_date"))
    if status not in (PO_PENDING, PO_ON_HOLD):
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       "only a Pending or On Hold order can be issued")
    if not lines and not extra_lines:
        raise CliError(no_lines(f"PO {po.get('reference')}", "po"))


def check_po_complete(po: dict, lines: list[dict], accept_short: bool = False) -> list[str]:
    """Returns the lines that are short, which are there only under
    `accept_short` (check_short)."""
    status = po.get("status")
    if status == PO_COMPLETE:
        raise CliError(already_done("PO", po, PO_STATUS, "completed", "complete_date"))
    if status != PO_PLACED:
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       f"only a Placed order can be completed{issue_first(po, 'po')}")
    short = [short_line(ln, ln.get("received"), "received", ln.get("sku")) for ln in lines
             if exact(ln.get("received")) < exact(ln.get("quantity"))]
    return check_short(po.get("reference"), short, accept_short,
                       done=any(exact(ln.get("received")) > 0 for ln in lines),
                       word="received", rest="come",
                       cure="Receive what is missing (`po receive`)")


def check_po_receive(po: dict, line: dict, part: dict, quantity: float,
                     serials: list[str] | None = None, pack: float = 1, *,
                     allow_over: bool = False, stock_flags: Collection[str] = ()):
    """Receipt of one stock item against one order line, or of one
    serialised item per serial for a trackable part. `quantity` is in the
    line's own units (packs, where the supplier part has a pack quantity),
    and `pack` is how many pieces one of them holds. The server counts
    serials against the pieces (1.7.7 source, 2026-12-26). `stock_flags`
    are the flags given that describe a stock item, which the receipt of a
    virtual part does not make. The caller checks the serials for prior
    use. A part that is inactive is received: the goods are there."""
    status = po.get("status")
    if status != PO_PLACED:
        raise CliError(f"PO {po.get('reference')} is {PO_STATUS.get(status, status)}; "
                       "stock is received only against a Placed order"
                       + issue_first(po, "po"))
    if line.get("order") != po.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on PO {po.get('reference')}")
    check_line_quantity(quantity)
    ordered = float(line.get("quantity") or 0)
    received = float(line.get("received") or 0)
    if exact(received + quantity) > exact(ordered) and not allow_over:
        raise CliError(f"line {line.get('pk')} {line.get('sku')}: {_quantity(received)} of "
                       f"{_quantity(ordered)} received; {_quantity(quantity)} more would "
                       "over-receive; if the supplier delivered more than was ordered, give "
                       "--allow-over")
    name = full_name(part)
    if part.get("is_template"):
        raise CliError(f"part {name} is a template; add a line for the variant that was "
                       "delivered (`po add-line`) and receive that")
    if part.get("virtual"):
        if stock_flags:
            raise CliError(f"part {name} is virtual, so its receipt makes no stock item; "
                           f"leave out {' and '.join(stock_flags)}")
        return
    pieces = exact(quantity * pack)
    if not serials:
        if part.get("trackable") and pieces != int(pieces):
            raise CliError(f"part {name} is trackable and is received in whole pieces; "
                           f"{_quantity(quantity)} pack(s) of {_quantity(pack)} is "
                           f"{_quantity(pieces)}")
        return
    if not part.get("trackable"):
        raise CliError(not_trackable(part))
    if pack == 1:
        check_quantity(quantity, serials)
    elif pieces != len(serials):
        raise CliError(f"{_quantity(quantity)} pack(s) of {_quantity(pack)} is "
                       f"{_quantity(pieces)} pieces; {len(serials)} serials given")


def receipt_text(line: dict, part: dict, quantity: float, pack: float = 1) -> str:
    """For the target of a receipt: how much of the line it is, and what
    the line has received before, which is the one sign of a receipt that
    is being sent a second time."""
    ordered, before = exact(line.get("quantity")), exact(line.get("received"))
    then = exact(before + quantity)
    return (f"{_quantity(quantity)} of {_quantity(ordered)} "
            f"({_quantity(quantity * pack)} pieces of {part.get('name')})"
            + (f", {_quantity(before)} received before" if before else "")
            + (f", line then {_quantity(then)} of {_quantity(ordered)} received"
               if then > ordered else ""))


def receipt_completes(lines: list[dict], line: dict, quantity: float,
                      auto_complete=None) -> bool:
    """Whether receiving `quantity` against `line` has the server complete
    the order. It does so within the receipt once no line of the order is
    short, unless its setting PURCHASEORDER_AUTO_COMPLETE is off, and a
    Complete order is locked (1.7.7 source, 2026-12-25). `lines` are all
    the lines of the order, and `auto_complete` the value of the setting:
    where it cannot be read the server's default, on, is assumed."""
    if str(auto_complete).lower() == "false":
        return False

    def short(ln: dict) -> bool:
        more = quantity if ln.get("pk") == line.get("pk") else 0
        return exact(exact(ln.get("received")) + more) < exact(ln.get("quantity"))
    return not any(short(ln) for ln in lines)
