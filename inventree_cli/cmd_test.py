"""The `test` noun: a test result on a stock item."""

from pathlib import Path

from . import common as common_steps
from . import resolve, validate
from .cmd_stock.shared import label_of

# --date names a day, and the server keeps the finish of a test as a date
# and time: noon is sent.
FINISHED_AT = "T12:00:00"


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
    x.add_argument("--date", help="date the test finished, YYYY-MM-DD; the server records "
                                  "separately when the result was entered")
    x.add_argument("--again", action="store_true",
                   help="record a repeat of a test that has a result already; the latest "
                        "is the one that counts")
    return s


def _file(c, given: str) -> Path:
    """The file of a result, checked before the dry run says it will be
    sent. The server applies its upload limit to attachment/ alone (1.7.7
    source, 2026-12-25), so that limit is not read here."""
    path = Path(given)
    common_steps.check_upload(c, path, path.name, limited=False)
    return path


def run(c, a):
    validate.check_given("--attach", a.attach)
    item = resolve.stock(c, a.ref)
    validate.check_item_testable(item)
    tpl = resolve.template(c, item["part"], a.template)
    # only this template's results are asked for, so that an item with many
    # results does not come up against the most a check reads
    earlier = c.list_all("stock/test/", stock_item=item["pk"], template=tpl["pk"])
    # the server lists a part's templates with those of the parts above it
    owner = tpl.get("part")
    inherited = (owner is not None and owner != item.get("part")
                 and common_steps.is_variant(c, item["part"], owner))
    after = validate.check_test_add(tpl, item, a.value, a.attach, earlier, a.again,
                                    inherited=inherited, notes=a.notes)
    payload = {"stock_item": item["pk"], "template": tpl["pk"],
               "result": a.passed, "value": a.value or "", "notes": a.notes}
    if a.date is not None:
        d = validate.parse_date(a.date, "test date")
        validate.not_future(d, "test date")
        payload["finished_datetime"] = f"{d.isoformat()}{FINISHED_AT}"
    kw = {"target": f"{label_of(item)}: {'PASS' if a.passed else 'FAIL'} on template "
                    f"{tpl['pk']} {tpl.get('test_name')}{after}",
          "context": {"item": item, "template": tpl, "results": earlier}}
    if a.attach is None:
        c.write("POST", "stock/test/", payload, **kw)
        return
    path = _file(c, a.attach)
    kw["target"] += validate.size_note(path.stat().st_size)
    if not c.apply:
        c.write("POST", "stock/test/", payload, **kw, files={"attachment": (path.name, None)})
        return
    with common_steps.opened(path) as fo:
        c.write("POST", "stock/test/", payload, **kw, files={"attachment": (path.name, fo)})
