"""Sales orders: header and lines, allocation, shipments and completion."""

import datetime as dt

from . import CliError, SentError, resolve, validate
from . import common as common_steps
from .cmd_stock.shared import label_of
from .output import changes, emit_json, kv, no_change, printable, quantity, table

COLS = [("pk", "pk", 6), ("ref", "reference", 9), ("customer", "customer_name", 24),
        ("status", "status_text", 12), ("created", "creation_date"),
        ("target", "target_date"), ("shipped", "shipment_date"),
        ("lines", lambda r: f"{r.get('completed_lines')}/{r.get('line_items')}"),
        ("customer ref", "customer_reference", 24), ("project", "project_code_label", 36)]


def register(sub, common):
    p = sub.add_parser("so", help="sales orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[common], help="sales orders")
    x.add_argument("--open", action="store_true",
                   help="Pending, In Progress, On Hold or Shipped")
    x.add_argument("--customer", help="pk or name")
    x.add_argument("--late", action="store_true",
                   help="shipped after target, or open and past target; every order with a "
                        "target date is searched, and --limit cuts what is shown")
    x = s.add_parser("show", parents=[common], help="one order with its lines")
    x.add_argument("ref")
    x = s.add_parser("set", parents=[common],
                     help="replace an order's description, target date or customer "
                          "reference (write)")
    x.add_argument("ref")
    x.add_argument("--description")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--customer-reference")
    common_steps.clear_arg(x, "so.set")
    x = s.add_parser("shipment-notes", parents=[common],
                     help="replace a shipment's notes, or add to them (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    common_steps.notes_args(x)
    x = s.add_parser("create", parents=[common], help="create a Pending sales order (write)")
    x.add_argument("--customer", required=True, help="pk or whole name")
    x.add_argument("--target", help="target delivery date YYYY-MM-DD")
    x.add_argument("--description", default="")
    x.add_argument("--customer-reference", default="")
    x.add_argument("--project-code", help="project code, or pk:<n>")
    x.add_argument("--responsible", help="owner: a group, or user:<name>; default: the "
                                         "configured one, else the token's user")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("add-line", parents=[common], help="add a part line (write)")
    x.add_argument("ref")
    x.add_argument("--part", required=True, help="IPN, name or pk:<n>")
    x.add_argument("--quantity", required=True, type=validate.finite_number)
    x.add_argument("--price", type=validate.finite_number, help="sale price per unit")
    x.add_argument("--currency", help="currency of --price; default: the order's, else its "
                                      "customer's, else the configured one, else the server's")
    x = s.add_parser("issue", parents=[common],
                     help="issue a Pending or On Hold order (write)")
    x.add_argument("ref")
    x = s.add_parser("allocate", parents=[common],
                     help="allocate stock to a line in a shipment: serialised items by "
                          "serial, or a quantity of one unserialised item (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True,
                   help="line pk, as `so show` lists it, or the line's part")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--serials", help="comma-separated serials of the line's part or a variant "
                                     "of it; pk:<n> names one item")
    g.add_argument("--stock", help="one unserialised item, by pk; needs --quantity")
    x.add_argument("--quantity", type=validate.finite_number, help="how much of --stock")
    x.add_argument("--shipment", help="shipment reference; default: the order's one unsent "
                                      "shipment")
    common_steps.concession_args(x)
    x = s.add_parser("shipment-set", parents=[common],
                     help="record a shipment's tracking number, delivery date, invoice "
                          "number, link or address (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    x.add_argument("--tracking", help="carrier tracking number")
    x.add_argument("--delivery-date", help="date of delivery YYYY-MM-DD, after despatch")
    x.add_argument("--invoice", help="invoice number")
    x.add_argument("--link", help="URL recorded on the shipment")
    x.add_argument("--address", type=int, help="pk of the customer's address")
    x.add_argument("--replace", action="store_true",
                   help="replace or empty the recorded tracking number or delivery date, or "
                        "the address, of a shipment that has been sent")
    common_steps.clear_arg(x, "so.shipment-set")
    x = s.add_parser("shipment-check", parents=[common],
                     help="mark a shipment checked before despatch, or withdraw the "
                          "check (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    x.add_argument("--uncheck", action="store_true",
                   help="withdraw the check, e.g. before changing the allocation")
    x = s.add_parser("shipment-ship", parents=[common],
                     help="send a shipment: the stock goes to the customer and "
                          "this tool cannot undo it (write)")
    x.add_argument("ref")
    x.add_argument("--shipment", required=True, help="shipment reference, e.g. 1")
    x.add_argument("--date", help="date it was despatched YYYY-MM-DD; default: today")
    x.add_argument("--tracking", help="carrier tracking number, if not already recorded")
    x.add_argument("--no-tracking", action="store_true",
                   help="the shipment has no tracking number (collected, hand delivered); "
                        "refused where one is on record")
    x.add_argument("--delivery-date", help="date of delivery YYYY-MM-DD, if already known")
    x.add_argument("--unchecked", action="store_true",
                   help="send it although nobody has checked it; refused where the server "
                        "requires a check")
    common_steps.concession_args(x)
    x = s.add_parser("complete", parents=[common],
                     help="complete an order whose shipments are all sent; an In Progress "
                          "order becomes Shipped first, unless the server skips that "
                          "(write)")
    x.add_argument("ref")
    common_steps.accept_short_arg(x, "shipped")
    x = s.add_parser("hold", parents=[common], help="put an order on hold (write)")
    x.add_argument("ref")
    x = s.add_parser("add-extra", parents=[common], help="add a non-stock line (write)")
    x.add_argument("ref")
    x.add_argument("--reference", required=True, help="line description")
    x.add_argument("--quantity", required=True, type=validate.finite_number)
    x.add_argument("--price", type=validate.finite_number,
                   help="price per unit; a credit is below zero, as --price -50")
    x.add_argument("--currency", help="currency of --price; default as for add-line")
    for verb, text in (("set-line", "a part line"), ("set-extra", "a non-stock line")):
        x = s.add_parser(verb, parents=[common], help=f"change {text} (write)")
        x.add_argument("ref")
        x.add_argument("--line", required=True, help="line pk"
                       + (", or the line's part" if verb == "set-line" else ""))
        x.add_argument("--quantity", type=validate.finite_number)
        x.add_argument("--price", type=validate.finite_number, help="price per unit")
        x.add_argument("--currency", help="currency of the line's price")
        x.add_argument("--notes")
        x.add_argument("--target", help="target date YYYY-MM-DD")
        common_steps.clear_arg(x, f"so.{verb}")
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


def _unexpired_on(c) -> dt.date | None:
    """Today where the server is set not to sell expired stock, else None."""
    return common_steps.unexpired_on(c, "STOCK_ALLOW_EXPIRED_SALE")


def _allocations(c, shipment):
    return c.list_all("order/so-allocation/", shipment=shipment["pk"], item_detail="true",
                      part_detail="true")


def _label(so) -> str:
    state = so.get("status_text") or validate.SO_STATUS.get(so.get("status"))
    return f"SO {so['reference']} ({state})"


def _shipments(c, so):
    return c.list_all("order/so/shipment/", order=so["pk"])


def _shipment(c, so, ref):
    ships = _shipments(c, so)
    named = [s for s in ships if str(s.get("reference")) == str(ref).strip()]
    if len(named) > 1:
        raise CliError(f"{so['reference']} has {len(named)} shipment(s) with reference {ref!r}")
    if not named:
        there = ", ".join(str(s.get("reference")) for s in ships) or "none"
        raise CliError(f"{so['reference']} has no shipment {ref!r}; it has {there}"
                       + (". `so shipment-add` adds one"
                          if so.get("status") in validate.SO_OPEN else ""))
    return named[0]


def _lines(c, so):
    return c.list_all("order/so-line/", order=so["pk"], part_detail="true")


def _extras(c, so, lines):
    """The extra lines of an order that has no other line, which is when
    they decide something."""
    return [] if lines else c.list_all("order/so-extra-line/", order=so["pk"])


def _line(c, so, ref):
    return resolve.line(c, _lines(c, so), ref, "line", so["reference"], part_field="part")


def run(c, a):
    VERBS[a.verb](c, a)


def list_(c, a):
    params = {"customer_detail": "true"}
    if a.customer is not None:
        params["customer"] = resolve.company(c, a.customer)["pk"]
    if a.open:
        params["outstanding"] = "true"
    if a.late:
        # The server has no filter for "shipped after its target date" (API
        # 570 schema, read 2026-12-26), so every order that has one is read,
        # and --limit cuts what is shown.
        every = c.list_all("order/so/", ordering="-reference", has_target_date="true", **params)
        rows = c.cut([r for r in every
                      if validate.is_late(r, "shipment_date", validate.SO_OPEN)])
    else:
        rows = c.list("order/so/", limit=a.limit, ordering="-reference", **params)
    for r in rows:
        r["customer_name"] = (r.get("customer_detail") or {}).get("name")
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def set_(c, a):
    clear = common_steps.cleared(a)
    so = resolve.so(c, a.ref)
    payload = validate.check_so_set(so, a.description, a.target,
                                    a.customer_reference, clear=clear)
    if not payload:
        return no_change(f"{so['reference']} already reads as given")
    common_steps.check_correctable(c, "so", so)
    changes(so, payload)
    c.write("PATCH", f"order/so/{so['pk']}/", payload,
            target=f"{_label(so)}: " + validate.fields_text(payload, clear)
                   + validate.past_note(payload.get("target_date")),
            record_url=f"order/so/{so['pk']}/", context={"so": so})


def create(c, a):
    common_steps.check_enabled(c, "SALESORDER_ENABLED", "sales orders")
    cust = resolve.company(c, a.customer, whole=True)
    validate.check_so_create(cust, a.target, description=a.description)
    ref = common_steps.next_reference(c, "order/so/", a.reference, "SO")
    theirs = a.customer_reference.strip()
    payload = {"customer": cust["pk"], "reference": ref, "target_date": a.target,
               "description": a.description.strip(),
               "customer_reference": theirs,
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if a.target is None:
        del payload["target_date"]
    code, code_text = common_steps.project_code(c, a.project_code)
    if code:
        payload["project_code"] = code["pk"]
    # The server cannot filter by the customer's reference (API 570 schema,
    # read 2026-12-26).
    held = c.list_all("order/so/", customer=cust["pk"], outstanding="true") if theirs else []
    c.write("POST", "order/so/", payload,
            target=f"new SO {ref} for {cust['name']} (pk {cust['pk']}){code_text}"
                   + validate.past_note(a.target)
                   + validate.same_reference_note(held, cust["pk"], theirs),
            context={"customer": cust, **({"project_code": code} if code else {})})


def add_line(c, a):
    so = resolve.so(c, a.ref)
    part = resolve.part(c, a.part)
    validate.check_so_add_line(so, part, a.quantity, a.price, a.currency)
    price = common_steps.price_fields(c, a, "sale_price", order=so)
    currency = price.get("sale_price_currency")
    lines = c.list_all("order/so-line/", order=so["pk"])
    c.write("POST", "order/so-line/",
            {"order": so["pk"], "part": part["pk"], "quantity": a.quantity, **price},
            target=f"{_label(so)}: line {part.get('name')} x {quantity(a.quantity)} "
                   + validate.cost_text(a.price, currency)
                   + validate.further_line_note(lines, part["pk"], a.quantity, a.price, currency,
                                                price_field="sale_price"),
            record_url=f"order/so/{so['pk']}/", context={"so": so, "part": part})


def issue(c, a):
    so = resolve.so(c, a.ref)
    lines = c.list_all("order/so-line/", order=so["pk"])
    validate.check_so_issue(so, lines, _extras(c, so, lines))
    c.write("POST", f"order/so/{so['pk']}/issue/", {},
            target=f"{_label(so)} -> In Progress{common_steps.reissued(so)}",
            record_url=f"order/so/{so['pk']}/", context={"so": so})


def allocate(c, a):
    so = resolve.so(c, a.ref)
    line = _line(c, so, a.line)
    sh = (_shipment(c, so, a.shipment) if a.shipment is not None
          else validate.unsent_shipment(so, _shipments(c, so)))
    if a.stock is not None:
        return _allocate_quantity(c, a, so, line, sh)
    if a.quantity is not None:
        raise CliError("--quantity goes with --stock; serials are counted")
    refs = [s.strip() for s in a.serials.split(",") if s.strip()]
    items = [common_steps.line_serial(c, line, ref) for ref in refs]
    accepted = common_steps.accepted_status(a)
    validate.check_so_allocate(so, line, sh, items, accepted, _unexpired_on(c),
                               common_steps.line_variants(c, line, items))
    common_steps.say_concession(a, accepted, items, "allocated")
    # an item given by its pk may share its serial with another
    named = [f"{item['serial']} (pk {item['pk']})" if ref.startswith("pk:") else item["serial"]
             for ref, item in zip(refs, items, strict=True)]
    c.write("POST", f"order/so/{so['pk']}/allocate/",
            {"items": [{"line_item": line["pk"], "stock_item": i["pk"], "quantity": 1}
                       for i in items], "shipment": sh["pk"]},
            target=f"{_label(so)}: allocate {', '.join(named)} "
                   f"to line {line['pk']}, shipment {sh['reference']}"
                   + validate.variant_note(line, items),
            record_url=f"order/so-line/{line['pk']}/",
            context={"so": so, "line": line, "shipment": sh, "items": items})


def _allocate_quantity(c, a, so, line, sh):
    if a.quantity is None:
        raise CliError("--stock needs --quantity")
    item = resolve.stock(c, a.stock)
    accepted = common_steps.accepted_status(a)
    validate.check_so_allocate_quantity(so, line, sh, item, a.quantity, accepted,
                                        _unexpired_on(c),
                                        common_steps.line_variants(c, line, [item]))
    common_steps.say_concession(a, accepted, [item], "allocated")
    c.write("POST", f"order/so/{so['pk']}/allocate/",
            {"items": [{"line_item": line["pk"], "stock_item": item["pk"],
                        "quantity": a.quantity}], "shipment": sh["pk"]},
            target=f"{_label(so)}: allocate {quantity(a.quantity)} of "
                   f"{label_of(item)} to line {line['pk']}, shipment {sh['reference']}"
                   + validate.variant_note(line, [item]),
            record_url=f"order/so-line/{line['pk']}/",
            context={"so": so, "line": line, "shipment": sh, "items": [item]})


def shipment_set(c, a):
    clear = common_steps.cleared(a)
    so = resolve.so(c, a.ref)
    sh = _shipment(c, so, a.shipment)
    address = None
    if a.address is not None:
        address = c.get_or_none(f"company/address/{a.address}/")
        if address is None:
            raise CliError(f"no company address with pk {a.address}")
    payload = validate.check_shipment_set(so, sh, a.tracking, a.delivery_date,
                                          invoice=a.invoice, link=a.link,
                                          address=address, replace=a.replace, clear=clear)
    if not payload:
        return no_change(f"shipment {sh['reference']} already reads as given")
    changes(sh, payload)
    c.write("PATCH", f"order/so/shipment/{sh['pk']}/", payload,
            target=f"SO {so['reference']} shipment {sh['reference']}: "
                   + validate.fields_text(payload, clear),
            record_url=f"order/so/shipment/{sh['pk']}/",
            context={"so": so, "shipment": sh, **({"address": address} if address else {})})


def _contents(c, so, allocations):
    for text in validate.shipment_contents(allocations, _lines(c, so)):
        print(printable(f"  {text}"))


def _shipment_label(c, so, sh) -> str:
    """For what is said of the goods in a shipment: whom they are for."""
    name = common_steps.customer_of(c, so).get("name")
    return f"SO {so['reference']}{f' ({name})' if name else ''} shipment {sh['reference']}"


def shipment_check(c, a):
    so = resolve.so(c, a.ref)
    sh = _shipment(c, so, a.shipment)
    me = c.get("user/me/")
    payload = validate.check_shipment_check(so, sh, me, a.uncheck)
    if not payload:
        return no_change(f"shipment {sh['reference']} is already "
                         f"{'unchecked' if a.uncheck else 'checked'}")
    allocs = _allocations(c, sh)
    print(printable(f"shipment {sh['reference']} holds {len(allocs)} allocated item(s): "
                    f"{validate.summarise_allocations(allocs)}"))
    _contents(c, so, allocs)
    print(f"state: {validate.shipment_state(sh)} -> "
          f"{'pending' if a.uncheck else 'checked'}")
    c.write("PATCH", f"order/so/shipment/{sh['pk']}/", payload,
            target=f"{_shipment_label(c, so, sh)}: "
                   + (f"withdraw the check by {validate.shipment_checker(sh)}" if a.uncheck
                      else f"checked by {me.get('username')}"),
            record_url=f"order/so/shipment/{sh['pk']}/",
            context={"so": so, "shipment": sh, "allocations": allocs})


def shipment_ship(c, a):
    so = resolve.so(c, a.ref)
    sh = _shipment(c, so, a.shipment)
    accepted = common_steps.accepted_status(a)
    allocs = _allocations(c, sh)
    checked = bool(sh.get("checked_by"))
    payload = validate.check_shipment_ship(
        so, sh, allocs, a.date, a.tracking, a.no_tracking, a.delivery_date, accepted,
        unexpired_on=_unexpired_on(c), unchecked=a.unchecked,
        requires_check=(common_steps.setting(c, "SALESORDER_SHIPMENT_REQUIRES_CHECK")
                        if a.unchecked and not checked else None))
    print(f"sending {len(allocs)} item(s): {validate.summarise_allocations(allocs)}")
    _contents(c, so, allocs)
    common_steps.say_concession(a, accepted, [x.get("item_detail") or {} for x in allocs],
                                "sent")
    print("warning: this moves the stock to the customer and this tool cannot undo it")
    url = f"order/so/shipment/{sh['pk']}/"
    on = payload["shipment_date"]
    tracking = payload.get("tracking_number") or (sh.get("tracking_number") or "").strip()
    # The allocations are logged with their stock items either side: once
    # sent, an allocation names the item that went, split from its source
    # where only part of that was allocated.
    resp = c.write("POST", f"{url}ship/", payload,
                   target=f"{_shipment_label(c, so, sh)}: send {len(allocs)} item(s) on {on}"
                          f"{validate.before_issue_note(so, on)}, "
                          + (f"tracking {tracking}" if tracking else "no tracking number")
                          + ("" if checked else ", not checked"),
                   record_url=[url, f"order/so-allocation/?shipment={sh['pk']}"
                                    f"&item_detail=true&limit={len(allocs)}"],
                   context={"so": so, "shipment": sh, "allocations": allocs})
    # The server ships in a background task, which write() has waited for:
    # where that is still queued, the line it printed says what to do.
    if resp is not None and c.requests[-1]["outcome"] == "applied":
        done = c.get(url)
        if not done.get("shipment_date"):
            raise SentError(f"shipment {sh['reference']} shows no shipment date yet: the server "
                            "has the request and finishes it in the background. Do not send it "
                            f"again; check `so show {so['reference']}`")
        print(printable(f"sent: shipment {sh['reference']} shipped {done.get('shipment_date')}, "
                        f"tracking {done.get('tracking_number') or '-'}"))


def complete(c, a):
    so = resolve.so(c, a.ref)
    lines = _lines(c, so)
    # with --accept-short they decide what a refusal says
    extra = _extras(c, so, [] if a.accept_short else lines)
    ships = _shipments(c, so)
    payload = validate.check_so_complete(so, lines, ships, extra, a.accept_short)
    short = validate.so_short_lines(lines)
    common_steps.say_short(a, short)
    skip = (c.get_or_none("settings/global/SALESORDER_SHIP_COMPLETE/") or {}).get("value")
    then = validate.so_complete_outcome(so, skip)
    # the server asks at the second step too whether a short line is accepted
    flag = ", with --accept-short again" if short else ""
    again = (f"; run `so complete` again for Complete{flag}" if then == validate.SO_SHIPPED
             else "")
    what = f"{len(lines)} line(s)" if lines else f"{len(extra)} extra line(s)"
    url = f"order/so/{so['pk']}/"
    resp = c.write("POST", f"{url}complete/", payload,
                   target=f"SO {so['reference']}: complete {what}, "
                          f"{len(ships)} shipment(s) sent: "
                          f"{validate.SO_STATUS.get(so.get('status'))} -> "
                          f"{validate.SO_STATUS[then]}{validate.short_note(short)}{again}",
                   final=validate.ORDER_CLOSED if then == validate.SO_COMPLETE else None,
                   record_url=url, context={"so": so})
    if resp is None:
        return
    after = common_steps.read_again(lambda: c.get(url), so["reference"])
    if after:
        print(printable(f"status: {after.get('status_text')}"))
        if after.get("status") == validate.SO_SHIPPED:
            print(f"the order is Shipped, not yet Complete: run `so complete` again{flag}")


def shipment_notes(c, a):
    so = resolve.so(c, a.ref)
    sh = _shipment(c, so, a.shipment)
    validate.check_shipment_on_order(so, sh)
    common_steps.set_notes(c, a, "order.salesordershipment", sh["pk"],
                           f"SO {so['reference']} shipment {sh['reference']}",
                           {"so": so, "shipment": sh})


def show(c, a):
    so = resolve.so(c, a.ref)
    lines = c.list("order/so-line/", limit=a.limit, order=so["pk"], part_detail="true")
    extra = c.list("order/so-extra-line/", limit=a.limit, order=so["pk"])
    ships = c.list("order/so/shipment/", limit=a.limit, order=so["pk"])
    if a.json:
        return emit_json({**so, "lines": lines, "extra_lines": extra, "shipments": ships})
    cust = common_steps.customer_of(c, so)
    kv(so, [("pk", "pk"), ("reference", "reference"),
            ("customer", lambda r: f"{r.get('customer')} {cust.get('name') or ''}"),
            ("customer ref", "customer_reference"), ("status", "status_text"),
            ("created", "creation_date"), ("issued", "issue_date"),
            ("target", "target_date"), ("shipped", "shipment_date"),
            ("project", "project_code_label"),
            ("description", "description")])
    print("lines:")
    table(lines, [("pk", "pk", 6), ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
                  ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
                  ("qty", "quantity"), ("shipped", "shipped"),
                  ("allocated", "allocated"), ("price", "sale_price"),
                  ("target", "target_date")], a.wide)
    common_steps.extra_lines(extra, a.wide)
    print("shipments:")
    table(ships, [("pk", "pk", 6), ("ref", "reference", 10),
                  ("state", validate.shipment_state), ("items", "allocated_items"),
                  ("checked by", lambda r: (r.get("checked_by_detail") or {}).get("username")),
                  ("shipped", "shipment_date"), ("delivered", "delivery_date"),
                  ("tracking", "tracking_number", 30),
                  ("invoice", "invoice_number", 20)], a.wide)


def hold(c, a):
    so = resolve.so(c, a.ref)
    common_steps.hold(c, "order/so/", so, validate.SO_HOLDABLE, validate.SO_STATUS, "SO",
                      _label(so), {"so": so})


def add_extra(c, a):
    so = resolve.so(c, a.ref)
    validate.check_so_add_extra(so, a.quantity, a.price, a.currency)
    common_steps.check_correctable(c, "so", so)
    cust = common_steps.credited(c, so, a.price)
    price = common_steps.price_fields(c, a, "price", order=so, company=cust)
    currency = price.get("price_currency")
    c.write("POST", "order/so-extra-line/",
            {"order": so["pk"], "reference": a.reference, "quantity": a.quantity, **price},
            target=f"{_label(so)}: extra line {a.reference!r} x "
                   f"{quantity(a.quantity)} {validate.cost_text(a.price, currency)}"
                   + validate.credit_note(so, a.price, a.quantity, currency, company=cust),
            record_url=f"order/so/{so['pk']}/", context={"so": so})


def _new_price(c, so, line, field, payload) -> str:
    """What the target says of the price of a line: where it changes, and
    where a credit is given more or fewer times."""
    price, count = (payload.get(k, line.get(k)) for k in (field, "quantity"))
    price = None if price is None else float(price)  # the schema has it as text
    if price is None or not (field in payload or (price < 0 and "quantity" in payload)):
        return ""
    currency = payload.get(f"{field}_currency", line.get(f"{field}_currency"))
    return (f"; price {validate.price_text(price, currency)}"
            + validate.credit_note(so, price, count, currency,
                                   company=common_steps.credited(c, so, price), line=line))


def _set_line(c, a, so, line, named, url, clear):
    field = validate.so_price_field(line)
    payload = validate.check_so_line_set(so, line, a.quantity, a.price,
                                         common_steps.changed_currency(c, a, so, line, field),
                                         a.notes, a.target, clear)
    if payload is None:
        return no_change(f"{named} already reads as given")
    common_steps.check_correctable(
        c, "so", so, quantities=field == "sale_price" and "quantity" in payload)
    changes(line, payload)
    kept = {k: line[k] for k in ("order", "part") if k in line}
    c.write("PATCH", url, {**kept, **payload},
            target=f"{_label(so)}: {named}: "
                   + validate.fields_text(payload, clear)
                   + _new_price(c, so, line, field, payload)
                   + validate.past_note(payload.get("target_date")),
            record_url=url, context={"so": so, "line": line})


def set_line(c, a):
    clear = common_steps.cleared(a)
    so = resolve.so(c, a.ref)
    line = _line(c, so, a.line)
    part = (line.get("part_detail") or {}).get("name") or f"part {line.get('part')}"
    named = f"line {line['pk']} {part}"
    _set_line(c, a, so, line, named, f"order/so-line/{line['pk']}/", clear)


def set_extra(c, a):
    clear = common_steps.cleared(a)
    so = resolve.so(c, a.ref)
    lines = c.list_all("order/so-extra-line/", order=so["pk"])
    line = resolve.line(c, lines, a.line, "extra line", so["reference"])
    _set_line(c, a, so, line, f"extra line {line['pk']} {line.get('reference')!r}",
              f"order/so-extra-line/{line['pk']}/", clear)


def shipment_add(c, a):
    so = resolve.so(c, a.ref)
    payload = validate.check_shipment_add(so, a.shipment, a.tracking, _shipments(c, so))
    c.write("POST", "order/so/shipment/", payload,
            target=f"SO {so['reference']}: new shipment {payload['reference']}",
            context={"so": so})


def pdf(c, a):
    so = resolve.so(c, a.ref)
    if a.shipment is None:
        return common_steps.pdf(c, a, "salesorder", so["pk"], "InvenTree Sales Order",
                                f"SO {so['reference']}", f"SalesOrder-{so['reference']}",
                                {"so": so}, name=so["reference"])
    sh = _shipment(c, so, a.shipment)
    common_steps.pdf(c, a, "salesordershipment", sh["pk"], "InvenTree Sales Order Shipment",
                     f"SO {so['reference']} shipment {sh['reference']}",
                     f"Shipment-{so['reference']}-{sh['reference']}",
                     {"so": so, "shipment": sh},
                     name=f"{so['reference']} shipment {sh['reference']}")


def set_notes(c, a):
    so = resolve.so(c, a.ref)
    common_steps.set_notes(c, a, "order.salesorder", so["pk"], f"SO {so['reference']}",
                           {"so": so})


def attachments(c, a):
    so = resolve.so(c, a.ref)
    common_steps.attachments(c, a, "salesorder", so["pk"], f"SO {so['reference']}")


def attach(c, a):
    so = resolve.so(c, a.ref)
    common_steps.attach(c, a, "salesorder", so["pk"], f"SO {so['reference']}",
                        context={"so": so})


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
