"""Stock labels."""

import subprocess
from pathlib import Path

from .. import common as common_steps
from .. import resolve, validate
from ..output import table
from .shared import label_of


def register(s, common):
    x = s.add_parser("label", parents=[common],
                     help="render stock labels and optionally print them (write)")
    x.add_argument("refs", nargs="+", help="serials or pks, one label each")
    x.add_argument("--template", help="label template name or pk; "
                                      "omit to list the stock item templates")
    x.add_argument("--printer", help="CUPS queue to send the PDF to")
    x.add_argument("-o", "--output", help="PDF to write (default: stock-labels_<pks>.pdf)")


def label(c, a):
    """The server renders the label from its own template, so the QR code
    and layout are the ones the web UI prints. The PDF is kept locally and
    only goes to a printer when one is named."""
    items = [resolve.stock(c, r) for r in a.refs]
    templates = c.list("label/template/", limit=200, model_type="stockitem")
    if not a.template:
        table(templates, [("pk", "pk", 4), ("name", "name", 40),
                          ("enabled", lambda r: "yes" if r.get("enabled") else "no"),
                          ("width", "width"), ("height", "height")])
        return
    tpl = validate.pick_label_template(templates, a.template)
    queues = subprocess.run(["lpstat", "-e"], capture_output=True,
                            text=True).stdout.split() if a.printer else []
    validate.check_printer(a.printer, queues)
    pks = validate.unique_pks([i["pk"] for i in items])
    payload = {"template": tpl["pk"], "plugin": "inventreelabel", "items": pks}
    target = (f"{len(pks)} label(s), template {tpl['name']!r}: "
              + "; ".join(label_of(i) for i in items)
              + (f"; print on {a.printer}" if a.printer else "; PDF only"))
    resp = c.write("POST", "label/print/", payload, target=target)
    if resp is None:
        return
    out = Path(a.output or f"stock-labels_{'-'.join(str(p) for p in pks)}.pdf")
    common_steps.fetch_output(c, resp, out, "label")
    if a.printer:
        subprocess.run(["lp", "-d", a.printer, str(out)], check=True)


VERBS = {
    "label": label,
}
