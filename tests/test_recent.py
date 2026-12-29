"""What the write log says of the last hours, and what is held back because
of it: the same command while its first outcome is not known or while it
got part of the way, and writes over the ceiling."""

import datetime as dt
import json
import math
from unittest import mock

import pytest
import requests

from inventree_cli import CliError, api, recent
from inventree_cli.config import Config
from inventree_cli.testing import FakeClient, run
from support import saves
from test_client_write import client

NOW = dt.datetime.fromisoformat("2003-09-09T12:00:00+00:00")
HOST = "https://inventree.example"
CREATE = ["po", "create", "--supplier", "Acme"]


@pytest.fixture(autouse=True)
def noon_utc(monkeypatch):
    """The local zone, in which times are shown."""
    import time
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def entry(outcome="applied", at="10:42", day="09", argv=CREATE, url="order/po/", method="POST",
          **more):
    return {"time": f"2003-09-{day}T{at}:00+00:00", "user": "alice", "server": HOST, "api": 570,
            "argv": argv, "event": "po.create", "method": method, "url": url,
            "outcome": outcome, **more, "payload": {"supplier": 531}, "files": [],
            "before": None}


def old(**more):
    """An entry as version 0.3.1 wrote it."""
    return {"time": "2003-09-09T10:42:00+00:00", "user": "alice", "argv": CREATE,
            "event": "po.create", "method": "POST", "url": "order/po/",
            "payload": {"supplier": 531}, "files": [], "before": None, **more}


def log(tmp_path, *entries):
    path = tmp_path / "writes.jsonl"
    path.write_text("".join(e if isinstance(e, str) else api.log_line(e) + "\n"
                            for e in entries))
    return path


def read(path, argv=CREATE, user="alice", server=HOST):
    return recent.read(path, NOW, user, server, argv)


def counted(path, **given):
    found = read(path, **given)
    return found.writes, found.limited


# -- the same command --------------------------------------------------------

def test_flags_that_do_not_change_what_is_asked_are_left_out():
    assert recent.same_command(
        ["--apply", "--limit", "7", "po", "create", "--supplier", "Acme", "--json", "--wide",
         "--limit=9", "--resend", "--again"]) == [*CREATE, "--again"]


@pytest.mark.parametrize("became", ["unknown", "queued"])
def test_a_command_whose_outcome_is_not_known_is_held_back(tmp_path, became):
    """A process stopped while it waited leaves its first entry alone."""
    path = log(tmp_path, entry("applied", at="09:00"),
               entry(became, **({"task": "waiting"} if became == "queued" else {})))
    assert recent.held_back(read(path), NOW, "order/po/") == (
        "this command was sent at 10:42 and may have been applied. Check order/po/. If it was "
        "not applied, or if this is a new one, add --resend")


def test_a_time_on_the_day_before_is_shown_with_its_date(tmp_path):
    path = log(tmp_path, entry("unknown", at="22:15", day="08"))
    assert recent.held_back(read(path), NOW, "order/po/") == (
        "this command was sent at 2003-09-08 22:15 and may have been applied. Check order/po/. "
        "If it was not applied, or if this is a new one, add --resend")


@pytest.mark.parametrize("entries", [
    [entry("unknown"), entry("applied", at="10:50")],
    [entry("queued", task="waiting"), entry("queued", at="10:50", task="queued")],
    [entry("unknown", method="PATCH", url="order/po/71/")],
    [entry("unknown", url="label/print/")], [entry("unknown", url="report/print/")],
    [entry("unknown", argv=[*CREATE, "--again"])],
    [{**entry("unknown"), "server": "https://other.example"}],
    [{**entry("unknown"), "user": "bob"}],
    [entry("unknown", at="15:59", day="08")],  # more than 20 hours ago
    # a clock that was years ahead
    [{**entry("unknown"), "time": "2031-01-01T00:00:00+00:00"}],
    [],
])
def test_nothing_else_is_held_back(tmp_path, entries):
    assert recent.held_back(read(log(tmp_path, *entries)), NOW, "order/po/") is None


def test_a_job_that_runs_every_night_does_not_meet_its_own_run_of_the_night_before(tmp_path):
    """The ceiling counts over the whole of a day all the same."""
    def looked_back(at, became):
        found = read(log(tmp_path, entry(became, at=at, day="08")))
        return recent.held_back(found, NOW, "order/po/"), recent.sent_before(found, NOW), \
            found.writes
    # 20 hours before noon, to the minute
    assert looked_back("16:00", "unknown") == (
        "this command was sent at 2003-09-08 16:00 and may have been applied. Check order/po/. "
        "If it was not applied, or if this is a new one, add --resend", None, 1)
    assert looked_back("15:59", "unknown") == (None, None, 1)
    assert looked_back("16:00", "applied") == (
        None, "the same command was applied at 2003-09-08 16:00", 1)
    assert looked_back("15:59", "applied") == (None, None, 1)


@pytest.mark.parametrize("newest, note", [
    (entry("applied", result_pks=[901]), "the same command was applied at 10:42 (pk 901)"),
    (entry("applied"), "the same command was applied at 10:42"),
    (entry("queued", task="queued", result_pks=[901, 902]),
     "the same command was queued on the server at 10:42 (pk 901, 902)"),
    (entry("failed"),
     "the same command was taken by the server, which then failed at it, at 10:42"),
    (entry("not-stored"),
     "the same command was applied, but not all of it was stored, at 10:42"),
    (entry("refused"), None), (entry("unknown"), None),
])
def test_a_command_that_took_effect_is_noted(tmp_path, newest, note):
    assert recent.sent_before(read(log(tmp_path, newest)), NOW) == note


def test_a_refused_second_request_does_not_hide_the_first(tmp_path):
    found = read(log(tmp_path, entry("applied", result_pks=[8]),
                     entry("refused", at="10:43", url="company/part/")))
    assert recent.sent_before(found, NOW) == "the same command was applied at 10:42 (pk 8)"


OTHER = ["po", "create", "--supplier", "pk:531"]
POSTED = ("POST", "order/po/", {"supplier": 531}, [])


@pytest.mark.parametrize("held, held_back", [
    ([entry("unknown", argv=OTHER)], True),
    # the newest entry of the request decides
    ([entry("applied", argv=OTHER), entry("unknown", argv=OTHER)], True),
    ([entry("unknown", argv=OTHER), entry("applied", argv=OTHER, at="10:50")], False),
    # one that is not the same request
    ([{**entry("unknown", argv=OTHER), "payload": {"supplier": 532}}], False),
    ([{**entry("unknown", argv=OTHER), "files": ["a.pdf"]}], False),
    ([entry("unknown", argv=OTHER, url="order/so/")], False),
    ([entry("unknown", argv=OTHER, method="PATCH")], False),
    ([entry("unknown", argv=OTHER, at="15:59", day="08")], False),  # more than 20 hours ago
])
def test_a_retry_worded_another_way_is_the_same_command(tmp_path, held, held_back):
    found = recent.read(log(tmp_path, *held), NOW, "alice", HOST, CREATE, POSTED)
    assert recent.held_back(found, NOW, "order/po/") == (
        "this command was sent at 10:42 and may have been applied. Check order/po/. If it was "
        "not applied, or if this is a new one, add --resend" if held_back else None)


@pytest.mark.parametrize("url", ["label/print/", "report/print/"])
def test_a_render_in_other_words_is_not_held_back(tmp_path, url):
    path = log(tmp_path, entry("unknown", argv=OTHER, url=url))
    found = recent.read(path, NOW, "alice", HOST, CREATE, ("POST", url, {"supplier": 531}, []))
    assert (found.last, found.writes) == (None, 1)


def test_an_entry_cut_short_in_its_payload_is_not_compared(tmp_path):
    line = api.log_line(entry("unknown", argv=OTHER))
    path = log(tmp_path, line[:line.index("531")] + "\n")
    assert recent.read(path, NOW, "alice", HOST, CREATE, POSTED).last is None


# how the refusal of a run that got part of the way ends
NEW_ONE = ". If the rest is there and this is a new one, add --resend"


def step(number, outcome="applied", run="5d41", **more):
    return entry(outcome, run=run, step=number, **more)


def test_a_run_that_got_part_of_the_way_is_not_to_be_repeated_whole(tmp_path):
    """The stock is there, and only its note is in doubt."""
    made = [step(1, url="stock/", result_pks=[607, 608]),
            step(2, "unknown", url="note/", task="sending")]
    assert recent.held_back(read(log(tmp_path, *made)), NOW, "note/") == (
        "this command was sent at 10:42: stock/ (pk 607, 608) was applied, and note/ may have "
        "been. Check note/. Only the rest can be missing: add it with a command of its own" + NEW_ONE)
    two = [step(1, url="company/part/manufacturer/"), step(2, url="company/part/"),
           step(3, "unknown", url="note/")]
    assert recent.held_back(read(log(tmp_path, *two)), NOW, "note/") == (
        "this command was sent at 10:42: company/part/manufacturer/, company/part/ were "
        "applied, and note/ may have been. Check note/. Only the rest can be missing: add it "
        "with a command of its own" + NEW_ONE)


def test_nor_is_one_whose_second_request_was_refused(tmp_path):
    made = [step(1, url="stock/", result_pks=[607]),
            step(2, "refused", url="note/", add_with="stock set-notes")]
    assert recent.held_back(read(log(tmp_path, *made)), NOW, "note/") == (
        "this command was sent at 10:42: stock/ (pk 607) was applied, and note/ was refused. "
        "Only the rest can be missing: add it with `stock set-notes`" + NEW_ONE)
    # one of two items has its note
    made = [step(1, url="stock/", result_pks=[607, 608]), step(2, url="note/", result_pks=[74]),
            step(3, "refused", url="note/", add_with="stock set-notes")]
    assert recent.held_back(read(log(tmp_path, *made)), NOW, "note/") == (
        "this command was sent at 10:42: stock/ (pk 607, 608), note/ (pk 74) were applied, and "
        "note/ was refused. Only the rest can be missing: add it with `stock set-notes`" + NEW_ONE)
    # a change in doubt is safe to send again, and what was made before it is not
    made = [step(1, result_pks=[901]), step(2, "unknown", url="order/po/901/", method="PATCH")]
    assert recent.held_back(read(log(tmp_path, *made)), NOW, "order/po/901/") == (
        "this command was sent at 10:42: order/po/ (pk 901) was applied, and order/po/901/ may "
        "have been. Check order/po/901/. Only the rest can be missing: add it with a command "
        "of its own" + NEW_ONE)


@pytest.mark.parametrize("made, note", [
    # nothing was applied before the refusal
    ([step(1, "refused")], None),
    # what comes after it was not refused
    ([step(1), step(2, "queued", url="note/", task="queued")],
     "the same command was applied at 10:42"),
    ([step(1), step(2, "failed", url="note/")], "the same command was applied at 10:42"),
    # work in the background, whose end is not known or was a failure
    ([step(1, "queued", task="queued"), step(2, "refused", url="note/")],
     "the same command got part of the way at 10:42: order/po/ was queued on the server, and "
     "note/ was refused"),
    ([step(1, "failed"), step(2, "refused", url="note/")],
     "the same command got part of the way at 10:42: order/po/ was taken by the server, which "
     "then failed at it, and note/ was refused"),
    # sent twice, these leave what one leaves
    ([step(1, method="PATCH"), step(2, "refused", url="note/")],
     "the same command got part of the way at 10:42: order/po/ was applied, and note/ was "
     "refused"),
    ([step(1, url="report/print/", result_pks=[142]), step(2, "refused", url="attachment/")],
     "the same command got part of the way at 10:42: report/print/ (pk 142) was applied, and "
     "attachment/ was refused"),
    # an earlier run got part of the way, and a newer one all of it
    ([step(1), step(2, "refused", url="note/"), step(1, run="7d79", at="10:50")],
     "the same command was applied at 10:50"),
])
def test_what_does_not_hold_back_a_command_after_a_refusal(tmp_path, made, note):
    found = read(log(tmp_path, *made))
    assert (recent.held_back(found, NOW, "note/"), recent.sent_before(found, NOW)) == (None, note)


def test_a_command_that_goes_on_where_the_last_run_stopped_repeats_nothing(tmp_path):
    """`company part-add --maker` finds the manufacturer part it made, and
    sends the supplier part alone."""
    rest = ("POST", "company/part/", {"supplier": 531}, [])

    def look_back(became):
        path = log(tmp_path, step(1, url="company/part/manufacturer/", result_pks=[561]),
                   step(2, became, url="company/part/"))
        return recent.held_back(recent.read(path, NOW, "alice", HOST, CREATE, rest), NOW,
                                "company/part/")
    assert look_back("refused") is None
    assert look_back("unknown") == (
        "this command was sent at 10:42 and may have been applied. Check company/part/. If it "
        "was not applied, or if this is a new one, add --resend")


def test_a_command_that_sends_neither_end_of_the_last_run_is_not_held_back(tmp_path):
    """The run stopped at the manufacturer part, which this command found."""
    def look_back(url, sends):
        path = log(tmp_path, step(1, "unknown", url=url))
        return recent.read(path, NOW, "alice", HOST, CREATE, ("POST", sends, {}, [])).last
    assert look_back("company/part/manufacturer/", "company/part/") is None
    # the same request of another record is no other request: a shipment that
    # was not there the first time
    assert look_back("order/so/shipment/91/ship/", "order/so/shipment/92/ship/")["step"] == 1


def test_only_the_first_request_of_a_run_is_compared(tmp_path):
    """The verb that a refusal names sends the second one by itself."""
    held = [step(1, argv=OTHER, url="stock/"), step(2, "unknown", argv=OTHER)]
    found = recent.read(log(tmp_path, *held), NOW, "alice", HOST, CREATE, POSTED)
    assert (found.last, found.writes) == (None, 2)
    found = recent.read(log(tmp_path, step(1, "unknown", argv=OTHER)), NOW, "alice", HOST,
                        CREATE, POSTED)
    assert found.last["outcome"] == "unknown"


def test_the_run_is_known_by_its_first_request_too(tmp_path):
    """The last one was met before, and is what the outcome rests on."""
    made = [step(1, argv=OTHER, result_pks=[901]),
            step(2, "unknown", argv=OTHER, url="note/")]
    found = recent.read(log(tmp_path, *made), NOW, "alice", HOST, CREATE, POSTED)
    assert (found.last["url"], [e["result_pks"] for e in found.earlier]) == ("note/", [[901]])


def test_the_note_names_what_the_first_request_made(tmp_path):
    made = [step(1, result_pks=[607, 608]), step(2, url="note/", result_pks=[74])]
    assert recent.sent_before(read(log(tmp_path, *made)), NOW) == (
        "the same command was applied at 10:42 (pk 607, 608)")


# -- how many ----------------------------------------------------------------

def test_what_counts_as_a_write(tmp_path):
    path = log(
        tmp_path,
        entry("applied", at="11:59", day="08"),  # older than a day
        entry("applied"), entry("queued", task="queued"), entry("failed"),
        entry("not-stored"), entry("unknown"), entry("refused"),
        {**entry("applied"), "server": "https://other.example"},
        {**entry("applied"), "user": "bob"},
        entry("applied", argv=["stock", "remove", "pk:7", "--allow-delete"]),
        entry("refused", argv=["stock", "remove", "pk:7", "--allow-delete"]),
        entry("applied", argv=["po", "complete", "PO-0012", "--accept-short"]),
        entry("refused", argv=["po", "complete", "PO-0012", "--accept-short"]))
    assert counted(path) == (7, 2)


def test_the_two_entries_of_a_write_that_was_waited_for_are_one(tmp_path):
    waiting = entry("queued", task="waiting")
    assert counted(log(tmp_path, waiting, entry("applied"))) == (1, 0)
    # the first of these was stopped while it waited
    assert counted(log(tmp_path, waiting, waiting, entry("applied"))) == (2, 0)
    assert counted(log(tmp_path, waiting)) == (1, 0)


@pytest.mark.parametrize("entries, count", [
    (["sending", None], 1), (["sending", "waiting", None], 1), (["sending", "waiting"], 1),
    (["sending"], 1),
])
def test_the_entries_of_one_request_are_one_write(tmp_path, entries, count):
    """Two commands of the same words run side by side are told apart by
    the run that each entry names."""
    made = [step(1, "applied" if task is None else "unknown", run=run, **(
        {"task": task} if task else {})) for task in entries for run in ("5d41", "7d79")]
    assert counted(log(tmp_path, *made)) == (2 * count, 0)


def test_a_request_the_server_refused_is_no_write_and_no_doubt(tmp_path):
    found = read(log(tmp_path, step(1, "unknown", task="sending"), step(1, "refused")))
    assert (found.writes, recent.held_back(found, NOW, "order/po/")) == (0, None)


def at(year):
    return {**entry("applied"), "time": f"{year}-01-01T00:00:00+00:00"}


def cut(entry_):
    """An entry as a disk that has filled up holds it: its payload is there,
    and what follows is not."""
    line = api.log_line(entry_)
    return line[:line.index('"files"')] + "\n"


def test_an_entry_that_did_not_fit_on_the_disk_is_of_a_request_never_sent(tmp_path):
    sending = {"outcome": "unknown", "task": "sending"}
    path = log(tmp_path, cut(step(1, **sending)))
    assert read(path) == recent.Recent()
    # nor does it hide a doubt before it
    path = log(tmp_path, step(1, **sending), cut(step(1, run="7d79", at="10:50", **sending)))
    assert recent.held_back(read(path), NOW, "order/po/") == DOUBT
    assert counted(path) == (1, 0)
    # what became of a write stands ahead of what was cut off
    path = log(tmp_path, step(1, **sending), cut(step(1, "applied", result_pks=[901])))
    assert recent.sent_before(read(path), NOW) == "the same command was applied at 10:42 (pk 901)"
    assert counted(path) == (1, 0)


def test_a_second_request_that_did_not_fit_on_the_disk_is_still_to_be_added(tmp_path):
    made = [step(1, url="stock/", result_pks=[607]),
            cut(step(2, "unknown", url="note/", task="sending", add_with="stock set-notes"))]
    path = log(tmp_path, *made)
    assert recent.held_back(read(path), NOW, "note/") == (
        "this command was sent at 10:42: stock/ (pk 607) was applied, and note/ was refused. "
        "Only the rest can be missing: add it with `stock set-notes`" + NEW_ONE)
    assert counted(path) == (1, 0)


def test_an_entry_stamped_by_a_wrong_clock_hides_nothing_before_it(tmp_path):
    """A board without a battery starts at 1970 until its time is set."""
    path = log(tmp_path, entry("unknown"), *[at(1970)] * (recent.OLDER - 1), entry("applied"),
               at(2031), at(1970))
    assert counted(path) == (2, 0)
    # what stands before a run of older entries is older too
    path = log(tmp_path, entry("unknown"), *[at(1970)] * recent.OLDER, entry("applied"))
    assert counted(path) == (1, 0)


@pytest.mark.parametrize("more, became, count", [
    ({}, "applied", 1), ({"error": "HTTP 400: no"}, "refused", 0),
    ({"error": "HTTPConnectionPool(host='inventree.example', port=80): Max retries exceeded "
               "with url: /api/stock/ (Caused by NewConnectionError(\"HTTPConnection("
               "host='inventree.example', port=80): Failed to establish a new connection: "
               "[Errno 111] Connection refused\"))"}, "refused", 0),
    ({"error": "HTTPConnectionPool(host='inventree.example', port=80): Max retries exceeded "
               "with url: /api/stock/ (Caused by ConnectTimeoutError(<HTTPConnection("
               "host='inventree.example', port=80) at 0x7f2c26545950>, 'Connection to "
               "inventree.example timed out. (connect timeout=10)'))"}, "refused", 0),
    # it logged these two as it did a refusal
    ({"error": "HTTP 500: "}, "unknown", 1),
    ({"error": "('Connection aborted.', RemoteDisconnected('Remote end closed connection without "
               "response'))"}, "unknown", 1),
    ({"error": "HTTPConnectionPool(host='inventree.example', port=80): Read timed out. (read "
               "timeout=10)"}, "unknown", 1),
    ({"error": 7}, "unknown", 1),
    ({"error": "Read timed out.", "outcome": "unknown"}, "unknown", 1),
    ({"error": "interrupted", "response": {"pk": 901}}, "unknown", 1),
    ({"task": "waiting"}, "unknown", 1), ({"task": "queued"}, "queued", 1),
    ({"task": "failed"}, "failed", 1), ({"not_echoed": ["notes"]}, "not-stored", 1),
])
def test_an_entry_of_an_earlier_version_is_read_for_what_it_meant(tmp_path, more, became, count):
    """It names no server, and is taken for this one."""
    found = read(log(tmp_path, old(**more)))
    assert (recent.outcome(found.last), found.writes) == (became, count)


@pytest.mark.parametrize("damage", [
    "\n", "not json\n", "[1, 2]\n", "null\n", '{"time": "2003-09-09T10:4\n', "\x00\x00\n",
    '{"time": 7}\n', '{"time": "soon"}\n', '{"outcome": "applied"}\n', "[" * 100_000 + "\n",
])
def test_a_damaged_line_is_passed_over(tmp_path, damage):
    for lines, writes in (([entry("applied"), damage], 1), ([damage, entry("applied")], 1),
                          ([entry("applied"), damage, damage, entry("applied")], 2),
                          ([entry("applied"), damage.rstrip("\n")], 1)):
        found = read(log(tmp_path, *lines))
        assert (found.last["outcome"], found.writes) == ("applied", writes)


def test_an_entry_with_fields_of_another_type_is_no_traceback(tmp_path):
    path = log(tmp_path, '{"time": "2003-09-09T10:42:00+00:00", "argv": 7, "outcome": 3, '
                         '"url": ["x"], "payload": {}}\n')
    assert counted(path) == (1, 0)


def test_a_line_that_is_not_text_is_passed_over(tmp_path):
    path = log(tmp_path, entry("applied"))
    path.write_bytes(path.read_bytes() + b"\xff\xfe\x00{\n")
    assert counted(path) == (1, 0)


def test_no_log_holds_nothing(tmp_path):
    assert read(tmp_path / "missing.jsonl") == recent.Recent()
    assert read(tmp_path) == recent.Recent()


@pytest.mark.parametrize("block", [1, 7, 64, 1000, 65536])
def test_the_lines_of_a_file_come_last_first_whatever_the_block(tmp_path, monkeypatch, block):
    monkeypatch.setattr(recent, "BLOCK", block)
    for text in ("", "a", "a\n", "\n\n", "first\nsecond\n\n" + "x" * 150 + "\nlast"):
        path = tmp_path / "lines"
        path.write_text(text)
        with open(path, "rb") as f:
            assert [line.decode() for line in recent._from_the_end(f)] == \
                text.split("\n")[::-1]


def test_no_more_of_a_long_log_is_read_than_the_last_day(tmp_path):
    path = log(tmp_path, entry("applied"), entry("applied", at="11:00"))
    recent_end = path.read_text()
    with open(path, "w") as f:
        for _ in range(4000):
            f.write(api.log_line(entry("applied", day="01")) + "\n")
        f.write(recent_end)
    read_, real = [], open

    def watched(*given):
        f = real(*given)
        return mock.Mock(wraps=f, **{
            "read.side_effect": lambda size: (read_.append(size), f.read(size))[1],
            "__enter__": lambda self: self, "__exit__": lambda *e: f.close()})
    with mock.patch.object(recent, "open", watched, create=True):
        assert counted(path) == (2, 0)
    assert (path.stat().st_size > 10 * recent.BLOCK, read_) == (True, [recent.BLOCK])


def test_the_records_in_an_entry_are_not_parsed():
    line = api.log_line(entry("applied", result_pks=[901], argv=["x", ', "payload": ']))
    cut = line[:line.index('"before"')].encode()  # no longer JSON
    assert recent._entry(cut) == {
        "time": "2003-09-09T10:42:00+00:00", "user": "alice", "server": HOST, "api": 570,
        "argv": ["x", ', "payload": '], "event": "po.create", "method": "POST",
        "url": "order/po/", "outcome": "applied", "result_pks": [901]}


# -- the ceiling -------------------------------------------------------------

SETS = "; INVENTREE_CLI_MAX_WRITES, or the set-up of this command, sets the number"
NONE_AT_ALL = ("the ceiling on writes is 0 here (INVENTREE_CLI_MAX_WRITES, or the set-up of this "
               "command), which allows dry runs only")
SPLIT = ["stock", "remove", "pk:7", "--allow-delete"]
SHORT = ["so", "complete", "SO-0012", "--accept-short"]
TENTH = ("200 writes with --allow-delete or --accept-short applied in the last 24 hours, and this "
         "tool makes at most 200 of those in that time, a tenth of its 2000 writes. Whoever runs "
         "this decides whether more are meant" + SETS)


@pytest.mark.parametrize("writes, limited, most, argv, reason", [
    (2000, 0, 2000, CREATE,
     "2000 writes applied in the last 24 hours, and this tool makes at most 2000 in that time. "
     "Whoever runs this decides whether more are meant" + SETS),
    (1, 0, 1, CREATE,
     "1 write applied in the last 24 hours, and this tool makes at most 1 in that time. "
     "Whoever runs this decides whether more are meant" + SETS),
    (900, 200, 2000, SPLIT, TENTH), (900, 200, 2000, SHORT, TENTH),
    (0, 0, 0, CREATE, NONE_AT_ALL),
    (1999, 1999, 2000, CREATE, None), (900, 199, 2000, SPLIT, None),
    (900, 199, 2000, SHORT, None),
    (99999, 99999, math.inf, SPLIT, None), (99999, 99999, math.inf, SHORT, None),
])
def test_the_ceiling_says_which_limit_it_was(writes, limited, most, argv, reason):
    found = recent.Recent(writes=writes, limited=limited)
    assert recent.at_the_ceiling(found, most, argv) == reason


# -- through the write path ----------------------------------------------------

@pytest.fixture
def at_noon(monkeypatch, tmp_path):
    """A client at noon on 2003-09-09, with a log of the entries given."""
    monkeypatch.setattr(api, "_now", NOW.isoformat)
    monkeypatch.setattr(api, "_user", lambda: "alice")

    def to(*entries, apply=True, most=2000, argv=CREATE, resend=False):
        c = client(apply)
        c.config.log, c.config.max_writes = log(tmp_path, *entries), most
        c.config.log.chmod(0o600)
        c.argv, c.args.resend = argv, resend
        c.api.request.return_value.json.return_value = {"pk": 902}
        return c
    return to


def create(c):
    return c.write("POST", "order/po/", {"supplier": 531}, target="new PO")


def outcomes(c) -> list[str]:
    return [json.loads(line)["outcome"] for line in c.config.log.read_text().splitlines()]


PLAN = 'target:  new PO\nrequest: POST order/po/\npayload: {\n  "supplier": 531\n}\n'
DRY = "dry run; re-run with --apply to send\n"
DOUBT = ("this command was sent at 10:42 and may have been applied. Check order/po/. If it was not "
         "applied, or if this is a new one, add --resend")
FULL = ("2 writes applied in the last 24 hours, and this tool makes at most 2 in that time. "
        "Whoever runs this decides whether more are meant" + SETS)


def test_the_same_command_is_not_sent_again_while_the_first_is_in_doubt(at_noon, capsys):
    c = at_noon(entry("unknown"), argv=[*CREATE, "--apply", "--json"])
    held = c.config.log.read_text()
    with pytest.raises(CliError) as e:
        create(c)
    assert str(e.value) == f"{DOUBT}. Nothing was sent"
    assert (type(e.value), e.value.exit_code, c.went) == (CliError, 1, False)
    assert c.api.mock_calls == []
    assert capsys.readouterr() == (PLAN, "")
    assert c.config.log.read_text() == held


def test_resend_sends_it(at_noon, capsys):
    c = at_noon(entry("unknown"), argv=[*CREATE, "--resend"], resend=True)
    assert create(c) == {"pk": 902}
    assert capsys.readouterr() == (f"{PLAN}applied: pk 902\n", "")


IDLE = "--resend is given, but no request of this command is in doubt; leave it out"


@pytest.mark.parametrize("entries", [[], [entry("applied")], [entry("refused")],
                                     [entry("unknown", method="PATCH")]])
def test_resend_is_refused_where_nothing_is_in_doubt(at_noon, capsys, entries):
    """A script that always gives it would have no check left."""
    c = at_noon(*entries, argv=[*CREATE, "--resend"], resend=True)
    with pytest.raises(CliError) as e:
        create(c)
    assert str(e.value) == f"{IDLE}. Nothing was sent"
    assert (e.value.exit_code, c.api.mock_calls) == (1, [])
    capsys.readouterr()
    create(at_noon(argv=[*CREATE, "--resend"], resend=True, apply=False))
    assert capsys.readouterr() == (f"{PLAN}note: {IDLE}\n{DRY}", "")


def test_resend_is_taken_where_the_log_cannot_be_read(at_noon, monkeypatch):
    def denied(*given):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(recent, "read", denied)
    assert create(at_noon(argv=[*CREATE, "--resend"], resend=True)) == {"pk": 902}


def test_resend_does_not_lift_the_ceiling(at_noon):
    """It is the flag that a script out of control would add."""
    c = at_noon(entry("unknown"), argv=[*CREATE, "--resend"], resend=True, most=1)
    with pytest.raises(CliError) as e:
        create(c)
    assert str(e.value) == (
        "1 write applied in the last 24 hours, and this tool makes at most 1 in that time. "
        "Whoever runs this decides whether more are meant" + SETS + ". Nothing was sent")
    assert (e.value.exit_code, c.api.mock_calls) == (1, [])


@pytest.mark.parametrize("argv", [["po", "create", "--supplier=Acme"],
                                  ["po", "create", "--supplier", "pk:531", "--json"]])
def test_a_reworded_retry_is_held_back_and_can_be_resent(at_noon, argv):
    with pytest.raises(CliError) as e:
        create(at_noon(entry("unknown"), argv=argv))
    assert str(e.value) == f"{DOUBT}. Nothing was sent"
    assert create(at_noon(entry("unknown"), argv=[*argv, "--resend"], resend=True)) == {"pk": 902}


def test_what_to_check_is_what_the_request_in_doubt_was_about(at_noon):
    """An action's own path takes a POST and nothing else."""
    c = at_noon(entry("unknown", url="stock/add/", look_at="stock/607/"))
    with pytest.raises(CliError) as e:
        c.write("POST", "stock/add/", {"items": [{"pk": 607, "quantity": 5}]}, target="x")
    assert str(e.value) == (
        "this command was sent at 10:42 and may have been applied. Check stock/607/. If it was "
        "not applied, or if this is a new one, add --resend. Nothing was sent")


def test_a_command_stopped_in_its_second_request_is_told_from_the_first(at_noon, monkeypatch):
    """As `stock create --notes` whose note got no answer."""
    c = at_noon()
    create(c)
    c.api.request.side_effect = requests.exceptions.ReadTimeout("Read timed out.")
    with pytest.raises(CliError):
        c.write("POST", "note/", {"model_id": 902}, target="notes")
    again = client(True)
    again.config.log, again.argv = c.config.log, CREATE
    with pytest.raises(CliError) as e:
        create(again)
    assert str(e.value) == (
        "this command was sent at 12:00: order/po/ (pk 902) was applied, and note/ may have "
        "been. Check note/. Only the rest can be missing: add it with a command of its own"
        + NEW_ONE + ". Nothing was sent")
    assert again.api.mock_calls == []
    held = [json.loads(line) for line in c.config.log.read_text().splitlines()]
    assert len({e["run"] for e in held}) == 1
    assert [(e["step"], e.get("task"), e["outcome"], e["look_at"]) for e in held] == [
        (1, "sending", "unknown", "order/po/"), (1, None, "applied", "order/po/"),
        (2, "sending", "unknown", "note/"), (2, None, "unknown", "note/")]


def test_a_dry_run_says_what_apply_would_meet(at_noon, capsys):
    c = at_noon(entry("applied"), entry("unknown"), apply=False, most=2)
    held = c.config.log.read_text()
    assert create(c) is None
    assert capsys.readouterr() == (f"{PLAN}note: {DOUBT}\nnote: {FULL}\n{DRY}", "")
    assert c.config.log.read_text() == held


@pytest.mark.parametrize("apply, end", [(False, DRY), (True, "applied: pk 902\n")])
def test_a_command_applied_before_is_noted_and_goes_ahead(at_noon, capsys, apply, end):
    create(at_noon(entry("applied", result_pks=[901]), apply=apply))
    assert capsys.readouterr() == (
        f"{PLAN}note: the same command was applied at 10:42 (pk 901)\n{end}", "")


def test_nothing_is_sent_over_the_ceiling(at_noon, capsys):
    c = at_noon(entry(argv=["po", "hold", "PO-0011"]), entry(argv=["po", "hold", "PO-0012"]),
                most=2)
    with pytest.raises(CliError) as e:
        create(c)
    assert str(e.value) == f"{FULL}. Nothing was sent"
    assert (e.value.exit_code, c.api.mock_calls) == (1, [])


def test_a_verb_that_sends_two_requests_is_not_stopped_between_them(at_noon):
    c = at_noon(entry(argv=["po", "hold", "PO-0011"]), most=2)
    create(c)
    create(c)
    assert c.api.request.call_count == 2
    assert outcomes(c) == ["applied", "unknown", "applied", "unknown", "applied"]


def test_a_ceiling_of_zero_needs_no_log(at_noon):
    c = at_noon(most=0)
    c.config.log = None
    with pytest.raises(CliError) as e:
        create(c)
    assert str(e.value) == NONE_AT_ALL + ". Nothing was sent"


def test_a_client_is_held_to_the_ceiling_where_nothing_sets_one(at_noon, monkeypatch):
    monkeypatch.setattr(recent, "read", lambda *given: recent.Recent(writes=2000))
    with pytest.raises(CliError) as e:
        create(at_noon(entry(), most=None))
    assert str(e.value).startswith("2000 writes applied in the last 24 hours, and this tool makes "
                                   "at most 2000 in that time. ")


def test_a_log_that_can_be_written_and_not_read_is_warned_about(at_noon, monkeypatch, capsys):
    def denied(*given):
        raise PermissionError(13, "Permission denied")
    c = at_noon(entry("unknown"))
    monkeypatch.setattr(recent, "read", denied)
    assert create(c) == {"pk": 902}
    assert capsys.readouterr().err == (
        f"warning: cannot read the log {c.config.log}: Permission denied. What was written in "
        "the last 24 hours is not counted\n")


def test_what_the_tool_logs_is_what_it_looks_for(at_noon, monkeypatch):
    """The write path and the reader agree on the entry."""
    c = at_noon()
    c.api.request.side_effect = requests.exceptions.ReadTimeout("Read timed out.")
    with pytest.raises(CliError):
        create(c)
    again = client(True)
    again.config.log, again.argv = c.config.log, [*CREATE, "--apply"]
    with pytest.raises(CliError) as e:
        create(again)
    assert str(e.value) == (
        "this command was sent at 12:00 and may have been applied. Check order/po/. If it was "
        "not applied, or if this is a new one, add --resend. Nothing was sent")
    assert again.api.mock_calls == []


def test_the_two_flags_share_one_tenth_of_the_ceiling(at_noon):
    c = at_noon(entry(argv=SPLIT), entry(argv=["po", "complete", "PO-0012", "--accept-short"]),
                argv=SHORT, most=20)
    with pytest.raises(CliError) as e:
        create(c)
    assert str(e.value) == (
        "2 writes with --allow-delete or --accept-short applied in the last 24 hours, and this "
        "tool makes at most 2 of those in that time, a tenth of its 20 writes. Whoever runs this "
        "decides whether more are meant" + SETS + ". Nothing was sent")
    assert (e.value.exit_code, c.api.mock_calls) == (1, [])


# -- two commands at the same moment ---------------------------------------------

def meanwhile(c, *entries):
    """What other commands log while this one reads the order it changes."""
    left = list(entries)

    def get(url, **params):
        while left:
            api.append_log(c.config.log, left.pop(0))
        return {"pk": 71}
    c.api.get.side_effect = get
    return c


def change(c):
    return c.write("POST", "order/po/", {"supplier": 531}, target="new PO",
                   record_url="order/po/71/")


HOLD = ["po", "hold", "PO-0012"]
SENDING = {"outcome": "unknown", "task": "sending"}


def test_a_command_started_at_the_same_moment_is_held_back(at_noon):
    c = meanwhile(at_noon(), step(1, **SENDING))
    with pytest.raises(CliError) as e:
        change(c)
    assert (type(e.value), str(e.value)) == (CliError, f"{DOUBT}. Nothing was sent")
    assert (c.api.request.call_count, c.went, outcomes(c)) == (0, False, ["unknown"])


def test_the_ceiling_is_not_passed_by_commands_started_at_the_same_moment(at_noon):
    c = meanwhile(at_noon(entry(argv=["po", "hold", "PO-0011"]), most=2),
                  step(1, argv=HOLD, url="order/po/72/hold/", **SENDING))
    with pytest.raises(CliError) as e:
        change(c)
    assert str(e.value) == f"{FULL}. Nothing was sent"
    assert c.api.request.call_count == 0


def test_another_command_started_at_the_same_moment_is_no_hindrance(at_noon, capsys):
    c = meanwhile(at_noon(entry("applied", result_pks=[901])),
                  step(1, argv=HOLD, url="order/po/72/hold/", **SENDING))
    assert change(c) == {"pk": 902}
    # what was said before is not said again
    assert capsys.readouterr() == (
        f"{PLAN}note: the same command was applied at 10:42 (pk 901)\napplied: pk 902\n", "")


def test_the_same_command_applied_in_the_meantime_is_not_sent_unseen(at_noon, capsys):
    """Started a moment later, it would have said so."""
    c = meanwhile(at_noon(), step(1, result_pks=[901]))
    with pytest.raises(CliError) as e:
        change(c)
    assert (type(e.value), str(e.value)) == (CliError, (
        "the same command was applied at 10:42 (pk 901), after this one was started. If this is "
        "a new one, run it again. Nothing was sent"))
    assert (c.api.request.call_count, capsys.readouterr().out) == (0, PLAN)
    # which works
    assert change(meanwhile(at_noon(step(1, result_pks=[901])))) == {"pk": 902}
    assert capsys.readouterr().out == (
        f"{PLAN}note: the same command was applied at 10:42 (pk 901)\napplied: pk 902\n")


@pytest.mark.parametrize("harmless", [{"method": "PATCH"}, {"url": "label/print/"}])
@pytest.mark.parametrize("became", ["unknown", "applied"])
def test_two_of_a_command_that_may_be_sent_twice_are_no_hindrance(at_noon, harmless, became):
    assert change(meanwhile(at_noon(), step(1, became, **harmless))) == {"pk": 902}


@pytest.mark.parametrize("logged, refusal", [
    ([], None),
    # the request it was given for ends without an answer
    ([step(1, "unknown", error="Read timed out.")], None),
    # or turns out to have been applied after all
    ([step(1, "applied")], IDLE),
    # and another command has sent it again already
    ([step(1, run="7d79", at="11:59", **SENDING)], DOUBT.replace("10:42", "11:59")),
])
def test_resend_is_for_the_request_that_was_in_doubt(at_noon, logged, refusal):
    c = meanwhile(at_noon(step(1, **SENDING), argv=[*CREATE, "--resend"], resend=True), *logged)
    try:
        said = change(c)
    except CliError as e:
        said = str(e)
    assert said == ({"pk": 902} if refusal is None else f"{refusal}. Nothing was sent")
    assert c.api.request.call_count == (refusal is None)


def test_the_log_is_read_again_only_where_it_has_grown(at_noon, monkeypatch):
    reads = mock.Mock(wraps=recent.read)
    monkeypatch.setattr(recent, "read", reads)
    change(meanwhile(at_noon(entry("applied"))))
    assert reads.call_count == 1
    change(meanwhile(at_noon(entry("applied")), entry("applied", argv=HOLD)))
    assert reads.call_count == 3


def free(path) -> bool:
    """Whether another command could lock the log now."""
    import fcntl
    with open(path) as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


def test_the_log_is_locked_until_the_request_is_in_it_and_no_longer(at_noon, monkeypatch):
    pytest.importorskip("fcntl")
    c, seen, real = at_noon(), [], api.append_log

    def append(path, entry_):
        seen.append((entry_.get("task"), free(path)))
        real(path, entry_)

    def request(*given, **more):
        seen.append(("request", free(c.config.log)))
        return mock.Mock(**{"json.return_value": {"pk": 902}})
    monkeypatch.setattr(api, "append_log", append)
    c.api.request.side_effect = request
    create(c)
    assert seen == [("sending", False), ("request", True), (None, True)]


def test_a_command_waits_for_one_that_is_writing_the_log(at_noon, monkeypatch):
    fcntl = pytest.importorskip("fcntl")
    c, naps = at_noon(), []
    with open(c.config.log) as other:
        fcntl.flock(other, fcntl.LOCK_EX)

        def sleep(seconds):
            naps.append(seconds)
            api.append_log(c.config.log, step(1, **SENDING))
            fcntl.flock(other, fcntl.LOCK_UN)
        monkeypatch.setattr(api.time, "sleep", sleep)
        with pytest.raises(CliError) as e:
            create(c)
    assert (str(e.value), naps) == (f"{DOUBT}. Nothing was sent", [api.LOCK_POLL])


def test_a_lock_that_is_never_given_up_stops_no_work(at_noon, monkeypatch, capsys):
    """Such as that of a script which locks the log around its commands."""
    fcntl = pytest.importorskip("fcntl")
    monkeypatch.setattr(api, "LOCK_SECONDS", 0)
    c = at_noon()
    with open(c.config.log) as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        assert create(c) == {"pk": 902}
    assert capsys.readouterr() == (f"{PLAN}applied: pk 902\n", (
        f"warning: another program keeps the log {c.config.log} locked, so a command started at "
        "the same moment as this one goes unnoticed\n"))


@pytest.mark.parametrize("how", ["a system without the lock", "a file system without it"])
def test_a_log_that_cannot_be_locked_stops_no_work(at_noon, monkeypatch, capsys, how):
    lock = mock.Mock(LOCK_EX=2, LOCK_NB=4, **{
        "flock.side_effect": OSError(95, "Operation not supported")})
    monkeypatch.setattr(api, "fcntl", None if how == "a system without the lock" else lock)
    c = at_noon()
    assert create(c) == {"pk": 902}
    assert capsys.readouterr() == (f"{PLAN}applied: pk 902\n", "")
    assert outcomes(c) == ["unknown", "applied"]


# -- a command of two requests, run again ----------------------------------------

@pytest.fixture
def commands(monkeypatch, tmp_path):
    """Commands with --apply that share one log, as a script that repeats
    itself runs them. `answers` is what the server says to each request in
    turn, an exception being raised. Gives the paths that were sent."""
    monkeypatch.setattr(api, "_now", NOW.isoformat)
    monkeypatch.setattr(api, "_user", lambda: "alice")
    monkeypatch.chdir(tmp_path)
    config = Config(server=HOST, token="unused", log=tmp_path / "writes.jsonl")

    def to(*argv, answers=(), data=None):
        c = FakeClient(config=config, **(data or {}))
        c.argv, c.apply, c.api = list(argv), True, mock.Mock()
        c.api.request.side_effect = [
            a if isinstance(a, Exception) else mock.Mock(**{"json.return_value": a})
            for a in answers]
        c.api.get.side_effect = c.data.get
        c.api.downloadFile.side_effect = saves
        try:
            run(c, *argv, "--apply")
        except CliError as e:
            said = (type(e), str(e))
        else:
            said = None
        return [call.args[0] for call in c.api.request.call_args_list], said
    return to


FORBIDDEN = requests.exceptions.HTTPError({"status_code": 403, "body": "not allowed"})
NO_ANSWER = requests.exceptions.ReadTimeout("Read timed out.")
STORES = {"part/401/": {"pk": 401, "name": "WIDGET", "active": True, "trackable": True,
                        "assembly": True},
          "stock/location/203/": {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf",
                                  "structural": False}}
STOCK = ("stock", "create", "--part", "pk:401", "--location", "pk:203", "--quantity", "5",
         "--notes", "from the old shelf")
BUILD = ("build", "create", "--part", "pk:401", "--quantity", "5", "--reference", "BO-0013",
         "--notes", "for the fair")


@pytest.mark.parametrize("argv, first, verb", [
    (STOCK, "stock/", "stock set-notes"), (BUILD, "build/", "build set-notes")])
def test_a_create_whose_note_was_refused_is_not_made_twice(commands, argv, first, verb):
    """The server's refusal of the note ends the first in exit 3."""
    sent, _ = commands(*argv, answers=[{"pk": 607}, FORBIDDEN], data=STORES)
    assert sent == [first, "note/"]
    held = (f"this command was sent at 12:00: {first} (pk 607) was applied, and note/ was "
            f"refused. Only the rest can be missing: add it with `{verb}`{NEW_ONE}. Nothing was sent")
    assert commands(*argv, data=STORES) == ([], (CliError, held))
    # the note is no part of what the first request sends
    assert commands(*argv[:-1], "another text", data=STORES) == ([], (CliError, held))
    assert commands(*argv, "--resend", answers=[{"pk": 608}, {"pk": 74}], data=STORES) == (
        [first, "note/"], None)


MADE = {"stock/607/": {"pk": 607, "part": 401, "quantity": 5.0, "serial": None},
        "build/607/": {"pk": 607, "part": 401, "quantity": 5.0, "reference": "BO-0013",
                       "status": 10}}


@pytest.mark.parametrize("became", [FORBIDDEN, NO_ANSWER])
@pytest.mark.parametrize("argv", [STOCK, BUILD])
def test_the_verb_that_is_named_is_not_held_back_itself(commands, argv, became):
    """It sends the very request that was refused, or that got no answer,
    once it has read that the record has no note."""
    commands(*argv, answers=[{"pk": 607}, became], data=STORES)
    add = (argv[0], "set-notes", "pk:607", "--notes", argv[-1])
    assert commands(*add, answers=[NO_ANSWER], data=MADE)[0] == ["note/"]
    # its own is held back as any other
    assert commands(*add, data=MADE) == ([], (CliError, (
        "this command was sent at 12:00 and may have been applied. Check note/. If it was not "
        "applied, or if this is a new one, add --resend. Nothing was sent")))


def test_a_create_whose_note_is_in_doubt_names_the_verb_for_it(commands):
    commands(*STOCK, answers=[{"pk": 607}, NO_ANSWER], data=STORES)
    assert commands(*STOCK, data=STORES) == ([], (CliError, (
        "this command was sent at 12:00: stock/ (pk 607) was applied, and note/ may have been. "
        "Check note/. Only the rest can be missing: add it with `stock set-notes`"
        + NEW_ONE + ". Nothing was sent")))


MAKER = {"company/512/": {"pk": 512, "name": "Contoso", "is_supplier": True, "active": True,
                          "is_manufacturer": True},
         "part/401/": {"pk": 401, "name": "WIDGET", "active": True, "purchaseable": True}}
PART_ADD = ("company", "part-add", "pk:512", "--part", "pk:401", "--sku", "M-1", "--maker")


MAKER_PART = {**MAKER, "company/part/manufacturer/": [
    {"pk": 561, "MPN": "M-1", "part": 401, "manufacturer": 512}]}


def test_a_supplier_part_that_was_refused_is_added_by_the_same_command(commands, capsys):
    assert commands(*PART_ADD, answers=[{"pk": 561}, FORBIDDEN], data=MAKER)[0] == [
        "company/part/manufacturer/", "company/part/"]
    capsys.readouterr()
    assert commands(*PART_ADD, answers=[{"pk": 542}], data=MAKER_PART) == (
        ["company/part/"], None)
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "note: the same command got part of the way at 12:00: company/part/manufacturer/ (pk 561) "
        "was applied, and company/part/ was refused", "applied: pk 542"]


def test_a_manufacturer_part_in_doubt_holds_back_itself_and_not_the_supplier_part(commands):
    assert commands(*PART_ADD, answers=[NO_ANSWER], data=MAKER)[0] == [
        "company/part/manufacturer/"]
    # it is not there, and may still come
    assert commands(*PART_ADD, data=MAKER) == ([], (CliError, (
        "this command was sent at 12:00 and may have been applied. Check "
        "company/part/manufacturer/. If it was not applied, or if this is a new one, add "
        "--resend. Nothing was sent")))
    assert commands(*PART_ADD, answers=[{"pk": 542}], data=MAKER_PART) == (
        ["company/part/"], None)


SALE = {"order/so/72/": {"pk": 72, "reference": "SO-0012"},
        "order/so/shipment/": [{"pk": 91, "reference": "1"}],
        "report/template/": [{"pk": 1, "name": "Slip", "enabled": True}]}
PDF = ("so", "pdf", "pk:72", "--template", "Slip", "--attach")
RENDERED = {"pk": 142, "complete": True, "output": "/media/data_output/a.pdf"}


def test_a_pdf_whose_upload_was_refused_is_rendered_again(commands):
    """A render does no harm a second time."""
    assert commands(*PDF, answers=[RENDERED, FORBIDDEN], data=SALE)[0] == [
        "report/print/", "attachment/"]
    assert commands(*PDF, "-o", "again.pdf", answers=[RENDERED, {"pk": 164}], data=SALE) == (
        ["report/print/", "attachment/"], None)


@pytest.mark.parametrize("flags, way", [
    ((), "`so attach`"),
    # which attaches to the order, and not to a shipment
    (("--shipment", "1"), "a command of its own"),
])
def test_a_pdf_whose_upload_is_in_doubt_names_the_verb_for_it(commands, tmp_path, flags, way):
    commands(*PDF, *flags, answers=[RENDERED, NO_ANSWER], data=SALE)
    for saved in tmp_path.glob("*.pdf"):
        saved.unlink()
    assert commands(*PDF, *flags, data=SALE) == ([], (CliError, (
        "this command was sent at 12:00: report/print/ (pk 142) was applied, and attachment/ "
        "may have been. Check attachment/. Only the rest can be missing: add it with "
        f"{way}{NEW_ONE}. Nothing was sent")))
