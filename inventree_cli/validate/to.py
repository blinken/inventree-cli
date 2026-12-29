"""Transfer orders. The server checks little of this itself (1.7.7
source, 2026-12-22), so the checks here are the guard."""

from collections.abc import Collection

from .. import CliError
from ..output import quantity as qty
from .common import (COUNTED, STOCK_STATUS, STOCK_STATUS_TEXT, already_done,
                     check_line_quantity, check_location, check_short, check_status, check_whole,
                     exact, free, full_name, further_line_note, inactive_part, iso_date,
                     short_line, state_text)
from .stock import check_held

TO_STATUS = {10: "Pending", 20: "Issued", 25: "On Hold", 30: "Complete", 40: "Cancelled"}
TO_PENDING, TO_ISSUED, TO_ON_HOLD, TO_COMPLETE = 10, 20, 25, 30
TO_OPEN = {TO_PENDING, TO_ISSUED, TO_ON_HOLD}
TO_HOLDABLE = {TO_PENDING, TO_ISSUED}


def check_to_create(source: dict | None, destination: dict | None, consume: bool,
                    target: str | None):
    if consume and destination:
        raise CliError("--consume removes the stock; it takes no --to")
    if not consume and not destination:
        raise CliError("give --to, the destination, or --consume to remove the stock")
    if destination:
        check_location(destination)
        if source and source.get("pk") == destination.get("pk"):
            raise CliError("source and destination are the same location")
    iso_date(target, "target date")


def check_to_add_line(order: dict, part: dict, quantity: float, lines: list[dict]) -> str:
    """Returns what the target adds where the order has a line for the part
    already: two lines are how one part goes in two lots."""
    check_status(order, TO_OPEN, TO_STATUS, "transfer order", "adding a line")
    if not part.get("active"):
        way = "removed with `stock remove`" if order.get("consume") else "moved with `stock move`"
        raise CliError(f"{inactive_part(part)}. Its stock can be {way} as it is")
    if part.get("virtual"):
        raise CliError(f"part {full_name(part)} is virtual; it has no stock to transfer")
    check_line_quantity(quantity)
    check_whole(part, quantity)
    return further_line_note(lines, part["pk"], quantity)


def _check_has_lines(order: dict, lines: list[dict]):
    if not lines:
        raise CliError(f"transfer order {order.get('reference')} has no lines; add one first "
                       "(`to add-line`)")


def check_to_issue(order: dict, lines: list[dict]):
    if order.get("status") == TO_ISSUED:
        raise CliError(already_done("transfer order", order, TO_STATUS, "issued", "issue_date"))
    check_status(order, {TO_PENDING, TO_ON_HOLD}, TO_STATUS, "transfer order", "issuing it")
    _check_has_lines(order, lines)


def check_to_server(api_version: int):
    """Before API 570 an item's allocated figure may leave out what other
    transfer orders hold, which the checks here rely on."""
    if api_version < 570:
        raise CliError(f"the server is API {api_version}; allocating and completing a "
                       "transfer order need API 570 or later. Use the web UI")


def location_under(location: dict | None, source: dict | None) -> bool:
    """Whether stock in `location` is the source's to give: anywhere when
    the order names no source, else the source itself or a location under
    it. Stock with no location is under none."""
    if source is None:
        return True
    if not location:
        return False
    path, root = location.get("pathstring") or "", source.get("pathstring")
    return location.get("pk") == source.get("pk") or path.startswith(f"{root}/")


def state_note(item: dict) -> str:
    """After the name of a stock item in a plan: its state, where that is
    not OK."""
    return f", {state_text(item)}" if item.get("status") not in (None, STOCK_STATUS["ok"]) else ""


def _in_state(item: dict, code: int) -> bool:
    """A state an instance has defined for itself is held beside the
    standard one it stands for, and either names it."""
    return code in (item.get("status"), item.get("status_custom_key"))


def check_to_item(order: dict, item: dict, quantity: float, *, right_part: bool,
                  in_source: bool):
    """One stock item onto a line, in any state as long as it is held:
    moving rejected goods to scrap is what such an order is for, and the
    server looks at no state either (1.7.7 source, 2026-12-26). The item's
    allocated figure includes what open transfer orders hold of it."""
    name = f"stock pk {item.get('pk')}"
    if not right_part:
        raise CliError(f"{name} is not the line's part or a variant of it")
    check_held(item)
    if not in_source:
        raise CliError(f"{name} is not under the source location of {order.get('reference')}")
    # The server would record a move that moves nothing, and count the
    # quantity as transferred (1.7.7 source, 2026-12-25). A location under
    # the destination is still a move.
    if (not order.get("consume") and item.get("location") is not None
            and item.get("location") == order.get("destination")):
        raise CliError(f"{name} is already in the destination of {order.get('reference')}")
    if item.get("serial"):
        if order.get("consume"):
            _serialised_consume(name)
        if quantity != 1:
            raise CliError(f"{name} is serialised; its quantity is 1")
    spare = free(item)
    check_line_quantity(quantity)
    if exact(quantity) > spare:
        raise CliError(f"{name} has {qty(max(spare, 0))} free; cannot allocate "
                       f"{qty(quantity)}")


def _serialised_consume(name: str):
    raise CliError(f"{name} is serialised, and the server fails to consume a serialised "
                   "item on a transfer order. Remove it in the web UI")


def check_to_line_room(order: dict, line: dict, total: float):
    check_status(order, TO_OPEN, TO_STATUS, "transfer order", "allocating")
    if line.get("order") != order.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {order.get('reference')}")
    needed = exact(exact(line.get("quantity")) - exact(line.get("allocated")))
    if exact(total) > needed:
        raise CliError(f"line {line.get('pk')} needs {qty(max(needed, 0))} more; "
                       f"cannot allocate {qty(total)}")


def check_to_complete(order: dict, destination: dict | None, lines: list[dict],
                      accept_short: bool = False) -> list[str]:
    """Returns the lines that are short of stock allocated, which are there
    only under `accept_short` (check_short)."""
    if order.get("status") == TO_COMPLETE:
        raise CliError(already_done("transfer order", order, TO_STATUS, "completed",
                                    "complete_date"))
    # the server answers success for any other state and does nothing
    check_status(order, {TO_ISSUED}, TO_STATUS, "transfer order", "completing it", "to")
    if not order.get("consume"):
        if not destination:
            raise CliError(f"{order.get('reference')} has no destination; give it one in the "
                           "web UI")
        check_location(destination)
    _check_has_lines(order, lines)
    lines = [line for line in lines if not (line.get("part_detail") or {}).get("virtual")]
    short = [short_line(line, line.get("allocated"), "allocated") for line in lines
             if exact(line.get("allocated")) < exact(line.get("quantity"))]
    return check_short(order.get("reference"), short, accept_short,
                       done=any(exact(line.get("allocated")) > 0 for line in lines),
                       word="allocated", rest="be transferred",
                       cure="Allocate what is missing (`to allocate`)")


def check_to_completing_item(order: dict, item: dict, needed: float,
                             accepted: Collection[int] = ()):
    """Stock may have moved on since it was allocated, and the server
    moves or removes what is there without looking. A move takes it in any
    state. Consuming it writes it off, and goods quarantined since they
    were allocated are not to go that way unread: a state the server does
    not count as in stock is among `accepted`, the codes of the states
    named on the command line."""
    name = f"stock pk {item.get('pk')}"
    check_held(item)
    if order.get("consume") and item.get("serial"):
        _serialised_consume(name)
    status = item.get("status")
    if (order.get("consume") and status is not None and status not in COUNTED
            and not any(_in_state(item, code) for code in accepted)):
        raise CliError(f"{name} is {state_text(item)}, and {order.get('reference')} consumes it. "
                       "If it is to be written off in that state, give --accept-status "
                       f"{STOCK_STATUS_TEXT.get(status, status)}")
    # the item's allocated figure includes what this order holds
    held = exact(item.get("quantity"))
    claimed = max(exact(item.get("allocated")), exact(needed))
    if claimed > held:
        raise CliError(f"{name} holds {qty(held)} with {qty(claimed)} allocated; "
                       f"{order.get('reference')} takes {qty(needed)}")


def states_not_needed(order: dict, items: list[dict], accepted: dict[str, int]) -> list[str]:
    """Of the states named with --accept-status, by name and code, those
    that release nothing in this order."""
    return [name for name, code in accepted.items()
            if not order.get("consume") or not any(_in_state(item, code) for item in items)]


def check_enabled(value, key: str, what: str):
    """An order type the server has turned off is not shown in its web UI."""
    if str(value).lower() == "false":
        raise CliError(f"{what} are turned off on this server ({key}); one created now "
                       "would not show in the web UI")
