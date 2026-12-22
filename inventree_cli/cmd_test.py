from pathlib import Path

from . import resolve, validate
from .output import emit_json


def register(sub, common):
    p = sub.add_parser("test", help="test results")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("add", parents=[common], help="record a test result (write)")
    x.add_argument("ref", help="stock serial or pk")
    x.add_argument("template", help="template pk, key or name")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--pass", dest="passed", action="store_true")
    g.add_argument("--fail", dest="passed", action="store_false")
    x.add_argument("--value")
    x.add_argument("--notes", default="")
    x.add_argument("--attach", help="file required by some templates")
    x.add_argument("--date", help="finished date YYYY-MM-DD (default: now)")
    x.add_argument("--again", action="store_true",
                   help="allow a second result for the same template")
    return s


def run(c, a):
    item = resolve.stock(c, a.ref)
    tpl = resolve.template(c, item["part"], a.template)
    existing = c.list("stock/test/", limit=200, stock_item=item["pk"])
    validate.check_test_add(tpl, item, a.value, a.attach, existing, a.again)
    payload = {"stock_item": item["pk"], "template": tpl["pk"],
               "result": a.passed, "value": a.value or "", "notes": a.notes}
    if a.date:
        d = validate.parse_date(a.date, "test date")
        validate.not_future(d, "test date")
        payload["finished_datetime"] = f"{d.isoformat()}T12:00:00"
    pd = item.get("part_detail") or {}
    target = (f"stock {item.get('serial') or item['pk']} ({pd.get('IPN')} "
              f"{pd.get('name')}), template {tpl['pk']} {tpl.get('test_name')}")
    if a.attach:
        path = Path(a.attach)
        validate.check_attachment(path.exists(), path.stat().st_size if path.exists() else 0,
                                  path.name, [])
        if not c.apply:
            return c.write("POST", "stock/test/", payload, target=target,
                           files={"attachment": (path.name, None)})
        with path.open("rb") as fo:
            return c.write("POST", "stock/test/", payload, target=target,
                           files={"attachment": (path.name, fo)})
    resp = c.write("POST", "stock/test/", payload, target=target)
    if resp is not None and a.json:
        emit_json(resp)
