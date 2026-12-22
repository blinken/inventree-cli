"""Reading stock."""

from .. import resolve, validate
from ..output import emit_json, kv, table
from .shared import COLS, label_of


def register(s, common):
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
    print(label_of(item))
    table(rows, [("pk", "pk", 6), ("date", lambda r: (r.get("date") or "")[:10]),
                 ("key", lambda r: (r.get("template_detail") or {}).get("key"), 36),
                 ("name", lambda r: (r.get("template_detail") or {}).get("test_name"), 36),
                 ("result", lambda r: "pass" if r.get("result") else "FAIL"),
                 ("value", "value", 40), ("attachment", lambda r: bool(r.get("attachment"))),
                 ("notes", "notes", 60)], a.wide)


VERBS = {
    "show": show,
    "list": list_,
    "tests": tests,
}
