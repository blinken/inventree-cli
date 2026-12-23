"""Transfer orders. The server checks little of this itself (1.7.7
source, 2026-12-22), so the checks here are the guard."""

from .. import CliError
from .common import check_location, check_not_past, check_status, exact

TO_STATUS = {10: "Pending", 20: "Issued", 25: "On Hold", 30: "Complete", 40: "Cancelled"}
TO_OPEN = {10, 20, 25}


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
    check_not_past(target, "target date")


def check_to_add_line(order: dict, part: dict, quantity: float, lines: list[dict]):
    check_status(order, TO_OPEN, TO_STATUS, "transfer order", "adding a line")
    name = part.get("name")
    if not part.get("active"):
        raise CliError(f"part {name} is inactive")
    if part.get("virtual"):
        raise CliError(f"part {name} is virtual; it has no stock to transfer")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if part.get("trackable") and quantity != int(quantity):
        raise CliError(f"part {name} is trackable; the quantity must be whole")
    if any(line.get("part") == part.get("pk") for line in lines):
        raise CliError(f"part {name} is already on {order.get('reference')}")


def check_to_issue(order: dict, lines: list[dict]):
    check_status(order, {10, 25}, TO_STATUS, "transfer order", "issuing it")
    if not lines:
        raise CliError(f"transfer order {order.get('reference')} has no lines")


def check_to_server(api_version: int):
    """Before API 570 an item's allocated figure may leave out what other
    transfer orders hold, which the checks here rely on."""
    if api_version < 570:
        raise CliError(f"the server is API {api_version}; allocating and completing a "
                       "transfer order need API 570 or later. Use the web UI")


def check_to_item(order: dict, item: dict, quantity: float, *, right_part: bool,
                  in_source: bool):
    """One stock item onto a line. The item's allocated figure includes what
    open transfer orders hold of it."""
    name = f"stock pk {item.get('pk')}"
    if not right_part:
        raise CliError(f"{name} is not the line's part or a variant of it")
    if not item.get("in_stock"):
        raise CliError(f"{name} is not in stock")
    if not in_source:
        raise CliError(f"{name} is not under the source location of {order.get('reference')}")
    if item.get("serial"):
        if order.get("consume"):
            _serialised_consume(name)
        if quantity != 1:
            raise CliError(f"{name} is serialised; its quantity is 1")
    free = exact(exact(item.get("quantity")) - exact(item.get("allocated")))
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if exact(quantity) > free:
        raise CliError(f"{name} has {max(free, 0):g} free; cannot allocate {quantity:g}")


def _serialised_consume(name: str):
    raise CliError(f"{name} is serialised, and the server fails to consume a serialised "
                   "item on a transfer order. Remove it in the web UI")


def check_to_line_room(order: dict, line: dict, total: float):
    check_status(order, TO_OPEN, TO_STATUS, "transfer order", "allocating")
    if line.get("order") != order.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {order.get('reference')}")
    needed = exact(exact(line.get("quantity")) - exact(line.get("allocated")))
    if exact(total) > needed:
        raise CliError(f"line {line.get('pk')} needs {max(needed, 0):g} more; "
                       f"cannot allocate {total:g}")


def check_to_complete(order: dict, destination: dict | None, lines: list[dict]):
    # the server answers success for any other state and does nothing
    check_status(order, {20}, TO_STATUS, "transfer order", "completing it")
    if not order.get("consume"):
        if not destination:
            raise CliError(f"{order.get('reference')} has no destination")
        check_location(destination)
    if not lines:
        raise CliError(f"transfer order {order.get('reference')} has no lines")
    short = [str(line.get("pk")) for line in lines
             if not (line.get("part_detail") or {}).get("virtual")
             and exact(line.get("allocated")) < exact(line.get("quantity"))]
    if short:
        raise CliError(f"line(s) {', '.join(short)} not fully allocated; allocate them, or "
                       "complete short in the web UI")


def check_to_completing_item(order: dict, item: dict, needed: float):
    """Stock may have moved on since it was allocated, and the server
    moves or removes what is there without looking."""
    name = f"stock pk {item.get('pk')}"
    if not item.get("in_stock"):
        raise CliError(f"{name} is no longer in stock")
    if order.get("consume") and item.get("serial"):
        _serialised_consume(name)
    # the item's allocated figure includes what this order holds
    held = exact(item.get("quantity"))
    claimed = max(exact(item.get("allocated")), exact(needed))
    if claimed > held:
        raise CliError(f"{name} holds {held:g} with {claimed:g} allocated; "
                       f"{order.get('reference')} takes {needed:g}")


def check_enabled(value, key: str, what: str):
    """An order type the server has turned off is not shown in its web UI."""
    if str(value).lower() == "false":
        raise CliError(f"{what} are turned off on this server ({key}); one created now "
                       "would not show in the web UI")
