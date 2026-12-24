"""Return orders: stock a customer sends back."""

from . import CliError, common, resolve, validate
from .output import emit_json, kv, table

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
    x.add_argument("--open", action="store_true")
    x.add_argument("--customer", help="pk or name")
    x = s.add_parser("show", parents=[flags], help="one order with its lines")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[flags], help="create a Pending return order (write)")
    x.add_argument("--customer", required=True, help="pk or name")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--description", default="")
    x.add_argument("--customer-reference", default="")
    x.add_argument("--responsible", help="owner group; default: the configured "
                                         "group, else the token's user")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("add-line", parents=[flags],
                     help="add an item the customer holds (write)")
    x.add_argument("ref")
    x.add_argument("--item", required=True, help="stock serial or pk")
    x.add_argument("--quantity", type=float, help="default: all of it")
    x.add_argument("--notes", default="")
    x = s.add_parser("add-extra", parents=[flags], help="add a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--reference", required=True, help="line description")
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--price", type=float)
    x.add_argument("--currency")
    x = s.add_parser("set", parents=[flags], help="change header fields (write)")
    x.add_argument("ref")
    x.add_argument("--description")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--customer-reference")
    for verb, text in (("issue", "Pending or On Hold -> In Progress"),
                       ("hold", "put an order on hold"),
                       ("complete", "complete a fully received order")):
        x = s.add_parser(verb, parents=[flags], help=f"{text} (write)")
        x.add_argument("ref")
    x = s.add_parser("receive", parents=[flags],
                     help="receive a return order line back into stock; with no order "
                          "use `stock return` (write)")
    x.description = "Receive a return order line back into stock. With no order use " \
                    "`stock return`."
    x.add_argument("ref")
    x.add_argument("--line", required=True, type=int, help="line pk")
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


def _lines(c, ro):
    return c.list("order/ro-line/", limit=200, order=ro["pk"], item_detail="true",
                  part_detail="true")


def list_(c, a):
    params = {"customer_detail": "true"}
    if a.customer:
        params["customer"] = resolve.company(c, a.customer)["pk"]
    if a.open:
        params["outstanding"] = "true"
    rows = c.list("order/ro/", limit=a.limit, ordering="-reference", **params)
    for r in rows:
        r["customer_name"] = (r.get("customer_detail") or {}).get("name")
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def show(c, a):
    ro = resolve.ro(c, a.ref)
    lines = _lines(c, ro)
    extra = c.list("order/ro-extra-line/", limit=200, order=ro["pk"])
    if a.json:
        return emit_json({**ro, "lines": lines, "extra_lines": extra})
    kv(ro, [("pk", "pk"), ("reference", "reference"), ("customer", "customer"),
            ("customer ref", "customer_reference"), ("status", "status_text"),
            ("created", "creation_date"), ("issued", "issue_date"),
            ("target", "target_date"), ("complete", "complete_date"),
            ("description", "description")])
    print("lines:")
    table(lines, LINE_COLS, a.wide)
    if extra:
        print("extra lines:")
        table(extra, [("pk", "pk", 6), ("reference", "reference", 40),
                      ("qty", "quantity"), ("price", "price")], a.wide)


def create(c, a):
    common.check_enabled(c, "RETURNORDER_ENABLED", "return orders")
    customer = resolve.company(c, a.customer)
    validate.check_so_create(customer, a.target)
    ref = a.reference or (c.options("order/ro/").get("actions", {}).get("POST", {})
                          .get("reference", {}).get("default"))
    if not ref:
        raise CliError("could not determine next RO reference; give --reference")
    if c.list("order/ro/", limit=5, reference=ref):
        raise CliError(f"RO reference {ref} already exists")
    payload = {"customer": customer["pk"], "reference": ref,
               "description": a.description.strip(),
               "customer_reference": a.customer_reference.strip(),
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if a.target:
        payload["target_date"] = a.target
    c.write("POST", "order/ro/", payload,
            target=f"new RO {ref} for {customer['name']} (pk {customer['pk']})",
            context={"customer": customer})


def add_line(c, a):
    ro = resolve.ro(c, a.ref)
    item = resolve.stock(c, a.item)
    quantity = validate.check_ro_add_line(ro, item, a.quantity, _lines(c, ro))
    c.write("POST", "order/ro-line/",
            {"order": ro["pk"], "item": item["pk"], "quantity": quantity,
             "notes": a.notes},
            target=f"{_label(ro)}: {quantity:g} of stock pk {item['pk']}",
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro, "item": item})


def add_extra(c, a):
    ro = resolve.ro(c, a.ref)
    validate.check_ro_extra(ro, a.quantity, a.price)
    payload = {"order": ro["pk"], "reference": a.reference, "quantity": a.quantity}
    if a.price is not None:
        payload["price"] = a.price
        if a.currency or c.config.currency:
            payload["price_currency"] = a.currency or c.config.currency
    c.write("POST", "order/ro-extra-line/", payload,
            target=f"{_label(ro)}: extra line {a.reference!r}",
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro})


def set_(c, a):
    ro = resolve.ro(c, a.ref)
    validate.check_ro_editable(ro)
    payload = validate.check_field_changes(ro, {
        "description": a.description, "customer_reference": a.customer_reference,
        "target_date": validate.check_not_past(a.target, "target date")})
    if payload is None:
        print(f"no change: {ro['reference']} already reads as given")
        return
    for k, v in payload.items():
        print(f"{k}: {ro.get(k)!r} -> {v!r}")
    c.write("PATCH", f"order/ro/{ro['pk']}/", payload,
            target=f"{_label(ro)}: " + ", ".join(payload),
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro})


def _action(c, ro, action: str, target: str):
    c.write("POST", f"order/ro/{ro['pk']}/{action}/", {}, target=target,
            record_url=f"order/ro/{ro['pk']}/", context={"ro": ro})


def issue(c, a):
    ro = resolve.ro(c, a.ref)
    validate.check_ro_issue(ro, _lines(c, ro))
    _action(c, ro, "issue", f"{_label(ro)} -> In Progress")


def hold(c, a):
    ro = resolve.ro(c, a.ref)
    common.hold(c, "order/ro/", ro, {10, 20}, validate.RO_STATUS, "return order",
                _label(ro), {"ro": ro})


def complete(c, a):
    ro = resolve.ro(c, a.ref)
    validate.check_ro_complete(ro, _lines(c, ro))
    _action(c, ro, "complete", f"{_label(ro)} -> Complete")


def receive(c, a):
    ro = resolve.ro(c, a.ref)
    hits = [line for line in _lines(c, ro) if line.get("pk") == a.line]
    if not hits:
        raise CliError(f"line {a.line} is not on {ro['reference']}")
    line = hits[0]
    item = c.get(f"stock/{line['item']}/")
    validate.check_ro_receive(ro, line, item)
    loc = resolve.location(c, a.location)
    validate.check_location(loc)
    status = common.stock_status_code(c, a.status)
    c.write("POST", f"order/ro/{ro['pk']}/receive/",
            {"items": [{"item": line["pk"], "status": status}], "location": loc["pk"],
             "note": a.notes},
            target=f"{_label(ro)}: line {line['pk']}, {float(line['quantity']):g} of "
                   f"stock pk {item['pk']} into {loc.get('pathstring') or loc.get('name')}, "
                   f"status {a.status.strip().lower()}",
            record_url=f"stock/{item['pk']}/",
            created=lambda: common.split_from(c, item["pk"]),
            context={"ro": ro, "line": line, "item": item, "location": loc})


def pdf(c, a):
    ro = resolve.ro(c, a.ref)
    common.pdf(c, a, "returnorder", ro["pk"], "InvenTree Return Order", f"RO {ro['reference']}",
               f"ReturnOrder-{ro['reference']}", {"ro": ro})


def set_notes(c, a):
    ro = resolve.ro(c, a.ref)
    common.set_notes(c, a, "order.returnorder", ro["pk"], f"RO {ro['reference']}", {"ro": ro})


def attachments(c, a):
    ro = resolve.ro(c, a.ref)
    common.attachments(c, a, "returnorder", ro["pk"], f"RO {ro['reference']}")


def attach(c, a):
    ro = resolve.ro(c, a.ref)
    common.attach(c, a, "returnorder", ro["pk"], f"RO {ro['reference']}")


VERBS = {
    "list": list_, "show": show, "create": create, "add-line": add_line,
    "add-extra": add_extra, "set": set_, "issue": issue, "hold": hold,
    "receive": receive, "complete": complete, "attach": attach, "attachments": attachments,
    "set-notes": set_notes, "pdf": pdf,
}
