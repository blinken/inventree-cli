"""Return orders."""

from collections.abc import Collection

from .. import CliError
from ..output import quantity as qty
from .common import (already_done, check_correctable, check_line_quantity, check_new_price,
                     check_short, check_status, exact, no_lines, short_line)

RO_STATUS = {10: "Pending", 20: "In Progress", 25: "On Hold", 30: "Complete",
             40: "Cancelled"}
RO_PENDING, RO_IN_PROGRESS, RO_ON_HOLD, RO_COMPLETE = 10, 20, 25, 30
RO_OPEN = {RO_PENDING, RO_IN_PROGRESS, RO_ON_HOLD}
RO_HOLDABLE = {RO_PENDING, RO_IN_PROGRESS}

# What check_correctable is told of a return order.
RO_CORRECTABLE = {"names": RO_STATUS, "what": "return order", "open_statuses": RO_OPEN,
                  "setting": "RETURNORDER_EDIT_COMPLETED_ORDERS"}


def check_ro_editable(ro: dict):
    """Whether what is to come back on the order can still be changed. Its
    header and its extra lines can be corrected for longer: see
    check_correctable."""
    check_correctable(ro, **RO_CORRECTABLE, quantities=True)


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
    check_line_quantity(quantity)
    if quantity > held:
        raise CliError(f"stock pk {pk} holds {qty(held)}; cannot return {qty(quantity)}")
    if item.get("serial") and quantity != 1:
        raise CliError(f"stock pk {pk} is serialised; it is returned whole")
    return quantity


def _check_has_lines(ro: dict, lines: list[dict], extra_lines: Collection[dict]):
    """An extra line counts. A repair fee has nothing to send back, and nor
    has a unit that was never in stock records: a part line needs a stock
    item."""
    if not lines and not extra_lines:
        raise CliError(no_lines(f"return order {ro.get('reference')}", "ro"))


def check_ro_issue(ro: dict, lines: list[dict], extra_lines: Collection[dict] = ()):
    if ro.get("status") == RO_IN_PROGRESS:
        raise CliError(already_done("return order", ro, RO_STATUS, "issued", "issue_date"))
    check_status(ro, {RO_PENDING, RO_ON_HOLD}, RO_STATUS, "return order", "issuing it")
    _check_has_lines(ro, lines, extra_lines)


def check_ro_receive(ro: dict, line: dict, item: dict):
    """The server moves whatever the line points at, wherever it has got to
    since the line was added."""
    check_status(ro, {RO_IN_PROGRESS}, RO_STATUS, "return order", "receiving", "ro")
    if line.get("order") != ro.get("pk"):
        raise CliError(f"line {line.get('pk')} is not on {ro.get('reference')}")
    if line.get("received_date"):
        raise CliError(f"line {line.get('pk')} was received on {line['received_date']}")
    if item.get("customer") != ro.get("customer"):
        raise CliError(f"stock pk {item.get('pk')} is no longer with the customer of "
                       f"{ro.get('reference')}")
    held, due = exact(item.get("quantity")), exact(line.get("quantity"))
    if held < due:
        raise CliError(f"stock pk {item.get('pk')} holds {qty(held)}; line "
                       f"{line.get('pk')} returns {qty(due)}")


def check_ro_complete(ro: dict, lines: list[dict], extra_lines: Collection[dict] = (),
                      accept_short: bool = False) -> list[str]:
    """Returns the lines that are not back, which are there only under
    `accept_short` (check_short). A line is received whole. The server
    completes the order without looking at its lines (1.7.7 source,
    2026-12-25)."""
    if ro.get("status") == RO_COMPLETE:
        raise CliError(already_done("return order", ro, RO_STATUS, "completed",
                                    "complete_date"))
    check_status(ro, {RO_IN_PROGRESS}, RO_STATUS, "return order", "completing it", "ro")
    waiting = [short_line(line, 0, "received") for line in lines
               if not line.get("received_date")]
    check_short(ro.get("reference"), waiting, accept_short, done=len(waiting) < len(lines),
                word="received", rest="come", cure="Receive what is missing (`ro receive`)")
    _check_has_lines(ro, lines, extra_lines)
    return waiting


def check_ro_extra(ro: dict, quantity: float, price: float | None,
                   currency: str | None = None):
    """The figures of a new extra line; whether the order takes one is for
    check_correctable. A price below zero is a credit."""
    check_line_quantity(quantity)
    check_new_price(price, currency, credit=True)
