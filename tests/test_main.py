"""The entry point: how a command line is read, what main() does with a
failure, and that a policy test under FakeClient sees what main() does."""

import argparse
import ast
import copy
import importlib.metadata
import json
import os
import re
import signal
import subprocess
import sys
import threading
import types
from pathlib import Path
from unittest import mock

import pytest
import requests
from support import Recorder, lost, saves, sent

from inventree_cli import ApiError, CliError, api, common, output, testing
from inventree_cli import __main__ as entry
from inventree_cli import validate as v
from inventree_cli.__main__ import MODULES, build_parser, main
from inventree_cli.config import Config
from inventree_cli.policy import Policy
from inventree_cli.testing import FakeClient, refused, run


# -- every flag is spelt out --------------------------------------------

class UsageError(Exception):
    pass


@pytest.fixture
def usage(monkeypatch):
    """A usage error as an exception holding its message, in place of the
    usage text on stderr and an exit."""
    def error(self, message):
        raise UsageError(message)
    monkeypatch.setattr(argparse.ArgumentParser, "error", error)


def tree(parser, path=()):
    """Every parser under this one, with the words that lead to it."""
    yield path, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                yield from tree(child, (*path, name))


def value(action) -> str:
    """Text that a flag or a word takes."""
    if action.choices:
        return str(next(iter(action.choices)))
    for text in ("1", "2001-02-03", "name=value"):
        try:
            (action.type or str)(text)
            return text
        except (ValueError, TypeError, argparse.ArgumentTypeError):
            pass
    raise AssertionError(f"no value known that {action.dest} takes")


def enough(parser) -> list[str]:
    """Arguments that satisfy a verb's parser: each one it requires."""
    chosen = [g._group_actions[0] for g in parser._mutually_exclusive_groups if g.required]
    words, flags = [], []
    for action in parser._actions:
        if not action.option_strings:
            if action.nargs in (None, "+"):
                words.append(value(action))
        elif action.required or action in chosen:
            flags.append(action.option_strings[-1])
            if action.nargs != 0:
                flags.append(value(action))
    return words + flags


def shortened(parser):
    """Each long flag of a parser cut short, at every length that is not a
    flag of that parser in its own right. One that takes a value is given
    it after `=`, so that the value cannot be read as anything else."""
    known = {s for action in parser._actions for s in action.option_strings}
    for action in parser._actions:
        for flag in action.option_strings:
            for length in range(3, len(flag)):
                if flag.startswith("--") and flag[:length] not in known:
                    yield flag[:length] + ("" if action.nargs == 0 else "=" + value(action))


def test_no_parser_of_any_noun_or_verb_takes_a_flag_cut_short():
    found = dict(tree(build_parser()))
    assert {path[0] for path in found if path} == set(MODULES)
    assert {(), ("po",), ("po", "hold"), ("stock", "remove"), ("get",)} - set(found) == set()
    assert [" ".join(path) for path, parser in found.items() if parser.allow_abbrev] == []


def test_every_flag_of_every_verb_is_refused_when_cut_short(usage, capsys):
    ap = build_parser()
    found = dict(tree(ap))
    verbs = {path: parser for path, parser in found.items()
             if not any(isinstance(a, argparse._SubParsersAction) for a in parser._actions)}
    for path, parser in verbs.items():
        ap.parse_args([*path, *enough(parser)])

    tried, taken = [], []
    for path, parser in found.items():
        # a flag before the noun, or between noun and verb, needs a verb after it
        rest = next([*verb[len(path):], *enough(verbs[verb])] for verb in verbs
                     if verb[:len(path)] == path)
        for flag in shortened(parser):
            argv = [*path, flag, *rest]
            tried.append((" ".join(path), flag))
            try:
                ap.parse_args(argv)
                taken.append((argv, "parsed"))
            except SystemExit:
                taken.append((argv, "printed the help"))
            except UsageError as e:
                if str(e) != f"unrecognized arguments: {flag}":
                    taken.append((argv, str(e)))
    assert taken == []
    # the walk is not an empty one: these were among those tried
    assert {("po hold", "--a"), ("po hold", "--appl"), ("", "--app"), ("", "--lim=1"),
            ("stock remove", "--allow-d"), ("po set", "--supplier=1"),
            ("so set", "--customer=1"), ("po", "--hel"), ("get", "--par=1")} - set(tried) == set()
    assert len(tried) > 5000


@pytest.mark.parametrize("argv, error", [
    (["po", "hold", "PO-0012", "--a"], "unrecognized arguments: --a"),
    (["po", "hold", "PO-0012", "--appl"], "unrecognized arguments: --appl"),
    (["--app", "po", "hold", "PO-0012"], "unrecognized arguments: --app"),
    (["project", "create", "--code", "X", "--description", "y", "--a"],
     "unrecognized arguments: --a"),
    (["project", "create", "--code", "X", "--desc", "y", "--apply"],
     "unrecognized arguments: --desc y"),
    (["stock", "remove", "pk:601", "--quantity", "5", "--notes", "scrapped", "--allow-d",
      "--apply"], "unrecognized arguments: --allow-d"),
    # --all is a flag of `stock list`; on `stock remove` it was read as --allow-delete
    (["stock", "remove", "pk:601", "--quantity", "5", "--notes", "scrapped", "--all"],
     "unrecognized arguments: --all"),
    # read as --supplier-reference and --customer-reference
    (["po", "set", "PO-0012", "--supplier", "Globex"],
     "unrecognized arguments: --supplier Globex"),
    (["so", "set", "SO-0012", "--customer", "Contoso"],
     "unrecognized arguments: --customer Contoso"),
    (["part", "list", "--lim", "5"], "unrecognized arguments: --lim 5"),
    (["part", "list", "--js"], "unrecognized arguments: --js"),
])
def test_a_flag_cut_short_is_a_usage_error(argv, error, capsys):
    client = FakeClient()
    with pytest.raises(SystemExit) as e:
        run(client, *argv)
    assert e.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1].split(": error: ")[1] == error
    assert client.lists == []


def test_a_flag_spelt_out_is_read_before_the_noun_or_after_the_verb():
    ap = build_parser()
    a = ap.parse_args(["po", "hold", "PO-0012", "--apply"])
    assert (a.noun, a.verb, a.ref, a.apply, a.json, a.wide, a.limit) == \
        ("po", "hold", "PO-0012", True, False, False, 200)
    a = ap.parse_args(["--apply", "--limit=7", "po", "hold", "PO-0012", "--json"])
    assert (a.apply, a.json, a.wide, a.limit) == (True, True, False, 7)
    a = ap.parse_args(["stock", "remove", "pk:601", "--quantity=5", "--notes", "scrapped",
                       "--allow-delete"])
    assert (a.quantity, a.notes, a.allow_delete, a.apply) == (5.0, "scrapped", True, False)


def colours(sub, common):
    p = sub.add_parser("paint", help="an invented noun of a site")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("mix", parents=[common])
    x.add_argument("--colour")


def test_a_noun_a_site_adds_reads_its_flags_the_same_way(capsys):
    site = {**MODULES, "paint": types.SimpleNamespace(register=colours)}
    ap = build_parser(site)
    assert ap.parse_args(["paint", "mix", "--colour", "red"]).colour == "red"
    assert [" ".join(path) for path, parser in tree(ap) if parser.allow_abbrev] == []
    for argv, unrecognised in ((["paint", "mix", "--col", "red"], "--col red"),
                               (["paint", "mix", "--colour", "red", "--ap"], "--ap")):
        with pytest.raises(SystemExit) as e:
            ap.parse_args(argv)
        assert e.value.code == 2
        assert capsys.readouterr().err.splitlines()[-1] == \
            f"inventree-cli: error: unrecognized arguments: {unrecognised}"


# -- --limit ---------------------------------------------------------------

@pytest.mark.parametrize("argv, given", [
    (["tag", "list", "--limit", "0"], "0"),
    (["tag", "list", "--limit", "-5"], "-5"),
    (["--limit", "0", "tag", "list"], "0"),
    (["get", "part/", "--limit=0"], "0"),
    (["part", "list", "--limit", "many"], "many"),
    (["part", "list", "--limit", "2.5"], "2.5"),
    (["part", "list", "--limit", ""], ""),
])
def test_a_limit_below_one_is_a_usage_error_and_nothing_is_read(argv, given, capsys):
    client = FakeClient()
    with pytest.raises(SystemExit) as e:
        run(client, *argv)
    assert e.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1].split(": error: ")[1] == \
        f"argument --limit: must be a whole number, 1 or more, not {given!r}"
    assert client.lists == []


def test_a_limit_of_one_or_more_is_taken_as_a_number():
    ap = build_parser()
    assert [ap.parse_args(argv).limit for argv in (
        ["tag", "list"], ["tag", "list", "--limit", "1"], ["--limit", "5000", "tag", "list"],
        ["--limit", "3", "tag", "list", "--limit", "9"])] == [200, 1, 5000, 9]


def test_a_verb_can_tell_a_limit_that_was_given_from_the_default():
    ap = build_parser()
    assert [ap.parse_args(argv).limit_given for argv in (
        ["tag", "list"], ["tag", "list", "--limit", "200"], ["--limit", "200", "tag", "list"],
        ["--json", "tag", "list"])] == [False, True, True, False]


def test_resend_is_read_before_the_noun_or_after_the_verb():
    ap = build_parser()
    assert [ap.parse_args(argv).resend for argv in (
        ["po", "hold", "PO-0012"], ["po", "hold", "PO-0012", "--resend"],
        ["--resend", "po", "hold", "PO-0012"])] == [False, True, True]


# -- main() ----------------------------------------------------------------

ITEM = {"pk": 405, "serial": "Q395", "status": 10, "status_text": "OK",
        "part_detail": {"name": "WIDGET-A"}}
PLAIN = Config(server="https://inventree.example", token="unused", log=None)
# only with `standard_states`: main() and run() keep a site's states
SITE = Config(server="https://inventree.example", token="unused", log=None,
              stock_status={"Under Review": 80})


@pytest.fixture
def standard_states(monkeypatch):
    """A state a site adds is kept for the life of the process, so each
    test starts from a copy."""
    monkeypatch.setattr(v.common, "STOCK_STATUS", dict(v.common.STOCK_STATUS))
    monkeypatch.setattr(v.common, "STOCK_STATUS_TEXT", dict(v.common.STOCK_STATUS_TEXT))
    monkeypatch.setattr(v, "STOCK_STATUS", v.common.STOCK_STATUS)
    monkeypatch.setattr(v, "STOCK_STATUS_TEXT", v.common.STOCK_STATUS_TEXT)


@pytest.fixture
def connected(monkeypatch):
    """main() with a FakeClient where it would connect to a server."""
    def to(client):
        def connect(config, policy=None, apply=False, argv=None, args=None):
            client.config, client.args = config, args
            return client
        monkeypatch.setattr(entry, "Client", connect)
        return client
    return to


def noun(run_, name="demo"):
    """An invented noun with one verb, as a site would add one."""
    def register(sub, common):
        s = sub.add_parser(name).add_subparsers(dest="verb", required=True)
        s.add_parser("go", parents=[common])
    return {name: types.SimpleNamespace(register=register, run=run_)}


STATUS = ["stock", "status", "pk:405", "--status", "under review"]
CHANGE = ("stock.status", "POST", "stock/change_status/",
          {"items": [405], "status": 80, "note": ""})


def test_main_registers_the_stock_states_of_the_site(standard_states, connected):
    seen = connected(FakeClient(Recorder(), **{"stock/405/": ITEM})).policy.seen
    assert main(STATUS, config=SITE) == 0
    assert [(event, given["method"], given["url"], given["payload"])
            for event, given in seen] == [CHANGE]


def test_main_holds_a_site_to_the_ceiling_in_the_environment(monkeypatch, connected):
    """Set to 0, it lets whoever runs the site's command propose and not
    write, whatever Config the site has built."""
    monkeypatch.setenv("INVENTREE_CLI_MAX_WRITES", "0")
    monkeypatch.setenv("INVENTREE_CLI_WAIT", "5")
    client = connected(FakeClient())
    for config in (PLAIN, lambda: PLAIN):
        assert main(["demo", "go"], config=config, modules=noun(lambda c, a: None)) == 0
        assert (client.config.max_writes, client.config.wait) == (0, 5.0)
    assert (PLAIN.max_writes, PLAIN.wait) == (None, None)


def test_a_setting_that_makes_no_sense_stops_a_sites_command_too(monkeypatch, connected, capsys):
    monkeypatch.setenv("INVENTREE_CLI_WAIT", "long")
    connected(FakeClient())
    assert main(["demo", "go"], config=PLAIN, modules=noun(lambda c, a: None)) == 2
    assert capsys.readouterr() == ("", "error: INVENTREE_CLI_WAIT must be a number of seconds, 0 "
                                   "or more, not 'long'\n")


def test_and_so_does_run_from_the_configuration_of_its_client(standard_states):
    assert sent(*STATUS, data={"stock/405/": ITEM}, config=SITE) == CHANGE


def test_without_a_site_the_state_is_unknown_to_run(standard_states):
    assert refused(FakeClient(**{"stock/405/": ITEM}),
                   "stock", "status", "pk:405", "--status", "under review") == (
        "unknown stock status 'under review'; one of ok, attention, damaged, destroyed, "
        "rejected, lost, quarantined, returned")


def test_a_refusal_shows_control_characters_as_escapes_and_keeps_its_lines(connected, capsys):
    def run_(c, a):
        raise CliError("part 401 (WIDGET\x1b[2K\rapplied: pk 12) is locked:\n"
                       "  line 81\twants 5\u2028line 82")
    connected(FakeClient())
    assert main(["demo", "go"], config=PLAIN, modules=noun(run_)) == 1
    assert capsys.readouterr().err == (
        "error: part 401 (WIDGET\\x1b[2K\\rapplied: pk 12) is locked:\n"
        "  line 81\twants 5\\u2028line 82\n")


def test_a_closed_pipe_inside_a_command_ends_it_quietly(connected, capsys):
    def run_(c, a):
        print("line 1")
        raise BrokenPipeError(32, "Broken pipe")
    connected(FakeClient())
    assert main(["demo", "go"], config=PLAIN, modules=noun(run_)) == 141
    assert capsys.readouterr() == ("line 1\n", "")


def test_an_interrupt_ends_quietly_and_a_crash_with_a_code_of_its_own(connected, capsys):
    def interrupted(c, a):
        raise KeyboardInterrupt
    connected(FakeClient())
    assert main(["demo", "go"], config=PLAIN, modules=noun(interrupted)) == 130
    assert capsys.readouterr() == ("", "")

    def crashed(c, a):
        raise RuntimeError("unforeseen")
    assert main(["demo", "go"], config=PLAIN, modules=noun(crashed)) == 4
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.splitlines()[0] == "Traceback (most recent call last):"
    assert out.err.splitlines()[-2:] == [
        "RuntimeError: unforeseen",
        "error: inventree-cli failed (this is a bug); nothing was sent"]


# -- the exit code once a request has gone -----------------------------------

REPEAT = "a write had been sent: check the record before repeating the command"


def http(status, body):
    return requests.exceptions.HTTPError({"status_code": status, "body": body})


@pytest.fixture
def writer(connected, monkeypatch):
    """main() running `demo go`, which sends one POST per answer given and
    then does `then`. An answer that is an exception is raised."""
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))

    def to(*answers, then=None, flags=("--apply",), policy=None, **data):
        def run_(c, a):
            for n, _ in enumerate(answers):
                c.write("POST", f"order/{['po', 'so', 'ro'][n]}/", {"n": n}, target=f"new {n}")
            if then:
                then(c, a)
        client = connected(FakeClient(policy, **data))
        client.apply, client.api = "--apply" in flags, mock.Mock()
        client.api.request.side_effect = [
            a if isinstance(a, BaseException) else mock.Mock(**{"json.return_value": a})
            for a in answers]
        client.wait_seconds, client.logged = 0, logged
        with monkeypatch.context() as m:
            # these requests are invented, and held to no schema
            m.setattr(FakeClient, "write", api.Client.write)
            return main(["demo", "go", *flags], config=PLAIN, modules=noun(run_))
    to.logged = logged
    return to


def fail(error):
    def then(c, a):
        raise error
    return then


@pytest.mark.parametrize("answers, then, code, last", [
    ([{"pk": 7}], None, 0, None),
    ([http(400, "no")], None, 2, "error: POST order/po/: HTTP 400: no"),
    ([requests.exceptions.ConnectTimeout("late")], None, 2, "error: POST order/po/: late"),
    ([requests.exceptions.ReadTimeout("late")], None, 3,
     "error: POST order/po/: no answer from the server (late). It may still have applied the "
     "request: check the record before sending it again"),
    # after a request that was applied, whatever its own code is
    ([{"pk": 7}, http(400, "no")], None, 3, f"note: {REPEAT}"),
    ([{"pk": 7}], fail(CliError("shipment 1 is not checked")), 3, f"note: {REPEAT}"),
    ([{"pk": 7}], fail(ApiError("download /media/a.pdf: gone")), 3, f"note: {REPEAT}"),
    ([{"pk": 7}], fail(BrokenPipeError(32, "Broken pipe")), 3,
     f"error: the reader of the output has gone; {REPEAT}"),
    ([{"pk": 7}], fail(RuntimeError("unforeseen")), 3,
     f"error: inventree-cli failed (this is a bug); {REPEAT}"),
    ([{"pk": 7}], fail(KeyboardInterrupt()), 130, None),
    # refused by the server, and then something else
    ([http(400, "no")], fail(AssertionError("not reached")), 2,
     "error: POST order/po/: HTTP 400: no"),
])
def test_what_an_exit_code_says_of_what_was_sent(writer, capsys, answers, then, code, last):
    assert writer(*answers, then=then) == code
    err = capsys.readouterr().err.splitlines()
    assert (err[-1] if err else None) == last


def test_a_refusal_after_a_write_is_shown_before_the_note(writer, capsys):
    assert writer({"pk": 7}, then=fail(CliError("shipment 1 is not checked"))) == 3
    assert capsys.readouterr().err == f"error: shipment 1 is not checked\nnote: {REPEAT}\n"


def test_a_write_that_is_only_queued_is_not_a_success(writer, capsys):
    waiting = {"task_id": "555", "complete": False, "success": False}
    assert writer(waiting, **{"background-task/555/": waiting}) == 3
    out = capsys.readouterr()
    assert out.out.splitlines()[-1] == (
        "queued; no result yet: do not send it again; check order/po/")
    assert out.err == "waiting for the server to finish\n"


@pytest.mark.parametrize("then, code", [
    (None, 0), (fail(CliError("no")), 1), (fail(ApiError("no")), 2),
    (fail(RuntimeError("no")), 4),
])
def test_a_dry_run_never_ends_as_if_it_had_sent_something(writer, then, code):
    assert writer({}, then=then, flags=()) == code


# -- a write under --json ------------------------------------------------------

def result(capsys):
    """stdout read as one JSON object, and stderr."""
    out = capsys.readouterr()
    return json.loads(out.out), out.err


PLANNED = 'target:  new 0\nrequest: POST order/po/\npayload: {\n  "n": 0\n}\n'
REQUEST = {"method": "POST", "url": "order/po/", "target": "new 0", "payload": {"n": 0},
           "outcome": "applied", "pks": [7], "created": [], "response": {"pk": 7}}


def test_an_applied_write_is_one_object_and_its_text_goes_to_stderr(writer, capsys):
    assert writer({"pk": 7}, flags=("--apply", "--json")) == 0
    assert result(capsys) == (
        {"event": "demo.go", "outcome": "applied", "pks": [7], "requests": [REQUEST],
         "files": [], "error": None},
        f"{PLANNED}applied: pk 7\n")


def test_so_is_a_dry_run(writer, capsys):
    assert writer({}, {}, flags=("--json",)) == 0
    found, err = result(capsys)
    planned = {**REQUEST, "outcome": "dry-run", "pks": [], "response": None}
    assert found == {
        "event": "demo.go", "outcome": "dry-run", "pks": [], "files": [], "error": None,
        "requests": [planned, {**planned, "url": "order/so/", "target": "new 1",
                               "payload": {"n": 1}}]}
    assert err.startswith(f"{PLANNED}dry run; re-run with --apply to send\n")


@pytest.mark.parametrize("answers, then, code, outcome, each, pks, error", [
    ([http(400, "no")], None, 2, "refused", ["refused"], [], "POST order/po/: HTTP 400: no"),
    ([{"pk": 7}, http(400, "no")], None, 3, "incomplete", ["applied", "refused"], [7],
     "POST order/so/: HTTP 400: no"),
    ([{"pk": 7}, http(504, "late")], None, 3, "unknown", ["applied", "unknown"], [7],
     "POST order/so/: no answer from the server (HTTP 504: late). It may still have applied "
     "the request: check the record before sending it again"),
    ([{"pk": 7}, {"pk": 8}], fail(CliError("lp failed")), 3, "incomplete",
     ["applied", "applied"], [7, 8], "lp failed"),
    ([{"pk": 7}], fail(RuntimeError("unforeseen")), 3, "incomplete", ["applied"], [7],
     f"inventree-cli failed (this is a bug); {REPEAT}"),
    ([{"pk": 7}], fail(KeyboardInterrupt()), 130, "incomplete", ["applied"], [7], "interrupted"),
    ([KeyboardInterrupt()], None, 130, "unknown", ["unknown"], [], "interrupted"),
])
def test_the_object_is_printed_however_the_command_ends(writer, capsys, answers, then, code,
                                                        outcome, each, pks, error):
    assert writer(*answers, then=then, flags=("--apply", "--json")) == code
    found, _ = result(capsys)
    assert (found["outcome"], [r["outcome"] for r in found["requests"]], found["pks"],
            found["error"]) == (outcome, each, pks, error)


def test_a_closing_read_that_fails_leaves_a_write_the_success_it_was(writer, capsys):
    def then(c, a):
        assert common.read_again(lost("order/po/7/"), "PO-0012") is None
    assert writer({"pk": 7}, then=then, flags=("--apply", "--json")) == 0
    found, err = result(capsys)
    assert (found["outcome"], found["error"], err) == (
        "applied", None, f"{PLANNED}applied: pk 7\nnote: PO-0012 could not be read again (GET "
        "order/po/7/: HTTP 502: Bad Gateway); what was sent stands\n")


def test_a_write_that_is_only_queued_is_not_called_incomplete(writer, capsys):
    """That word is for one that was applied."""
    waiting = {"task_id": "555", "complete": False, "success": False}
    assert writer(waiting, then=fail(CliError("no file yet")), flags=("--apply", "--json"),
                  **{"background-task/555/": waiting}) == 3
    assert result(capsys)[0]["outcome"] == "queued"


def test_the_log_keeps_its_own_words_for_a_command_that_is_incomplete(writer):
    assert writer({"pk": 7}, http(400, "no"), flags=("--apply", "--json")) == 3
    assert [entry_["outcome"] for entry_ in writer.logged] == ["applied", "refused"]


SHELF = {"stock/location/203/": {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf",
                                 "structural": False}}
WIDGET = {"part/401/": {"pk": 401, "name": "WIDGET", "active": True, "trackable": True,
                        "purchaseable": True}}
MAKER = {"company/531/": {"pk": 531, "name": "Globex", "is_supplier": True, "active": True,
                          "is_manufacturer": True}}
SLIP = {"order/so/72/": {"pk": 72, "reference": "SO-0012"},
        "report/template/": [{"pk": 1, "name": "Slip", "enabled": True}]}
PDF = {"pk": 142, "complete": True, "output": "/media/data_output/a.pdf"}
NOTED = ["stock", "create", "--part", "pk:401", "--location", "pk:203", "--serials", "Q361,Q362",
         "--notes", "x"]


@pytest.mark.parametrize("argv, data, answers, code, outcome, pks, each", [
    (NOTED, {**WIDGET, **SHELF}, [[{"pk": 607}, {"pk": 608}], {"pk": 74}, {"pk": 75}],
     0, "applied", [607, 608], [[607, 608], [74], [75]]),
    (NOTED, {**WIDGET, **SHELF}, [[{"pk": 607}, {"pk": 608}], http(403, "no")],
     3, "incomplete", [607, 608], [[607, 608], []]),
    (["company", "part-add", "pk:531", "--part", "pk:401", "--sku", "M-1", "--maker"],
     {**WIDGET, **MAKER}, [{"pk": 561}, {"pk": 542}], 0, "applied", [542], [[561], [542]]),
    # the supplier part, which the command is about, was not made
    (["company", "part-add", "pk:531", "--part", "pk:401", "--sku", "M-1", "--maker"],
     {**WIDGET, **MAKER}, [{"pk": 561}, http(400, "no")], 3, "incomplete", [], [[561], []]),
    (["so", "pdf", "pk:72", "--template", "Slip", "--attach"], SLIP, [PDF, {"pk": 164}],
     0, "applied", [142], [[142], [164]]),
])
def test_the_pks_at_the_top_are_those_of_what_the_command_is_about(
        connected, monkeypatch, tmp_path, capsys, argv, data, answers, code, outcome, pks, each):
    """A script that creates a record reads its pk there, and would take
    that of the note for another."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(api, "append_log", lambda path, entry_: None)
    client = connected(FakeClient(**data))
    client.apply, client.api = True, mock.Mock()
    client.api.request.side_effect = [
        a if isinstance(a, Exception) else mock.Mock(**{"json.return_value": a}) for a in answers]
    client.api.downloadFile.side_effect = saves
    assert main([*argv, "--json", "--apply"], config=PLAIN) == code
    found, err = result(capsys)
    assert (found["outcome"], found["pks"], [r["pks"] for r in found["requests"]]) == (
        outcome, pks, each)
    # the text still names the pk of every request
    assert [line for line in err.splitlines() if line.startswith("applied")] == [
        f"applied: pk {', '.join(map(str, p))}" for p in each if p]


def test_the_plan_is_on_stderr_before_the_request_goes(connected, monkeypatch, capsys):
    monkeypatch.setattr(api, "append_log", lambda path, entry: None)
    seen = []

    def request(url, **given):
        seen.append(capsys.readouterr())
        return mock.Mock(**{"json.return_value": {"pk": 401}})

    def run_(c, a):
        print("description: 'x' -> 'y'")
        c.write("PATCH", "part/401/", {"description": "y"}, target="part 401 WIDGET")
    client = connected(FakeClient())
    client.apply, client.api = True, mock.Mock()
    client.api.request.side_effect = request
    main(["demo", "go", "--json", "--apply"], config=PLAIN, modules=noun(run_))
    assert seen == [("", "description: 'x' -> 'y'\ntarget:  part 401 WIDGET\n"
                         "request: PATCH part/401/\npayload: {\n  \"description\": \"y\"\n}\n")]


def test_a_write_the_policy_refuses_is_an_object_too(writer, capsys):
    assert writer({}, flags=("--json",), policy=Refuse()) == 1
    assert result(capsys) == (
        {"event": "demo.go", "outcome": "refused", "pks": [], "requests": [], "files": [],
         "error": "demo.go is not allowed here"}, "error: demo.go is not allowed here\n")


def test_no_change_is_an_object_too(connected, capsys):
    connected(FakeClient())
    assert main(["demo", "go", "--json"], config=PLAIN, modules=noun(
        lambda c, a: output.no_change("part 401 already reads as given"))) == 0
    assert result(capsys) == (
        {"event": "demo.go", "outcome": "no-change", "pks": [], "requests": [], "files": [],
         "error": None}, "no change: part 401 already reads as given\n")


def test_what_a_verb_prints_as_json_after_a_write_is_not_a_second_object(writer, capsys):
    assert writer({"pk": 7}, then=lambda c, a: output.emit_json({"pk": 7}),
                  flags=("--apply", "--json")) == 0
    found, err = result(capsys)
    assert (found["outcome"], err) == ("applied", f'{PLANNED}applied: pk 7\n{{\n  "pk": 7\n}}\n')


def test_a_read_prints_the_servers_objects_as_before(connected, capsys):
    connected(FakeClient(**{"tag/": [{"pk": 1, "name": "10kΩ"}]}))
    assert main(["tag", "list", "--json"], config=PLAIN) == 0
    assert capsys.readouterr() == ('[\n  {\n    "pk": 1,\n    "name": "10kΩ"\n  }\n]\n', "")


def test_a_read_that_fails_prints_nothing_on_stdout(connected, capsys):
    connected(FakeClient())
    assert main(["part", "show", "pk:999", "--json"], config=PLAIN) == 1
    out = capsys.readouterr()
    assert (out.out, out.err.splitlines()[-1][:7]) == ("", "error: ")


def test_a_write_verb_refused_before_it_could_write_is_an_object(connected, capsys):
    """Its help says that it writes; nothing it did shows it."""
    connected(FakeClient())
    assert main(["stock", "remove", "pk:999", "--quantity", "5", "--notes", "x", "--json"],
                config=PLAIN) == 1
    found, err = result(capsys)
    assert found == {"event": "stock.remove", "outcome": "refused", "pks": [], "requests": [],
                     "files": [], "error": err[len("error: "):-1]}


@pytest.mark.parametrize("apply, outcome, files", [
    (False, "dry-run", []), (True, "applied", ["a.pdf"])])
def test_a_file_saved_here_is_named(connected, monkeypatch, tmp_path, capsys, apply, outcome,
                                    files):
    monkeypatch.chdir(tmp_path)
    client = connected(FakeClient(**{"attachment/5/": {
        "pk": 5, "attachment": "/media/a.pdf", "filename": "a.pdf", "model_type": "part",
        "model_id": 401}}))
    client.apply, client.api = apply, mock.Mock()
    client.api.downloadFile.side_effect = saves
    assert main(["attachment", "get", "5", "--json"], config=PLAIN) == 0
    found, _ = result(capsys)
    assert found == {"event": "attachment.get", "outcome": outcome, "pks": [], "requests": [],
                     "files": files, "error": None}


READS = {"show", "list", "templates", "bom", "params", "used-in", "requirements", "pricing",
         "attachments", "history", "serials", "tests", "parts", "contacts", "maker-parts",
         "price-breaks", "lines", "allocations", "scan", "get"}


def test_the_help_of_every_verb_that_writes_says_so():
    """main() goes by it where a verb is refused before it shows what it does."""
    ap = build_parser()
    verbs = [path for path, parser in tree(ap)
             if path and not any(isinstance(x, argparse._SubParsersAction)
                                 for x in parser._actions)]
    unmarked = {path for path in verbs if not entry._says_that_it_writes(ap, path)}
    assert {path[-1] for path in unmarked} - READS == set()
    assert {("po", "receive"), ("stock", "remove"), ("part", "template-set"),
            ("attachment", "get"), ("test", "add")} & unmarked == set()


@pytest.mark.parametrize("words", [["paint", "mix"], ["paint", "unheard-of"]])
def test_a_noun_of_a_site_built_another_way_is_no_traceback(connected, capsys, words):
    """Its verb is a plain argument, and no help tells what it does."""
    def register(sub, common):
        p = sub.add_parser("paint", parents=[common], help="mix colours (write)")
        p.add_argument("verb")
    connected(FakeClient())
    assert main([*words, "--json"], config=PLAIN, modules={
        "paint": types.SimpleNamespace(register=register, run=fail(CliError("no colour")))}) == 1
    found, err = result(capsys)
    assert (found["event"], found["outcome"], err) == (
        ".".join(words), "refused", "error: no colour\n")


def verbs_of(parser) -> dict:
    return next((x.choices for x in parser._actions
                 if isinstance(x, argparse._SubParsersAction)), {})


def texts(path: Path):
    """Every text in a module but its docstrings, an f-string with {} for
    each value in it."""
    tree = ast.parse(path.read_text())
    inside = {id(x) for f in ast.walk(tree) if isinstance(f, ast.JoinedStr)
              for x in ast.walk(f) if x is not f}
    said = {id(x.value) for x in ast.walk(tree) if isinstance(x, ast.Expr)}

    def text(x):
        if isinstance(x, ast.JoinedStr):
            return "".join("{}" if isinstance(v, ast.FormattedValue) else text(v)
                           for v in x.values)
        return x.value if isinstance(x, ast.Constant) and isinstance(x.value, str) else ""
    return [text(x) for x in ast.walk(tree) if id(x) not in inside | said and text(x)]


def test_every_command_and_flag_that_a_message_names_is_there():
    """A refusal that names a way on which does not exist sends a script in
    circles."""
    nouns = verbs_of(build_parser())
    flags = {(noun, verb): set(parser._option_string_actions)
             for noun, p in nouns.items() for verb, parser in verbs_of(p).items()}
    known = set().union(*flags.values(), nouns["get"]._option_string_actions)
    unknown = []
    for path in sorted(Path(entry.__file__).parent.rglob("*.py")):
        for text in texts(path):
            unknown += [flag for flag in re.findall(r"--[a-z][a-z-]*[a-z]", text)
                        if flag not in known]
            for command in re.findall(r"`([a-z]+ [a-z-]+(?: [^`]*)?)`", text):
                noun, verb, *_ = command.split()
                if noun == "get":  # a path follows it, and no verb
                    continue
                used = set(re.findall(r"--[a-z][a-z-]*", command))
                if (noun, verb) not in flags or used - flags[noun, verb]:
                    unknown.append(command)
    assert unknown == []


def test_text_that_stdout_cannot_encode_is_escaped_in_the_object(writer, monkeypatch):
    import io
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="latin-1"))
    assert writer({"pk": 7, "name": "10k\u03a9"}, flags=("--apply", "--json")) == 0
    assert b'"name": "10k\\u03a9"' in raw.getvalue()


def test_a_name_that_stdout_cannot_encode_is_shown_with_an_escape(writer, monkeypatch):
    """A pipe under Windows takes the characters of one code page."""
    import io
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    assert writer({"pk": 7}, then=lambda c, a: print("RES 10k\u03a9 5\u20ac")) == 0
    assert raw.getvalue().splitlines()[-1] == b"RES 10k\\u03a9 5\x80"


def test_a_command_without_a_stdout_ends_with_its_own_code(writer, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    assert writer({"pk": 7}) == 0
    assert writer({"pk": 7}, flags=("--apply", "--json")) == 0
    assert writer(http(400, "no")) == 2


@pytest.mark.parametrize("error, sent_, code, err", [
    (BrokenPipeError(32, "Broken pipe"), True, 3,
     f"error: the reader of the output has gone; {REPEAT}\n"),
    (BrokenPipeError(32, "Broken pipe"), False, 141, ""),
    (OSError(28, "No space left on device"), True, 3,
     f"error: cannot write the output: No space left on device; {REPEAT}\n"),
    (OSError(28, "No space left on device"), False, 2,
     "error: cannot write the output: No space left on device\n"),
])
def test_output_that_is_lost_at_the_end(writer, connected, monkeypatch, capsys, error, sent_,
                                        code, err):
    """The line that says what was applied is lost with it."""
    class Lost:
        flushed = 0

        def write(self, text):
            return len(text)

        def flush(self):
            self.flushed += 1
            if self.flushed > sent_:  # the plan got through
                raise error

        def fileno(self):
            raise OSError("not a file")
    monkeypatch.setattr(sys, "stdout", Lost())
    if sent_:
        assert writer({"pk": 7}) == code
    else:
        connected(FakeClient())
        assert main(["demo", "go"], config=PLAIN, modules=noun(lambda c, a: print("x"))) == code
    monkeypatch.undo()
    assert capsys.readouterr().err == err


def test_a_stderr_without_a_reader_loses_no_log_entry(writer, monkeypatch):
    class Gone:
        def write(self, text):
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self):
            raise BrokenPipeError(32, "Broken pipe")
    monkeypatch.setattr(sys, "stderr", Gone())
    waiting = {"task_id": "555", "complete": False, "success": False}
    assert writer(waiting, **{"background-task/555/": waiting}) == 3
    assert [entry_["task"] for entry_ in writer.logged] == ["waiting", "queued"]


# A real pipe, closed by its reader: the case of `inventree-cli ... | head`.
CHILD = """
import pathlib, sys, time, types
from unittest import mock
from inventree_cli import CliError, __main__ as entry
from inventree_cli.testing import FakeClient

def register(sub, common):
    p = sub.add_parser("demo", parents=[common])
    p.add_argument("--lines", type=int)
    p.add_argument("--wait", action="store_true")
    p.add_argument("--refuse", action="store_true")
    p.add_argument("--write", choices=("answered", "slow"))

def request(url, **given):
    sys.stderr.write("the request is out\\n")
    if given["json"]["how"] == "slow":
        time.sleep(30)
    return mock.Mock(**{"json.return_value": {"pk": 71}})

def run(c, a):
    for n in range(a.lines):
        print(f"line {n}")
    if a.wait:
        sys.stdin.readline()
    if a.write:
        c.apply, c.api, c.args, a.verb = True, mock.Mock(), a, "go"
        c.config.log = pathlib.Path("writes.jsonl").absolute()
        c.api.request.side_effect = request
        c.write("POST", "order/po/", {"how": a.write}, target="new PO")
    if a.refuse:
        raise CliError("part 401 is locked")

client = FakeClient()
entry.Client = lambda config, policy, **given: client
sys.exit(entry.main(sys.argv[1:], config=client.config,
                    modules={"demo": types.SimpleNamespace(register=register, run=run)}))
"""


def piped(*argv, cwd=None, **given):
    root = Path(__file__).parent.parent
    return subprocess.Popen([sys.executable, "-c", CHILD, *argv], text=True, cwd=cwd or root,
                            env={**os.environ, "PYTHONPATH": str(root)},
                            **{"stdin": subprocess.PIPE, "stdout": subprocess.PIPE,
                               "stderr": subprocess.PIPE, **given})


def test_output_piped_to_a_reader_that_stops_early_is_no_traceback():
    child = piped("demo", "--lines", "200000")
    first = child.stdout.readline()
    child.stdout.close()
    child.stdin.close()
    assert (first, child.stderr.read(), child.wait(timeout=30)) == ("line 0\n", "", 141)
    child.stderr.close()


@pytest.mark.parametrize("argv, err, code", [
    (["demo", "--lines", "3", "--wait"], "", 141),
    (["demo", "--lines", "3", "--wait", "--refuse"], "error: part 401 is locked\n", 1),
])
def test_nor_when_the_reader_has_gone_before_a_short_answer_is_flushed(argv, err, code):
    """Python would find that out as it exits, and say so with code 120.
    A refusal keeps its own code."""
    child = piped(*argv)
    child.stdout.close()
    child.stdin.write("\n")
    child.stdin.close()
    assert (child.stderr.read(), child.wait(timeout=30)) == (err, code)
    child.stderr.close()


@pytest.fixture
def unread():
    """The write end of a pipe whose reader has gone."""
    read, write = os.pipe()
    os.close(read)
    yield write
    os.close(write)


@pytest.mark.parametrize("where", ["a pipe", "a full disk"])
@pytest.mark.parametrize("argv, code", [
    # what the server says is lost, so the outcome is not known
    (["demo", "--lines", "0", "--write", "answered"], 3),
    (["demo", "--lines", "0", "--refuse"], 1), (["demo", "--lines", "0", "--json"], 0),
    (["demo", "--no-such-flag"], 2),
])
def test_a_stderr_that_is_lost_leaves_the_exit_code_as_it_was(tmp_path, unread, where, argv,
                                                              code):
    """Python flushes stderr as it exits, and ends with 120 where it cannot."""
    with open("/dev/full", "w") as full:
        child = piped(*argv, cwd=tmp_path, stdin=subprocess.DEVNULL,
                      stderr=unread if where == "a pipe" else full)
        child.communicate(timeout=30)
    assert child.returncode == code


@pytest.mark.parametrize("argv", [["--help"], ["demo", "--help"]])
def test_help_that_nobody_reads_is_no_failure(unread, argv):
    child = piped(*argv, stdin=subprocess.DEVNULL, stdout=unread)
    _, err = child.communicate(timeout=30)
    assert (err, child.returncode) == ("", 0)


def test_output_read_to_its_end_exits_zero():
    child = piped("demo", "--lines", "3")
    out, err = child.communicate(timeout=30)
    assert (out, err, child.returncode) == ("line 0\nline 1\nline 2\n", "", 0)


def test_a_write_is_not_sent_once_the_reader_of_its_plan_has_gone(tmp_path):
    child = piped("demo", "--lines", "1", "--wait", "--write", "answered", cwd=tmp_path)
    child.stdout.close()
    child.stdin.write("\n")
    child.stdin.close()
    assert (child.stderr.read(), child.wait(timeout=30)) == ("", 141)
    child.stderr.close()
    assert list(tmp_path.iterdir()) == []


def test_the_plan_comes_before_the_request_and_the_error_last(tmp_path):
    """stdout and stderr on one pipe, as in `... --apply 2>&1 | tail -5`."""
    child = piped("demo", "--lines", "1", "--write", "answered", "--refuse", cwd=tmp_path,
                  stderr=subprocess.STDOUT)
    out, _ = child.communicate(timeout=30)
    assert (out, child.returncode) == (
        "line 0\n"
        "target:  new PO\n"
        "request: POST order/po/\n"
        'payload: {\n  "how": "answered"\n}\n'
        "the request is out\n"
        "applied: pk 71\n"
        "error: part 401 is locked\n"
        f"note: {REPEAT}\n", 3)


@pytest.mark.parametrize("number, code", [(signal.SIGTERM, 143), (signal.SIGHUP, 129),
                                          (signal.SIGINT, 130)])
def test_a_signal_while_the_request_is_out_is_logged_and_explained(tmp_path, number, code):
    child = piped("demo", "--lines", "0", "--write", "slow", cwd=tmp_path)
    assert child.stderr.readline() == "the request is out\n"
    child.send_signal(number)
    _, err = child.communicate(timeout=30)
    log = tmp_path / "writes.jsonl"
    assert (err, child.returncode) == (
        "interrupted: POST order/po/ was sent and may have been applied. Check the record "
        f"before sending it again; what is known is in {log}\n", code)
    assert [(e.get("task"), e.get("error"), e["outcome"], e["payload"])
            for e in map(json.loads, log.read_text().splitlines())] == [
        ("sending", None, "unknown", {"how": "slow"}),
        (None, "interrupted", "unknown", {"how": "slow"})]


def test_a_second_signal_does_not_cut_the_log_entry_short(connected, monkeypatch, tmp_path,
                                                          capsys):
    """A harness that wants a command gone often sends two."""
    log, real = tmp_path / "writes.jsonl", api.append_log

    def append(path, entry_):
        if entry_["outcome"] == "unknown" and "error" in entry_:
            signal.raise_signal(signal.SIGTERM)
        real(path, entry_)

    def request(url, **given):
        signal.raise_signal(signal.SIGTERM)
    monkeypatch.setattr(api, "append_log", append)
    client = connected(FakeClient())
    client.apply, client.api = True, mock.Mock()
    client.api.request.side_effect = request
    before = signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        code = main(["demo", "go", "--apply"], config=Config(
            server="https://inventree.example", token="unused", log=log), modules=noun(
            lambda c, a: c.write("POST", "order/po/71/hold/", {}, target="x")))
    finally:
        signal.signal(signal.SIGTERM, before)
    assert [(e.get("task"), e.get("error")) for e in map(json.loads, log.read_text().splitlines())
            ] == [("sending", None), (None, "interrupted")]
    assert (code, capsys.readouterr().err) == (
        143, "interrupted: POST order/po/71/hold/ was sent and may have been applied. Check the "
        f"record before sending it again; what is known is in {log}\n")


def test_a_signal_that_is_ignored_stays_ignored(tmp_path):
    """As under nohup, which ignores SIGHUP."""
    child = piped("demo", "--lines", "2", "--wait", cwd=tmp_path, stdout=subprocess.PIPE,
                  preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
    for number in (signal.SIGHUP, signal.SIGHUP):
        child.send_signal(number)
    out, err = child.communicate("\n", timeout=30)
    assert (out, err, child.returncode) == ("line 0\nline 1\n", "", 0)


def test_the_handlers_of_a_program_that_calls_main_are_left_as_they_were(connected):
    seen = {}

    def run_(c, a):
        seen.update({n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGHUP)})

    def own(number, frame):
        pass
    before = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGHUP)}
    connected(FakeClient())
    try:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGHUP, own)
        assert main(["demo", "go"], config=PLAIN, modules=noun(run_)) == 0
        assert seen[signal.SIGTERM].__qualname__ == "_ended_by_signals.<locals>.stop"
        assert seen[signal.SIGHUP] is own
        assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
        assert signal.getsignal(signal.SIGHUP) is own
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def test_main_may_run_outside_the_main_thread(connected):
    """Only the main thread may set a handler."""
    connected(FakeClient())
    codes = []
    thread = threading.Thread(target=lambda: codes.append(
        main(["demo", "go"], config=PLAIN, modules=noun(lambda c, a: None))))
    thread.start()
    thread.join()
    assert codes == [0]


# -- a policy found installed --------------------------------------------------

class Installed(Policy):
    def check(self, event, **given):
        raise CliError(f"{event} is not allowed here")


def installed(monkeypatch, **values):
    """Packages that declare a policy, by name, as pip leaves them."""
    points = []
    for name, value in values.items():
        point = importlib.metadata.EntryPoint(name="policy", value=value, group=entry.POLICY_GROUP)
        dist = types.SimpleNamespace(name=name.replace("_", "-"))
        points.append(point._for(dist))
    monkeypatch.setattr(entry, "entry_points",
                        lambda group: points if group == "inventree_cli.policy" else [])


@pytest.fixture
def asks(monkeypatch, capsys):
    """main() with a client that keeps the policy it is given."""
    class Asked(FakeClient):
        def __init__(self, config, policy=None, apply=False, argv=None, args=None):
            super().__init__(policy, config)
            self.args = args

    monkeypatch.setattr(entry, "Client", Asked)

    def to(**given):
        def run_(c, a):
            c.write("POST", "order/po/71/hold/", {}, target="PO PO-0012 -> On Hold")
        return main(["demo", "go"], config=PLAIN, modules=noun(run_), **given), \
            capsys.readouterr().err
    return to


def test_without_an_installed_policy_there_are_no_rules(asks, monkeypatch):
    installed(monkeypatch)
    assert asks() == (0, "")


def test_an_installed_policy_is_used_and_its_refusal_names_the_package(asks, monkeypatch):
    installed(monkeypatch, acme_rules=f"{__name__}:Installed")
    assert asks() == (1, "error: demo.go is not allowed here (a rule of the installed package "
                         "acme-rules)\n")


class Reads(Policy):
    def check(self, event, *, client, **given):
        raise ApiError("GET part/99999/: HTTP 404: not found")


class Faulty(Policy):
    """As one written when --price was still required."""

    def check(self, event, *, args, **given):
        return args.price > 500


def test_a_policy_that_fails_is_said_to_have_failed(asks, monkeypatch):
    """Neither a rule of the package nor a fault of this tool."""
    installed(monkeypatch, acme_rules=f"{__name__}:Reads")
    assert asks() == (2, "error: the site policy of acme-rules failed on demo.go (GET "
                         "part/99999/: HTTP 404: not found); nothing was sent\n")
    installed(monkeypatch, acme_rules=f"{__name__}:Faulty")
    code, err = asks()
    said = ("failed on demo.go (AttributeError: 'Namespace' object has no attribute 'price'); "
            "nothing was sent")
    assert (code, err.splitlines()[0], err.splitlines()[-1]) == (
        2, "Traceback (most recent call last):", f"error: the site policy of acme-rules {said}")
    # one given to main() has no package to name
    assert asks(policy=Faulty())[1].splitlines()[-1] == f"error: the site policy {said}"


def test_a_policy_that_fails_on_a_second_request_says_so_of_that_one(writer, capsys):
    class Second(Policy):
        def check(self, event, *, payload, **given):
            return 1 / (payload["n"] - 1)
    assert writer({"pk": 7}, {"pk": 8}, policy=Second()) == 3
    assert capsys.readouterr().err.splitlines()[-2:] == [
        "error: the site policy failed on demo.go (ZeroDivisionError: division by zero); this "
        "request was not sent", f"note: {REPEAT}"]


def test_a_policy_given_to_main_is_used_in_its_place(asks, monkeypatch):
    installed(monkeypatch, acme_rules=f"{__name__}:Installed")
    assert asks(policy=Policy()) == (0, "")
    assert asks(policy=Refuse()) == (1, "error: demo.go is not allowed here\n")


@pytest.mark.parametrize("packages, message", [
    ({"acme_rules": f"{__name__}:Installed", "globex_rules": f"{__name__}:Installed"},
     "more than one site policy is installed, by acme-rules and globex-rules. Uninstall all "
     "but one; nothing was read or sent"),
    ({"acme_rules": "acme_rules_missing:Rules"},
     "the site policy of acme-rules cannot be loaded (ModuleNotFoundError: No module named "
     "'acme_rules_missing'). Repair or uninstall that package; nothing was read or sent"),
    ({"acme_rules": "json:JSONDecoder"},
     "the site policy of acme-rules cannot be loaded (TypeError: json:JSONDecoder is not a "
     "subclass of inventree_cli.policy.Policy). Repair or uninstall that package; nothing was "
     "read or sent"),
])
def test_a_policy_that_cannot_be_used_stops_everything(monkeypatch, capsys, packages, message):
    def never(*args, **given):
        raise AssertionError("connected without the rules of the site")
    installed(monkeypatch, **packages)
    monkeypatch.setattr(entry, "Client", never)
    assert main(["part", "list"], config=never) == 2
    assert capsys.readouterr() == ("", f"error: {message}\n")


# -- the seam a site policy is tested through ----------------------------

class Refuse(Policy):
    def check(self, event, **given):
        raise CliError(f"{event} is not allowed here")


def test_a_policy_is_asked_before_the_target_request_and_payload_are_printed(capsys):
    """What a verb prints of its own before it calls write() comes first."""
    def run_(c, a):
        print("description: 'x' -> 'y'")
        c.write("PATCH", "part/401/", {"description": "y"}, target="part 401 WIDGET")
    for policy, printed in ((Refuse(), "description: 'x' -> 'y'\n"),
                            (Recorder(), "description: 'x' -> 'y'\n"
                                         "target:  part 401 WIDGET\n"
                                         "request: PATCH part/401/\n"
                                         'payload: {\n  "description": "y"\n}\n'
                                         "dry run; re-run with --apply to send\n")):
        try:
            run(FakeClient(policy), "demo", "go", modules=noun(run_))
            refusal = None
        except CliError as e:
            refusal = str(e)
        assert (capsys.readouterr().out, refusal) == (
            printed, "demo.go is not allowed here" if isinstance(policy, Refuse) else None)


def test_what_the_fake_answers_for_a_url_it_was_not_given():
    """An empty list, and no record. The real client raises ApiError for a
    GET the server answers 404; only get_or_none() answers None there."""
    c = FakeClient()
    assert (c.list("part/"), c.get("part/999/"), c.get_or_none("part/999/")) == ([], None, None)
    assert c.lists == [("part/", {})]


def test_each_fake_client_has_its_own_copy_of_the_standard_answers(monkeypatch):
    monkeypatch.setattr(testing, "USER", copy.deepcopy(testing.USER))
    monkeypatch.setattr(testing, "PATTERNS", copy.deepcopy(testing.PATTERNS))
    first = FakeClient()
    first.data["user/me/"]["username"] = "alice"
    first.data["user/owner/"].append({"pk": 62, "owner_model": "group", "name": "Purchasing"})
    first.data["user/owner/"][0]["name"] = "alice"
    first.data["settings/global/PURCHASEORDER_REFERENCE_PATTERN/"]["value"] = "P{ref:06d}"
    second = FakeClient()
    assert second.data["user/me/"] == {"pk": 1, "username": "tester"}
    assert second.data["user/owner/"] == [
        {"pk": 1, "owner_model": "user", "owner_id": 1, "name": "tester"}]
    assert second.data["settings/global/PURCHASEORDER_REFERENCE_PATTERN/"] == {
        "key": "PURCHASEORDER_REFERENCE_PATTERN", "value": "PO-{ref:04d}"}
    assert first.data["user/me/"] == {"pk": 1, "username": "alice"}


@pytest.mark.parametrize("flags", [(), ("--json",)])
def test_a_policy_test_needs_no_log_clock_or_environment(monkeypatch, capsys, flags):
    def never(*args):
        raise AssertionError("asked for")
    monkeypatch.setattr(api, "_now", never)
    monkeypatch.setattr(api, "_user", never)
    monkeypatch.setattr(os, "environ", {})
    c = FakeClient(**{"project-code/": []})
    argv = ["project", "create", "--code", "X-1", "--description", "y", *flags]
    for _ in range(2):  # each command starts afresh
        run(c, *argv)
        assert [r["outcome"] for r in c.requests] == ["dry-run"]
        assert c.about == c.requests
    assert capsys.readouterr().out.splitlines()[-1] == "dry run; re-run with --apply to send"


def test_an_answer_given_to_a_fake_client_replaces_the_standard_one():
    mine = {"pk": 7, "username": "alice"}
    c = FakeClient(**{"user/me/": mine})
    assert c.data["user/me/"] is mine
    assert c.data["user/owner/"] == [
        {"pk": 1, "owner_model": "user", "owner_id": 1, "name": "tester"}]


# -- an empty value is not read as none given ------------------------------------

HELD = {"pk": 605, "serial": None, "part": 401, "quantity": 10.0, "allocated": 0.0,
        "status": 10, "location": 203, "delete_on_deplete": False,
        "part_detail": {"name": "WIDGET", "testable": True}}
SERVER = {
    "stock/605/": HELD,
    "part/401/": {"pk": 401, "name": "WIDGET", "active": True, "salable": True,
                  "purchaseable": True, "trackable": False},
    "stock/location/203/": {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf",
                            "structural": False, "parent": None},
    "company/531/": {"pk": 531, "name": "Globex", "is_customer": True, "is_supplier": True,
                     "active": True},
    "company/part/541/": {"pk": 541, "SKU": "W-1", "supplier": 531, "part": 401},
    "order/so/72/": {"pk": 72, "reference": "SO-0012", "status": 10, "customer": 531},
    "order/ro/77/": {"pk": 77, "reference": "RMA-0012", "status": 10, "customer": 531},
    "part/test-template/": [{"pk": 57, "part": 401, "key": "leaktest",
                             "test_name": "Leak test", "enabled": True}],
    "label/template/": [{"pk": 9, "name": "Small", "enabled": True}],
    "report/template/": [{"pk": 1, "name": "InvenTree Sales Order", "enabled": True}],
}
NEW_STOCK = "stock create --part pk:401 --location pk:203 --quantity 1"
NO_REFERENCE = "--reference is empty; leave it out to take the next in sequence"
PRICED = "--quantity 1 --price 2 --currency"


@pytest.mark.parametrize("command, message", [
    ("stock count pk:605 --quantity 10 --location", "location reference '' is empty"),
    ("stock split pk:605 --quantity 1 --location", "location reference '' is empty"),
    (f"{NEW_STOCK} --status", "--status is empty"),
    (f"{NEW_STOCK} --supplier-part", "supplier part reference '' is empty"),
    (f"{NEW_STOCK} --batch", "--batch is empty"),
    (f"{NEW_STOCK} --lot", "--lot is empty"),
    ("test add pk:605 pk:57 --pass --attach", "--attach is empty"),
    ("test add pk:605 pk:57 --pass --date", "test date must be YYYY-MM-DD, got ''"),
    ("stock list --part", "part reference '' is empty"),
    ("stock list --batch", "--batch is empty"),
    ("stock list --location", "location reference '' is empty"),
    ("stock list --status", "--status is empty"),
    ("stock list --search", "--search is empty"),
    ("stock list --serial-prefix", "--serial-prefix is empty"),
    ("stock list --supplier", "company reference '' is empty"),
    ("stock list --customer", "company reference '' is empty"),
    ("stock list --serial-from", "--serial-from is empty"),
    ("stock list --serial-to", "--serial-to is empty"),
    ("so create --customer pk:531 --responsible", "--responsible is empty"),
    ("ro create --customer pk:531 --responsible", "--responsible is empty"),
    ("to create --to pk:203 --responsible", "--responsible is empty"),
    ("so create --customer pk:531 --reference", NO_REFERENCE),
    ("ro create --customer pk:531 --reference", NO_REFERENCE),
    ("to create --to pk:203 --reference", NO_REFERENCE),
    ("to create --to pk:203 --from", "location reference '' is empty"),
    ("to create --consume --to", "location reference '' is empty"),
    (f"so add-line pk:72 --part pk:401 {PRICED}", "--currency is empty"),
    (f"so add-extra pk:72 --reference Carriage {PRICED}", "--currency is empty"),
    (f"ro add-extra pk:77 --reference Carriage {PRICED}", "--currency is empty"),
    (f"part price-break-add pk:401 --kind sale {PRICED}", "--currency is empty"),
    (f"company price-break-add pk:531 --supplier-part pk:541 {PRICED}",
     "--currency is empty"),
    ("company create --name Initech --currency", "--currency is empty"),
    ("company part-add pk:531 --part pk:401 --pack", "--pack is empty"),
    ("location set pk:203 --name Rack --parent", "location reference '' is empty"),
    ("location set pk:203 --name Rack --type",
     "location_type is empty; to empty the field use --clear type"),
    ("so list --customer", "company reference '' is empty"),
    ("ro list --customer", "company reference '' is empty"),
    ("part list --search", "--search is empty"),
    ("category list --search", "--search is empty"),
    ("location list --search", "--search is empty"),
    ("project list --search", "--search is empty"),
    ("tag list --search", "--search is empty"),
    ("so pdf pk:72 --template", "--template is empty"),
    ("so pdf pk:72 --output", "--output is empty"),
    ("part label pk:401 --template Small --printer", "--printer is empty"),
    ("part label pk:401 --template Small --output", "--output is empty"),
    ("part attach pk:401 quote.pdf --as", "--as is empty"),
])
def test_an_empty_value_for_an_optional_flag_is_refused_and_not_dropped(command, message):
    """An unset shell variable gives one. Read as no value, the flag was
    left out without a word: a list held everything, and a write went
    ahead with a default in its place."""
    policy = Recorder()
    assert refused(FakeClient(policy, **SERVER), *command.split(), "") == message
    assert policy.seen == []
