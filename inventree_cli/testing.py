"""A client with canned answers, for testing a site policy offline.

write() is the real one, so the policy under test sees exactly what each
verb passes it. Nothing reaches a server, and nothing can be applied.
"""

import copy

from . import CliError, validate
from .__main__ import MODULES, build_parser
from .api import LIST_ALL, TESTED_API, Client, partial_list
from .config import Config
from .policy import Policy


# The token's user, which a new order belongs to unless a group is named.
USER = {"user/me/": {"pk": 1, "username": "tester"},
        "user/owner/": [{"pk": 1, "owner_model": "user", "owner_id": 1,
                         "name": "tester"}]}

# The pattern of a reference for each kind of order. A server always answers
# these: it makes a setting that is missing from its default (1.7.7 source,
# 2026-12-25).
PATTERNS = {f"settings/global/{key}/": {"key": key, "value": default}
            for key, default in [("PURCHASEORDER_REFERENCE_PATTERN", "PO-{ref:04d}"),
                                 ("SALESORDER_REFERENCE_PATTERN", "SO-{ref:04d}"),
                                 ("RETURNORDER_REFERENCE_PATTERN", "RMA-{ref:04d}"),
                                 ("TRANSFERORDER_REFERENCE_PATTERN", "TO-{ref:04d}"),
                                 ("BUILDORDER_REFERENCE_PATTERN", "BO-{ref:04d}")]}


class FakeClient(Client):
    """`data` maps a URL to the answer for it: a value, or a function of
    the query parameters. An unknown URL reads as an empty list, and as
    None from `get` and `get_or_none`; the real client's `get` raises
    ApiError where the server has no such record. `lists` records every
    list query made, those of `list_all` and `exists` among them, and not
    those of `count`.

    The five settings that hold the pattern of an order's reference
    (`settings/global/PURCHASEORDER_REFERENCE_PATTERN/` and its like) are
    answered with the server's defaults, `PO-{ref:04d}` and so on, as a
    real server answers them. `data` may hold another answer for one; None
    there stands for a server that has no such setting."""

    def __init__(self, policy: Policy | None = None, config: Config | None = None,
                 **data):
        self.config = config or Config(server="https://inventree.example",
                                       token="unused", log=None)
        self.policy = policy or Policy()
        self.apply = False
        self.argv = []
        self.args = None
        self.api = None
        self.api_version = TESTED_API
        # copies, so that a test which edits an answer in place leaves the
        # standard ones as they were for the next client
        self.data = {**copy.deepcopy(USER), **copy.deepcopy(PATTERNS), **data}
        self.lists = []

    def _answer(self, url, params, default):
        answer = self.data.get(url, default)
        return answer(**params) if callable(answer) else answer

    def get(self, url, /, **params):
        return self._answer(url, params, None)

    def get_or_none(self, url):
        return self._answer(url, {}, None)

    def list(self, url, /, limit=200, **params):
        self.lists.append((url, params))
        return self._answer(url, params, [])

    def list_all(self, url, /, limit=LIST_ALL, **params):
        """Refuses an answer longer than `limit`, as the real client does,
        so that a test can show a check refusing to decide on part of a
        list."""
        rows = self.list(url, limit=limit, **params)
        if len(rows) > limit:
            raise CliError(partial_list(url, len(rows), limit))
        return rows

    def exists(self, url, /, **params):
        return bool(self.list(url, limit=1, **params))

    def count(self, url, /, **params):
        """An answer may be the rows, or the first page of them as the
        server gives it, with their number as "count"."""
        rows = self._answer(url, params, [])
        return rows["count"] if isinstance(rows, dict) else len(rows)

    def scan(self, barcode):
        return self._answer("barcode/", {"barcode": barcode}, None)

    def options(self, url):
        return {"actions": {"POST": {"reference": {"default": "NEXT-1"}}}}


def run(client: FakeClient, *argv, modules=None):
    """Run one command line against the fake, as a dry run. The stock
    states of the client's Config are made known first, as main() does."""
    modules = MODULES if modules is None else modules
    # of this command, not of the last one
    client.requests, client.about, client.saved = (), (), ()
    client.args = build_parser(modules).parse_args(argv)
    validate.add_stock_status(client.config.stock_status)
    modules[client.args.noun].run(client, client.args)


def refused(client: FakeClient, *argv, modules=None) -> str:
    """The message a command is refused with."""
    try:
        run(client, *argv, modules=modules)
    except CliError as e:
        return str(e)
    raise AssertionError("the command was not refused")
