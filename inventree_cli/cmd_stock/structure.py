"""Where stock is, and what it is part of."""

from .. import resolve, validate
from .shared import label_of


def register(s, common):
    x = s.add_parser("move", parents=[common],
                     help="move a whole item to another location (write)")
    x.add_argument("ref")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--notes", default="", help="recorded in the item's tracking history")


def move(c, a):
    item = resolve.stock(c, a.ref)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    if not validate.check_stock_move(item, loc):
        print(f"no change: {label_of(item)} is already at "
              f"{loc.get('pathstring') or loc.get('name')}")
        return
    payload = {"items": [{"pk": item["pk"], "quantity": float(item["quantity"])}],
               "location": loc["pk"], "notes": a.notes}
    c.write("POST", "stock/transfer/", payload,
            target=f"{label_of(item)}: {float(item['quantity']):g} from "
                   f"{(item.get('location_detail') or {}).get('pathstring')} to "
                   f"{loc.get('pathstring') or loc.get('name')}",
            record_url=f"stock/{item['pk']}/")


VERBS = {
    "move": move,
}
