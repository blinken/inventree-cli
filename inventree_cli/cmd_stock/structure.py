"""Where stock is, and what it is part of."""

from .. import common as common_steps
from .. import resolve, validate
from .shared import label_of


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
    x.add_argument("--quantity", type=float, default=1)
    x.add_argument("--notes", default="")
    x = s.add_parser("uninstall", parents=[common],
                     help="take an installed item out into a location (write)")
    x.add_argument("ref", help="the installed item")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--notes", default="")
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
    x.add_argument("--quantity", type=float, help="default: all of it")
    x.add_argument("--notes", required=True,
                   help="why; recorded in the item's tracking history")


def _place(loc: dict) -> str:
    return loc.get("pathstring") or loc.get("name")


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
            print(f"no change: {label_of(item)} is already at {_place(loc)}")
    if not moving:
        return
    payload = {"items": [{"pk": i["pk"], "quantity": float(i["quantity"])}
                         for i in moving],
               "location": loc["pk"], "notes": a.notes}
    target = "; ".join(
        f"{label_of(i)}: {float(i['quantity']):g} from {_where(c, i)} to {_place(loc)}"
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
    return _place(item.get("location_detail")
                  or resolve.location(c, f"pk:{item['location']}"))


def install(c, a):
    parent = resolve.stock(c, a.ref)
    child = resolve.stock(c, a.item)
    bom = c.list("bom/", limit=500, part=parent["part"])
    validate.check_install(parent, child, a.quantity, bom)
    c.write("POST", f"stock/{parent['pk']}/install/",
            {"stock_item": child["pk"], "quantity": int(a.quantity), "note": a.notes},
            target=f"{label_of(parent)}: install {a.quantity:g} of {label_of(child)}",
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
                   f"{_place(loc)}",
            record_url=f"stock/{item['pk']}/", context={"item": item})


def convert(c, a):
    item = resolve.stock(c, a.ref)
    part = resolve.part(c, a.part)
    options = c.list("part/", limit=500, convert_from=item["part"])
    validate.check_convert(item, part, options)
    c.write("POST", f"stock/{item['pk']}/convert/", {"part": part["pk"]},
            target=f"{label_of(item)}: becomes part {part['pk']} {part.get('name')}",
            record_url=f"stock/{item['pk']}/", context={"item": item, "part": part})


def return_(c, a):
    item = resolve.stock(c, a.ref)
    quantity = validate.check_stock_return(item, a.quantity)
    loc = _destination(c, a.location)
    notes = a.notes.strip()
    if not notes:
        raise validate.CliError("--notes is empty; say why the stock is returned")
    # merge would delete the returned item into the one it was split from
    payload = {"items": [{"pk": item["pk"], "quantity": quantity}],
               "location": loc["pk"], "notes": notes, "merge": False}
    c.write("POST", "stock/return/", payload,
            target=f"{label_of(item)}: {quantity:g} returned to {_place(loc)}",
            record_url=f"stock/{item['pk']}/",
            created=lambda: common_steps.split_from(c, item["pk"]),
            context={"item": item, "location": loc})


VERBS = {
    "move": move,
    "install": install,
    "uninstall": uninstall,
    "convert": convert,
    "return": return_,
}
