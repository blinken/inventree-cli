"""Verbs that change what is recorded about an item."""

import argparse

from .. import common as common_steps
from .. import resolve, validate
from ..output import changes, no_change
from .shared import label_of


def register(s, common):
    x = s.add_parser("set", parents=[common],
                     help="change expiry, packaging, link, owner or deletion when "
                          "empty (write)")
    x.add_argument("ref")
    x.add_argument("--expiry", help="expiry date YYYY-MM-DD")
    x.add_argument("--packaging")
    x.add_argument("--link", help="URL recorded on the item")
    x.add_argument("--owner", help="a group by its whole name, or user:NAME")
    x.add_argument("--keep-when-empty", action=argparse.BooleanOptionalAction,
                   help="whether the item stays, with its history, when its quantity "
                        "reaches zero, or the server deletes it")
    common_steps.clear_arg(x, "stock.set")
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
                     help="give an item a batch code (write)")
    x.add_argument("ref")
    x.add_argument("--batch", required=True)
    _replace(x)
    common_steps.notes_parser(s, common)
    x = s.add_parser("set-supplier-part", parents=[common],
                     help="link an item to a supplier part (write)")
    x.add_argument("ref")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    x.add_argument("--supplier", help="pk or whole name, where the SKU alone is ambiguous")
    _replace(x)


def _replace(x):
    x.add_argument("--replace", action="store_true",
                   help="put it in place of the one the item has")


def attach(c, a):
    item = resolve.stock(c, a.ref)
    common_steps.attach(c, a, "stockitem", item["pk"], label_of(item),
                        context={"item": item})


def attachments(c, a):
    item = resolve.stock(c, a.ref)
    common_steps.attachments(c, a, "stockitem", item["pk"], label_of(item))


def status(c, a):
    item = resolve.stock(c, a.ref)
    code = common_steps.stock_status_code(c, a.status)
    if validate.status_is(item, code):
        # The server writes no tracking entry, and so drops the note, when
        # the status is unchanged (seen 2026-11-07).
        no_change(f"{label_of(item)} already {item.get('status_text')}"
                  + ("; the note is not recorded without a status change" if a.notes else ""))
        return
    # change_status rather than a PATCH of the item, so that the change is
    # written to the item's tracking history with the note.
    payload = {"items": [item["pk"]], "status": code, "note": a.notes or ""}
    c.write("POST", "stock/change_status/", payload,
            target=f"{label_of(item)}: {item.get('status_text')} -> "
                   f"{validate.STOCK_STATUS_TEXT[code]}",
            record_url=f"stock/{item['pk']}/", context={"item": item})


def set_batch(c, a):
    item = resolve.stock(c, a.ref)
    code = validate.check_batch_assign(item, a.batch, a.replace)
    if code is None:
        no_change(f"{label_of(item)} already carries {item.get('batch')}")
        return
    c.write("PATCH", f"stock/{item['pk']}/", {"batch": code},
            target=f"{label_of(item)}, {item.get('purchase_order_reference') or 'no PO'}: "
                   f"batch {(item.get('batch') or '').strip()!r} -> {code!r}",
            record_url=f"stock/{item['pk']}/", context={"item": item})


def set_notes(c, a):
    item = resolve.stock(c, a.ref)
    common_steps.set_notes(c, a, "stock.stockitem", item["pk"], label_of(item),
                           {"item": item})


def set_supplier_part(c, a):
    item = resolve.stock(c, a.ref)
    supplier = (resolve.company(c, a.supplier, whole=True) if a.supplier is not None
                else None)
    sp = resolve.supplier_part(c, a.supplier_part,
                               supplier_pk=supplier["pk"] if supplier else None)
    if validate.check_supplier_part_assign(item, sp, supplier, a.replace) is None:
        no_change(f"{label_of(item)} already links supplier part {sp.get('SKU')!r}")
        return
    # Stock entered before its supplier part existed has no link; this
    # records where it came from.
    old = f"{item.get('SKU')!r} (pk {item['supplier_part']}) " if item.get("supplier_part") else ""
    c.write("PATCH", f"stock/{item['pk']}/", {"supplier_part": sp["pk"]},
            target=f"{label_of(item)}: supplier part {old}-> {sp.get('SKU')!r} "
                   f"(pk {sp['pk']}, supplier {sp.get('supplier')})",
            record_url=f"stock/{item['pk']}/", context={"item": item, "supplier_part": sp})


def set_(c, a):
    clear = common_steps.cleared(a)
    item = resolve.stock(c, a.ref)
    validate.check_keep_when_empty(item, a.keep_when_empty)
    asked = {
        "expiry_date": validate.iso_date(a.expiry, "expiry date"),
        "packaging": a.packaging,
        "link": a.link,
        "owner": (resolve.group_owner(c, a.owner)["pk"]
                  if a.owner is not None else None),
        "delete_on_deplete": None if a.keep_when_empty is None else not a.keep_when_empty,
    }
    payload = validate.check_field_changes(item, asked, clear)
    if payload is None:
        no_change(f"{label_of(item)} already reads as given")
        return
    changes(item, payload)
    c.write("PATCH", f"stock/{item['pk']}/", payload,
            target=f"{label_of(item)}: {validate.fields_text(payload, clear)}",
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
