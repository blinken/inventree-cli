"""Sales orders, their lines, allocations and shipments."""

import datetime as dt
from collections.abc import Collection

from .. import CliError
from ..output import quantity as qty
from .common import (SO_STATUS, Clearable, _so_text, _status_text, allocated_name, already_done,
                     check_correctable, check_field_changes, check_line_quantity,
                     check_new_price, check_notes, check_order_description, check_price,
                     check_short, check_whole, emptied, exact, expired, flag_first, free,
                     full_name, inactive_part, iso_date, issue_first, new_target, no_lines,
                     not_future, not_ok, parse_date, short_items, short_line, uses_expired)
from .company import check_company_active, check_company_role

SO_PENDING, SO_IN_PROGRESS, SO_SHIPPED, SO_ON_HOLD, SO_COMPLETE = 10, 15, 20, 25, 30

SO_OPEN = {SO_PENDING, SO_IN_PROGRESS, SO_ON_HOLD}
SO_EDITABLE = SO_OPEN
SO_HOLDABLE = {SO_PENDING, SO_IN_PROGRESS}

# What check_correctable is told of a sales order. The server locks a
# Complete one and never a Shipped one (1.7.7 source, 2026-12-26).
SO_CORRECTABLE = {"names": SO_STATUS, "what": "SO", "open_statuses": SO_OPEN,
                  "also": (SO_SHIPPED,), "setting": "SALESORDER_EDIT_COMPLETED_ORDERS"}


def check_so_set(so: dict, description: str | None, target: str | None,
                 customer_reference: str | None, today: dt.date | None = None,
                 clear: Collection[Clearable] = ()) -> dict | None:
    """Payload for a sales order's header fields; None when nothing
    changes. `clear` is as for check_field_changes. Whether the order's
    state takes a change is for check_correctable. A target date that is
    past is taken (past_note), so `today` decides nothing."""
    check_order_description(description)
    return check_field_changes(so, {
        "description": description,
        "target_date": new_target(so, target),
        "customer_reference": customer_reference}, clear)


def check_shipment_on_order(so: dict, shipment: dict):
    if shipment.get("order") != so.get("pk"):
        raise CliError(f"shipment {shipment.get('reference')} is not on "
                       f"{so.get('reference')}")


def check_shipment_notes(so: dict, shipment: dict, current: str | None,
                         notes: str) -> str | None:
    """Replacement text for a shipment's notes, in any state of the order:
    the paperwork they print on is sometimes made out again after it has
    closed."""
    check_shipment_on_order(so, shipment)
    return check_notes(current, notes)


def check_so_create(customer: dict, target: str | None,
                    today: dt.date | None = None, description: str | None = None):
    """A target date that is past is taken (past_note), so `today` decides
    nothing."""
    check_company_role(customer, "customer")
    check_company_active(customer, "customer")
    iso_date(target, "target date")
    check_order_description(description)


def same_reference_note(orders: list[dict], customer: int, reference: str) -> str:
    """For the target of a new order: which open orders of the customer
    have the same customer reference, which the new one may be a second
    entry of. They are said and not refused, since a blanket order has one
    number for every release."""
    same = [so for so in orders if reference and so.get("customer") == customer
            and (so.get("customer_reference") or "").strip() == reference
            and so.get("status") in SO_OPEN | {SO_SHIPPED}]
    if not same:
        return ""
    if len(same) == 1:
        return (f"; {same[0].get('reference')} of this customer, {_so_text(same[0])}, has the "
                "same customer reference")
    named = [f"{so.get('reference')} ({_so_text(so)})" for so in same]
    if len(named) > 4:
        named[3:] = [f"{len(named) - 3} more"]
    *most, last = named
    return (f"; {', '.join(most)} and {last} of this customer have the same customer "
            "reference")


def check_so_add_line(so: dict, part: dict, quantity: float, price: float | None = None,
                      currency: str | None = None):
    check_correctable(so, **SO_CORRECTABLE, quantities=True)
    if not part.get("active", True):
        raise CliError(inactive_part(part))
    if not part.get("salable"):
        raise CliError(f"part {full_name(part)} is not salable"
                       + flag_first(part, "be sold", "salable"))
    check_line_quantity(quantity)
    check_whole(part, quantity)
    check_new_price(price, currency)


def check_so_add_extra(so: dict, quantity: float, price: float | None = None,
                       currency: str | None = None):
    """A line for something that is not stock, such as carriage, or a
    credit, which has a price below zero. Whether the order's state takes
    one is for check_correctable."""
    check_line_quantity(quantity)
    check_new_price(price, currency, credit=True)


def check_so_issue(so: dict, lines: list[dict], extra_lines: Collection[dict] = ()):
    """An extra line counts: an order for a repair or for design work may
    have no other."""
    if so.get("status") == SO_IN_PROGRESS:
        raise CliError(already_done("SO", so, SO_STATUS, "issued", "issue_date"))
    if so.get("status") not in (SO_PENDING, SO_ON_HOLD):
        raise CliError(f"SO {so.get('reference')} is {_so_text(so)}; "
                       "only a Pending or On Hold order can be issued")
    if not lines and not extra_lines:
        raise CliError(no_lines(f"SO {so.get('reference')}", "so"))


def _check_allocates(so: dict):
    if so.get("status") not in SO_OPEN:
        raise CliError(f"SO {so.get('reference')} is {_so_text(so)}; stock is allocated "
                       "while Pending, In Progress or On Hold")


def unsent_shipment(so: dict, shipments: list[dict]) -> dict:
    """The shipment stock goes into where none is named: the only one of
    the order that has not been sent. With several, which goods leave
    together is not guessed."""
    _check_allocates(so)
    unsent = [s for s in shipments if not s.get("shipment_date")]
    if not unsent:
        raise CliError(f"{so.get('reference')} has no unsent shipment; add one with "
                       "`so shipment-add`")
    if len(unsent) > 1:
        refs = ", ".join(str(s.get("reference")) for s in unsent)
        raise CliError(f"{so.get('reference')} has {len(unsent)} unsent shipments ({refs}); "
                       "give --shipment")
    return unsent[0]


def _check_allocation_open(so: dict, line: dict, shipment: dict):
    """The order, line and shipment can take an allocation."""
    _check_allocates(so)
    if line.get("order") != so.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {so.get('reference')}")
    check_shipment_on_order(so, shipment)
    if shipment.get("shipment_date"):
        raise CliError(f"shipment {shipment.get('reference')} has already been sent")
    if shipment.get("checked_by"):
        raise CliError(f"shipment {shipment.get('reference')} has been checked, and "
                       "this allocation would change what was checked; withdraw the "
                       "check (`so shipment-check --uncheck`), allocate, then check it again")


def _committed(line: dict) -> float:
    """What is allocated or shipped. The server's `allocated` includes
    the allocations already despatched, so the two are not added."""
    return max(float(line.get("allocated") or 0), float(line.get("shipped") or 0))


def _still_needed(line: dict) -> float:
    return exact((line.get("quantity") or 0) - _committed(line))


def sells_expired(expiry_enabled, expired_sale_allowed) -> bool:
    """Whether the server's settings let expired stock be sold
    (uses_expired, with STOCK_ALLOW_EXPIRED_SALE)."""
    return uses_expired(expiry_enabled, expired_sale_allowed)


def _expired(item: dict, unexpired_on: dt.date | None) -> str | None:
    return expired(item, unexpired_on, "STOCK_ALLOW_EXPIRED_SALE")


def check_so_serial(line: dict, serial: str, holders: list[dict],
                    variants: Collection[int] | None = None) -> dict | None:
    """The stock item a serial names for a line, among the `holders` that
    carry it: those on the line's part and its variants, or on every part
    where none of these does. The server keeps serials apart per part
    unless set otherwise, so another part may carry the same one, and the
    line's part decides. A single holder on some other part is returned,
    to be refused as that part's. None where there is no holder.

    A verb that takes a variant in place of the line's part gives
    `variants`, the parts among the holders' that are one. The line's part
    does not decide between those, since any of them fills the line: the
    item meant is then named by its pk."""
    fits = {line.get("part"), *(variants or ())}
    mine = [h for h in holders if h.get("part") in fits] or holders
    if len(mine) > 1:
        raise CliError(f"serial {serial!r} names {len(mine)} stock items for line "
                       f"{line.get('pk')} (pk {', '.join(str(h.get('pk')) for h in mine)}); "
                       + ("allocate the one meant in the web UI" if variants is None
                          else "give the one meant as pk:<n>"))
    return mine[0] if mine else None


def _item_name(item: dict) -> str:
    return str(item.get("serial") or f"stock pk {item.get('pk')}")


def _part_name(detail: dict | None, pk) -> str:
    return (detail or {}).get("name") or f"part {pk}"


def _wrong_part(name: str, item: dict, line: dict, variants: Collection[int]) -> str | None:
    if item.get("part") == line.get("part") or item.get("part") in variants:
        return None
    return (f"{name} is part {item.get('part')}, not the line's part {line.get('part')} or a "
            "variant of it")


def _not_salable(name: str, item: dict) -> str | None:
    """Stock of a part that is not flagged salable goes on no sales order
    (1.7.7 source, 2026-12-27). The line's own part was salable when the
    line was added; a variant in its place may not be."""
    part = item.get("part_detail") or {}
    if part.get("salable") is not False:
        return None
    return (f"{name} is {_part_name(part, item.get('part'))}, which is not salable"
            + flag_first({"pk": item.get("part")}, "be sold", "salable"))


def variant_note(line: dict, items: list[dict]) -> str:
    """For the target of an allocation: which of the items are of a
    variant of the line's part, and of which one."""
    of: dict = {}
    for it in items:
        if it.get("part") != line.get("part"):
            of.setdefault(it.get("part"), []).append(it)
    named = (line.get("part_detail") or {}).get("name")
    ordered = f"the line's part {named or line.get('part')}"
    return "".join(
        f"; {', '.join(_item_name(it) for it in its)} {'are' if len(its) > 1 else 'is'} "
        f"{_part_name(its[0].get('part_detail'), pk)}, a variant of {ordered}"
        for pk, its in of.items())


def _states(held: list[tuple[str, dict]], accepted: int | None) -> list[str]:
    """What not_ok says of the items that may not be used for their state.
    The way round it is long, so items in one state share it."""
    of: dict = {}
    for name, item in held:
        of.setdefault(item.get("status"), []).append((name, item))
    said = []
    for its in of.values():
        names = ", ".join(name for name, _ in its)
        said.append(not_ok(f"each of {names}" if len(its) > 1 else names, its[0][1], accepted))
    return said


def check_so_allocate_quantity(so: dict, line: dict, shipment: dict, item: dict,
                               quantity: float, accepted: int | None = None,
                               unexpired_on: dt.date | None = None,
                               variants: Collection[int] = ()):
    """A quantity of one unserialised stock item onto a line.
    `unexpired_on` and `variants` as for check_so_allocate."""
    _check_allocation_open(so, line, shipment)
    name = f"stock pk {item.get('pk')}"
    if item.get("serial"):
        raise CliError(f"{name} is serialised; use --serials")
    wrong = _wrong_part(name, item, line, variants) or _not_salable(name, item)
    if wrong:
        raise CliError(wrong)
    # The state is asked before the in_stock flag, which is false as well
    # for stock held in a state such as Quarantined (1.7.7 source,
    # 2026-12-25): the refusal then names the state.
    held = not_ok(name, item, accepted)
    if held:
        raise CliError(f"cannot allocate: {held}")
    if not item.get("in_stock", True):
        raise CliError(f"{name} is not in stock")
    if _expired(item, unexpired_on):
        raise CliError(f"cannot allocate: {name} {_expired(item, unexpired_on)}")
    check_line_quantity(quantity)
    spare = free(item)
    if exact(quantity) > spare:
        raise CliError(f"{name} has {qty(max(spare, 0))} free; cannot allocate {qty(quantity)}")
    if exact(quantity) > _still_needed(line):
        raise CliError(f"line {line.get('pk')} needs {qty(max(_still_needed(line), 0))} more; "
                       f"cannot allocate {qty(quantity)}")


def check_so_allocate(so: dict, line: dict, shipment: dict, items: list[dict],
                      accepted: int | None = None, unexpired_on: dt.date | None = None,
                      variants: Collection[int] = ()):
    """Serialised stock items onto one line, into one open shipment. Each
    item is the line's part or one of its `variants` (those among the
    items' own parts), in stock, status OK and not allocated, and is given
    once; the total never exceeds what the line still needs. `accepted` is
    the one other stock status the caller has put under a recorded
    concession (check_concession); items in it are allocated like OK
    stock. `unexpired_on` is today where the server is set not to sell
    expired stock (sells_expired), else None."""
    _check_allocation_open(so, line, shipment)
    if not items:
        raise CliError("no stock items given")
    problems, held, seen = [], [], set()
    for it in items:
        name = _item_name(it)
        wrong = _wrong_part(name, it, line, variants) or _not_salable(name, it)
        if it.get("pk") in seen:
            problems.append(f"{name} is listed twice")
        elif not it.get("serial"):
            problems.append(f"{name} has no serial number; give it with --stock and --quantity")
        elif wrong:
            problems.append(wrong)
        elif not_ok(name, it, accepted):
            held.append((name, it))
        elif not it.get("in_stock", True):
            problems.append(f"{name} is not in stock")
        elif _expired(it, unexpired_on):
            problems.append(f"{name} {_expired(it, unexpired_on)}")
        elif (it.get("allocated") or 0) > 0:
            problems.append(f"{name} is already allocated")
        seen.add(it.get("pk"))
    if problems or held:
        raise CliError("cannot allocate: " + "; ".join([*_states(held, accepted), *problems]))
    remaining = _still_needed(line)
    if len(items) > remaining:
        raise CliError(f"{len(items)} item(s) given; line {line.get('pk')} needs "
                       f"{qty(max(remaining, 0))} more")


TRACKING_MAX = 100  # server field length

SHIPMENT_RECORDABLE = SO_OPEN | {SO_SHIPPED, SO_COMPLETE}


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
    check_shipment_on_order(so, shipment)
    if shipment_state(shipment) == "inconsistent":
        raise CliError(f"shipment {shipment.get('reference')} has a delivery date but no "
                       "shipment date; take that date off first (`so shipment-set --clear "
                       "delivery-date`)")


def _date_on_or_after(d: dt.date, floor, what: str, floor_what: str):
    if floor and d < dt.date.fromisoformat(str(floor)[:10]):
        raise CliError(f"{what} {d.isoformat()} is before the {floor_what} {str(floor)[:10]}")


def _latest_today(so: dict, today: dt.date) -> dt.date:
    """The last date that is not in the future. The date an order was
    issued is the server's, in its own time zone (1.7.7 source, read
    2026-12-25), and may be a day ahead of the clock here. That day has
    come all the same."""
    issued = so.get("issue_date")
    return max(today, dt.date.fromisoformat(str(issued)[:10])) if issued else today


def check_tracking(text: str | None, none: str = "leave it out") -> str:
    """Any text: carriers print their numbers in groups, and a shipment of
    two parcels has two. A line break or a tab is refused where it is
    sent, as in any other text. `none` says what to do where there is no
    number."""
    t = (text or "").strip()
    if not t:
        raise CliError(f"--tracking is empty; give the number, or {none}")
    if len(t) > TRACKING_MAX:
        raise CliError(f"tracking number is {len(t)} characters; InvenTree allows {TRACKING_MAX}")
    return t


# What a shipment that has been sent keeps, beside its address.
_SENT_WITH = {"tracking_number": "was sent with tracking number {!r}",
              "delivery_date": "records delivery on {:.10}"}


def _check_kept(shipment: dict, field: str, replace: bool, way: str = "replace"):
    """Once a shipment has been sent, the tracking number and delivery date
    on record and its address are changed or emptied (`way`) only with
    --replace, so that a job which runs every night does not write over
    them. One that is not recorded yet is added without."""
    if replace or not shipment.get("shipment_date"):
        return
    ref = f"shipment {shipment.get('reference')}"
    if field == "shipment_address":
        raise CliError(f"{ref} has been sent; give --replace to change its address")
    held = str(shipment.get(field) or "").strip()
    if held and field in _SENT_WITH:
        raise CliError(f"{ref} {_SENT_WITH[field].format(held)}; give --replace to {way} it")


def check_shipment_set(so: dict, shipment: dict, tracking: str | None,
                       delivery_date: str | None,
                       today: dt.date | None = None, invoice: str | None = None,
                       link: str | None = None,
                       address: dict | None = None, replace: bool = False,
                       clear: Collection[Clearable] = ()) -> dict | None:
    """Payload recording a shipment's details; None when nothing changes.
    `replace` is what _check_kept asks for, and `clear` is as for
    check_field_changes. The shipment date is never set here: only the send
    verb sets it."""
    today = today or dt.date.today()
    if any(f.field == "delivery_date" for f in clear):
        # the cure for the state that _on_order refuses
        check_shipment_on_order(so, shipment)
    else:
        _on_order(so, shipment)
    if so.get("status") not in SHIPMENT_RECORDABLE:
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; its shipment details are "
                       "changed in the web UI")
    if all(v is None for v in (tracking, delivery_date, invoice, link, address)) and not clear:
        raise CliError("nothing to set")
    ref = shipment.get("reference")
    sent = shipment.get("shipment_date")
    payload = {}
    if tracking is not None:
        t = check_tracking(tracking)
        if t != (shipment.get("tracking_number") or "").strip():
            _check_kept(shipment, "tracking_number", replace)
            payload["tracking_number"] = t
    if delivery_date is not None:
        d = parse_date(delivery_date, "delivery date")
        not_future(d, "delivery date", _latest_today(so, today))
        if not sent:
            raise CliError(f"shipment {ref} has not been sent; a delivery date is "
                           "recorded after despatch")
        _date_on_or_after(d, sent, "delivery date", "shipment date")
        if str(shipment.get("delivery_date") or "")[:10] != d.isoformat():
            _check_kept(shipment, "delivery_date", replace)
            payload["delivery_date"] = d.isoformat()
    for field, value in (("invoice_number", invoice), ("link", link)):
        if value is None:
            continue
        value = value.strip()
        if not value:
            raise CliError(f"{field} is empty")
        if value != (shipment.get(field) or ""):
            payload[field] = value
    if address is not None:
        if address.get("company") != so.get("customer"):
            raise CliError(f"address {address.get('pk')} is not an address of this "
                           "order's customer")
        if address.get("pk") != shipment.get("shipment_address"):
            _check_kept(shipment, "shipment_address", replace)
            payload["shipment_address"] = address.get("pk")
    for field, nothing in emptied(shipment, clear).items():
        _check_kept(shipment, field, replace, "empty")
        payload[field] = nothing
    return payload or None


def check_shipment_check(so: dict, shipment: dict, user: dict,
                         uncheck: bool = False) -> dict | None:
    """Payload marking a shipment checked by the user, or withdrawing the
    check; None when it already is as asked. An unsent shipment with stock
    allocated is checked, and its check withdrawn, wherever stock can
    still be allocated: goods are often packed while an order is on hold,
    and allocating into a checked shipment is refused until the check is
    withdrawn."""
    _on_order(so, shipment)
    ref = shipment.get("reference")
    if so.get("status") not in SO_OPEN:
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; "
                       f"{'a check is withdrawn' if uncheck else 'a shipment is checked'} "
                       "while the order is Pending, In Progress or On Hold")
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
        raise CliError(f"shipment {ref} was checked by {shipment_checker(shipment)}; withdraw "
                       "that check first (--uncheck) to check it as yourself")
    return {"checked_by": user.get("pk")}


def shipment_checker(shipment: dict):
    """Who has checked a shipment: a username, or the pk of a user the
    server does not name."""
    return (shipment.get("checked_by_detail") or {}).get("username") or shipment.get("checked_by")


def summarise_allocations(allocations: list[dict]) -> str:
    """'7 OK, 2 Damaged' from the stock items on a shipment."""
    counts: dict[str, int] = {}
    for a in allocations:
        text = str(_status_text((a.get("item_detail") or {}).get("status")))
        label = "OK" if text == "ok" else text.capitalize()
        counts[label] = counts.get(label, 0) + 1
    return ", ".join(f"{counts[k]} {k}" for k in sorted(counts, key=lambda k: (k != "OK", k)))


def shipment_contents(allocations: list[dict], lines: Collection[dict] = ()) -> list[str]:
    """What a shipment holds, a line for each part: how much of it, and
    which stock items. `lines` are those of the order. A variant that
    fills one is named with the part that was ordered."""
    ordered = {ln.get("pk"): ln for ln in lines}
    of: dict = {}
    for a in allocations:
        ln = ordered.get(a.get("line")) or {}
        wanted = ""
        if ln.get("part") not in (None, a.get("part")):
            wanted = f" (for {_part_name(ln.get('part_detail'), ln['part'])})"
        of.setdefault((a.get("part"), wanted), []).append(a)
    return [f"{qty(sum(exact(a.get('quantity')) for a in its))} of "
            f"{_part_name(its[0].get('part_detail'), part)}{wanted}: "
            f"{', '.join(allocated_name(a) for a in its)}"
            for (part, wanted), its in of.items()]


def before_issue_note(so: dict, date: str) -> str:
    """For the target of a despatch: that its date is before that of the
    order's issue. The server sets the date of issue anew each time an
    order comes off hold (1.7.7 source, 2026-12-26), and an order may be
    entered after the goods have gone."""
    issued = str(so.get("issue_date") or "")[:10]
    return f", before the order was issued ({issued})" if issued and date < issued else ""


def _check_unchecked(requires_check):
    setting = "SALESORDER_SHIPMENT_REQUIRES_CHECK"
    if str(requires_check).lower() == "false":
        return
    why = (f"this server sends no shipment that has not been checked ({setting})"
           if requires_check is not None else
           "this server may send no shipment that has not been checked: its setting "
           f"{setting} cannot be read")
    raise CliError(f"{why}; have it checked with `so shipment-check` first")


def check_shipment_ship(so: dict, shipment: dict, allocations: list[dict],
                        date: str | None, tracking: str | None, no_tracking: bool,
                        delivery_date: str | None, accepted: int | None = None,
                        today: dt.date | None = None,
                        unexpired_on: dt.date | None = None, unchecked: bool = False,
                        requires_check=None) -> dict:
    """Payload sending a shipment. Sending moves the allocated stock to
    the customer, and this tool cannot undo it, so everything is checked
    first: the order is In Progress, the shipment is checked and not
    already sent, the allocation records read match what the server
    counts, every item is in stock, finished and OK (or in the status
    accepted under a recorded concession), still holds what is allocated
    of it and is not expired where the server is set not to sell expired
    stock (`unexpired_on`, as for check_so_allocate), the date is not in
    the future (it is today where none is given), and a tracking number is
    on record unless the caller says there is none, which a number on
    record contradicts.

    `unchecked` sends a shipment that nobody has checked. A check states
    that someone has verified the contents, and a site that makes none
    should not have to record one to get its goods out. `requires_check`
    is the value of the server's setting that forbids it, None where it
    cannot be read."""
    today = _latest_today(so, today or dt.date.today())
    _on_order(so, shipment)
    ref = shipment.get("reference")
    if shipment.get("shipment_date"):
        raise CliError(already_done("shipment", {**shipment, "status": "sent"}, {}, "on",
                                    "shipment_date"))
    if so.get("status") != SO_IN_PROGRESS:
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; only the shipment of "
                       f"an In Progress order is sent{issue_first(so, 'so')}")
    if not shipment.get("checked_by"):
        if not unchecked:
            raise CliError(f"shipment {ref} has not been checked; have it checked with "
                           "`so shipment-check`, or give --unchecked to send it with no check "
                           "on record")
        _check_unchecked(requires_check)
    expected = shipment.get("allocated_items") or 0
    if expected == 0 or not allocations:
        raise CliError(f"shipment {ref} has no stock allocated; allocate it first "
                       "(`so allocate`)")
    if len(allocations) != expected:
        raise CliError(f"shipment {ref}: the server counts {expected} allocated item(s) "
                       f"but {len(allocations)} allocation record(s) were read")
    if tracking is not None and no_tracking:
        raise CliError("--tracking and --no-tracking contradict each other")
    payload = {}
    current = (shipment.get("tracking_number") or "").strip()
    if tracking is not None:
        t = check_tracking(tracking, "--no-tracking if there is none")
        if t != current:
            payload["tracking_number"] = t
        current = t
    if current and no_tracking:
        raise CliError(f"shipment {ref} has tracking number {current!r} on record; "
                       "--no-tracking contradicts it")
    if not current and not no_tracking:
        raise CliError(f"shipment {ref} has no tracking number; give --tracking, "
                       "or --no-tracking if there is none")
    d = today if date is None else parse_date(date, "shipment date")
    not_future(d, "shipment date", today)
    payload = {"shipment_date": d.isoformat(), **payload}
    if delivery_date is not None:
        dd = parse_date(delivery_date, "delivery date")
        not_future(dd, "delivery date", today)
        _date_on_or_after(dd, d.isoformat(), "delivery date", "shipment date")
        payload["delivery_date"] = dd.isoformat()
    problems, held = [], []
    for a in allocations:
        it = a.get("item_detail") or {}
        name = allocated_name(a)
        if not it:
            problems.append(f"{name} has no stock item detail")
        elif it.get("is_building"):
            problems.append(f"{name} is still in production")
        elif not_ok(name, it, accepted):
            held.append((name, it))
        elif not it.get("in_stock", True):
            problems.append(f"{name} is not in stock")
        elif _expired(it, unexpired_on):
            problems.append(f"{name} {_expired(it, unexpired_on)}")
    problems = [*_states(held, accepted), *problems, *short_items(allocations, "this shipment")]
    if problems:
        raise CliError("cannot send: " + "; ".join(problems))
    return payload


def _shippable(lines: list[dict]) -> list[dict]:
    return [ln for ln in lines if not (ln.get("part_detail") or {}).get("virtual")]


def so_short_lines(lines: list[dict]) -> list[str]:
    """The lines of an order that have not shipped in full (short_line)."""
    return [short_line(ln, ln.get("shipped"), "shipped") for ln in _shippable(lines)
            if exact(ln.get("shipped")) < exact(ln.get("quantity"))]


def _check_all_shipped(lines: list[dict]):
    """With every shipment sent, what a line has allocated beyond what it
    has shipped is in no shipment, which the server allows. It then
    completes the order under no flag (1.7.7 source, 2026-12-27)."""
    left = [f"line {ln.get('pk')} {_part_name(ln.get('part_detail'), ln.get('part'))} has "
            f"{qty(exact(exact(ln.get('allocated')) - exact(ln.get('shipped'))))} allocated to no "
            "shipment" for ln in lines if exact(ln.get("allocated")) > exact(ln.get("shipped"))]
    if left:
        raise CliError(f"{'; '.join(left)}. The server does not complete an order that still "
                       "holds stock: take it off, or put it in a shipment, in the web UI")


def check_so_complete(so: dict, lines: list[dict], shipments: list[dict],
                      extra_lines: Collection[dict] = (), accept_short: bool = False) -> dict:
    """Payload completing an order whose shipments have all been sent and
    whose lines have all shipped in full, or part of them under
    `accept_short` (check_short). An order with nothing to ship, whose
    lines are extra lines or for virtual parts, needs no shipment. Beside
    goods of which nothing was shipped, such a line may stand for work
    that was done, so the order is not said to be one to cancel."""
    if so.get("status") == SO_COMPLETE:
        raise CliError(already_done("SO", so, SO_STATUS, "shipped", "shipment_date"))
    if so.get("status") not in (SO_IN_PROGRESS, SO_SHIPPED):
        raise CliError(f"{so.get('reference')} is {_so_text(so)}; only an In Progress or "
                       f"Shipped order is completed{issue_first(so, 'so')}")
    if not lines and not extra_lines:
        raise CliError(no_lines(so.get("reference"), "so"))
    every = lines
    lines, short = _shippable(lines), so_short_lines(lines)
    shipped = any(exact(ln.get("shipped")) > 0 for ln in lines)
    # Asked to close an order with nothing shipped, the answer is that it is
    # a cancel, and not that it wants a shipment.
    if lines and not shipments and (shipped or not (short and accept_short)):
        raise CliError(f"{so.get('reference')} has no shipments; "
                       + ("add one with `so shipment-add`" if so.get("status") == SO_IN_PROGRESS
                          else "complete it in the web UI"))
    unsent = [str(s.get("reference")) for s in shipments if not s.get("shipment_date")]
    if unsent:
        raise CliError(f"shipment(s) {', '.join(unsent)} not sent; send them, or remove "
                       "an unused shipment in the web UI")
    _check_all_shipped(every)
    # On a Shipped order nothing more is sent.
    cure = ("Ship what is missing (`so shipment-add`)"
            if so.get("status") == SO_IN_PROGRESS else "")
    other = {"instead": "complete it in the web UI if the other lines were delivered, else "
                        "cancel it there"} if extra_lines or len(lines) < len(every) else {}
    check_short(so.get("reference"), short, accept_short, done=shipped, word="shipped",
                rest="be shipped", cure=cure, **other)
    return {"accept_incomplete": bool(short)}


def so_complete_outcome(so: dict, skip_shipped) -> int:
    """The status the server's complete action leaves an order in. An In
    Progress order goes to Shipped, and a second call takes it on to
    Complete, unless the server is set to skip Shipped (`skip_shipped`,
    the value of its setting SALESORDER_SHIP_COMPLETE; off unless set.
    1.7.7 source, read 2026-12-25)."""
    if so.get("status") == SO_SHIPPED or str(skip_shipped).lower() == "true":
        return SO_COMPLETE
    return SO_SHIPPED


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


def so_price_field(line: dict) -> str:
    """The field that holds the price of a sales order's line: an extra
    line, which has no part, calls it something else."""
    return "sale_price" if "sale_price" in line or "part" in line else "price"


def check_so_line_set(so: dict, line: dict, quantity: float | None,
                      price: float | None, currency: str | None, notes: str | None,
                      target: str | None, clear: Collection[Clearable] = ()) -> dict | None:
    """Payload for a part or extra line of a sales order. The line of a
    trackable part keeps a whole quantity, as when it is added; the part
    is read from the line's `part_detail`. An extra line may be a credit.
    `clear` is as for check_field_changes. Whether the order's state takes
    the change is for check_correctable."""
    if line.get("order") != so.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {so.get('reference')}")
    if quantity is not None:
        committed = _committed(line)
        check_line_quantity(quantity)
        check_whole(line.get("part_detail") or {}, quantity)
        if quantity < committed:
            raise CliError(f"line {line.get('pk')} has {qty(committed)} allocated or "
                           f"shipped; its quantity cannot be {qty(quantity)}")
    price_field = so_price_field(line)
    check_price(price, credit=price_field == "price")
    return check_field_changes(line, {
        "quantity": quantity, price_field: price,
        f"{price_field}_currency": currency, "notes": notes,
        "target_date": iso_date(target, "target date")}, clear)
