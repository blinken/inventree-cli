import time
from pathlib import Path

from . import CliError, common, resolve, validate
from .output import emit_json, kv, table

COLS = [("pk", "pk", 6), ("ref", "reference", 9), ("supplier", "supplier_name", 24),
        ("status", "status_text", 10), ("created", "creation_date"),
        ("target", "target_date"), ("complete", "complete_date"),
        ("lines", lambda r: f"{r.get('completed_lines')}/{r.get('line_items')}"),
        ("description", "description", 50)]

LINE_COLS = [("pk", "pk", 6), ("sku", "sku", 24), ("part", "internal_part_name", 30),
             ("qty", "quantity"), ("received", "received"),
             ("price", lambda r: f"{r.get('purchase_price')} {r.get('purchase_price_currency') or ''}"),
             ("target", "target_date"), ("notes", "notes", 40)]


def register(sub, flags):
    p = sub.add_parser("po", help="purchase orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[flags], help="list purchase orders")
    x.add_argument("--open", action="store_true", help="Pending, Placed, On Hold")
    x.add_argument("--no-target-date", action="store_true")
    x.add_argument("--late", action="store_true",
                   help="completed after target, or open and past target")
    x.add_argument("--supplier")
    x.add_argument("--since", help="created on or after YYYY-MM-DD")
    x = s.add_parser("show", parents=[flags], help="one order with its lines")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[flags], help="create a Pending order (write)")
    x.add_argument("--supplier", required=True, help="pk or name")
    x.add_argument("--target", help="required-by date YYYY-MM-DD")
    x.add_argument("--reference", help="default: next in sequence")
    x.add_argument("--description", default="")
    x.add_argument("--supplier-reference", default="")
    x.add_argument("--currency", help="order currency, e.g. EUR")
    x.add_argument("--project-code", help="project code pk")
    x.add_argument("--responsible",
                   help="owner group responsible for the order; default: the "
                        "configured group, else the token's user")
    x = s.add_parser("add-line", parents=[flags], help="add a supplier-part line (write)")
    x.add_argument("ref")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--price", required=True, type=float)
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    x.add_argument("--notes", default="")
    x = s.add_parser("add-extra", parents=[flags], help="add a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--reference", required=True, help="line description")
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--price", required=True, type=float)
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    x = s.add_parser("set", parents=[flags], help="change header fields (write)")
    x.add_argument("ref")
    x.add_argument("--description")
    x.add_argument("--supplier-reference")
    x.add_argument("--currency", help="order currency, e.g. USD")
    x.add_argument("--responsible", help="owner group, by exact name")
    x.add_argument("--address", type=int,
                   help="pk of the supplier's address the order prints "
                        "(company show lists them)")
    x.add_argument("--target", help="required-by date YYYY-MM-DD")
    x = s.add_parser("set-line", parents=[flags], help="change a line's price or notes (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="line pk or SKU")
    x.add_argument("--price", type=float)
    x.add_argument("--currency")
    x.add_argument("--notes")
    x.add_argument("--quantity", type=float)
    x.add_argument("--target", help="required-by date YYYY-MM-DD")
    x = s.add_parser("issue", parents=[flags], help="Pending -> Placed (write)")
    x.add_argument("ref")
    x = s.add_parser("pdf", parents=[flags],
                     help="render the order on its report template and save the PDF (write)")
    x.add_argument("ref")
    x.add_argument("--template", default="InvenTree Purchase Order",
                   help="report template name or pk")
    x.add_argument("-o", "--output", help="PDF to write (default: PurchaseOrder-<ref>.pdf)")
    x = s.add_parser("complete", parents=[flags], help="Placed -> Complete when fully received (write)")
    x.add_argument("ref")
    common.attachments_parser(s, flags)
    common.notes_parser(s, flags)
    x = s.add_parser("attach", parents=[flags],
                     help="upload a supplier document to an order (write)")
    x.add_argument("ref")
    x.add_argument("file")
    x.add_argument("--comment", default="")
    x.add_argument("--as", dest="upload_name", help="filename to store under")
    x = s.add_parser("receive", parents=[flags],
                     help="receive one stock item against a line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="line pk or SKU")
    x.add_argument("--quantity", required=True, type=float,
                   help="in the line's units (packs, where the supplier part has a pack quantity)")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--batch", help="your own batch code")
    x.add_argument("--lot", help="manufacturer's date or lot code as marked; "
                                 "goes in the batch field")
    x.add_argument("--serials", help="comma-separated, one per unit, for a trackable part")
    x.add_argument("--status", default="ok", help="stock status, default ok")
    x = s.add_parser("hold", parents=[flags], help="put an order on hold (write)")
    x.add_argument("ref")
    x = s.add_parser("set-extra", parents=[flags], help="change a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, type=int, help="extra line pk")
    x.add_argument("--reference")
    x.add_argument("--quantity", type=float)
    x.add_argument("--price", type=float)
    x.add_argument("--currency")
    x.add_argument("--notes")
    return s


def _lines(c, po):
    return (c.list("order/po-line/", limit=200, order=po["pk"]),
            c.list("order/po-extra-line/", limit=200, order=po["pk"]))


def _line(c, po, ref):
    lines, _ = _lines(c, po)
    match = [ln for ln in lines
             if str(ln.get("pk")) == ref or ln.get("sku") == ref]
    if len(match) != 1:
        raise CliError(f"{len(match)} lines on {po['reference']} match {ref!r}")
    return match[0]


def _label(po):
    return f"PO {po['reference']} ({po.get('supplier_name')}, {po.get('status_text')})"


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    params = {}
    if a.supplier:
        params["supplier"] = resolve.company(c, a.supplier)["pk"]
    rows = c.list("order/po/", limit=a.limit, ordering="-reference", **params)
    if a.open:
        rows = [r for r in rows if r.get("status") in validate.PO_OPEN]
    if a.no_target_date:
        rows = [r for r in rows if not r.get("target_date")]
    if a.late:
        rows = [r for r in rows if _late(r)]
    if a.since:
        rows = [r for r in rows if (r.get("creation_date") or "") >= a.since]
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def show(c, a):
    po = resolve.po(c, a.ref)
    lines, extra = _lines(c, po)
    if a.json:
        return emit_json({**po, "lines": lines, "extra_lines": extra})
    kv(po, [("pk", "pk"), ("reference", "reference"),
            ("supplier", lambda r: f"{r.get('supplier')} {r.get('supplier_name')}"),
            ("supplier ref", "supplier_reference"), ("status", "status_text"),
            ("created", "creation_date"), ("issued", "issue_date"),
            ("target", "target_date"), ("complete", "complete_date"),
            ("currency", "order_currency"), ("total", "total_price"),
            ("project", "project_code_label"), ("description", "description")])
    print("lines:")
    table(lines, LINE_COLS, a.wide)
    atts = c.list("attachment/", limit=100, model_type="purchaseorder",
                  model_id=po["pk"])
    if atts:
        print(f"attachments ({len(atts)}):")
        for at in atts:
            print(f"  {at.get('pk')}  {at.get('filename')}  {at.get('comment') or ''}")
    if extra:
        print("extra lines:")
        table(extra, [("pk", "pk", 6), ("reference", "reference", 40),
                      ("qty", "quantity"), ("price", "price"),
                      ("currency", "price_currency")], a.wide)


def create(c, a):
    sup = resolve.company(c, a.supplier)
    validate.check_po_create(sup, a.target)
    ref = a.reference
    if not ref:
        opts = c.options("order/po/")
        ref = (opts.get("actions", {}).get("POST", {}).get("reference", {})
               .get("default"))
        if not ref:
            raise CliError("could not determine next PO reference; give --reference")
    if c.list("order/po/", limit=5, reference=ref):
        raise CliError(f"PO reference {ref} already exists")
    payload = {"supplier": sup["pk"], "reference": ref,
               "target_date": a.target, "description": a.description,
               "supplier_reference": a.supplier_reference,
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if not a.target:
        del payload["target_date"]
    if a.currency:
        payload["order_currency"] = a.currency
    if a.project_code:
        payload["project_code"] = int(a.project_code)
    c.write("POST", "order/po/", payload,
            target=f"new PO {ref} for {sup['name']} (pk {sup['pk']})",
            context={"supplier": sup})


def add_line(c, a):
    po = resolve.po(c, a.ref)
    sp = resolve.supplier_part(c, a.supplier_part, supplier_pk=po["supplier"])
    validate.check_po_add_line(po, sp, a.quantity)
    if a.price < 0:
        raise CliError("price must not be negative")
    payload = {"order": po["pk"], "part": sp["pk"], "quantity": a.quantity,
               "purchase_price": a.price,
               "purchase_price_currency": a.currency or c.config.currency,
               "notes": a.notes,
               # else the server adds the quantity to a like line and drops
               # this price and note. Repricing is off by default on a new
               # line, unlike a PATCH (1.7.7 source, 2026-12-22)
               "auto_pricing": False, "merge_items": False}
    if not payload["purchase_price_currency"]:
        del payload["purchase_price_currency"]
    c.write("POST", "order/po-line/", payload,
            target=f"{_label(po)}: line {sp.get('SKU')} x {a.quantity:g}",
            record_url=f"order/po/{po['pk']}/")


def add_extra(c, a):
    po = resolve.po(c, a.ref)
    validate.check_po_add_line(po, None, a.quantity)
    if a.price < 0:
        raise CliError("price must not be negative")
    payload = {"order": po["pk"], "reference": a.reference,
               "quantity": a.quantity, "price": a.price,
               "price_currency": a.currency or c.config.currency}
    if not payload["price_currency"]:
        del payload["price_currency"]
    c.write("POST", "order/po-extra-line/", payload,
            target=f"{_label(po)}: extra line {a.reference!r}",
            record_url=f"order/po/{po['pk']}/")


def set_(c, a):
    po = resolve.po(c, a.ref)
    owner = (resolve.group_owner(c, a.responsible)["pk"]
             if a.responsible else None)
    address = None
    if a.address is not None:
        address = c.get_or_none(f"company/address/{a.address}/")
        if address is None:
            raise CliError(f"no company address with pk {a.address}")
    payload = validate.check_po_set(po, a.description, a.supplier_reference,
                                    a.currency, owner, address, a.target)
    if payload is None:
        return print(f"{_label(po)}: unchanged")
    for key in payload:
        print(f"current: {key} = {po.get(key)!r}")
    c.write("PATCH", f"order/po/{po['pk']}/", payload, target=_label(po),
            record_url=f"order/po/{po['pk']}/", context={"po": po})


def set_line(c, a):
    po = resolve.po(c, a.ref)
    line = _line(c, po, a.line)
    payload = validate.check_po_set_line(po, line, a.price, a.currency, a.notes,
                                         a.quantity, a.target)
    if payload is None:
        return print(f"{_label(po)}: line {line['pk']} unchanged")
    for key in payload:
        print(f"current: {key} = {line.get(key)!r}")
    # The server refuses a line PATCH that omits the order or the
    # supplier part, so the line's own values are sent back unchanged.
    # A PATCH that does not say otherwise has the server recalculate the
    # price from the supplier's price breaks (1.7.7 source, 2026-12-22).
    payload = {"order": po["pk"], "part": line["part"], "auto_pricing": False, **payload}
    c.write("PATCH", f"order/po-line/{line['pk']}/", payload,
            target=f"{_label(po)}: line {line['pk']} {line.get('sku')}",
            record_url=f"order/po-line/{line['pk']}/",
            context={"po": po, "line": line})


def issue(c, a):
    po = resolve.po(c, a.ref)
    lines, extra = _lines(c, po)
    validate.check_po_issue(po, lines, extra)
    c.write("POST", f"order/po/{po['pk']}/issue/", {},
            target=f"{_label(po)} -> Placed",
            record_url=f"order/po/{po['pk']}/", context={"po": po})


def pdf(c, a):
    # The server renders the order on its report template and keeps a
    # copy attached to the order, which is why this is a write.
    po = resolve.po(c, a.ref)
    templates = c.list("report/template/", limit=200, model_type="purchaseorder")
    tpl = validate.pick_label_template(templates, a.template, "report")

    def attached():
        return {x["pk"] for x in c.list("attachment/", limit=200,
                                        model_type="purchaseorder",
                                        model_id=po["pk"])}
    before = attached()
    resp = c.write("POST", "report/print/",
                   {"template": tpl["pk"], "items": [po["pk"]]},
                   target=f"{_label(po)}: PDF on template {tpl['name']!r}",
                   context={"po": po})
    if resp is None:
        return
    out = Path(a.output or f"PurchaseOrder-{po['reference']}.pdf")
    common.fetch_output(c, resp, out, "report")
    # The copy on the order is the point-in-time snapshot of what was
    # issued. The template normally attaches it; where it has not,
    # the saved file is attached so the snapshot always exists.
    new = attached() - before
    if new:
        print(f"attached to {po['reference']} by the server: attachment "
              f"{', '.join(str(p) for p in sorted(new))}")
    else:
        stamp = time.strftime("%Y-%m-%d")
        with out.open("rb") as fo:
            c.write("POST", "attachment/",
                    {"model_type": "purchaseorder", "model_id": po["pk"],
                     "comment": f"Order as rendered {stamp}"},
                    target=_label(po), context={"po": po},
                    files={"attachment": (f"PurchaseOrder-{po['reference']}_{stamp}.pdf", fo)})


def complete(c, a):
    po = resolve.po(c, a.ref)
    lines, _ = _lines(c, po)
    validate.check_po_complete(po, lines)
    c.write("POST", f"order/po/{po['pk']}/complete/",
            {"accept_incomplete": False},
            target=f"{_label(po)} -> Complete",
            record_url=f"order/po/{po['pk']}/")


def attach(c, a):
    po = resolve.po(c, a.ref)
    common.attach(c, a, "purchaseorder", po["pk"], _label(po), po["reference"])


def set_notes(c, a):
    po = resolve.po(c, a.ref)
    common.set_notes(c, a, "order.purchaseorder", po["pk"], f"PO {po['reference']}", {"po": po})


def attachments(c, a):
    po = resolve.po(c, a.ref)
    common.attachments(c, a, "purchaseorder", po["pk"], _label(po))


def receive(c, a):
    po = resolve.po(c, a.ref)
    line = _line(c, po, a.line)
    sp = c.get(f"company/part/{line['part']}/")
    part = c.get(f"part/{sp['part']}/")
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    status = common.stock_status_code(c, a.status)
    serials = validate.parse_serials(a.serials) if a.serials else None
    validate.check_po_receive(po, line, part, a.quantity, serials)
    code = validate.batch_text(a.batch, a.lot)
    pack = float(sp.get("pack_quantity_native") or 1)
    # The receive action is the one the web UI uses: it creates the
    # stock item and raises the line's received quantity together.
    item = {"line_item": line["pk"], "quantity": a.quantity,
            "location": loc["pk"], "batch_code": code, "status": status}
    if serials:
        if pack != 1:
            raise CliError("serialised receipt needs a supplier part with "
                           "a pack quantity of 1")
        validate.check_serials_free(
            serials, resolve.serial_holders(c, serials, part["pk"]))
        item["serial_numbers"] = ",".join(serials)
    payload = {"location": loc["pk"], "items": [item]}
    c.write("POST", f"order/po/{po['pk']}/receive/", payload,
            target=(f"{_label(po)}: line {line['pk']} {line.get('sku')}, "
                    f"{a.quantity:g} of {float(line.get('quantity') or 0):g} "
                    f"({a.quantity * pack:g} pieces of {part.get('name')}), "
                    + (f"serials {','.join(serials)}, " if serials else "")
                    + f"batch {code!r}, status {a.status.strip().lower()}, "
                    f"to {loc.get('pathstring') or loc.get('name')}"),
            record_url=f"order/po-line/{line['pk']}/",
            context={"po": po, "line": line, "part": part, "serials": serials})


def _late(r):
    t = r.get("target_date")
    if not t:
        return False
    if r.get("status") == 30:
        return (r.get("complete_date") or "") > t
    if r.get("status") in validate.PO_OPEN:
        return bool(r.get("overdue"))
    return False


def hold(c, a):
    po = resolve.po(c, a.ref)
    common.hold(c, "order/po/", po, {10, 20}, validate.PO_STATUS, "PO", _label(po),
                {"po": po})


def set_extra(c, a):
    po = resolve.po(c, a.ref)
    _, extra = _lines(c, po)
    hits = [ln for ln in extra if ln.get("pk") == a.line]
    if not hits:
        raise CliError(f"extra line {a.line} is not on {po['reference']}")
    validate.check_status(po, validate.PO_OPEN, validate.PO_STATUS, "PO", "editing a line")
    validate.check_price(a.price)
    if a.quantity is not None and a.quantity <= 0:
        raise CliError("quantity must be positive")
    payload = validate.check_field_changes(hits[0], {
        "reference": a.reference, "quantity": a.quantity, "price": a.price,
        "price_currency": a.currency, "notes": a.notes})
    if payload is None:
        return print(f"{_label(po)}: extra line {a.line} unchanged")
    for key in payload:
        print(f"current: {key} = {hits[0].get(key)!r}")
    c.write("PATCH", f"order/po-extra-line/{a.line}/", {"order": po["pk"], **payload},
            target=f"{_label(po)}: extra line {a.line}",
            record_url=f"order/po-extra-line/{a.line}/", context={"po": po})


VERBS = {
    "list": list_,
    "show": show,
    "create": create,
    "add-line": add_line,
    "add-extra": add_extra,
    "set": set_,
    "set-line": set_line,
    "issue": issue,
    "pdf": pdf,
    "complete": complete,
    "attach": attach,
    "attachments": attachments,
    "set-notes": set_notes,
    "receive": receive,
    "hold": hold,
    "set-extra": set_extra,
}
