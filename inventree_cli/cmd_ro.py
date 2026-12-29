"""Return orders: stock a customer sends back."""

from . import common, resolve, validate
from .cmd_stock.shared import label_of, place
from .output import changes, emit_json, kv, no_change, table
from .output import quantity as qty

COLS = [("pk", "pk", 6), ("ref", "reference", 10), ("customer", "customer_name", 24),
        ("status", "status_text", 12), ("created", "creation_date"),
        ("target", "target_date"), ("complete", "complete_date"),
        ("lines", "line_items"), ("customer ref", "customer_reference", 24)]

LINE_COLS = [("pk", "pk", 6), ("stock", "item"),
             ("serial", lambda r: (r.get("item_detail") or {}).get("serial"), 12),
             ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
             ("qty", "quantity"), ("received", "received_date"), ("notes", "notes", 40)]


def register(sub, flags):
    p = sub.add_parser("ro", help="return orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[flags], help="list return orders")
    x.add_argument("--open", action="store_true", help="Pending, In Progress or On Hold")
    x.add_argument("--customer", help="pk or name")
    x = s.add_parser("show", parents=[flags], help="one order with its lines")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[flags], help="create a Pending return order (write)")
    x.add_argument("--customer", required=True, help="pk or whole name")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--description", default="")
    x.add_argument("--customer-reference", default="")
    x.add_argument("--responsible",
                   help="group responsible for the order, or user:<name>; default: the "
                        "configured owner, else the token's user")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("add-line", parents=[flags],
                     help="add an item the customer holds (write)")
    x.add_argument("ref")
    x.add_argument("--item", required=True, help="stock serial or pk")
    x.add_argument("--quantity", type=validate.finite_number, help="default: all of it")
    x.add_argument("--notes", default="")
    x = s.add_parser("add-extra", parents=[flags], help="add a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--reference", required=True, help="line description")
    x.add_argument("--quantity", required=True, type=validate.finite_number)
    x.add_argument("--price", type=validate.finite_number,
                   help="price of one; may be left out until it is known; below zero for a "
                        "credit")
    x.add_argument("--currency", help="default: the order's currency (its own, or its "
                                      "customer's), else the configured one")
    x = s.add_parser("set", parents=[flags], help="change header fields (write)")
    x.add_argument("ref")
    x.add_argument("--description")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--customer-reference")
    common.clear_arg(x, "ro.set")
    for verb, text in (("issue", "Pending or On Hold -> In Progress"),
                       ("hold", "put an order on hold"),
                       ("complete", "complete an order, when received in full or with "
                                    "--accept-short")):
        x = s.add_parser(verb, parents=[flags], help=f"{text} (write)")
        x.add_argument("ref")
        if verb == "complete":
            common.accept_short_arg(x, "received")
    x = s.add_parser("receive", parents=[flags],
                     help="receive a return order line back into stock; with no order "
                          "use `stock return` (write)")
    x.description = "Receive a return order line back into stock. With no order use " \
                    "`stock return`."
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="line pk, as `ro show` lists it")
    x.add_argument("--location", required=True, help="pk, name or path")
    x.add_argument("--status", default="quarantined",
                   help="stock status, default quarantined")
    x.add_argument("--notes", default="")
    x = s.add_parser("attach", parents=[flags], help="upload a file to an order (write)")
    x.add_argument("ref")
    common.attach_parser(x)
    common.attachments_parser(s, flags)
    common.notes_parser(s, flags)
    x = s.add_parser("pdf", parents=[flags], help="save the order PDF (write)")
    x.add_argument("ref")
    common.pdf_parser(x)
    return s


def run(c, a):
    VERBS[a.verb](c, a)


def _label(ro):
    return f"RO {ro['reference']} ({ro.get('status_text')})"


LINE_DETAIL = {"item_detail": "true", "part_detail": "true"}


def _lines(c, ro):
    """Every line of the order, for a check to decide on. The server
    completes a return order without looking at its lines (1.7.7 source,
    2026-12-25), so a check that saw part of them would complete it short."""
    return c.list_all("order/ro-line/", order=ro["pk"], **LINE_DETAIL)


def _extras(c, ro, lines) -> list[dict]:
    """The extra lines of an order that has no other line, which is when
    they decide something."""
    return [] if lines else c.list_all("order/ro-extra-line/", order=ro["pk"])


def list_(c, a):
    params = {"customer_detail": "true"}
    if a.customer is not None:
        params["customer"] = resolve.company(c, a.customer)["pk"]
    if a.open:
        params["outstanding"] = "true"
    rows = c.list("order/ro/", limit=a.limit, ordering="-reference", **params)
    for r in rows:
        r["customer_name"] = (r.get("customer_detail") or {}).get("name")
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def show(c, a):
    ro = resolve.ro(c, a.ref)
    lines = c.list("order/ro-line/", limit=a.limit, order=ro["pk"], **LINE_DETAIL)
    extra = c.list("order/ro-extra-line/", limit=a.limit, order=ro["pk"])
    if a.json:
        return emit_json({**ro, "lines": lines, "extra_lines": extra})
    customer = common.customer_of(c, ro)
    kv(ro, [("pk", "pk"), ("reference", "reference"),
            ("customer", lambda r: f"{r.get('customer')} {customer.get('name') or ''}"),
            ("customer ref", "customer_reference"), ("status", "status_text"),
            ("created", "creation_date"), ("issued", "issue_date"),
            ("target", "target_date"), ("complete", "complete_date"),
            ("description", "description")])
    print("lines:")
    table(lines, LINE_COLS, a.wide)
    common.extra_lines(extra, a.wide)


def create(c, a):
    common.check_enabled(c, "RETURNORDER_ENABLED", "return orders")
    customer = resolve.company(c, a.customer, whole=True)
    validate.check_so_create(customer, a.target)
    ref = common.next_reference(c, "order/ro/", a.reference, "RO")
    payload = {"customer": customer["pk"], "reference": ref,
               "description": a.description.strip(),
               "customer_reference": a.customer_reference.strip(),
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if a.target:
        payload["target_date"] = a.target
    c.write("POST", "order/ro/", payload,
            target=f"new RO {ref} for {customer['name']} (pk {customer['pk']})"
                   + validate.past_note(a.target),
            context={"customer": customer})


def add_line(c, a):
    ro = resolve.ro(c, a.ref)
    item = resolve.stock(c, a.item)
    quantity = validate.check_ro_add_line(ro, item, a.quantity, _lines(c, ro))
    c.write("POST", "order/ro-line/",
            {"order": ro["pk"], "item": item["pk"], "quantity": quantity,
             "notes": a.notes},
            target=f"{_label(ro)}: {qty(quantity)} of {label_of(item)}",
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro, "item": item})


def add_extra(c, a):
    ro = resolve.ro(c, a.ref)
    common.check_correctable(c, "ro", ro)
    validate.check_ro_extra(ro, a.quantity, a.price, a.currency)
    customer = common.credited(c, ro, a.price)
    price = common.price_fields(c, a, "price", order=ro, company=customer)
    currency = price.get("price_currency")
    payload = {"order": ro["pk"], "reference": a.reference, "quantity": a.quantity, **price}
    c.write("POST", "order/ro-extra-line/", payload,
            target=f"{_label(ro)}: extra line {a.reference!r} x {qty(a.quantity)} "
                   + validate.cost_text(a.price, currency)
                   + validate.credit_note(ro, a.price, a.quantity, currency, company=customer),
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro})


def set_(c, a):
    clear = common.cleared(a)
    ro = resolve.ro(c, a.ref)
    payload = validate.check_field_changes(ro, {
        "description": a.description, "customer_reference": a.customer_reference,
        "target_date": validate.new_target(ro, a.target)}, clear)
    if payload is None:
        no_change(f"{ro['reference']} already reads as given")
        return
    common.check_correctable(c, "ro", ro)
    changes(ro, payload)
    c.write("PATCH", f"order/ro/{ro['pk']}/", payload,
            target=f"{_label(ro)}: " + validate.fields_text(payload, clear)
                   + validate.past_note(payload.get("target_date")),
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro})


def _action(c, ro, action: str, target: str, final: str | None = None):
    c.write("POST", f"order/ro/{ro['pk']}/{action}/", {}, target=target, final=final,
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro})


def issue(c, a):
    ro = resolve.ro(c, a.ref)
    lines = _lines(c, ro)
    validate.check_ro_issue(ro, lines, _extras(c, ro, lines))
    _action(c, ro, "issue", f"{_label(ro)} -> In Progress{common.reissued(ro)}")


def hold(c, a):
    ro = resolve.ro(c, a.ref)
    common.hold(c, "order/ro/", ro, validate.RO_HOLDABLE, validate.RO_STATUS, "return order",
                _label(ro), {"ro": ro})


def complete(c, a):
    ro = resolve.ro(c, a.ref)
    lines = _lines(c, ro)
    short = validate.check_ro_complete(ro, lines, _extras(c, ro, lines), a.accept_short)
    common.say_short(a, short)
    _action(c, ro, "complete", f"{_label(ro)} -> Complete{validate.short_note(short)}",
            final=validate.ORDER_CLOSED)


def receive(c, a):
    ro = resolve.ro(c, a.ref)
    line = resolve.line(c, _lines(c, ro), a.line, "line", ro["reference"])
    item = c.get(f"stock/{line['item']}/")
    validate.check_ro_receive(ro, line, item)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    status = common.stock_status_code(c, a.status)
    lost = common.returned_allocations(c, item, line["quantity"])
    c.write("POST", f"order/ro/{ro['pk']}/receive/",
            {"items": [{"item": line["pk"], "status": status}], "location": loc["pk"],
             "note": a.notes},
            target=f"{_label(ro)}: line {line['pk']}, {qty(line['quantity'])} of "
                   f"{label_of(item)} into {place(loc)}, "
                   f"status {a.status.strip().lower()}",
            record_url=f"stock/{item['pk']}/",
            created=lambda: common.split_from(c, item["pk"]),
            context={"ro": ro, "line": line, "item": item, "location": loc}, **lost)


def pdf(c, a):
    ro = resolve.ro(c, a.ref)
    common.pdf(c, a, "returnorder", ro["pk"], "InvenTree Return Order", f"RO {ro['reference']}",
               f"ReturnOrder-{ro['reference']}", {"ro": ro}, name=ro["reference"])


def set_notes(c, a):
    ro = resolve.ro(c, a.ref)
    common.set_notes(c, a, "order.returnorder", ro["pk"], f"RO {ro['reference']}", {"ro": ro})


def attachments(c, a):
    ro = resolve.ro(c, a.ref)
    common.attachments(c, a, "returnorder", ro["pk"], f"RO {ro['reference']}")


def attach(c, a):
    ro = resolve.ro(c, a.ref)
    common.attach(c, a, "returnorder", ro["pk"], f"RO {ro['reference']}",
                  context={"ro": ro})


VERBS = {
    "list": list_, "show": show, "create": create, "add-line": add_line,
    "add-extra": add_extra, "set": set_, "issue": issue, "hold": hold,
    "receive": receive, "complete": complete, "attach": attach, "attachments": attachments,
    "set-notes": set_notes, "pdf": pdf,
}
