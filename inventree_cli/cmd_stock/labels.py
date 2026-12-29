"""Stock labels."""

from .. import common as common_steps
from .. import resolve
from .shared import label_of


def register(s, common):
    x = s.add_parser("label", parents=[common],
                     help="render stock labels and optionally print them (write)")
    x.add_argument("refs", nargs="+", help="serials or pks, one label each")
    common_steps.label_parser(x)


def label(c, a):
    items = [resolve.stock(c, r) for r in a.refs]
    common_steps.label(c, a, "stockitem", items, label_of, "stock",
                       context={"items": items})


VERBS = {
    "label": label,
}
