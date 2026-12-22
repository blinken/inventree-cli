"""Run a command against canned server answers and see what it would send."""

from inventree_cli.policy import Policy
from inventree_cli.testing import FakeClient, refused, run


class Recorder(Policy):
    def __init__(self):
        self.seen = []

    def check(self, event, **given):
        self.seen.append((event, given))


def sent(*argv, data=None, config=None):
    """The one write a command makes: (event, method, url, payload)."""
    policy = Recorder()
    run(FakeClient(policy, config, **(data or {})), *argv)
    assert len(policy.seen) == 1, policy.seen
    event, given = policy.seen[0]
    return event, given["method"], given["url"], given["payload"]


def refusal(*argv, data=None) -> str:
    return refused(FakeClient(**(data or {})), *argv)
