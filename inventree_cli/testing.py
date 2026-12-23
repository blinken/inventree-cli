"""A client with canned answers, for testing a site policy offline.

write() is the real one, so the policy under test sees exactly what each
verb passes it. Nothing reaches a server, and nothing can be applied.
"""

from . import CliError
from .__main__ import MODULES, build_parser
from .api import TESTED_API, Client
from .config import Config
from .policy import Policy


# The token's user, which a new order belongs to unless a group is named.
USER = {"user/me/": {"pk": 1, "username": "tester"},
        "user/owner/": [{"pk": 1, "owner_model": "user", "owner_id": 1,
                         "name": "tester"}]}


class FakeClient(Client):
    """`data` maps a URL to the answer for it: a value, or a function of
    the query parameters. An unknown URL reads as an empty list, or as no
    such record. `lists` records every list query made."""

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
        self.data = {**USER, **data}
        self.lists = []

    def _answer(self, url, params, default):
        answer = self.data.get(url, default)
        return answer(**params) if callable(answer) else answer

    def get(self, url, **params):
        return self._answer(url, params, None)

    def get_or_none(self, url):
        return self._answer(url, {}, None)

    def list(self, url, limit=200, **params):
        self.lists.append((url, params))
        return self._answer(url, params, [])

    def scan(self, barcode):
        return self._answer("barcode/", {"barcode": barcode}, None)

    def options(self, url):
        return {"actions": {"POST": {"reference": {"default": "NEXT-1"}}}}


def run(client: FakeClient, *argv, modules=None):
    """Run one command line against the fake, as a dry run."""
    modules = MODULES if modules is None else modules
    client.args = build_parser(modules).parse_args(argv)
    modules[client.args.noun].run(client, client.args)


def refused(client: FakeClient, *argv, modules=None) -> str:
    """The message a command is refused with."""
    try:
        run(client, *argv, modules=modules)
    except CliError as e:
        return str(e)
    raise AssertionError("the command was not refused")
