import sys
import time

from . import CliError, resolve, validate
from . import common as common_steps
from .output import emit_json, kv, table

COLS = [("pk", "pk", 6), ("ref", "reference", 9), ("customer", "customer_name", 24),
        ("status", "status_text", 12), ("created", "creation_date"),
        ("target", "target_date"), ("shipped", "shipment_date"),
        ("lines", lambda r: f"{r.get('completed_lines')}/{r.get('line_items')}"),
        ("customer ref", "customer_reference", 24), ("project", "project_code_label", 36)]


def register(sub, common):
    p = sub.add_parser("so", help="sales orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common])
    x.add_argument("--open", action="store_true")
    x.add_argument("--customer", help="pk or name")
    x.add_argument("--late", action="store_true",
                   help="shipped after target, or open and past target")
    x = s.add_parser("show", parents=[common], help="one order with its lines")
    x.add_argument("ref")
    x = s.add_parser("set", parents=[common],
                     help="replace an order's description, target date or customer "
                          "reference (write)")
    x.add_argument("ref")
    x.add_argument("--description")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--customer-reference")
    x = s.add_parser("shipment-notes", parents=[common],
                     help="replace a shipment's notes (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    x.add_argument("--notes", required=True)
    x = s.add_parser("create", parents=[common], help="create a Pending sales order (write)")
    x.add_argument("--customer", required=True)
    x.add_argument("--target", help="target delivery date YYYY-MM-DD")
    x.add_argument("--description", default="")
    x.add_argument("--customer-reference", default="")
    x.add_argument("--project-code", help="project code label or pk")
    x.add_argument("--responsible", help="owner group; default: the configured "
                                         "group, else the token's user")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("add-line", parents=[common], help="add a part line (write)")
    x.add_argument("ref")
    x.add_argument("--part", required=True)
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--price", type=float, help="sale price per unit")
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    x = s.add_parser("issue", parents=[common], help="issue a Pending order (write)")
    x.add_argument("ref")
    x = s.add_parser("allocate", parents=[common],
                     help="allocate serialised stock to a line in a shipment (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="line pk, or the line's part")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--serials", help="comma-separated serials")
    g.add_argument("--stock", help="one unserialised item, by pk; needs --quantity")
    x.add_argument("--quantity", type=float, help="how much of --stock")
    x.add_argument("--shipment", default="1", help="shipment reference (default 1)")
    _concession_args(x)
    x = s.add_parser("shipment-set", parents=[common],
                     help="record a shipment's tracking number or delivery date (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    x.add_argument("--tracking", help="carrier tracking number")
    x.add_argument("--delivery-date", help="date of delivery YYYY-MM-DD, after despatch")
    x.add_argument("--invoice", help="invoice number")
    x.add_argument("--link", help="URL recorded on the shipment")
    x.add_argument("--address", type=int, help="pk of the customer's address")
    x = s.add_parser("shipment-check", parents=[common],
                     help="mark a shipment checked before despatch, or withdraw the "
                          "check (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    x.add_argument("--uncheck", action="store_true",
                   help="withdraw the check, e.g. before changing the allocation")
    x = s.add_parser("shipment-ship", parents=[common],
                     help="send a checked shipment: the stock goes to the customer and "
                          "this tool cannot undo it (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    x.add_argument("--date", required=True, help="date it was despatched YYYY-MM-DD")
    x.add_argument("--tracking", help="carrier tracking number, if not already recorded")
    x.add_argument("--no-tracking", action="store_true",
                   help="the shipment has no tracking number (collected, hand delivered)")
    x.add_argument("--delivery-date", help="date of delivery YYYY-MM-DD, if already known")
    _concession_args(x)
    x = s.add_parser("complete", parents=[common],
                     help="complete an order whose shipments are all sent (write)")
    x.add_argument("ref")
    x = s.add_parser("hold", parents=[common], help="put an order on hold (write)")
    x.add_argument("ref")
    x = s.add_parser("add-extra", parents=[common], help="add a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--reference", required=True, help="line description")
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--price", type=float)
    x.add_argument("--currency")
    for verb, text in (("set-line", "a part line"), ("set-extra", "a non-stock line")):
        x = s.add_parser(verb, parents=[common], help=f"change {text} (write)")
        x.add_argument("ref")
        x.add_argument("--line", required=True, help="line pk"
                       + (", or the line's part" if verb == "set-line" else ""))
        x.add_argument("--quantity", type=float)
        x.add_argument("--price", type=float)
        x.add_argument("--currency")
        x.add_argument("--notes")
        x.add_argument("--target", help="target date YYYY-MM-DD")
    x = s.add_parser("shipment-add", parents=[common],
                     help="add a shipment to an open order (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", help="shipment reference; default: the next number")
    x.add_argument("--tracking", help="carrier tracking number")
    x = s.add_parser("attach", parents=[common], help="upload a file to an order (write)")
    x.add_argument("ref")
    common_steps.attach_parser(x)
    common_steps.attachments_parser(s, common)
    common_steps.notes_parser(s, common)
    x = s.add_parser("pdf", parents=[common],
                     help="save the order PDF, or a shipment's packing list (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", help="render this shipment in place of the order")
    common_steps.pdf_parser(x)
    return s


def _concession_args(x):
    x.add_argument("--accept-status", help="release stock in this status (attention or "
                   "damaged) under a concession; needs --concession")
    x.add_argument("--concession", help="reference of the record that says why the "
                   "stock is released")


def _accepted(a) -> int | None:
    """The stock status code released under a concession, or None."""
    return validate.check_concession(a.accept_status, a.concession)


def _allocations(c, shipment):
    return c.list("order/so-allocation/", limit=500, shipment=shipment["pk"],
                  item_detail="true")


def _wait_sent(c, pk, tries=15, delay=2.0, sleep=time.sleep):
    """The server sends a shipment in a background task. Read the
    shipment until it shows a shipment date, or give up and say so."""
    for i in range(tries):
        sh = c.get(f"order/so/shipment/{pk}/")
        if sh.get("shipment_date"):
            return sh
        if i + 1 < tries:
            sleep(delay)
    return None


def _shipment(c, so, ref):
    ships = [s for s in c.list("order/so/shipment/", limit=50, order=so["pk"])
             if str(s.get("reference")) == str(ref).strip()]
    if len(ships) != 1:
        raise CliError(f"{so['reference']} has {len(ships)} shipment(s) with reference {ref!r}")
    return ships[0]


def _line(c, so, ref):
    lines = c.list("order/so-line/", limit=200, order=so["pk"])
    if ref.isdigit() or ref.startswith("pk:"):
        hits = [ln for ln in lines if ln["pk"] == int(ref.split(":")[-1])]
    else:
        part = resolve.part(c, ref)
        hits = [ln for ln in lines if ln["part"] == part["pk"]]
    if len(hits) != 1:
        raise CliError(f"{so['reference']} has {len(hits)} line(s) matching {ref!r}")
    return hits[0]


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    params = {"customer_detail": "true"}
    if a.customer:
        params["customer"] = resolve.company(c, a.customer)["pk"]
    if a.open:
        params["outstanding"] = "true"
    rows = c.list("order/so/", limit=a.limit, ordering="-reference", **params)
    for r in rows:
        r["customer_name"] = (r.get("customer_detail") or {}).get("name")
    if a.late:
        rows = [r for r in rows if validate.is_late(r, "shipment_date", {10, 15, 25})]
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def set_(c, a):
    so = resolve.so(c, a.ref)
    payload = validate.check_so_set(so, a.description, a.target,
                                    a.customer_reference)
    if not payload:
        print(f"no change: {so['reference']} already reads as given")
        return
    for k in payload:
        print(f"{k}: {so.get(k)!r} -> {payload[k]!r}")
    c.write("PATCH", f"order/so/{so['pk']}/", payload,
            target=f"SO {so['reference']}: " + ", ".join(payload),
            record_url=f"order/so/{so['pk']}/")


def create(c, a):
    cust = resolve.company(c, a.customer)
    validate.check_so_create(cust, a.target)
    ref = a.reference or (c.options("order/so/").get("actions", {}).get("POST", {})
                          .get("reference", {}).get("default"))
    if not ref:
        raise CliError("could not determine next SO reference; give --reference")
    if c.list("order/so/", limit=5, reference=ref):
        raise CliError(f"SO reference {ref} already exists")
    payload = {"customer": cust["pk"], "reference": ref, "target_date": a.target,
               "description": a.description.strip(),
               "customer_reference": a.customer_reference.strip(),
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if not a.target:
        del payload["target_date"]
    if a.project_code:
        codes = c.list("project-code/", limit=200)
        hits = [p for p in codes if str(p.get("pk")) == a.project_code
                or p.get("code") == a.project_code]
        if len(hits) != 1:
            raise CliError(f"project code {a.project_code!r} matches {len(hits)} codes")
        payload["project_code"] = hits[0]["pk"]
    c.write("POST", "order/so/", payload,
            target=f"new SO {ref} for {cust['name']} (pk {cust['pk']})",
            context={"customer": cust})


def add_line(c, a):
    so = resolve.so(c, a.ref)
    part = resolve.part(c, a.part)
    validate.check_so_add_line(so, part, a.quantity)
    payload = {"order": so["pk"], "part": part["pk"], "quantity": a.quantity}
    if a.price is not None:
        if a.price < 0:
            raise CliError("price must not be negative")
        payload["sale_price"] = a.price
        if a.currency or c.config.currency:
            payload["sale_price_currency"] = a.currency or c.config.currency
    c.write("POST", "order/so-line/", payload,
            target=f"SO {so['reference']}: line {part.get('name')} x {a.quantity:g}",
            record_url=f"order/so/{so['pk']}/")


def issue(c, a):
    so = resolve.so(c, a.ref)
    validate.check_so_issue(so, c.list("order/so-line/", limit=200, order=so["pk"]))
    c.write("POST", f"order/so/{so['pk']}/issue/", {},
            target=f"SO {so['reference']} -> In Progress", record_url=f"order/so/{so['pk']}/")


def allocate(c, a):
    so = resolve.so(c, a.ref)
    line = _line(c, so, a.line)
    sh = _shipment(c, so, a.shipment)
    if a.stock:
        return _allocate_quantity(c, a, so, line, sh)
    if a.quantity is not None:
        raise CliError("--quantity goes with --stock; serials are counted")
    items = [resolve.stock(c, f"serial:{s.strip()}") for s in a.serials.split(",") if s.strip()]
    if len({i["pk"] for i in items}) != len(items):
        raise CliError("a serial is listed twice")
    accepted = _accepted(a)
    validate.check_so_allocate(so, line, sh, items, accepted)
    if accepted is not None:
        print(f"concession: {a.concession.strip()}; stock in status "
              f"{a.accept_status.strip().lower()} is allocated as if OK")
    c.write("POST", f"order/so/{so['pk']}/allocate/",
            {"items": [{"line_item": line["pk"], "stock_item": i["pk"], "quantity": 1}
                       for i in items], "shipment": sh["pk"]},
            target=f"SO {so['reference']}: allocate {', '.join(i.get('serial') for i in items)} "
                   f"to line {line['pk']}, shipment {sh['reference']}",
            record_url=f"order/so-line/{line['pk']}/",
            context={"so": so, "line": line, "shipment": sh, "items": items})


def _allocate_quantity(c, a, so, line, sh):
    if a.quantity is None:
        raise CliError("--stock needs --quantity")
    item = resolve.stock(c, a.stock)
    accepted = _accepted(a)
    validate.check_so_allocate_quantity(so, line, sh, item, a.quantity, accepted)
    if accepted is not None:
        print(f"concession: {a.concession.strip()}; stock in status "
              f"{a.accept_status.strip().lower()} is allocated as if OK")
    c.write("POST", f"order/so/{so['pk']}/allocate/",
            {"items": [{"line_item": line["pk"], "stock_item": item["pk"],
                        "quantity": a.quantity}], "shipment": sh["pk"]},
            target=f"SO {so['reference']}: allocate {a.quantity:g} of stock pk "
                   f"{item['pk']} to line {line['pk']}, shipment {sh['reference']}",
            record_url=f"order/so-line/{line['pk']}/",
            context={"so": so, "line": line, "shipment": sh, "items": [item]})


def shipment_set(c, a):
    so = resolve.so(c, a.ref)
    sh = _shipment(c, so, a.shipment)
    address = None
    if a.address is not None:
        address = c.get_or_none(f"company/address/{a.address}/")
        if address is None:
            raise CliError(f"no company address with pk {a.address}")
    payload = validate.check_shipment_set(so, sh, a.tracking, a.delivery_date,
                                          invoice=a.invoice, link=a.link,
                                          address=address)
    if not payload:
        print(f"no change: shipment {sh['reference']} already reads as given")
        return
    for k in payload:
        print(f"{k}: {sh.get(k)!r} -> {payload[k]!r}")
    c.write("PATCH", f"order/so/shipment/{sh['pk']}/", payload,
            target=f"SO {so['reference']} shipment {sh['reference']}: " + ", ".join(payload),
            record_url=f"order/so/shipment/{sh['pk']}/")


def shipment_check(c, a):
    so = resolve.so(c, a.ref)
    sh = _shipment(c, so, a.shipment)
    me = c.get("user/me/")
    payload = validate.check_shipment_check(so, sh, me, a.uncheck)
    if not payload:
        print(f"no change: shipment {sh['reference']} is already "
              f"{'unchecked' if a.uncheck else 'checked'}")
        return
    allocs = _allocations(c, sh)
    print(f"shipment {sh['reference']} holds {len(allocs)} allocated item(s): "
          f"{validate.summarise_allocations(allocs)}")
    print(f"state: {validate.shipment_state(sh)} -> "
          f"{'pending' if a.uncheck else 'checked'}")
    c.write("PATCH", f"order/so/shipment/{sh['pk']}/", payload,
            target=f"SO {so['reference']} shipment {sh['reference']}: "
                   f"{'withdraw check' if a.uncheck else 'checked by ' + str(me.get('username'))}",
            record_url=f"order/so/shipment/{sh['pk']}/")


def shipment_ship(c, a):
    so = resolve.so(c, a.ref)
    sh = _shipment(c, so, a.shipment)
    accepted = _accepted(a)
    allocs = _allocations(c, sh)
    payload = validate.check_shipment_ship(
        so, sh, allocs, a.date, a.tracking, a.no_tracking, a.delivery_date, accepted)
    serials = ", ".join(str(x.get("serial") or (x.get("item_detail") or {}).get("serial"))
                        for x in allocs)
    print(f"sending {len(allocs)} item(s): {validate.summarise_allocations(allocs)}")
    print(f"serials: {serials}")
    if accepted is not None:
        print(f"concession: {a.concession.strip()}; "
              f"{a.accept_status.strip().lower()} stock is sent as if OK")
    print("warning: this moves the stock to the customer and this tool cannot undo it")
    resp = c.write("POST", f"order/so/shipment/{sh['pk']}/ship/", payload,
                   target=f"SO {so['reference']} shipment {sh['reference']}: send "
                          f"{len(allocs)} item(s) on {payload['shipment_date']}",
                   record_url=f"order/so/shipment/{sh['pk']}/",
                   context={"so": so, "shipment": sh, "allocations": allocs})
    if resp is not None:
        done = _wait_sent(c, sh["pk"])
        if done:
            print(f"sent: shipment {sh['reference']} shipped {done.get('shipment_date')}, "
                  f"tracking {done.get('tracking_number') or '-'}")
        else:
            print(f"warning: shipment {sh['reference']} shows no shipment date yet; the "
                  "server finishes it in the background. Check `so show` before going on",
                  file=sys.stderr)


def complete(c, a):
    so = resolve.so(c, a.ref)
    lines = c.list("order/so-line/", limit=200, order=so["pk"], part_detail="true")
    ships = c.list("order/so/shipment/", limit=50, order=so["pk"])
    payload = validate.check_so_complete(so, lines, ships)
    so_pk = so["pk"]
    resp = c.write("POST", f"order/so/{so_pk}/complete/", payload,
                   target=f"SO {so['reference']}: complete {len(lines)} line(s), "
                          f"{len(ships)} shipment(s) sent",
                   record_url=f"order/so/{so['pk']}/")
    if resp is not None:
        print(f"status: {c.get(f'order/so/{so_pk}/').get('status_text')}")


def shipment_notes(c, a):
    so = resolve.so(c, a.ref)
    ships = [s for s in c.list("order/so/shipment/", limit=50, order=so["pk"])
             if str(s.get("reference")) == a.shipment.strip()]
    if len(ships) != 1:
        raise CliError(f"{so['reference']} has {len(ships)} shipment(s) with "
                       f"reference {a.shipment!r}")
    sh = ships[0]
    note = common_steps.note_of(c, "order.salesordershipment", sh["pk"])
    current = (note or {}).get("content")
    content = validate.check_shipment_notes(so, sh, current, a.notes)
    if content is None:
        print("no change: the shipment notes already read as given")
        return
    print(f"current: {validate.note_text(current)}")
    common_steps.write_note(c, note, "order.salesordershipment", sh["pk"], content,
                            target=f"SO {so['reference']} shipment {sh['reference']}: notes")

def show(c, a):
    so = resolve.so(c, a.ref)
    lines = c.list("order/so-line/", limit=200, order=so["pk"], part_detail="true")
    ships = c.list("order/so/shipment/", limit=50, order=so["pk"])
    if a.json:
        return emit_json({**so, "lines": lines, "shipments": ships})
    cust = c.get_or_none(f"company/{so['customer']}/") or {}
    kv(so, [("pk", "pk"), ("reference", "reference"),
            ("customer", lambda r: f"{r.get('customer')} {cust.get('name')}"),
            ("customer ref", "customer_reference"), ("status", "status_text"),
            ("created", "creation_date"), ("target", "target_date"),
            ("shipped", "shipment_date"), ("project", "project_code_label"),
            ("description", "description")])
    print("lines:")
    table(lines, [("pk", "pk", 6), ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
                  ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
                  ("qty", "quantity"), ("shipped", "shipped"),
                  ("allocated", "allocated"), ("price", "sale_price"),
                  ("target", "target_date")], a.wide)
    print("shipments:")
    table(ships, [("pk", "pk", 6), ("ref", "reference", 10),
                  ("state", validate.shipment_state), ("items", "allocated_items"),
                  ("checked by", lambda r: (r.get("checked_by_detail") or {}).get("username")),
                  ("shipped", "shipment_date"), ("delivered", "delivery_date"),
                  ("tracking", "tracking_number", 30),
                  ("invoice", "invoice_number", 20)], a.wide)


def hold(c, a):
    so = resolve.so(c, a.ref)
    common_steps.hold(c, "order/so/", so, {10, 15}, validate.SO_STATUS, "SO",
                      f"SO {so['reference']}", {"so": so})


def add_extra(c, a):
    so = resolve.so(c, a.ref)
    validate.check_status(so, validate.SO_EDITABLE, validate.SO_STATUS, "SO",
                          "adding a line")
    if a.quantity <= 0:
        raise CliError("quantity must be positive")
    validate.check_price(a.price)
    payload = {"order": so["pk"], "reference": a.reference, "quantity": a.quantity}
    if a.price is not None:
        payload["price"] = a.price
        if a.currency or c.config.currency:
            payload["price_currency"] = a.currency or c.config.currency
    c.write("POST", "order/so-extra-line/", payload,
            target=f"SO {so['reference']}: extra line {a.reference!r}",
            record_url=f"order/so/{so['pk']}/", context={"so": so})


def _set_line(c, a, so, line, url):
    payload = validate.check_so_line_set(so, line, a.quantity, a.price, a.currency,
                                         a.notes, a.target)
    if payload is None:
        print(f"no change: line {line['pk']} already reads as given")
        return
    for k in payload:
        print(f"{k}: {line.get(k)!r} -> {payload[k]!r}")
    kept = {k: line[k] for k in ("order", "part") if k in line}
    c.write("PATCH", url, {**kept, **payload},
            target=f"SO {so['reference']}: line {line['pk']}", record_url=url,
            context={"so": so, "line": line})


def set_line(c, a):
    so = resolve.so(c, a.ref)
    line = _line(c, so, a.line)
    _set_line(c, a, so, line, f"order/so-line/{line['pk']}/")


def set_extra(c, a):
    so = resolve.so(c, a.ref)
    lines = c.list("order/so-extra-line/", limit=200, order=so["pk"])
    hits = [ln for ln in lines if str(ln.get("pk")) == a.line]
    if not hits:
        raise CliError(f"extra line {a.line} is not on {so['reference']}")
    _set_line(c, a, so, hits[0], f"order/so-extra-line/{hits[0]['pk']}/")


def shipment_add(c, a):
    so = resolve.so(c, a.ref)
    existing = c.list("order/so/shipment/", limit=200, order=so["pk"])
    payload = validate.check_shipment_add(so, a.shipment, a.tracking, existing)
    c.write("POST", "order/so/shipment/", payload,
            target=f"SO {so['reference']}: new shipment {payload['reference']}",
            context={"so": so})


def pdf(c, a):
    so = resolve.so(c, a.ref)
    if a.shipment is None:
        return common_steps.pdf(c, a, "salesorder", so["pk"], "InvenTree Sales Order",
                                f"SO {so['reference']}", f"SalesOrder-{so['reference']}",
                                {"so": so})
    sh = _shipment(c, so, a.shipment)
    common_steps.pdf(c, a, "salesordershipment", sh["pk"], "InvenTree Sales Order Shipment",
                     f"SO {so['reference']} shipment {sh['reference']}",
                     f"Shipment-{so['reference']}-{sh['reference']}",
                     {"so": so, "shipment": sh})


def set_notes(c, a):
    so = resolve.so(c, a.ref)
    common_steps.set_notes(c, a, "order.salesorder", so["pk"], f"SO {so['reference']}",
                           {"so": so})


def attachments(c, a):
    so = resolve.so(c, a.ref)
    common_steps.attachments(c, a, "salesorder", so["pk"], f"SO {so['reference']}")


def attach(c, a):
    so = resolve.so(c, a.ref)
    common_steps.attach(c, a, "salesorder", so["pk"], f"SO {so['reference']}")


VERBS = {
    "list": list_,
    "set": set_,
    "create": create,
    "add-line": add_line,
    "issue": issue,
    "allocate": allocate,
    "shipment-set": shipment_set,
    "shipment-check": shipment_check,
    "shipment-ship": shipment_ship,
    "complete": complete,
    "shipment-notes": shipment_notes,
    "show": show,
    "hold": hold,
    "add-extra": add_extra,
    "set-line": set_line,
    "set-extra": set_extra,
    "shipment-add": shipment_add,
    "attach": attach,
    "attachments": attachments,
    "set-notes": set_notes,
    "pdf": pdf,
}
