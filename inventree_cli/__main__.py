"""Command-line entry point."""

import argparse
import sys

from . import CliError, validate
from . import (cmd_attachment, cmd_barcode, cmd_build, cmd_category, cmd_company, cmd_get,
               cmd_location, cmd_part, cmd_po, cmd_project, cmd_ro, cmd_so, cmd_stock, cmd_tag,
               cmd_test, cmd_to)
from .api import Client
from .config import Config

MODULES = {"part": cmd_part, "category": cmd_category, "stock": cmd_stock, "test": cmd_test,
           "company": cmd_company, "po": cmd_po, "build": cmd_build,
           "so": cmd_so, "ro": cmd_ro, "location": cmd_location, "project": cmd_project,
           "attachment": cmd_attachment, "barcode": cmd_barcode, "tag": cmd_tag, "get": cmd_get,
           "to": cmd_to}

DESCRIPTION = ("Command-line tool for InvenTree. Writes are dry runs unless "
               "--apply is given; there are no delete verbs.")

DEFAULTS = {"json": False, "wide": False, "limit": 200, "apply": False}


def _common(defaults: bool) -> argparse.ArgumentParser:
    """Global flags, accepted before the noun or after the verb. The verb
    copy uses SUPPRESS defaults so it cannot clobber a value given before
    the noun."""
    p = argparse.ArgumentParser(add_help=False)
    d = (lambda k: DEFAULTS[k]) if defaults else (lambda k: argparse.SUPPRESS)
    p.add_argument("--json", action="store_true", default=d("json"),
                   help="raw API objects")
    p.add_argument("--wide", action="store_true", default=d("wide"),
                   help="no column truncation")
    p.add_argument("--limit", type=int, default=d("limit"), help="list size cap")
    p.add_argument("--apply", action="store_true", default=d("apply"),
                   help="send the write (otherwise print the payload only)")
    return p


def build_parser(modules=None, prog="inventree-cli", description=DESCRIPTION):
    modules = MODULES if modules is None else modules
    ap = argparse.ArgumentParser(prog=prog, parents=[_common(True)],
                                 description=description)
    sub = ap.add_subparsers(dest="noun", required=True)
    common = _common(False)
    for m in modules.values():
        m.register(sub, common)
    return ap


def main(argv=None, *, config=None, policy=None, modules=None,
         prog="inventree-cli", description=DESCRIPTION):
    """Run one command.

    A site with rules of its own calls this from its own entry point with
    a Policy subclass, and with `modules` extended by any nouns it adds.
    `config` is a Config or a function returning one; a function is only
    called once the arguments have parsed, so --help needs no token.
    """
    modules = MODULES if modules is None else modules
    a = build_parser(modules, prog, description).parse_args(argv)

    try:
        if callable(config):
            config = config()
        config = config or Config.from_environment()
        validate.add_stock_status(config.stock_status)
        c = Client(config, policy, apply=a.apply,
                   argv=argv or sys.argv[1:], args=a)
        modules[a.noun].run(c, a)
    except CliError as e:
        print(f"error: {e}", file=sys.stderr)
        return e.exit_code
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
