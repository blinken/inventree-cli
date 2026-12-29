"""Verbs that change how much stock there is."""

from .. import common as common_steps
from .. import resolve, validate
from ..output import quantity as qty
from .shared import label_of, place


def register(s, common):
    x = s.add_parser("create", parents=[common], help="create stock (write)")
    x.add_argument("--part", required=True, help="pk, IPN or name")
    x.add_argument("--location", required=True, help="pk, name or path")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--serials", help="comma-separated, no ranges")
    g.add_argument("--quantity", type=validate.finite_number,
                   help="in the part's own units, never in supplier packs")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--batch", help="your own batch code")
    g.add_argument("--lot", help="manufacturer's date or lot code as marked; "
                                 "goes in the batch field")
    x.add_argument("--notes", help="the note of each new item")
    x.add_argument("--supplier-part", help="pk or SKU")
    x.add_argument("--status", help="stock status, default ok")
    x = s.add_parser("split", parents=[common],
                     help="move part of an item's quantity into a new item (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=validate.finite_number,
                   help="quantity to move into the new item")
    x.add_argument("--location", help="pk, name or path; default: where the item is")
    x.add_argument("--notes", default="",
                   help="recorded in the tracking history of both items")
    x = s.add_parser("add", parents=[common], help="add to an item's quantity (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=validate.finite_number,
                   help="amount to add")
    x.add_argument("--notes", default="", help="recorded in the item's tracking history")
    x = s.add_parser("remove", parents=[common],
                     help="take from an item's quantity (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=validate.finite_number,
                   help="amount to remove")
    x.add_argument("--notes", help="why; recorded in the item's tracking history")
    _allow_delete(x)
    x = s.add_parser("count", parents=[common],
                     help="record a stocktake of an item (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=validate.finite_number,
                   help="amount counted")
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
    # an empty --serials is still a list of serials, with none in it
    serials = validate.parse_serials(a.serials) if a.serials is not None else None
    quantity = float(len(serials)) if serials else a.quantity
    validate.check_quantity(quantity, serials)
    validate.check_stored_quantity(quantity)
    validate.check_part_for_stock(part, serialised=bool(serials))
    validate.check_location(loc)
    payload = {"part": part["pk"], "location": loc["pk"], "quantity": quantity}
    if serials:
        validate.check_serials_free(
            serials, resolve.serial_holders(c, serials, part["pk"]))
        payload["serial_numbers"] = ",".join(serials)
    named = " ".join(str(x) for x in (part["pk"], part.get("IPN"), part.get("name")) if x)
    target = (f"{validate.serials_text(serials) if serials else qty(quantity)} of part "
              f"{named} rev {part.get('revision') or '-'} -> {place(loc)}")
    for flag, given in (("--batch", a.batch), ("--lot", a.lot), ("--status", a.status)):
        validate.check_given(flag, given)
    code = validate.batch_text(a.batch, a.lot)
    if code:
        payload["batch"] = code
        target += f", batch {code}"
    if a.status is not None:
        payload["status"] = common_steps.stock_status_code(c, a.status)
        target += f", status {validate.STOCK_STATUS_TEXT[payload['status']]}"
    if a.supplier_part is not None:
        sp = resolve.supplier_part(c, a.supplier_part)
        validate.check_supplier_part_is_for(sp, part["pk"])
        payload["supplier_part"] = sp["pk"]
        target += f", supplier part {sp.get('SKU')!r}"
        # The quantity given is always in the part's own units, never in
        # supplier packs; the server refuses the item without this flag
        # when the supplier part has a pack size.
        payload["use_pack_size"] = False
    target += validate.inactive_note(part)
    # Receipt against a purchase order is deliberately not offered here:
    # linking `purchase_order` on a manually created item leaves the PO
    # line's received quantity untouched. That is what `po receive` is for.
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
    validate.check_stock_split(item, a.quantity, located=a.location is not None)
    if a.location is not None:
        loc = resolve.location(c, a.location)
    else:
        loc = c.get(f"stock/location/{item['location']}/")
    validate.check_location(loc)
    # A transfer of less than the whole quantity is how the server
    # splits: the new item copies the batch, status, order link and test
    # results, but not the notes or earlier history.
    payload = {"items": [{"pk": item["pk"], "quantity": a.quantity}],
               "location": loc["pk"], "notes": a.notes}
    c.write("POST", "stock/transfer/", payload,
            target=f"{label_of(item)}: {qty(a.quantity)} of "
                   f"{qty(item.get('quantity') or 0)} into a new item at {place(loc)}",
            record_url=f"stock/{item['pk']}/",
            created=lambda: common_steps.split_from(c, item["pk"]),
            context={"item": item, "location": loc})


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
            f"{label_of(item)}: {qty(held)} + {qty(a.quantity)} = "
            f"{qty(held + a.quantity)}", {})


def remove(c, a):
    item = resolve.stock(c, a.ref)
    left = validate.check_stock_remove(item, a.quantity)
    notes = validate.check_reason(a.notes, "removed") if a.notes is not None else ""
    kw = common_steps.deletion(c, a, item, left)
    _adjust(c, "stock/remove/", item, a.quantity, notes,
            f"{label_of(item)}: {qty(item['quantity'])} - {qty(a.quantity)} = {qty(left)}"
            + validate.reason_note(notes), {}, **kw)


def count(c, a):
    item = resolve.stock(c, a.ref)
    validate.check_stock_count(item, a.quantity)
    loc = resolve.location(c, a.location) if a.location is not None else None
    changed = validate.count_changes(item, a.quantity, loc)
    extra, where, records = {}, "", {}
    if loc:
        validate.check_location(loc)
        extra["location"] = loc["pk"]
        records["location"] = loc
        where = f", at {place(loc)}"
    kw = common_steps.deletion(c, a, item, a.quantity)
    short = validate.below_allocated(item, a.quantity)
    recorded = f"recorded {qty(item.get('quantity') or 0)}" if changed else "as recorded"
    _adjust(c, "stock/count/", item, a.quantity, a.notes,
            f"{label_of(item)}: counted {qty(a.quantity)}{short}{';' if short else ','} "
            f"{recorded}{where}", extra, records, **kw)
    # The one write that is sent though it changes nothing: that the figure
    # was right is what a stocktake is there to put on record.
    if not changed:
        print("note: the count and its note go into the item's history; the server does not "
              "move the stocktake date of a bulk item that counts the same")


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
                for r in c.list_all("stock/", serial=s, part=part["pk"])]
    c.write("POST", f"stock/{item['pk']}/serialize/",
            {"quantity": len(serials), "serial_numbers": ",".join(serials),
             "destination": loc["pk"], "notes": a.notes},
            target=f"{label_of(item)}: {len(serials)} of "
                   f"{qty(item.get('quantity') or 0)} become "
                   f"{validate.serials_text(serials)} at {place(loc)}"
                   + validate.inactive_note(part),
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
