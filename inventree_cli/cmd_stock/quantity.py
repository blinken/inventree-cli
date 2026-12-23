"""Verbs that change how much stock there is."""

from .. import common as common_steps
from .. import resolve, validate
from .shared import label_of


def register(s, common):
    x = s.add_parser("create", parents=[common], help="create stock (write)")
    x.add_argument("--part", required=True)
    x.add_argument("--location", required=True)
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--serials", help="comma-separated, no ranges")
    g.add_argument("--quantity", type=float)
    g = x.add_mutually_exclusive_group()
    g.add_argument("--batch", help="your own batch code")
    g.add_argument("--lot", help="manufacturer's date or lot code as marked; "
                                 "goes in the batch field")
    x.add_argument("--notes")
    x.add_argument("--supplier-part", help="pk or SKU")
    x.add_argument("--status", help="stock status, default ok")
    x = s.add_parser("split", parents=[common],
                     help="move part of an item's quantity into a new item (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=float,
                   help="quantity to move into the new item")
    x.add_argument("--location", help="pk, name or path; default: where the item is")
    x = s.add_parser("add", parents=[common], help="add to an item's quantity (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=float, help="amount to add")
    x.add_argument("--notes", default="", help="recorded in the item's tracking history")
    x = s.add_parser("remove", parents=[common],
                     help="take from an item's quantity (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=float, help="amount to remove")
    x.add_argument("--notes", required=True,
                   help="why; recorded in the item's tracking history")
    _allow_delete(x)
    x = s.add_parser("count", parents=[common],
                     help="record a stocktake of an item (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=float, help="amount counted")
    x.add_argument("--location", help="where it was found, if it has moved")
    x.add_argument("--notes", default="", help="recorded in the item's tracking history")
    _allow_delete(x)
    x = s.add_parser("serialise", parents=[common],
                     help="turn quantity of a trackable part into serialised items (write)")
    x.add_argument("ref")
    x.add_argument("--serials", required=True, help="comma-separated, no ranges")
    x.add_argument("--location", required=True, help="where the new items go")
    x.add_argument("--notes", default="", help="recorded in the tracking history")
    _allow_delete(x)


def _allow_delete(x):
    x.add_argument("--allow-delete", action="store_true",
                   help="go ahead where the server deletes the emptied item and "
                        "its history")


def create(c, a):
    part = resolve.part(c, a.part)
    loc = resolve.location(c, a.location)
    serials = validate.parse_serials(a.serials) if a.serials else None
    quantity = float(len(serials)) if serials else a.quantity
    validate.check_quantity(quantity, serials)
    validate.check_part_for_stock(part, serialised=bool(serials))
    validate.check_location(loc)
    payload = {"part": part["pk"], "location": loc["pk"], "quantity": quantity}
    if serials:
        validate.check_serials_free(
            serials, resolve.serial_holders(c, serials, part["pk"]))
        payload["serial_numbers"] = ",".join(serials)
    code = validate.batch_text(a.batch, a.lot)
    if code:
        payload["batch"] = code
    if a.status:
        payload["status"] = common_steps.stock_status_code(c, a.status)
    if a.supplier_part:
        sp = resolve.supplier_part(c, a.supplier_part)
        if sp.get("part") != part["pk"]:
            raise validate.CliError(f"supplier part {sp.get('SKU')!r} is for part "
                                    f"{sp.get('part')}, not {part['pk']}")
        payload["supplier_part"] = sp["pk"]
        # The quantity given is always in the part's own units, never in
        # supplier packs; the server refuses the item without this flag
        # when the supplier part has a pack size.
        payload["use_pack_size"] = False
    # Receipt against a purchase order is deliberately not offered here:
    # linking `purchase_order` on a manually created item leaves the PO
    # line's received quantity untouched. That is what `po receive` is for.
    target = (f"part {part['pk']} {part.get('IPN') or ''} {part.get('name')} "
              f"rev {part.get('revision') or '-'} -> {loc.get('pathstring')}")
    notes = (a.notes or "").strip()
    if notes:
        common_steps.check_new_note(c, notes)
    resp = c.write("POST", "stock/", payload, target=target,
                   context={"part": part, "location": loc, "serials": serials})
    if notes:
        common_steps.add_note(c, "stock.stockitem", resp, notes, "stock item",
                              "stock set-notes")


def split(c, a):
    item = resolve.stock(c, a.ref)
    validate.check_stock_split(item, a.quantity)
    if a.location:
        loc = resolve.location(c, a.location)
    else:
        loc = c.get(f"stock/location/{item['location']}/")
    validate.check_location(loc)
    # A transfer of less than the whole quantity is how the server
    # splits: the new item copies the batch, status, order link and test
    # results, but not the notes or earlier history.
    payload = {"items": [{"pk": item["pk"], "quantity": a.quantity}],
               "location": loc["pk"], "notes": "Split into packaging units"}
    c.write("POST", "stock/transfer/", payload,
            target=f"{label_of(item)}: {a.quantity:g} of "
                   f"{float(item.get('quantity') or 0):g} into a new item at "
                   f"{loc.get('pathstring') or loc.get('name')}",
            record_url=f"stock/{item['pk']}/",
            created=lambda: common_steps.split_from(c, item["pk"]))


def _adjust(c, url: str, item: dict, quantity: float, notes: str, target: str,
            extra: dict, records: dict | None = None, **kw):
    payload = {"items": [{"pk": item["pk"], "quantity": quantity}], "notes": notes,
               **extra}
    c.write("POST", url, payload, target=target, record_url=f"stock/{item['pk']}/",
            context={"item": item, **(records or {})}, **kw)


def add(c, a):
    item = resolve.stock(c, a.ref)
    validate.check_stock_add(item, a.quantity)
    held = float(item.get("quantity") or 0)
    _adjust(c, "stock/add/", item, a.quantity, a.notes,
            f"{label_of(item)}: {held:g} + {a.quantity:g} = {held + a.quantity:g}", {})


def remove(c, a):
    item = resolve.stock(c, a.ref)
    left = validate.check_stock_remove(item, a.quantity)
    notes = a.notes.strip()
    if not notes:
        raise validate.CliError("--notes is empty; say why the stock is removed")
    kw = common_steps.deletion(c, a, item, left)
    _adjust(c, "stock/remove/", item, a.quantity, notes,
            f"{label_of(item)}: {float(item['quantity']):g} - {a.quantity:g} = {left:g}",
            {}, **kw)


def count(c, a):
    item = resolve.stock(c, a.ref)
    validate.check_stock_count(item, a.quantity)
    loc = resolve.location(c, a.location) if a.location else None
    # The server stamps the stocktake date of a serialised item on every
    # count, of a bulk one only when the count changes something (1.7.7
    # source, 2026-12-22).
    if (not item.get("serial")
            and (loc is None or loc["pk"] == item.get("location"))
            and validate.exact(a.quantity) == validate.exact(item.get("quantity"))):
        print(f"no change: {label_of(item)} already holds {a.quantity:g}; the server "
              "records no stocktake date for an unchanged count")
        return
    extra, where, records = {}, "", {}
    if loc:
        validate.check_location(loc)
        extra["location"] = loc["pk"]
        records["location"] = loc
        where = f", at {loc.get('pathstring') or loc.get('name')}"
    kw = common_steps.deletion(c, a, item, a.quantity)
    _adjust(c, "stock/count/", item, a.quantity, a.notes,
            f"{label_of(item)}: counted {a.quantity:g}, recorded "
            f"{float(item.get('quantity') or 0):g}{where}", extra, records, **kw)


def serialise(c, a):
    item = resolve.stock(c, a.ref)
    part = c.get(f"part/{item['part']}/")
    serials = validate.parse_serials(a.serials)
    left = validate.check_serialise(item, part, serials)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    validate.check_serials_free(serials, resolve.serial_holders(c, serials, part["pk"]))
    kw = common_steps.deletion(c, a, item, left)

    def made():
        return [r for s in serials
                for r in c.list("stock/", limit=20, serial=s, part=part["pk"])]
    c.write("POST", f"stock/{item['pk']}/serialize/",
            {"quantity": len(serials), "serial_numbers": ",".join(serials),
             "destination": loc["pk"], "notes": a.notes},
            target=f"{label_of(item)}: {len(serials)} of "
                   f"{float(item.get('quantity') or 0):g} become serial(s) "
                   f"{', '.join(serials)} at {loc.get('pathstring') or loc.get('name')}",
            record_url=f"stock/{item['pk']}/", created=made,
            context={"item": item, "part": part, "serials": serials}, **kw)


VERBS = {
    "create": create,
    "split": split,
    "add": add,
    "remove": remove,
    "count": count,
    "serialise": serialise,
}
