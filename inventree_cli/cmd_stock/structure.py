"""Where stock is, and what it is part of."""

from .. import common as common_steps
from .. import resolve, validate
from ..output import no_change
from ..output import quantity as qty
from .shared import label_of, place


def register(s, common):
    x = s.add_parser("move", parents=[common],
                     help="move whole items to another location (write)")
    x.add_argument("ref", nargs="+")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--notes", default="", help="recorded in the item's tracking history")
    x = s.add_parser("install", parents=[common],
                     help="install an item into another, from its BOM (write)")
    x.add_argument("ref", help="the item installed into")
    x.add_argument("--item", required=True, help="the item to install, serial or pk")
    x.add_argument("--quantity", type=validate.finite_number, default=1,
                   help="a whole number (default: 1)")
    x.add_argument("--notes", default="", help="recorded in the tracking history")
    common_steps.concession_args(x)
    x = s.add_parser("uninstall", parents=[common],
                     help="take an installed item out into a location (write)")
    x.add_argument("ref", help="the installed item")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--notes", default="", help="recorded in the tracking history")
    x = s.add_parser("convert", parents=[common],
                     help="change an item to a variant of its part (write)")
    x.add_argument("ref")
    x.add_argument("--part", required=True, help="pk, IPN or name")
    x = s.add_parser("return", parents=[common],
                     help="bring back stock from a customer or a build; against a "
                          "return order use `ro receive` (write)")
    x.description = "Bring back stock from a customer or a build with no order. Against " \
                    "a return order use `ro receive`, which records the receipt."
    x.add_argument("ref")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--quantity", type=validate.finite_number, help="default: all of it")
    x.add_argument("--status", help="the state it comes back in, e.g. ok or quarantined "
                                    "(default: the state it is in)")
    x.add_argument("--notes", help="why; recorded in the item's tracking history")


def _destination(c, ref: str) -> dict:
    loc = resolve.location(c, ref)
    validate.check_location(loc)
    return loc


def move(c, a):
    items = [resolve.stock(c, r) for r in a.ref]
    validate.unique_pks([i["pk"] for i in items])
    loc = _destination(c, a.location)
    moving = []
    for item in items:
        if validate.check_stock_move(item, loc):
            moving.append(item)
        else:
            no_change(f"{label_of(item)} is already at {place(loc)}")
    if not moving:
        return
    payload = {"items": [{"pk": i["pk"], "quantity": float(i["quantity"])}
                         for i in moving],
               "location": loc["pk"], "notes": a.notes}
    target = f"{len(moving)} items: " if len(moving) > 1 else ""
    target += "; ".join(
        f"{label_of(i)}: {qty(i['quantity'])} from {_where(c, i)} to {place(loc)}"
        + (" (in production)" if i.get("is_building") else "")
        for i in moving)
    urls = [f"stock/{i['pk']}/" for i in moving]
    c.write("POST", "stock/transfer/", payload, target=target,
            record_url=urls[0] if len(urls) == 1 else urls,
            context={"items": moving})


def _where(c, item: dict) -> str:
    """Where an item is now. The server leaves the location detail out of a
    single item unless asked."""
    if not item.get("location"):
        return "no location"
    return place(item.get("location_detail")
                 or resolve.location(c, f"pk:{item['location']}"))


def install(c, a):
    parent = resolve.stock(c, a.ref)
    child = resolve.stock(c, a.item)
    # The whole BOM is read. The server's filter for the lines that use a
    # part (`uses`) leaves out a variant of a substitute, which its check
    # of an installation lets in (1.7.7 source, 2026-12-26).
    bom = c.list_all("bom/", part=parent["part"], substitutes="true", sub_part_detail="true")
    variant_of = set()
    if (any(line.get("allow_variants") for line in bom)
            and not any(line.get("sub_part") == child["part"] for line in bom)):
        variant_of = common_steps.variant_of(c, child["part"])
    enforced = None
    if validate.bom_place(child, bom, variant_of) is None:
        enforced = common_steps.setting(c, validate.ENFORCE_BOM)
    accepted = common_steps.accepted_status(a)
    note = validate.check_install(parent, child, a.quantity, bom, variant_of, accepted, enforced)
    common_steps.say_concession(a, accepted, [child], "installed")
    recorded = a.notes
    if validate.concession_used([child], accepted):
        # the history of both items is where the assembly's reader looks
        recorded = " ".join(x for x in (f"concession {a.concession.strip()}", a.notes) if x)
    c.write("POST", f"stock/{parent['pk']}/install/",
            {"stock_item": child["pk"], "quantity": int(a.quantity), "note": recorded},
            target=f"{label_of(parent)}: install {qty(a.quantity)} of {label_of(child)}{note}",
            record_url=[f"stock/{parent['pk']}/", f"stock/{child['pk']}/"],
            created=lambda: common_steps.split_from(c, child["pk"]),
            context={"item": parent, "child": child})


def uninstall(c, a):
    item = resolve.stock(c, a.ref)
    validate.check_uninstall(item)
    loc = _destination(c, a.location)
    c.write("POST", f"stock/{item['pk']}/uninstall/",
            {"location": loc["pk"], "note": a.notes},
            target=f"{label_of(item)}: out of stock pk {item['belongs_to']} into "
                   f"{place(loc)}",
            record_url=f"stock/{item['pk']}/", context={"item": item})


def convert(c, a):
    item = resolve.stock(c, a.ref)
    part = resolve.part(c, a.part)
    options = c.list_all("part/", convert_from=item["part"])
    validate.check_convert(item, part, options)
    c.write("POST", f"stock/{item['pk']}/convert/", {"part": part["pk"]},
            target=f"{label_of(item)}: becomes part {part['pk']} {part.get('name')}",
            record_url=f"stock/{item['pk']}/", context={"item": item, "part": part})


def return_(c, a):
    item = resolve.stock(c, a.ref)
    quantity = validate.check_stock_return(item, a.quantity)
    loc = _destination(c, a.location)
    notes = validate.check_reason(a.notes, "returned") if a.notes is not None else ""
    returned = {"pk": item["pk"], "quantity": quantity}
    state = item.get("status_text")
    if a.status is not None:
        returned["status"] = code = common_steps.stock_status_code(c, a.status)
        if not validate.status_is(item, code):
            state = validate.STOCK_STATUS_TEXT[code]
    # merge would delete the returned item into the one it was split from
    payload = {"items": [returned], "location": loc["pk"], "notes": notes, "merge": False}
    kw = common_steps.returned_allocations(c, item, quantity)
    c.write("POST", "stock/return/", payload,
            target=f"{label_of(item)}: {qty(quantity)} returned to {place(loc)} as {state}"
                   + validate.reason_note(notes) + validate.consumed_note(item),
            record_url=f"stock/{item['pk']}/",
            created=lambda: common_steps.split_from(c, item["pk"]),
            context={"item": item, "location": loc}, **kw)


VERBS = {
    "move": move,
    "install": install,
    "uninstall": uninstall,
    "convert": convert,
    "return": return_,
}
