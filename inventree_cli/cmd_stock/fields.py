"""Verbs that change what is recorded about an item."""

from .. import common as common_steps
from .. import resolve, validate
from .shared import label_of


def register(s, common):
    x = s.add_parser("set", parents=[common],
                     help="change expiry, packaging, link, owner or deletion when "
                          "empty (write)")
    x.add_argument("ref")
    x.add_argument("--expiry", help="expiry date YYYY-MM-DD")
    x.add_argument("--packaging")
    x.add_argument("--link", help="URL recorded on the item")
    x.add_argument("--owner", help="owner group, by exact name")
    x.add_argument("--keep-when-empty", action="store_true",
                   help="do not delete the item when its quantity reaches zero")
    x = s.add_parser("attach", parents=[common], help="upload a file to an item (write)")
    x.add_argument("ref")
    common_steps.attach_parser(x)
    common_steps.attachments_parser(s, common)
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


def attachments(c, a):
    item = resolve.stock(c, a.ref)
    common_steps.attachments(c, a, "stockitem", item["pk"], label_of(item))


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


def set_(c, a):
    item = resolve.stock(c, a.ref)
    asked = {
        "expiry_date": (validate.parse_date(a.expiry, "expiry date").isoformat()
                        if a.expiry else a.expiry),
        "packaging": a.packaging,
        "link": a.link,
        "owner": (resolve.group_owner(c, a.owner)["pk"]
                  if a.owner is not None else None),
        "delete_on_deplete": False if a.keep_when_empty else None,
    }
    payload = validate.check_field_changes(item, asked)
    if payload is None:
        print(f"no change: {label_of(item)} already reads as given")
        return
    for k, v in payload.items():
        print(f"{k}: {item.get(k)!r} -> {v!r}")
    c.write("PATCH", f"stock/{item['pk']}/", payload,
            target=f"{label_of(item)}: " + ", ".join(payload),
            record_url=f"stock/{item['pk']}/", context={"item": item})


VERBS = {
    "set": set_,
    "attach": attach,
    "attachments": attachments,
    "status": status,
    "set-batch": set_batch,
    "set-notes": set_notes,
    "set-supplier-part": set_supplier_part,
}
