"""`po`: purchase orders, their lines, goods receipt and the order PDF."""

from . import CliError, common, resolve, validate
from .cmd_stock.shared import place
from .output import changes, emit_json, kv, no_change, plain, printable, quantity, table


def _price(line: dict) -> str:
    price = line.get("purchase_price")
    if price is None:
        return ""
    return f"{plain(price)} {line.get('purchase_price_currency') or ''}".rstrip()


COLS = [("pk", "pk", 6), ("ref", "reference", 9), ("supplier", "supplier_name", 24),
        ("status", "status_text", 10), ("created", "creation_date"),
        ("target", "target_date"), ("complete", "complete_date"),
        ("lines", lambda r: f"{r.get('completed_lines')}/{r.get('line_items')}"),
        ("description", "description", 50)]

LINE_COLS = [("pk", "pk", 6), ("sku", "sku", 24), ("part", "internal_part_name", 30),
             ("qty", "quantity"), ("received", "received"), ("price", _price),
             ("target", "target_date"), ("notes", "notes", 40)]

REPORT = "InvenTree Purchase Order"

# The setting that has the server complete an order once it is received.
AUTO_COMPLETE = "settings/global/PURCHASEORDER_AUTO_COMPLETE/"

PRICE_HELP = "price of one; may be left out until it is known"
CURRENCY_HELP = ("default: the order's currency (its own, or its supplier's), else the "
                 "configured one")


def register(sub, flags):
    number = validate.finite_number
    p = sub.add_parser("po", help="purchase orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[flags], help="list purchase orders")
    x.add_argument("--open", action="store_true", help="Pending, Placed, On Hold")
    x.add_argument("--no-target-date", action="store_true", help="with no target date")
    x.add_argument("--late", action="store_true",
                   help="completed after target, or open and past target; every order "
                        "with a target date is searched, and --limit cuts what is shown")
    x.add_argument("--supplier", help="pk or name")
    x.add_argument("--since", help="created on or after YYYY-MM-DD")
    x = s.add_parser("show", parents=[flags], help="one order with its lines")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[flags], help="create a Pending order (write)")
    x.add_argument("--supplier", required=True, help="pk or whole name")
    x.add_argument("--target", help="required-by date YYYY-MM-DD")
    x.add_argument("--reference", help="default: next in sequence")
    x.add_argument("--description", default="")
    x.add_argument("--supplier-reference", default="",
                   help="the supplier's own number for the order")
    x.add_argument("--currency", help="order currency, e.g. EUR; default: the supplier's")
    x.add_argument("--project-code", help="project code, by its code or as pk:<n>")
    x.add_argument("--responsible",
                   help="group responsible for the order, or user:<name>; default: the "
                        "configured owner, else the token's user")
    x = s.add_parser("add-line", parents=[flags], help="add a supplier-part line (write)")
    x.add_argument("ref")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    x.add_argument("--quantity", required=True, type=number)
    x.add_argument("--price", type=number, help=PRICE_HELP)
    x.add_argument("--currency", help=CURRENCY_HELP)
    x.add_argument("--notes", default="")
    x = s.add_parser("add-extra", parents=[flags], help="add a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--reference", required=True, help="line description")
    x.add_argument("--quantity", required=True, type=number)
    x.add_argument("--price", type=number, help=f"{PRICE_HELP}; below zero for a credit")
    x.add_argument("--currency", help=CURRENCY_HELP)
    x = s.add_parser("set", parents=[flags], help="change header fields (write)")
    x.add_argument("ref")
    x.add_argument("--description")
    x.add_argument("--supplier-reference")
    x.add_argument("--currency", help="order currency, e.g. USD")
    x.add_argument("--responsible", help="group, by its whole name, or user:<name>")
    x.add_argument("--address", type=int,
                   help="pk of the supplier's address the order prints "
                        "(company show lists them)")
    x.add_argument("--target", help="required-by date YYYY-MM-DD")
    common.clear_arg(x, "po.set")
    x = s.add_parser("set-line", parents=[flags],
                     help="change a line's quantity, price, target date or notes (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True,
                   help="line pk or SKU; pk:<n> or sku:<SKU> says which")
    x.add_argument("--price", type=number)
    x.add_argument("--currency")
    x.add_argument("--notes")
    x.add_argument("--quantity", type=number)
    x.add_argument("--target", help="required-by date YYYY-MM-DD")
    common.clear_arg(x, "po.set-line")
    x = s.add_parser("issue", parents=[flags], help="Pending or On Hold -> Placed (write)")
    x.add_argument("ref")
    x = s.add_parser("pdf", parents=[flags],
                     help="render the order on its report template and save the PDF (write)")
    x.add_argument("ref")
    common.pdf_parser(x, REPORT)
    x = s.add_parser("complete", parents=[flags],
                     help="Placed -> Complete, when received in full or with --accept-short "
                          "(write)")
    x.add_argument("ref")
    common.accept_short_arg(x, "received")
    common.attachments_parser(s, flags)
    common.notes_parser(s, flags)
    x = s.add_parser("attach", parents=[flags],
                     help="upload a supplier document to an order (write)")
    x.add_argument("ref")
    common.attach_parser(x)
    x = s.add_parser("receive", parents=[flags],
                     help="receive one stock item against a line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True,
                   help="line pk or SKU; pk:<n> or sku:<SKU> says which")
    x.add_argument("--quantity", required=True, type=number,
                   help="in the line's units (packs, where the supplier part has a pack quantity)")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--batch", help="your own batch code")
    x.add_argument("--lot", help="manufacturer's date or lot code as marked; "
                                 "goes in the batch field")
    x.add_argument("--serials", help="comma-separated, one per piece, for a trackable part; "
                                     "without them it is received as one item")
    x.add_argument("--status", default="ok", help="stock status, default ok")
    x.add_argument("--allow-over", action="store_true",
                   help="receive more than was ordered, where the supplier delivered more")
    x = s.add_parser("hold", parents=[flags], help="put an order on hold (write)")
    x.add_argument("ref")
    x = s.add_parser("set-extra", parents=[flags], help="change a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="extra line pk")
    x.add_argument("--reference", help="line description")
    x.add_argument("--quantity", type=number)
    x.add_argument("--price", type=number)
    x.add_argument("--currency")
    x.add_argument("--notes")
    common.clear_arg(x, "po.set-extra")
    return s


def _lines(c, po) -> list[dict]:
    """Every line of the order. A line named, a receipt or a completion
    decided on the first 200 would pass over the rest."""
    return c.list_all("order/po-line/", order=po["pk"])


def _extras(c, po) -> list[dict]:
    return c.list_all("order/po-extra-line/", order=po["pk"])


def _line(c, po, lines: list[dict], ref: str) -> dict:
    return resolve.line(c, lines, ref, "line", po["reference"], sku_field="sku")


def _label(po):
    return f"PO {po['reference']} ({po.get('supplier_name')}, {po.get('status_text')})"


def _url(po) -> str:
    return f"order/po/{po['pk']}/"


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    params = {}
    if a.supplier is not None:
        params["supplier"] = resolve.company(c, a.supplier)["pk"]
    if a.open:
        params["outstanding"] = "true"
    if a.no_target_date:
        params["has_target_date"] = "false"
    elif a.late:
        params["has_target_date"] = "true"
    since = common.created_since(a.since, params)
    if a.late:
        # The server has no filter for "completed after its target date"
        # (API 570 schema, read 2026-12-25), so every order that has one is
        # read, and --limit cuts what is shown.
        rows = c.list_all("order/po/", ordering="-reference", **params)
    else:
        rows = c.list("order/po/", limit=a.limit, ordering="-reference", **params)
    # The answer is filtered again here: a server ignores a filter it does
    # not know and returns every order.
    if a.open:
        rows = [r for r in rows if r.get("status") in validate.PO_OPEN]
    if a.no_target_date:
        rows = [r for r in rows if not r.get("target_date")]
    if a.late:
        rows = [r for r in rows if validate.is_late(r, "complete_date", validate.PO_OPEN)]
    if since:
        rows = [r for r in rows if (r.get("creation_date") or "") >= since]
    if a.late:
        rows = c.cut(rows)
    if a.json:
        emit_json(rows)
    else:
        table(rows, COLS, a.wide)


def show(c, a):
    po = resolve.po(c, a.ref)
    lines, extra = _lines(c, po), _extras(c, po)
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
    atts = c.list("attachment/", limit=a.limit, model_type="purchaseorder",
                  model_id=po["pk"])
    if atts:
        common.attachment_lines(atts)
    common.extra_lines(extra, a.wide)


def create(c, a):
    common.check_enabled(c, "PURCHASEORDER_ENABLED", "purchase orders")
    sup = resolve.company(c, a.supplier, whole=True)
    target = validate.check_po_create(sup, a.target, currency=a.currency,
                                      reference=a.reference, responsible=a.responsible,
                                      description=a.description)
    ref = common.next_reference(c, "order/po/", a.reference, "PO")
    payload = {"supplier": sup["pk"], "reference": ref,
               **({} if target is None else {"target_date": target.isoformat()}),
               "description": a.description,
               "supplier_reference": a.supplier_reference,
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if a.currency is not None:
        payload["order_currency"] = a.currency
    code, on_code = common.project_code(c, a.project_code)
    if code:
        payload["project_code"] = code["pk"]
    c.write("POST", "order/po/", payload,
            target=f"new PO {ref} for {sup['name']} (pk {sup['pk']}){on_code}"
                   + validate.past_note(payload.get("target_date")),
            context={"supplier": sup, **({"project_code": code} if code else {})})


def add_line(c, a):
    po = resolve.po(c, a.ref)
    sp = resolve.supplier_part(c, a.supplier_part, supplier_pk=po["supplier"])
    validate.check_po_add_line(po, sp, a.quantity, a.price, a.currency)
    price = common.price_fields(c, a, "purchase_price", order=po)
    currency = price.get("purchase_price_currency")
    payload = {"order": po["pk"], "part": sp["pk"], "quantity": a.quantity, **price,
               "notes": a.notes,
               # else the server adds the quantity to a like line and drops
               # this price and note. Repricing is off by default on a new
               # line, unlike a PATCH (1.7.7 source, 2026-12-22)
               "auto_pricing": False, "merge_items": False}
    c.write("POST", "order/po-line/", payload,
            target=f"{_label(po)}: line {sp.get('SKU')} x {quantity(a.quantity)} "
                   + validate.cost_text(a.price, currency)
                   + validate.further_line_note(_lines(c, po), sp["pk"], a.quantity, a.price,
                                                currency, price_field="purchase_price"),
            record_url=_url(po), context={"po": po, "supplier_part": sp})


def add_extra(c, a):
    po = resolve.po(c, a.ref)
    validate.check_po_add_extra(po, a.reference, a.quantity, a.price, a.currency)
    common.check_correctable(c, "po", po)
    supplier = common.credited(c, po, a.price)
    price = common.price_fields(c, a, "price", order=po, company=supplier)
    currency = price.get("price_currency")
    c.write("POST", "order/po-extra-line/",
            {"order": po["pk"], "reference": a.reference, "quantity": a.quantity, **price},
            target=f"{_label(po)}: extra line {a.reference!r} x {quantity(a.quantity)} "
                   + validate.cost_text(a.price, currency)
                   + validate.credit_note(po, a.price, a.quantity, currency, company=supplier),
            record_url=_url(po), context={"po": po})


def set_(c, a):
    clear = common.cleared(a)
    po = resolve.po(c, a.ref)
    owner = (resolve.group_owner(c, a.responsible)["pk"]
             if a.responsible is not None else None)
    address = None
    if a.address is not None:
        address = c.get_or_none(f"company/address/{a.address}/")
        if address is None:
            raise CliError(f"no company address with pk {a.address}")
    payload = validate.check_po_set(po, a.description, a.supplier_reference,
                                    a.currency, owner, address, a.target, clear)
    if payload is None:
        return no_change(f"{_label(po)} already reads as given")
    common.check_correctable(c, "po", po)
    changes(po, payload)
    c.write("PATCH", _url(po), payload,
            target=f"{_label(po)}: {validate.fields_text(payload, clear, 'replace ')}"
                   + validate.past_note(payload.get("target_date")), record_url=_url(po),
            context={"po": po, **({"address": address} if address else {})})


def set_line(c, a):
    clear = common.cleared(a)
    po = resolve.po(c, a.ref)
    line = _line(c, po, _lines(c, po), a.line)
    payload = validate.check_po_set_line(po, line, a.price,
                                         common.changed_currency(c, a, po, line,
                                                                 "purchase_price"),
                                         a.notes, a.quantity, a.target, clear)
    named = f"{_label(po)}: line {line['pk']} {line.get('sku')}"
    if payload is None:
        return no_change(f"{named} already reads as given")
    common.check_correctable(c, "po", po)
    validate.check_po_line_part(po, line)
    changes(line, payload)
    # The server refuses a line PATCH that omits the order or the
    # supplier part, so the line's own values are sent back unchanged.
    # A PATCH that does not say otherwise has the server recalculate the
    # price from the supplier's price breaks (1.7.7 source, 2026-12-22).
    url = f"order/po-line/{line['pk']}/"
    c.write("PATCH", url,
            {"order": po["pk"], "part": line["part"], "auto_pricing": False, **payload},
            target=f"{named}: {validate.fields_text(payload, clear, 'replace ')}"
                   + validate.past_note(payload.get("target_date")), record_url=url,
            context={"po": po, "line": line})


def issue(c, a):
    po = resolve.po(c, a.ref)
    lines, extras = _lines(c, po), _extras(c, po)
    validate.check_po_issue(po, lines, extras)
    c.write("POST", f"{_url(po)}issue/", {},
            target=f"{_label(po)} -> Placed{common.reissued(po)}"
                   + validate.unpriced_note(lines, extras),
            record_url=_url(po), context={"po": po})


def pdf(c, a):
    po = resolve.po(c, a.ref)
    common.pdf(c, a, "purchaseorder", po["pk"], REPORT, _label(po),
               f"PurchaseOrder-{po['reference']}", {"po": po}, name=po["reference"])


def complete(c, a):
    po = resolve.po(c, a.ref)
    short = validate.check_po_complete(po, _lines(c, po), a.accept_short)
    common.say_short(a, short)
    c.write("POST", f"{_url(po)}complete/",
            {"accept_incomplete": bool(short)},
            target=f"{_label(po)} -> Complete{validate.short_note(short)}",
            record_url=_url(po), context={"po": po},
            final=validate.ORDER_CLOSED)


def attach(c, a):
    po = resolve.po(c, a.ref)
    common.attach(c, a, "purchaseorder", po["pk"], _label(po), po["reference"],
                  context={"po": po})


def set_notes(c, a):
    po = resolve.po(c, a.ref)
    common.set_notes(c, a, "order.purchaseorder", po["pk"], f"PO {po['reference']}", {"po": po})


def attachments(c, a):
    po = resolve.po(c, a.ref)
    common.attachments(c, a, "purchaseorder", po["pk"], _label(po))


def _completes(c, lines: list[dict], line: dict, received: float) -> bool:
    """Whether the server will complete the order within this receipt. Its
    setting is read only where the receipt leaves no line short."""
    if not validate.receipt_completes(lines, line, received):
        return False
    setting = c.get_or_none(AUTO_COMPLETE) or {}
    return validate.receipt_completes(lines, line, received, setting.get("value"))


def receive(c, a):
    po = resolve.po(c, a.ref)
    lines = _lines(c, po)
    line = _line(c, po, lines, a.line)
    validate.check_po_line_part(po, line)
    sp = c.get(f"company/part/{line['part']}/")
    part = c.get(f"part/{sp['part']}/")
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    status = common.stock_status_code(c, a.status)
    serials = validate.parse_serials(a.serials) if a.serials is not None else None
    for flag, given in (("--batch", a.batch), ("--lot", a.lot)):
        validate.check_given(flag, given)
    pack = float(sp.get("pack_quantity_native") or 1)
    of_an_item = [flag for flag, given in (("--serials", serials), ("--batch", a.batch),
                                           ("--lot", a.lot),
                                           ("--status", status != validate.STOCK_STATUS["ok"]))
                  if given]
    validate.check_po_receive(po, line, part, a.quantity, serials, pack=pack,
                              allow_over=a.allow_over, stock_flags=of_an_item)
    code = validate.batch_text(a.batch, a.lot)
    # The receive action is the one the web UI uses: it creates the
    # stock item and raises the line's received quantity together.
    item = {"line_item": line["pk"], "quantity": a.quantity,
            "location": loc["pk"], "batch_code": code, "status": status}
    if serials:
        validate.check_serials_free(
            serials, resolve.serial_holders(c, serials, part["pk"]))
        item["serial_numbers"] = ",".join(serials)
    payload = {"location": loc["pk"], "items": [item]}
    completes = ("; no line is then left to receive, so the server completes the order "
                 "(its setting PURCHASEORDER_AUTO_COMPLETE)"
                 if _completes(c, lines, line, a.quantity) else "")
    if serials:
        as_items = f", {validate.serials_text(serials)}"
    elif part.get("trackable"):
        as_items = (f", one item of {quantity(a.quantity * pack)} pieces, without serials "
                    "(`stock serialise` gives them later)")
    else:
        as_items = ""
    made = (f"{as_items}, batch {code!r}, status {a.status.strip().lower()}, to {place(loc)}")
    resp = c.write(
        "POST", f"{_url(po)}receive/", payload,
        target=(f"{_label(po)}: line {line['pk']} {line.get('sku')}, "
                + validate.receipt_text(line, part, a.quantity, pack)
                + (made if not part.get("virtual") else
                   f"; {part.get('name')} is virtual: the received quantity of the line rises "
                   "and no stock is made")
                + validate.inactive_note(part) + completes),
        # the order with the line: the receipt may complete it
        record_url=[f"order/po-line/{line['pk']}/", _url(po)],
        context={"po": po, "line": line, "part": part, "serials": serials,
                 "supplier_part": sp, "location": loc})
    if resp is None:
        return
    now = common.read_again(lambda: c.get(_url(po)), po["reference"])
    if now and now.get("status") != po.get("status"):
        print(printable(f"{po['reference']} is now {now.get('status_text')}"))


def hold(c, a):
    po = resolve.po(c, a.ref)
    common.hold(c, "order/po/", po, validate.PO_HOLDABLE, validate.PO_STATUS, "PO",
                _label(po), {"po": po})


def set_extra(c, a):
    clear = common.cleared(a)
    po = resolve.po(c, a.ref)
    line = resolve.line(c, _extras(c, po), a.line, "extra line", po["reference"])
    payload = validate.check_po_set_extra(po, line, a.reference, a.quantity, a.price,
                                          common.changed_currency(c, a, po, line, "price"),
                                          a.notes, clear)
    if payload is None:
        return no_change(f"{_label(po)}: extra line {line['pk']} already reads as given")
    common.check_correctable(c, "po", po)
    changes(line, payload)
    credit = ""
    if {"quantity", "price", "price_currency"} & set(payload):
        price, count, currency = ({**line, **payload}.get(k)
                                  for k in ("price", "quantity", "price_currency"))
        price = None if price is None else float(price)
        credit = validate.credit_note(po, price, count, currency, line=line,
                                      company=common.credited(c, po, price))
    url = f"order/po-extra-line/{line['pk']}/"
    c.write("PATCH", url, {"order": po["pk"], **payload},
            target=f"{_label(po)}: extra line {line['pk']} {line.get('reference')!r}: "
                   f"{validate.fields_text(payload, clear, 'replace ')}{credit}",
            record_url=url, context={"po": po, "line": line})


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
