"""Reading stock."""

from .. import CliError, resolve, validate
from .. import common as common_steps
from ..output import emit_json, kv, printable, table, tell
from .shared import COLS, HELD, label_of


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
    x.add_argument("--batch", help="the whole batch code, in either case")
    x.add_argument("--location", help="pk, name or path")
    x.add_argument("--serial-prefix", help="e.g. SN00")
    x.add_argument("--status", help="status name, e.g. ok or quarantined; lists the items "
                                    "held in that status")
    x.add_argument("--all", action="store_true",
                   help="include items no longer in stock. Without it a list holds what is "
                        "in stock, which for the server leaves out held stock that is not "
                        "OK, Attention, Damaged or Returned: name such a status with --status")
    x.add_argument("--search", help="text the server searches for")
    x.add_argument("--supplier", help="pk or name")
    x.add_argument("--customer", help="pk or name; items held by a customer")
    x.add_argument("--allocated", action="store_true",
                   help="items allocated to a build or an order")
    x.add_argument("--expired", action="store_true", help="items past their expiry date")
    x.add_argument("--expiry-before", help="expiry date before YYYY-MM-DD")
    x.add_argument("--serial-from", help="serial number at or above")
    x.add_argument("--serial-to", help="serial number at or below")
    x = s.add_parser("tests", parents=[common], help="test results on an item")
    x.add_argument("ref")


def show(c, a):
    item = resolve.stock(c, a.ref)
    atts = c.list("attachment/", limit=a.limit, model_type="stockitem",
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
    part = " ".join(str(x) for x in (item["part"], pd.get("IPN"),
                                     pd.get("full_name") or pd.get("name")) if x)
    kv(item, [("pk", "pk"), ("serial", "serial"), ("batch", "batch"),
              ("part", lambda r: part),
              ("quantity", "quantity"), ("status", "status_text"),
              ("in stock", "in_stock"),
              ("location", lambda r: (r.get("location_detail") or {}).get("pathstring")),
              ("build", "build"), ("purchase order", "purchase_order_reference"),
              ("sales order", "sales_order_reference"), ("customer", "customer"),
              ("supplier part", "SKU"), ("created", "creation_date"),
              ("updated", "updated"), ("notes", "notes")])
    common_steps.attachment_lines(atts)


def list_(c, a):
    params = {}
    for flag in ("batch", "status", "search", "serial_prefix", "serial_from", "serial_to"):
        validate.check_given(f"--{flag.replace('_', '-')}", getattr(a, flag))
    if a.part is not None:
        params["part"] = resolve.part(c, a.part)["pk"]
    if a.batch:
        params["batch"] = a.batch
    if a.location is not None:
        params["location"] = resolve.location(c, a.location)["pk"]
    if a.status:
        params["status"] = common_steps.stock_status_code(c, a.status)
    if a.search:
        params["search"] = a.search
    if a.serial_prefix:
        # The server has no filter for the start of a serial. Its search
        # finds the items that hold each word given somewhere in the serial
        # or in another of its fields (1.7.7 source, 2026-12-25); those
        # wanted are among them, and are picked out of the answer below.
        params["search"] = " ".join(x for x in (a.search, a.serial_prefix) if x)
        params["serialized"] = "true"
    if a.supplier is not None:
        supplier = resolve.company(c, a.supplier)
        # the server's filter takes no other company, and answers HTTP 400
        # for one (1.7.7 source, 2026-12-25)
        validate.check_company_is_supplier(supplier)
        params["supplier"] = supplier["pk"]
    if a.allocated:
        params["allocated"] = "true"
    if a.expired:
        setting = c.get_or_none("settings/global/STOCK_ENABLE_EXPIRY/") or {}
        validate.check_expiry_enabled(setting.get("value"))
        params["expired"] = "true"
    if a.expiry_before is not None:
        params["expiry_before"] = validate.parse_date(a.expiry_before,
                                                      "--expiry-before").isoformat()
    if a.serial_from:
        params["serial_gte"] = a.serial_from
    if a.serial_to:
        params["serial_lte"] = a.serial_to
    if a.customer is not None:
        # stock with a customer is by definition no longer in stock
        params["customer"] = resolve.company(c, a.customer)["pk"]
    elif a.status and not a.all:
        # The server's in_stock filter also asks for a status of OK,
        # Attention, Damaged or Returned (1.7.7 source, 2026-12-25), so with
        # it a Quarantined or Rejected lot would list as none.
        params.update(HELD)
    elif not a.all:
        params["in_stock"] = "true"
    rows = _with_prefix(a, c.list("stock/", limit=a.limit, part_detail="true",
                                  location_detail="true", ordering="-creation_date", **params))
    # A lot in quarantine that lists as "(none)" is booked in again. Said
    # only where something is named: on a site with a scrap store it would
    # otherwise stand under every plain list.
    named = (a.part, a.batch, a.location, a.search, a.supplier, a.serial_prefix,
             a.serial_from, a.serial_to)
    more = (_left_out(c, a, params) if "in_stock" in params
            and any(x is not None for x in named) else 0)
    emit_json(rows) if a.json else table(rows, COLS, a.wide)
    if more:
        tell(f"note: {more} more item(s) are held but not counted as in stock because of "
             "their status, such as Quarantined or Lost; --all lists everything, --status "
             "NAME lists one status")


def _with_prefix(a, rows: list[dict]) -> list[dict]:
    if not a.serial_prefix:
        return rows
    return [r for r in rows if (r.get("serial") or "").startswith(a.serial_prefix)]


def _left_out(c, a, params: dict) -> int:
    """How many items a list leaves out for their status alone: those that
    are held (HELD) and that the server's in_stock filter does not take.
    The list itself is whole without this count, so where it cannot be had
    nothing is said."""
    asked = {**params, **HELD, "in_stock": "false"}
    try:
        if a.serial_prefix:
            return len(_with_prefix(a, c.list_all("stock/", **asked)))
        return c.count("stock/", **asked)
    except CliError:
        return 0


def tests(c, a):
    item = resolve.stock(c, a.ref)
    rows = c.list("stock/test/", limit=a.limit, stock_item=item["pk"],
                  template_detail="true")
    rows.sort(key=lambda r: ((r.get("template_detail") or {}).get("key") or "",
                             r.get("date") or ""))
    if a.json:
        return emit_json(rows)
    print(printable(label_of(item)))
    # `date` is when the result was entered, which the server sets itself;
    # the date given to `test add --date` is the finish.
    table(rows, [("pk", "pk", 6), ("entered", lambda r: (r.get("date") or "")[:10]),
                 ("finished", lambda r: (r.get("finished_datetime") or "")[:10]),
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
    print(printable(label_of(item)))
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
    print(printable(f"part {part['pk']} {part.get('name')}"))
    kv(numbers, [("latest", "latest"), ("next", "next")])


VERBS = {
    "show": show,
    "list": list_,
    "tests": tests,
    "history": history,
    "serials": serials,
}
