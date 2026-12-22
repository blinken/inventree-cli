"""Verbs that change what is recorded about an item."""

from .. import common as common_steps
from .. import resolve, validate
from .shared import label_of


def register(s, common):
    x = s.add_parser("attach", parents=[common], help="upload a file to an item (write)")
    x.add_argument("ref")
    common_steps.attach_parser(x)
    x = s.add_parser("status", parents=[common], help="set item status (write)")
    x.add_argument("ref")
    x.add_argument("--status", required=True,
                   help="status name, e.g. ok or quarantined")
    x.add_argument("--notes", help="recorded in the item's tracking history")
    x = s.add_parser("set-batch", parents=[common],
                     help="give an item with no batch a batch code (write)")
    x.add_argument("ref")
    x.add_argument("--batch", required=True)
    x = s.add_parser("set-notes", parents=[common],
                     help="replace an item's notes field (write)")
    x.add_argument("ref")
    x.add_argument("--notes", required=True)
    x = s.add_parser("set-supplier-part", parents=[common],
                     help="link an item with no supplier part to one (write)")
    x.add_argument("ref")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    x.add_argument("--supplier", help="pk or name, where the SKU alone is ambiguous")


def attach(c, a):
    item = resolve.stock(c, a.ref)
    common_steps.attach(c, a, "stockitem", item["pk"], label_of(item))


def status(c, a):
    item = resolve.stock(c, a.ref)
    code = validate.stock_status_code(a.status)
    if item.get("status") == code:
        # The server writes no tracking entry, and so drops the note, when
        # the status is unchanged (seen 2026-11-07).
        print(f"no change: {label_of(item)} already {item.get('status_text')}"
              + ("; the note is not recorded without a status change" if a.notes else ""))
        return
    # change_status rather than a PATCH of the item, so that the change is
    # written to the item's tracking history with the note.
    payload = {"items": [item["pk"]], "status": code, "note": a.notes or ""}
    c.write("POST", "stock/change_status/", payload,
            target=f"{label_of(item)}: {item.get('status_text')} -> "
                   f"{validate.STOCK_STATUS_TEXT[code]}",
            record_url=f"stock/{item['pk']}/")


def set_batch(c, a):
    item = resolve.stock(c, a.ref)
    code = validate.check_batch_assign(item, a.batch)
    if code is None:
        print(f"no change: {label_of(item)} already carries {item.get('batch')}")
        return
    c.write("PATCH", f"stock/{item['pk']}/", {"batch": code},
            target=f"{label_of(item)}, {item.get('purchase_order_reference') or 'no PO'}: "
                   f"batch '' -> {code}",
            record_url=f"stock/{item['pk']}/", context={"item": item})


def set_notes(c, a):
    item = resolve.stock(c, a.ref)
    text = validate.check_notes(item.get("notes"), a.notes)
    if text is None:
        print(f"no change: {label_of(item)} notes already read as given")
        return
    print(f"current: {item.get('notes') or ''}")
    c.write("PATCH", f"stock/{item['pk']}/", {"notes": text},
            target=f"{label_of(item)}: notes replaced",
            record_url=f"stock/{item['pk']}/")


def set_supplier_part(c, a):
    item = resolve.stock(c, a.ref)
    sup = resolve.company(c, a.supplier)["pk"] if a.supplier else None
    sp = resolve.supplier_part(c, a.supplier_part, supplier_pk=sup)
    if validate.check_supplier_part_assign(item, sp) is None:
        print(f"no change: {label_of(item)} already links supplier part {sp.get('SKU')!r}")
        return
    # Stock entered before its supplier part existed has no link; this
    # records where it came from.
    c.write("PATCH", f"stock/{item['pk']}/", {"supplier_part": sp["pk"]},
            target=f"{label_of(item)}: supplier part -> {sp.get('SKU')!r} "
                   f"(pk {sp['pk']}, supplier {sp.get('supplier')})",
            record_url=f"stock/{item['pk']}/")


VERBS = {
    "attach": attach,
    "status": status,
    "set-batch": set_batch,
    "set-notes": set_notes,
    "set-supplier-part": set_supplier_part,
}
