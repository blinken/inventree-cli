"""Transfer orders: a planned move, or removal, of stock."""

from . import CliError, common, resolve, validate
from .cmd_stock.shared import label_of, place
from .output import emit_json, kv, printable, table
from .output import quantity as qty

COLS = [("pk", "pk", 6), ("ref", "reference", 9), ("status", "status_text", 10),
        ("from", "from_path", 30), ("to", "to_path", 30), ("consume", "consume"),
        ("target", "target_date"), ("lines", "line_items"),
        ("description", "description", 40)]

LINE_COLS = [("pk", "pk", 6), ("part", "part"),
             ("name", lambda r: (r.get("part_detail") or {}).get("name"), 30),
             ("qty", "quantity"), ("allocated", "allocated"), ("done", "transferred")]

ALLOCATION_COLS = [("pk", "pk", 6), ("line", "line"), ("stock", "item"),
                   ("serial", "serial", 12), ("qty", "quantity"), ("location", "location")]


def register(sub, flags):
    p = sub.add_parser("to", help="transfer orders")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("list", parents=[flags], help="list transfer orders")
    x.add_argument("--open", action="store_true", help="Pending, Issued or On Hold")
    x = s.add_parser("show", parents=[flags], help="one order with lines and allocations")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[flags], help="create a Pending transfer order (write)")
    x.add_argument("--from", dest="source", help="location the stock is taken from")
    x.add_argument("--to", dest="destination", help="location it moves to")
    x.add_argument("--consume", action="store_true",
                   help="remove the stock in place of moving it")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--description", default="")
    x.add_argument("--responsible",
                   help="group responsible for the order, or user:<name>; default: the "
                        "configured owner, else the token's user")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("add-line", parents=[flags], help="add a part to move (write)")
    x.add_argument("ref")
    x.add_argument("--part", required=True, help="pk, IPN or name")
    x.add_argument("--quantity", required=True, type=validate.finite_number)
    x.add_argument("--notes", default="")
    for verb, text in (("issue", "Pending or On Hold -> Issued"),
                       ("hold", "put an order on hold")):
        x = s.add_parser(verb, parents=[flags], help=f"{text} (write)")
        x.add_argument("ref")
    x = s.add_parser("allocate", parents=[flags], help="choose the stock for a line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True,
                   help="line pk, or its part by IPN or name; a bare number is a line pk")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--serials", help="comma-separated serials of the line's part or a variant "
                                     "of it; pk:<n> names one item")
    g.add_argument("--stock", help="one unserialised item, with --quantity")
    x.add_argument("--quantity", type=validate.finite_number)
    x = s.add_parser("complete", parents=[flags],
                     help="move or consume the allocated stock (write)")
    x.add_argument("ref")
    x.add_argument("--accept-status", action="append", default=[], metavar="STATUS",
                   help="on an order that consumes its stock: write off stock in this state too "
                        "(quarantined, rejected, lost or destroyed); may be given again")
    common.accept_short_arg(x, "allocated")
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


def _url(order):
    return f"order/transfer-order/{order['pk']}/"


def _label(order):
    return f"TO {order['reference']} ({order.get('status_text')})"


def _lines(c, order):
    """Every line of the order, for a check to decide on."""
    return c.list_all("order/transfer-order-line/", order=order["pk"], part_detail="true")


def _allocations(c, order):
    """Every allocation of the order, for a check to decide on: each names
    stock that completing the order moves or removes."""
    return c.list_all("order/transfer-order-allocation/", order=order["pk"])


def _location(c, pk):
    return c.get(f"stock/location/{pk}/") if pk else None


def _path(location):
    return place(location or {})


def list_(c, a):
    params = {"outstanding": "true"} if a.open else {}
    rows = c.list("order/transfer-order/", limit=a.limit, ordering="-reference", **params)
    for r in rows:
        r["from_path"] = _path(r.get("take_from_detail"))
        r["to_path"] = _path(r.get("destination_detail"))
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def show(c, a):
    order = resolve.to(c, a.ref)
    lines = c.list("order/transfer-order-line/", limit=a.limit, order=order["pk"],
                   part_detail="true")
    allocations = c.list("order/transfer-order-allocation/", limit=a.limit,
                         order=order["pk"])
    if a.json:
        return emit_json({**order, "lines": lines, "allocations": allocations})
    source, destination = (common.place_path(c, order.get(k)) for k in ("take_from",
                                                                         "destination"))
    kv(order, [("pk", "pk"), ("reference", "reference"), ("status", "status_text"),
               ("from", lambda r: source), ("to", lambda r: destination), ("consume", "consume"),
               ("created", "creation_date"), ("issued", "issue_date"),
               ("target", "target_date"), ("complete", "complete_date"),
               ("description", "description")])
    print("lines:")
    table(lines, LINE_COLS, a.wide)
    if allocations:
        print("allocations:")
        table(allocations, ALLOCATION_COLS, a.wide)


def create(c, a):
    common.check_enabled(c, "TRANSFERORDER_ENABLED", "transfer orders")
    source = resolve.location(c, a.source) if a.source is not None else None
    destination = (resolve.location(c, a.destination) if a.destination is not None
                   else None)
    validate.check_to_create(source, destination, a.consume, a.target)
    ref = common.next_reference(c, "order/transfer-order/", a.reference, "TO")
    payload = {"reference": ref, "description": a.description.strip(),
               "consume": a.consume,
               "responsible": resolve.responsible(c, a.responsible)["pk"]}
    if source:
        payload["take_from"] = source["pk"]
    if destination:
        payload["destination"] = destination["pk"]
    if a.target:
        payload["target_date"] = a.target
    where = "consume" if a.consume else f"to {_path(destination)}"
    c.write("POST", "order/transfer-order/", payload,
            target=f"new TO {ref}: from {_path(source) or 'anywhere'}, {where}"
                   + validate.past_note(a.target),
            context={"source": source, "destination": destination})


def add_line(c, a):
    order = resolve.to(c, a.ref)
    part = resolve.part(c, a.part)
    further = validate.check_to_add_line(order, part, a.quantity, _lines(c, order))
    c.write("POST", "order/transfer-order-line/",
            {"order": order["pk"], "part": part["pk"], "quantity": a.quantity,
             "notes": a.notes},
            target=f"{_label(order)}: {qty(a.quantity)} of {part.get('name')}{further}",
            record_url=_url(order), context={"to": order, "part": part})


def issue(c, a):
    order = resolve.to(c, a.ref)
    validate.check_to_issue(order, _lines(c, order))
    c.write("POST", f"{_url(order)}issue/", {},
            target=f"{_label(order)} -> Issued{common.reissued(order)}",
            record_url=_url(order), context={"to": order})


def hold(c, a):
    order = resolve.to(c, a.ref)
    common.hold(c, "order/transfer-order/", order, validate.TO_HOLDABLE, validate.TO_STATUS,
                "transfer order", _label(order), {"to": order})


def _by_serial(c, line, ref: str) -> dict:
    item = common.line_serial(c, line, ref)
    if not item.get("serial"):
        raise CliError(f"stock pk {item['pk']} has no serial number; give it with --stock and "
                       "--quantity")
    return item


def allocate(c, a):
    validate.check_to_server(c.api_version)
    order = resolve.to(c, a.ref)
    line = resolve.line(c, _lines(c, order), a.line, "line", order["reference"],
                        part_field="part")
    by_pk = set()  # given by a pk in place of a serial, which another may share
    if a.stock is not None:
        if a.quantity is None:
            raise CliError("--stock needs --quantity")
        chosen = [(resolve.stock(c, a.stock), a.quantity)]
        if chosen[0][0].get("serial"):
            raise CliError(f"stock pk {chosen[0][0]['pk']} is serialised; use --serials")
    else:
        if a.quantity is not None:
            raise CliError("--quantity goes with --stock; serials are counted")
        refs = [s.strip() for s in a.serials.split(",") if s.strip()]
        chosen = [(_by_serial(c, line, ref), 1) for ref in refs]
        by_pk = {item["pk"] for ref, (item, _) in zip(refs, chosen, strict=True)
                 if ref.startswith("pk:")}
        if not chosen or len({i["pk"] for i, _ in chosen}) != len(chosen):
            raise CliError("give each serial once")
    total = sum(q for _, q in chosen)
    validate.check_to_line_room(order, line, total)
    source = _location(c, order.get("take_from"))
    for item, quantity in chosen:
        place = _location(c, item.get("location")) if source else None
        validate.check_to_item(
            order, item, quantity, right_part=common.is_variant(c, item["part"], line["part"]),
            in_source=validate.location_under(place, source))
    what = ", ".join(f"{qty(q)} of {label_of(i)}" + (f" (pk {i['pk']})" if i["pk"] in by_pk else "")
                     + validate.state_note(i) for i, q in chosen)
    if validate.state_note(chosen[-1][0]):
        what += ","
    c.write("POST", f"{_url(order)}allocate/",
            {"items": [{"line_item": line["pk"], "stock_item": i["pk"], "quantity": q}
                       for i, q in chosen]},
            target=f"{_label(order)}: {what} to line {line['pk']}",
            record_url=f"order/transfer-order-line/{line['pk']}/",
            context={"to": order, "line": line, "items": [i for i, _ in chosen]})


def complete(c, a):
    order = resolve.to(c, a.ref)
    destination = _location(c, order.get("destination"))
    short = validate.check_to_complete(order, destination, _lines(c, order), a.accept_short)
    validate.check_to_server(c.api_version)
    accepted = {s.strip().lower(): common.stock_status_code(c, s) for s in a.accept_status}
    needed: dict[int, float] = {}
    for x in _allocations(c, order):
        needed[x["item"]] = needed.get(x["item"], 0) + float(x.get("quantity") or 0)
    items = []
    for pk, quantity in needed.items():
        item = c.get(f"stock/{pk}/")
        validate.check_to_completing_item(order, item, quantity, accepted.values())
        items.append(item)
    for item in items:
        verb = "consume" if order.get("consume") else "move"
        taken = needed[item["pk"]]
        left = validate.exact(validate.exact(item["quantity"]) - validate.exact(taken))
        stays = "; it stays in stock records at 0" if order.get("consume") and left <= 0 else ""
        print(printable(f"{verb} {qty(taken)} of {qty(item['quantity'])} from "
                        f"{label_of(item)}{validate.state_note(item)}{stays}"))
    for state in validate.states_not_needed(order, items, accepted):
        print(printable(f"note: --accept-status {state} is not needed here"))
    common.say_short(a, short)
    where = "consumed" if order.get("consume") else f"moved to {_path(destination)}"
    c.write("POST", f"{_url(order)}complete/", {"accept_incomplete_allocation": bool(short)},
            target=f"{_label(order)} -> Complete{validate.short_note(short)}; "
                   f"{len(items)} stock item(s) {where}",
            final=validate.ORDER_CLOSED,
            record_url=[_url(order), *(f"stock/{pk}/" for pk in needed)],
            # a partial move splits the item
            created=None if order.get("consume") else lambda: [
                r for pk in needed for r in common.split_from(c, pk)],
            context={"to": order, "items": items})


def pdf(c, a):
    order = resolve.to(c, a.ref)
    common.pdf(c, a, "transferorder", order["pk"], "InvenTree Transfer Order",
               f"TO {order['reference']}", f"TransferOrder-{order['reference']}", {"to": order},
               name=order["reference"])


def set_notes(c, a):
    order = resolve.to(c, a.ref)
    common.set_notes(c, a, "order.transferorder", order["pk"], f"TO {order['reference']}",
                     {"to": order})


def attachments(c, a):
    order = resolve.to(c, a.ref)
    common.attachments(c, a, "transferorder", order["pk"], f"TO {order['reference']}")


def attach(c, a):
    order = resolve.to(c, a.ref)
    common.attach(c, a, "transferorder", order["pk"], f"TO {order['reference']}",
                  context={"to": order})


VERBS = {
    "list": list_, "show": show, "create": create, "add-line": add_line,
    "issue": issue, "hold": hold, "allocate": allocate, "complete": complete,
    "attach": attach, "attachments": attachments, "set-notes": set_notes, "pdf": pdf,
}
