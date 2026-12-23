"""Reading stock."""

from .. import common as common_steps
from .. import resolve, validate
from ..output import emit_json, kv, table
from .shared import COLS, label_of


def register(s, common):
    x = s.add_parser("history", parents=[common], help="tracking history of an item")
    x.add_argument("ref")
    x = s.add_parser("serials", parents=[common],
                     help="latest and next serial number of a part")
    x.add_argument("part", help="pk, IPN or name")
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
    x.add_argument("--search", help="text the server searches for")
    x.add_argument("--supplier", help="pk or name")
    x.add_argument("--customer", help="pk or name; items held by a customer")
    x.add_argument("--allocated", action="store_true")
    x.add_argument("--expired", action="store_true")
    x.add_argument("--expiry-before", help="expiry date before YYYY-MM-DD")
    x.add_argument("--serial-from", help="serial number at or above")
    x.add_argument("--serial-to", help="serial number at or below")
    x = s.add_parser("tests", parents=[common], help="test results on an item")
    x.add_argument("ref")


def show(c, a):
    item = resolve.stock(c, a.ref)
    atts = c.list("attachment/", limit=100, model_type="stockitem",
                  model_id=item["pk"])
    item["notes"] = common_steps.notes_text(c, "stock.stockitem", item["pk"])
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
        params["status"] = common_steps.stock_status_code(c, a.status)
    if a.search:
        params["search"] = a.search
    if a.supplier:
        params["supplier"] = resolve.company(c, a.supplier)["pk"]
    if a.allocated:
        params["allocated"] = "true"
    if a.expired:
        setting = c.get_or_none("settings/global/STOCK_ENABLE_EXPIRY/") or {}
        validate.check_expiry_enabled(setting.get("value"))
        params["expired"] = "true"
    if a.expiry_before:
        params["expiry_before"] = validate.parse_date(a.expiry_before).isoformat()
    if a.serial_from:
        params["serial_gte"] = a.serial_from
    if a.serial_to:
        params["serial_lte"] = a.serial_to
    if a.customer:
        # stock with a customer is by definition no longer in stock
        params["customer"] = resolve.company(c, a.customer)["pk"]
    elif not a.all:
        params["in_stock"] = "true"
    rows = c.list("stock/", limit=a.limit, part_detail="true",
                  location_detail="true", ordering="-creation_date", **params)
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
    print(label_of(item))
    table(rows, [("pk", "pk", 6), ("date", lambda r: (r.get("date") or "")[:10]),
                 ("key", lambda r: (r.get("template_detail") or {}).get("key"), 36),
                 ("name", lambda r: (r.get("template_detail") or {}).get("test_name"), 36),
                 ("result", lambda r: "pass" if r.get("result") else "FAIL"),
                 ("value", "value", 40), ("attachment", lambda r: bool(r.get("attachment"))),
                 ("notes", "notes", 60)], a.wide)


def _delta(value):
    """A reference to another record arrives as {model_type, pk, str}."""
    if isinstance(value, dict) and "model_type" in value:
        return value.get("str") or value.get("pk")
    return value


def _changes(entry: dict) -> str:
    """Fields that changed arrive as `changes`, [old, new]; `deltas` holds
    only what an event recorded besides. A new record lists every field as
    changed, which says nothing."""
    # action 0 is a create; its label is in the user's language
    changed = {} if entry.get("action") == 0 else entry.get("changes") or {}
    blank = lambda v: "-" if v in (None, "", "None") else v
    parts = [f"{k} {blank(v[0])}->{blank(v[1])}" for k, v in changed.items()
             if isinstance(v, list) and len(v) == 2]
    parts += [f"{k}={_delta(v)}" for k, v in (entry.get("deltas") or {}).items()
              if k not in changed]
    return ", ".join(parts)


def history(c, a):
    item = resolve.stock(c, a.ref)
    rows = common_steps.audit_entries(c, item["pk"], a.limit)
    if a.json:
        return emit_json(rows)
    print(label_of(item))
    table(rows, [("pk", "pk", 6), ("date", lambda r: (r.get("timestamp") or "")[:16]),
                 # a plain edit, a status change among them, has no event
                 ("event", lambda r: r.get("event_label") or r.get("action_label"), 40),
                 ("user", lambda r: (r.get("actor_detail") or {}).get("username")
                  or r.get("actor_username")),
                 ("changes", _changes, 60),
                 ("notes", "notes", 60)], a.wide)


def serials(c, a):
    part = resolve.part(c, a.part)
    numbers = c.get(f"part/{part['pk']}/serial-numbers/")
    if a.json:
        return emit_json(numbers)
    print(f"part {part['pk']} {part.get('name')}")
    kv(numbers, [("latest", "latest"), ("next", "next")])


VERBS = {
    "show": show,
    "list": list_,
    "tests": tests,
    "history": history,
    "serials": serials,
}
