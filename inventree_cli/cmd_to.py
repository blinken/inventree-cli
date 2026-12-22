"""Transfer orders: a planned move, or removal, of stock."""

from . import CliError, common, resolve, validate
from .output import emit_json, kv, table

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
    x.add_argument("--open", action="store_true")
    x = s.add_parser("show", parents=[flags], help="one order with lines and allocations")
    x.add_argument("ref")
    x = s.add_parser("create", parents=[flags], help="create a Pending transfer order (write)")
    x.add_argument("--from", dest="source", help="location the stock is taken from")
    x.add_argument("--to", dest="destination", help="location it moves to")
    x.add_argument("--consume", action="store_true",
                   help="remove the stock in place of moving it")
    x.add_argument("--target", help="target date YYYY-MM-DD")
    x.add_argument("--description", default="")
    x.add_argument("--responsible", help="owner group; default: the configured "
                                         "group, else the token's user")
    x.add_argument("--reference", help="default: next in sequence")
    x = s.add_parser("add-line", parents=[flags], help="add a part to move (write)")
    x.add_argument("ref")
    x.add_argument("--part", required=True, help="pk, IPN or name")
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--notes", default="")
    for verb, text in (("issue", "Pending or On Hold -> Issued"),
                       ("hold", "put an order on hold")):
        x = s.add_parser(verb, parents=[flags], help=f"{text} (write)")
        x.add_argument("ref")
    x = s.add_parser("allocate", parents=[flags], help="choose the stock for a line (write)")
    x.add_argument("ref")
    x.add_argument("--line", required=True, help="line pk, or the part")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--serials", help="comma-separated")
    g.add_argument("--stock", help="one unserialised item, with --quantity")
    x.add_argument("--quantity", type=float)
    x = s.add_parser("complete", parents=[flags],
                     help="move or consume the allocated stock (write)")
    x.add_argument("ref")
    x.add_argument("--allow-delete", action="store_true",
                   help="consume even where the server then deletes the item")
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
    return c.list("order/transfer-order-line/", limit=200, order=order["pk"],
                  part_detail="true")


def _allocations(c, order):
    return c.list("order/transfer-order-allocation/", limit=1000, order=order["pk"])


def _location(c, pk):
    return c.get(f"stock/location/{pk}/") if pk else None


def _path(location):
    return (location or {}).get("pathstring") or (location or {}).get("name")


def list_(c, a):
    params = {"outstanding": "true"} if a.open else {}
    rows = c.list("order/transfer-order/", limit=a.limit, ordering="-reference", **params)
    for r in rows:
        r["from_path"] = _path(r.get("take_from_detail"))
        r["to_path"] = _path(r.get("destination_detail"))
    emit_json(rows) if a.json else table(rows, COLS, a.wide)


def show(c, a):
    order = resolve.to(c, a.ref)
    lines, allocations = _lines(c, order), _allocations(c, order)
    if a.json:
        return emit_json({**order, "lines": lines, "allocations": allocations})
    kv(order, [("pk", "pk"), ("reference", "reference"), ("status", "status_text"),
               ("from", "take_from"), ("to", "destination"), ("consume", "consume"),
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
    source = resolve.location(c, a.source) if a.source else None
    destination = resolve.location(c, a.destination) if a.destination else None
    validate.check_to_create(source, destination, a.consume, a.target)
    ref = a.reference or (c.options("order/transfer-order/").get("actions", {})
                          .get("POST", {}).get("reference", {}).get("default"))
    if not ref:
        raise CliError("could not determine next TO reference; give --reference")
    if c.list("order/transfer-order/", limit=5, reference=ref):
        raise CliError(f"TO reference {ref} already exists")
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
            target=f"new TO {ref}: from {_path(source) or 'anywhere'}, {where}",
            context={"source": source, "destination": destination})


def add_line(c, a):
    order = resolve.to(c, a.ref)
    part = resolve.part(c, a.part)
    validate.check_to_add_line(order, part, a.quantity, _lines(c, order))
    c.write("POST", "order/transfer-order-line/",
            {"order": order["pk"], "part": part["pk"], "quantity": a.quantity,
             "notes": a.notes},
            target=f"{_label(order)}: {a.quantity:g} of {part.get('name')}",
            context={"to": order, "part": part})


def issue(c, a):
    order = resolve.to(c, a.ref)
    validate.check_to_issue(order, _lines(c, order))
    c.write("POST", f"{_url(order)}issue/", {}, target=f"{_label(order)} -> Issued",
            record_url=_url(order), context={"to": order})


def hold(c, a):
    order = resolve.to(c, a.ref)
    common.hold(c, "order/transfer-order/", order, {10, 20}, validate.TO_STATUS,
                "transfer order", _label(order), {"to": order})


def _line(c, order, ref):
    lines = _lines(c, order)
    if ref.isdigit() or ref.startswith("pk:"):
        hits = [ln for ln in lines if ln["pk"] == int(ref.split(":")[-1])]
    else:
        part = resolve.part(c, ref)
        hits = [ln for ln in lines if ln["part"] == part["pk"]]
    if len(hits) != 1:
        raise CliError(f"{order['reference']} has {len(hits)} lines matching {ref!r}; "
                       "use --line <pk>")
    return hits[0]


def _is_variant(c, part: int, of: int) -> bool:
    """The server's own test of an allocation's part never fails."""
    seen = set()
    while part and part not in seen:
        if part == of:
            return True
        seen.add(part)
        part = c.get(f"part/{part}/").get("variant_of")
    return False


def _under(c, location: int | None, source: dict | None) -> bool:
    if source is None:
        return True
    if not location:
        return False
    path, root = _location(c, location).get("pathstring") or "", source.get("pathstring")
    return location == source["pk"] or path.startswith(f"{root}/")


def allocate(c, a):
    order = resolve.to(c, a.ref)
    line = _line(c, order, a.line)
    if a.stock:
        if a.quantity is None:
            raise CliError("--stock needs --quantity")
        chosen = [(resolve.stock(c, a.stock), a.quantity)]
        if chosen[0][0].get("serial"):
            raise CliError(f"stock pk {chosen[0][0]['pk']} is serialised; use --serials")
    else:
        if a.quantity is not None:
            raise CliError("--quantity goes with --stock; serials are counted")
        chosen = [(resolve.stock(c, f"serial:{s.strip()}"), 1)
                  for s in a.serials.split(",") if s.strip()]
        if not chosen or len({i["pk"] for i, _ in chosen}) != len(chosen):
            raise CliError("give each serial once")
    total = sum(q for _, q in chosen)
    validate.check_to_line_room(order, line, total)
    source = _location(c, order.get("take_from"))
    for item, quantity in chosen:
        claimed = sum(float(x.get("quantity") or 0) for x in c.list(
            "order/transfer-order-allocation/", limit=1000, item=item["pk"],
            outstanding="true"))
        validate.check_to_item(
            order, item, quantity, right_part=_is_variant(c, item["part"], line["part"]),
            in_source=_under(c, item.get("location"), source), claimed=claimed)
    what = ", ".join(f"{q:g} of stock pk {i['pk']}" for i, q in chosen)
    c.write("POST", f"{_url(order)}allocate/",
            {"items": [{"line_item": line["pk"], "stock_item": i["pk"], "quantity": q}
                       for i, q in chosen]},
            target=f"{_label(order)}: {what} to line {line['pk']}",
            record_url=f"order/transfer-order-line/{line['pk']}/",
            context={"to": order, "line": line, "items": [i for i, _ in chosen]})


def complete(c, a):
    order = resolve.to(c, a.ref)
    destination = _location(c, order.get("destination"))
    validate.check_to_complete(order, destination, _lines(c, order))
    needed: dict[int, float] = {}
    for x in _allocations(c, order):
        needed[x["item"]] = needed.get(x["item"], 0) + float(x.get("quantity") or 0)
    items, snapshots = [], {}
    for pk, quantity in needed.items():
        item = c.get(f"stock/{pk}/")
        validate.check_to_completing_item(order, item, quantity)
        items.append(item)
        if order.get("consume"):
            gone = common.deletion(c, a, item, float(item["quantity"]) - quantity)
            if gone:
                snapshots[pk] = gone["snapshot"]
    for item in items:
        verb = "consume" if order.get("consume") else "move"
        print(f"{verb} {needed[item['pk']]:g} of {float(item['quantity']):g} "
              f"from stock pk {item['pk']}")
    where = "consumed" if order.get("consume") else f"moved to {_path(destination)}"
    c.write("POST", f"{_url(order)}complete/", {"accept_incomplete_allocation": False},
            target=f"{_label(order)} -> Complete; stock {where}",
            record_url=[_url(order), *(f"stock/{pk}/" for pk in needed)],
            # a partial move splits the item
            created=None if order.get("consume") else lambda: [
                r for pk in needed for r in c.list("stock/", limit=1000, ancestor=pk)],
            snapshot=snapshots or None, context={"to": order, "items": items})


def pdf(c, a):
    order = resolve.to(c, a.ref)
    common.pdf(c, a, "transferorder", order["pk"], "InvenTree Transfer Order",
               f"TO {order['reference']}", f"TransferOrder-{order['reference']}", {"to": order})


def set_notes(c, a):
    order = resolve.to(c, a.ref)
    common.set_notes(c, a, _url(order), f"TO {order['reference']}", {"to": order})


def attachments(c, a):
    order = resolve.to(c, a.ref)
    common.attachments(c, a, "transferorder", order["pk"], f"TO {order['reference']}")


def attach(c, a):
    order = resolve.to(c, a.ref)
    common.attach(c, a, "transferorder", order["pk"], f"TO {order['reference']}")


VERBS = {
    "list": list_, "show": show, "create": create, "add-line": add_line,
    "issue": issue, "hold": hold, "allocate": allocate, "complete": complete,
    "attach": attach, "attachments": attachments, "set-notes": set_notes, "pdf": pdf,
}
