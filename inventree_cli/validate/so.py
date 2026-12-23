"""Sales orders, shipments and concessions."""

import datetime as dt
import re

from .. import CliError
from .common import (check_field_changes, check_not_past, check_price,
                     check_status)
from .common import SO_STATUS, STOCK_STATUS, _so_text, _status_text, check_notes, not_future, parse_date
from .common import exact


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


def check_shipment_notes(so: dict, shipment: dict, current: str | None,
                         notes: str) -> str | None:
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
    return check_notes(current, notes)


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


def _check_allocation_open(so: dict, line: dict, shipment: dict):
    """The order, line and shipment can take an allocation."""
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


def _committed(line: dict) -> float:
    """What is allocated or shipped. The server's `allocated` includes
    the allocations already despatched, so the two are not added."""
    return max(float(line.get("allocated") or 0), float(line.get("shipped") or 0))


def _still_needed(line: dict) -> float:
    return exact((line.get("quantity") or 0) - _committed(line))


def check_so_allocate_quantity(so: dict, line: dict, shipment: dict, item: dict,
                               quantity: float, accepted: int | None = None):
    """A quantity of one unserialised stock item onto a line."""
    _check_allocation_open(so, line, shipment)
    name = item.get("pk")
    if item.get("serial"):
        raise CliError(f"stock pk {name} is serialised; use --serials")
    if item.get("part") != line.get("part"):
        raise CliError(f"stock pk {name} is part {item.get('part')}, line is part "
                       f"{line.get('part')}")
    if not item.get("in_stock", True):
        raise CliError(f"stock pk {name} is not in stock")
    if item.get("status") != STOCK_STATUS["ok"] and item.get("status") != accepted:
        raise CliError("cannot allocate: "
                       + _not_releasable(f"stock pk {name}", item.get("status"), accepted))
    free = float(item.get("quantity") or 0) - float(item.get("allocated") or 0)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity > free:
        raise CliError(f"stock pk {name} has {free:g} free; cannot allocate {quantity:g}")
    if quantity > _still_needed(line):
        raise CliError(f"line {line.get('pk')} needs {_still_needed(line):g} more; "
                       f"cannot allocate {quantity:g}")


def check_so_allocate(so: dict, line: dict, shipment: dict, items: list[dict],
                      accepted: int | None = None):
    """Serialised stock items onto one line, into one open shipment. Each
    item is the line's part, in stock, status OK and not allocated; the
    total never exceeds what the line still needs. `accepted` is the one
    other stock status the caller has put under a recorded concession
    (check_concession); items in it are allocated like OK stock."""
    _check_allocation_open(so, line, shipment)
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
    remaining = _still_needed(line)
    if len(items) > remaining:
        raise CliError(f"{len(items)} item(s) given; line {line.get('pk')} needs {remaining:g} more")

TRACKING_MAX = 100  # server field length

TRACKING_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")

CONCESSION_STATUSES = ("attention", "damaged")

SHIPMENT_RECORDABLE = {15, 20, 25, 30}  # issued orders, until they close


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
                       today: dt.date | None = None, invoice: str | None = None,
                       link: str | None = None,
                       address: dict | None = None) -> dict | None:
    """Payload recording a shipment's details; None when
    nothing changes. The tracking number may be replaced until the
    shipment is sent, and added after; a number recorded on a sent
    shipment, and any recorded delivery date, are corrected in the web UI.
    The shipment date is never set here: only the send verb sets it."""
    today = today or dt.date.today()
    _on_order(so, shipment)
    if so.get("status") not in SHIPMENT_RECORDABLE:
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; shipment details are "
                       "recorded on an issued order, until it closes")
    if all(v is None for v in (tracking, delivery_date, invoice, link, address)):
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
    for field, value in (("invoice_number", invoice), ("link", link)):
        if value is None:
            continue
        value = value.strip()
        if not value:
            raise CliError(f"{field} is empty; a field is replaced, never cleared, "
                           "by this tool")
        if value != (shipment.get(field) or ""):
            payload[field] = value
    if address is not None:
        if address.get("company") != so.get("customer"):
            raise CliError(f"address {address.get('pk')} is not an address of this "
                           "order's customer")
        if address.get("pk") != shipment.get("shipment_address"):
            if sent:
                raise CliError(f"shipment {ref} has been sent; its address is fixed")
            payload["shipment_address"] = address.get("pk")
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
    """'7 OK, 2 Damaged' from the stock items on a shipment."""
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


def check_shipment_add(so: dict, reference: str | None, tracking: str | None,
                       existing: list[dict]) -> dict:
    """Payload for a further shipment on an open order. The default
    reference is the next number."""
    if so.get("status") not in SO_EDITABLE:
        raise CliError(f"SO {so.get('reference')} is {_so_text(so)}; a shipment is "
                       "added while Pending, In Progress or On Hold")
    used = [str(s.get("reference")) for s in existing]
    if reference is None:
        reference = str(max((int(r) for r in used if r.isdigit()), default=0) + 1)
    reference = reference.strip()
    if not reference:
        raise CliError("shipment reference is empty")
    if reference in used:
        raise CliError(f"{so.get('reference')} already has shipment {reference!r}")
    payload = {"order": so.get("pk"), "reference": reference}
    if tracking is not None:
        payload["tracking_number"] = check_tracking(tracking)
    return payload


def check_so_line_set(so: dict, line: dict, quantity: float | None,
                      price: float | None, currency: str | None, notes: str | None,
                      target: str | None) -> dict | None:
    """Payload for a part or extra line of a sales order."""
    check_status(so, SO_EDITABLE, SO_STATUS, "SO", "editing a line")
    if line.get("order") != so.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {so.get('reference')}")
    if quantity is not None:
        committed = _committed(line)
        if quantity <= 0:
            raise CliError("quantity must be positive")
        if quantity < committed:
            raise CliError(f"line {line.get('pk')} has {committed:g} allocated or "
                           f"shipped; its quantity cannot be {quantity:g}")
    check_price(price)
    price_field = "sale_price" if "sale_price" in line else "price"
    return check_field_changes(line, {
        "quantity": quantity, price_field: price,
        f"{price_field}_currency": currency, "notes": notes,
        "target_date": check_not_past(target, "target date")})
