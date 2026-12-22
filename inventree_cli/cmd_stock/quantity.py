"""Verbs that change how much stock there is."""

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
    if a.notes:
        payload["notes"] = a.notes
    if a.status:
        payload["status"] = validate.stock_status_code(a.status)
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
    c.write("POST", "stock/", payload, target=target,
            context={"part": part, "location": loc, "serials": serials})


def split(c, a):
    item = resolve.stock(c, a.ref)
    validate.check_stock_split(item, a.quantity)
    if a.location:
        loc = resolve.location(c, a.location)
    else:
        loc = c.get(f"stock/location/{item['location']}/")
    validate.check_location(loc)
    # A transfer of less than the whole quantity is how the server
    # splits: the new item copies the batch, status, notes and order
    # link, and the tracking history of each records the split.
    payload = {"items": [{"pk": item["pk"], "quantity": a.quantity}],
               "location": loc["pk"], "notes": "Split into packaging units"}
    c.write("POST", "stock/transfer/", payload,
            target=f"{label_of(item)}: {a.quantity:g} of "
                   f"{float(item.get('quantity') or 0):g} into a new item at "
                   f"{loc.get('pathstring') or loc.get('name')}",
            record_url=f"stock/{item['pk']}/")


VERBS = {
    "create": create,
    "split": split,
}
