"""The `stock` noun: one module per group of verbs."""

from . import fields, labels, quantity, read, structure
from .shared import COLS  # noqa: F401 - site nouns list stock with the same columns

PARTS = (read, quantity, fields, structure, labels)
VERBS = {verb: run_ for part in PARTS for verb, run_ in part.VERBS.items()}


def register(sub, common):
    p = sub.add_parser("stock", help="stock items")
    s = p.add_subparsers(dest="verb", required=True)
    for part in PARTS:
        part.register(s, common)
    return s


def run(c, a):
    VERBS[a.verb](c, a)
