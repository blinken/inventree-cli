import subprocess
import time
from pathlib import Path

from . import CliError, resolve, validate
from .output import emit_json, kv, table


def register(sub, common):
    p = sub.add_parser("stock", help="stock items")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("show", parents=[common], help="one item by serial or pk")
    x.add_argument("ref")
    x = s.add_parser("list", parents=[common], help="list stock items")
    x.add_argument("--part", help="pk, IPN or name")
    x.add_argument("--batch")
    x.add_argument("--location", help="pk, name or path")
    x.add_argument("--serial-prefix", help="e.g. SN00")
    x.add_argument("--status", help="status name, e.g. ok or quarantined")
    x.add_argument("--all", action="store_true",
                   help="include items no longer in stock")
    x = s.add_parser("tests", parents=[common], help="test results on an item")
    x.add_argument("ref")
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
    x = s.add_parser("attach", parents=[common], help="upload a file to an item (write)")
    x.add_argument("ref")
    x.add_argument("file")
    x.add_argument("--comment", default="")
    x.add_argument("--as", dest="upload_name", help="filename to upload as")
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
    x = s.add_parser("split", parents=[common],
                     help="move part of an item's quantity into a new item (write)")
    x.add_argument("ref")
    x.add_argument("--quantity", required=True, type=float,
                   help="quantity to move into the new item")
    x.add_argument("--location", help="pk, name or path; default: where the item is")
    x = s.add_parser("move", parents=[common],
                     help="move a whole item to another location (write)")
    x.add_argument("ref")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--notes", default="", help="recorded in the item's tracking history")
    x = s.add_parser("label", parents=[common],
                     help="render stock labels and optionally print them (write)")
    x.add_argument("refs", nargs="+", help="serials or pks, one label each")
    x.add_argument("--template", help="label template name or pk; "
                                      "omit to list the stock item templates")
    x.add_argument("--printer", help="CUPS queue to send the PDF to")
    x.add_argument("-o", "--output", help="PDF to write (default: stock-labels_<pks>.pdf)")
    return s


COLS = [("pk", "pk", 6), ("serial", "serial", 10), ("batch", "batch", 12),
        ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
        ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
        ("qty", "quantity"), ("status", "status_text", 16),
        ("location", lambda r: (r.get("location_detail") or {}).get("pathstring"), 30)]


def _label(item):
    pd = item.get("part_detail") or {}
    ident = item.get("serial") or f"pk {item['pk']}"
    part = " ".join(x for x in (pd.get("IPN"), pd.get("name")) if x)
    return f"stock {ident} ({part})"


def run(c, a):
    if a.verb == "show":
        return show(c, a)
    if a.verb == "list":
        return list_(c, a)
    if a.verb == "tests":
        return tests(c, a)
    if a.verb == "create":
        return create(c, a)
    if a.verb == "attach":
        return attach(c, a)
    if a.verb == "status":
        return status(c, a)
    if a.verb == "set-batch":
        return set_batch(c, a)
    if a.verb == "set-notes":
        return set_notes(c, a)
    if a.verb == "split":
        return split(c, a)
    if a.verb == "set-supplier-part":
        return set_supplier_part(c, a)
    if a.verb == "label":
        return label(c, a)
    if a.verb == "move":
        return move(c, a)


def show(c, a):
    item = resolve.stock(c, a.ref)
    atts = c.list("attachment/", limit=100, model_type="stockitem",
                  model_id=item["pk"])
    if a.json:
        item["attachments"] = atts
        return emit_json(item)
    # A serial lookup goes through the list endpoint, which omits the
    # location detail; fetch it so the location is not shown blank.
    if item.get("location") and not item.get("location_detail"):
        item["location_detail"] = resolve.location(c, f"pk:{item['location']}")
    pd = item.get("part_detail") or {}
    kv(item, [("pk", "pk"), ("serial", "serial"), ("batch", "batch"),
              ("part", lambda r: f"{r['part']} {pd.get('IPN')} {pd.get('full_name')}"),
              ("quantity", "quantity"), ("status", "status_text"),
              ("in stock", "in_stock"),
              ("location", lambda r: (r.get("location_detail") or {}).get("pathstring")),
              ("build", "build"), ("purchase order", "purchase_order_reference"),
              ("sales order", "sales_order_reference"), ("customer", "customer"),
              ("supplier part", "SKU"), ("created", "creation_date"),
              ("updated", "updated"), ("notes", "notes")])
    print(f"attachments ({len(atts)}):")
    for att in atts:
        print(f"  {att.get('pk')}  {att.get('filename')}  {att.get('comment') or ''}")


def list_(c, a):
    params = {}
    if a.part:
        params["part"] = resolve.part(c, a.part)["pk"]
    if a.batch:
        params["batch"] = a.batch
    if a.location:
        params["location"] = resolve.location(c, a.location)["pk"]
    if a.status:
        params["status"] = validate.stock_status_code(a.status)
    if not a.all:
        params["in_stock"] = "true"
    rows = c.list("stock/", limit=a.limit, part_detail="true",
                  location_detail="true", ordering="-pk", **params)
    if a.serial_prefix:
        rows = [r for r in rows if (r.get("serial") or "").startswith(a.serial_prefix)]
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def tests(c, a):
    item = resolve.stock(c, a.ref)
    rows = c.list("stock/test/", limit=a.limit, stock_item=item["pk"],
                  template_detail="true")
    rows.sort(key=lambda r: ((r.get("template_detail") or {}).get("key") or "",
                             r.get("date") or ""))
    if a.json:
        return emit_json(rows)
    print(_label(item))
    table(rows, [("pk", "pk", 6), ("date", lambda r: (r.get("date") or "")[:10]),
                 ("key", lambda r: (r.get("template_detail") or {}).get("key"), 36),
                 ("name", lambda r: (r.get("template_detail") or {}).get("test_name"), 36),
                 ("result", lambda r: "pass" if r.get("result") else "FAIL"),
                 ("value", "value", 40), ("attachment", lambda r: bool(r.get("attachment"))),
                 ("notes", "notes", 60)], a.wide)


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


def attach(c, a):
    item = resolve.stock(c, a.ref)
    path = Path(a.file)
    name = a.upload_name or path.name
    existing = c.list("attachment/", limit=200, model_type="stockitem",
                      model_id=item["pk"])
    size = path.stat().st_size if path.exists() else 0
    proceed = validate.check_attachment(path.exists(), size, name,
                                        [e.get("filename") for e in existing])
    if not proceed:
        print(f"skip: {name} already attached to {_label(item)}")
        return
    payload = {"model_type": "stockitem", "model_id": item["pk"],
               "comment": a.comment}
    if not c.apply:
        c.write("POST", "attachment/", payload, target=_label(item),
                files={"attachment": (name, None)})
        return
    with path.open("rb") as fo:
        c.write("POST", "attachment/", payload, target=_label(item),
                files={"attachment": (name, fo)})


def status(c, a):
    item = resolve.stock(c, a.ref)
    code = validate.stock_status_code(a.status)
    if item.get("status") == code:
        # The server writes no tracking entry, and so drops the note, when
        # the status is unchanged (seen 2026-11-07).
        print(f"no change: {_label(item)} already {item.get('status_text')}"
              + ("; the note is not recorded without a status change" if a.notes else ""))
        return
    # change_status rather than a PATCH of the item, so that the change is
    # written to the item's tracking history with the note.
    payload = {"items": [item["pk"]], "status": code, "note": a.notes or ""}
    c.write("POST", "stock/change_status/", payload,
            target=f"{_label(item)}: {item.get('status_text')} -> "
                   f"{validate.STOCK_STATUS_TEXT[code]}",
            record_url=f"stock/{item['pk']}/")


def set_batch(c, a):
    item = resolve.stock(c, a.ref)
    code = validate.check_batch_assign(item, a.batch)
    if code is None:
        print(f"no change: {_label(item)} already carries {item.get('batch')}")
        return
    c.write("PATCH", f"stock/{item['pk']}/", {"batch": code},
            target=f"{_label(item)}, {item.get('purchase_order_reference') or 'no PO'}: "
                   f"batch '' -> {code}",
            record_url=f"stock/{item['pk']}/", context={"item": item})


def set_notes(c, a):
    item = resolve.stock(c, a.ref)
    text = validate.check_notes(item.get("notes"), a.notes)
    if text is None:
        print(f"no change: {_label(item)} notes already read as given")
        return
    print(f"current: {item.get('notes') or ''}")
    c.write("PATCH", f"stock/{item['pk']}/", {"notes": text},
            target=f"{_label(item)}: notes replaced",
            record_url=f"stock/{item['pk']}/")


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
            target=f"{_label(item)}: {a.quantity:g} of "
                   f"{float(item.get('quantity') or 0):g} into a new item at "
                   f"{loc.get('pathstring') or loc.get('name')}",
            record_url=f"stock/{item['pk']}/")


def move(c, a):
    item = resolve.stock(c, a.ref)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    if not validate.check_stock_move(item, loc):
        print(f"no change: {_label(item)} is already at "
              f"{loc.get('pathstring') or loc.get('name')}")
        return
    payload = {"items": [{"pk": item["pk"], "quantity": float(item["quantity"])}],
               "location": loc["pk"], "notes": a.notes}
    c.write("POST", "stock/transfer/", payload,
            target=f"{_label(item)}: {float(item['quantity']):g} from "
                   f"{(item.get('location_detail') or {}).get('pathstring')} to "
                   f"{loc.get('pathstring') or loc.get('name')}",
            record_url=f"stock/{item['pk']}/")


def set_supplier_part(c, a):
    item = resolve.stock(c, a.ref)
    sup = resolve.company(c, a.supplier)["pk"] if a.supplier else None
    sp = resolve.supplier_part(c, a.supplier_part, supplier_pk=sup)
    if validate.check_supplier_part_assign(item, sp) is None:
        print(f"no change: {_label(item)} already links supplier part {sp.get('SKU')!r}")
        return
    # Stock entered before its supplier part existed has no link; this
    # records where it came from.
    c.write("PATCH", f"stock/{item['pk']}/", {"supplier_part": sp["pk"]},
            target=f"{_label(item)}: supplier part -> {sp.get('SKU')!r} "
                   f"(pk {sp['pk']}, supplier {sp.get('supplier')})",
            record_url=f"stock/{item['pk']}/")


def label(c, a):
    """The server renders the label from its own template, so the QR code
    and layout are the ones the web UI prints. The PDF is kept locally and
    only goes to a printer when one is named."""
    items = [resolve.stock(c, r) for r in a.refs]
    templates = c.list("label/template/", limit=200, model_type="stockitem")
    if not a.template:
        table(templates, [("pk", "pk", 4), ("name", "name", 40),
                          ("enabled", lambda r: "yes" if r.get("enabled") else "no"),
                          ("width", "width"), ("height", "height")])
        return
    tpl = validate.pick_label_template(templates, a.template)
    queues = subprocess.run(["lpstat", "-e"], capture_output=True,
                            text=True).stdout.split() if a.printer else []
    validate.check_printer(a.printer, queues)
    pks = validate.unique_pks([i["pk"] for i in items])
    payload = {"template": tpl["pk"], "plugin": "inventreelabel", "items": pks}
    target = (f"{len(pks)} label(s), template {tpl['name']!r}: "
              + "; ".join(_label(i) for i in items)
              + (f"; print on {a.printer}" if a.printer else "; PDF only"))
    resp = c.write("POST", "label/print/", payload, target=target)
    if resp is None:
        return
    for _ in range(30):
        if resp.get("complete") or resp.get("output"):
            break
        time.sleep(1)
        resp = c.get(f"data-output/{resp['pk']}/")
    if not resp.get("output"):
        raise CliError(f"label output {resp.get('pk')} has no file: "
                       f"{resp.get('errors') or 'not complete after 30 s'}")
    out = Path(a.output or f"stock-labels_{'-'.join(str(p) for p in pks)}.pdf")
    c.download(resp["output"], out)
    print(f"wrote {out}")
    if a.printer:
        subprocess.run(["lp", "-d", a.printer, str(out)], check=True)
