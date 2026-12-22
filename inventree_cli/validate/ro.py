"""Return orders."""

from .. import CliError
from .common import check_price, check_status, exact

RO_STATUS = {10: "Pending", 20: "In Progress", 25: "On Hold", 30: "Complete",
             40: "Cancelled"}
RO_OPEN = {10, 20, 25}


def check_ro_editable(ro: dict):
    check_status(ro, RO_OPEN, RO_STATUS, "return order", "editing it")


def check_ro_add_line(ro: dict, item: dict, quantity: float | None,
                      lines: list[dict]) -> float:
    """Stock the order's customer holds, to be sent back. Returns the
    quantity."""
    check_ro_editable(ro)
    pk = item.get("pk")
    if item.get("customer") != ro.get("customer"):
        raise CliError(f"stock pk {pk} is not with the customer of "
                       f"{ro.get('reference')}")
    if any(line.get("item") == pk for line in lines):
        raise CliError(f"stock pk {pk} is already on {ro.get('reference')}")
    held = float(item.get("quantity") or 0)
    quantity = held if quantity is None else quantity
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if quantity > held:
        raise CliError(f"stock pk {pk} holds {held:g}; cannot return {quantity:g}")
    if item.get("serial") and quantity != 1:
        raise CliError(f"stock pk {pk} is serialised; it is returned whole")
    return quantity


def check_ro_issue(ro: dict, lines: list[dict]):
    check_status(ro, {10, 25}, RO_STATUS, "return order", "issuing it")
    if not lines:
        raise CliError(f"return order {ro.get('reference')} has no lines")


def check_ro_receive(ro: dict, line: dict, item: dict):
    """The server moves whatever the line points at, wherever it has got to
    since the line was added."""
    check_status(ro, {20}, RO_STATUS, "return order", "receiving")
    if line.get("order") != ro.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {ro.get('reference')}")
    if line.get("received_date"):
        raise CliError(f"line {line.get('pk')} was received on {line['received_date']}")
    if item.get("customer") != ro.get("customer"):
        raise CliError(f"stock pk {item.get('pk')} is no longer with the customer of "
                       f"{ro.get('reference')}")
    held, due = exact(item.get("quantity")), exact(line.get("quantity"))
    if held < due:
        raise CliError(f"stock pk {item.get('pk')} holds {held:g}; line {line.get('pk')} "
                       f"returns {due:g}")


def check_ro_complete(ro: dict, lines: list[dict]):
    check_status(ro, {20}, RO_STATUS, "return order", "completing it")
    waiting = [str(line.get("pk")) for line in lines if not line.get("received_date")]
    if waiting:
        raise CliError(f"line(s) {', '.join(waiting)} not received; receive them, or "
                       "complete in the web UI")
    if not lines:
        raise CliError(f"return order {ro.get('reference')} has no lines")


def check_ro_extra(ro: dict, quantity: float, price: float | None):
    check_ro_editable(ro)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    check_price(price)
