"""Run a command against canned server answers and see what it would send."""

from pathlib import Path
from unittest import mock

from inventree_cli import ApiError, api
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


def lost(url):
    """An answer that a proxy gives in place of the server's."""
    def answer(**params):
        raise ApiError(f"GET {url}: HTTP 502: Bad Gateway")
    return answer


def saves(url, destination, overwrite):
    """The library's downloadFile, which says whether it saved a file."""
    Path(destination).write_bytes(b"%PDF")
    return True


def applied(monkeypatch, *argv, data=None, answer=None, after=None):
    """Run a command with --apply against canned answers, which `after`
    replaces once a write is sent. `answer` is what the server says to
    each write: a value, or a function of the payload. The client returned
    holds each request as `sent`, a file as its bytes, and each log entry
    as `logged`, less what stands in every entry: its time, user, server,
    API version, run, step, command line, where to look and outcome."""
    c = FakeClient(**(data or {}))
    c.apply, c.api, c.sent, c.logged = True, mock.Mock(), [], []
    monkeypatch.setattr(api, "append_log", lambda path, entry: c.logged.append(
        {k: v for k, v in entry.items()
         if k not in ("time", "user", "server", "api", "run", "step", "argv", "look_at",
                      "outcome")}))

    def request(url, json, files, method, params):
        assert params == {"format": "json"}
        c.sent.append((method, url, json,
                       {k: (name, f.read()) for k, (name, f) in files.items()}))
        c.data.update(after or {})
        return mock.Mock(**{"json.return_value": answer(json) if callable(answer) else answer})

    c.api.request.side_effect = request
    c.api.get.side_effect = c.data.get
    c.api.downloadFile.side_effect = saves
    run(c, *argv, "--apply")
    return c


def next_reference(monkeypatch, known):
    """The server offers the next reference as the field's default. Only
    the answer is replaced: conftest still holds the path to the schema."""
    held = FakeClient.options

    def options(self, url):
        held(self, url)
        return {"actions": {"POST": {"reference": {"default": known[url]}}}}

    monkeypatch.setattr(FakeClient, "options", options)
