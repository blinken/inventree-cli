"""What the write log holds of the last hours: whether the same command was
sent before, and how many writes were applied. The checks built on it hold
back a script that repeats itself, and are pure functions.

The log is read from its end and no further back than it has to be, and of
an entry only the start is parsed, so a long log costs no more than a short
one. A line that cannot be read is passed over: a damaged log stops no
work here."""

import datetime as dt
import json
import math
import os
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

DAY = dt.timedelta(hours=24)  # what the ceiling counts over
# How far back the same command is looked for. Less than a day, so that a
# job that runs every night does not meet its own run of the night before.
SAME = dt.timedelta(hours=20)
BLOCK = 65536
# Entries older than a day in a row, before the rest of the log is taken to
# be older too. A single one may carry the time of a clock that was wrong.
OLDER = 100
# A path of these renders a PDF, which does no harm a second time.
PRINTS = ("label/print/", "report/print/")
# Flags for what nothing brings back: stock deleted, and an order or build
# closed with part of it missing.
LIMITED = ("--allow-delete", "--accept-short")
# Flags that change how a command is run or shown, and not what it does.
_ASIDE = {"--apply", "--json", "--wide", "--resend"}

# How version 0.3.1 and earlier logged a request that was not applied: the
# server refused it, or no connection was made to send it on.
_NOT_TAKEN = re.compile(
    r"HTTP 4|.*\(Caused by (NewConnection|NameResolution|ConnectTimeout)Error\(")

_TOOK_EFFECT = {"applied": "was applied", "queued": "was queued on the server",
                "failed": "was taken by the server, which then failed at it,",
                "not-stored": "was applied, but not all of it was stored,"}


@dataclass
class Recent:
    writes: int = 0  # applied, or possibly applied
    limited: int = 0  # of those, the ones whose command carried a flag of LIMITED
    last: dict | None = None  # the last request of the newest run of the same command
    # What that run had applied before it, where this command would send the
    # same again.
    earlier: list[dict] = field(default_factory=list)
    # The first request that the server did not refuse, of the newest run of
    # the same command that has one, and the last of that run if refused.
    taken: dict | None = None
    refused: dict | None = None


def same_command(argv: list) -> list[str]:
    """A command line without the flags that make no difference to what it
    asks of the server."""
    kept, skip = [], False
    for word in map(str, argv):
        if skip or word in _ASIDE or word.startswith("--limit="):
            skip = False
        elif word == "--limit":
            skip = True
        else:
            kept.append(word)
    return kept


def outcome(entry: dict) -> str:
    """What became of a write. An entry made before a wait stands for a
    process that was stopped during it, unless a later one follows.

    Version 0.3.1 and earlier logged no outcome, and nothing at all of a
    command that was interrupted. Theirs is worked out from the error: a
    lost answer and a fault of the server (HTTP 5xx) were logged as a
    refusal was."""
    if entry.get("task") == "waiting":
        return "unknown"
    if isinstance(entry.get("outcome"), str):
        return entry["outcome"]
    if "error" in entry:
        return "refused" if _NOT_TAKEN.match(str(entry["error"])) else "unknown"
    if entry.get("task") in ("queued", "failed"):
        return entry["task"]
    return "not-stored" if entry.get("not_echoed") else "applied"


def read(path: Path, now: dt.datetime, user: str, server: str, argv: list,
         request: tuple | None = None) -> Recent:
    """The entries made by this user on this server, of the last DAY for
    the count and of the last SAME for the comparison. Those of version
    0.3.1 and earlier name no server and are taken for this one, so that
    they are counted and compared, not passed over. A log that is not
    there, or is no regular file, holds nothing.

    A command is the same one where its command line is, or where it sends
    the same POST, which `request` holds: method, path, payload and names
    of files. A retry is often worded another way. The command line counts
    as well, since a new order takes another reference each time.

    Only the first request of a run is compared. The verb that a refusal
    names for the second one, such as `stock set-notes`, sends that very
    request, and has read that it is still missing."""
    found = Recent()
    if not path.is_file():
        return found
    command = same_command(argv)
    last: list[dict] = []  # a run of the same command, its last request first
    taken: list[dict] = []
    newest = _NewestEntries()
    older = 0
    with open(path, "rb") as f:
        for line in _from_the_end(f):
            entry = _entry(line)
            when = _time(entry)
            if when is None:
                continue
            if when < now - DAY:
                older += 1
                if older == OLDER:
                    break
                continue
            older = 0
            if when > now + DAY or entry.get("user", user) != user \
                    or entry.get("server", server) != server:
                continue
            given = entry["argv"] if isinstance(entry.get("argv"), list) else []
            run = newest.run_of(entry, given)
            if run is None:
                continue
            first = str(entry.get("step", 1)) == "1"
            if entry.get("task") == "sending" and not _is_whole(line):
                # The disk was full, and what cannot be logged is not sent.
                # What the command had applied before it still stands.
                if first:
                    continue
                entry["outcome"] = "refused"
            became = outcome(entry)
            compared = when >= now - SAME
            same = compared and bool(given) and same_command(given) == command
            if compared and not last and (
                    same or (first and _same_request(line, entry, request))):
                last = run
            if became != "refused":
                found.writes += 1
                found.limited += _is_limited(given)
                if same and not taken:
                    taken = run
    if last:
        # A command that starts elsewhere than the run did has found what the
        # run made and goes on from there, as `company part-add --maker`
        # does. It repeats the last request of the run, or none of them.
        begins, ends = _endpoint(last[-1].get("url")), _endpoint(last[0].get("url"))
        sends = _endpoint(request[1]) if request else begins
        if sends in (begins, ends):
            found.last = last[0]
        if sends == begins:
            found.earlier = [e for e in reversed(last[1:]) if outcome(e) in _TOOK_EFFECT]
    if taken:
        found.taken = next(e for e in reversed(taken) if outcome(e) != "refused")
        found.refused = taken[0] if outcome(taken[0]) == "refused" else None
    return found


def _endpoint(url) -> str:
    """A path without its pks. A command that finds another record the
    second time, such as the next shipment, sends the same request all the
    same."""
    return re.sub(r"\d+", "#", str(url))


def _is_whole(line: bytes) -> bool:
    try:
        json.loads(line)
    except (ValueError, RecursionError):
        return False
    return True


def name_of(entry: dict | None) -> tuple:
    """What tells a request from every other. One that version 0.3.1 or
    earlier logged has no such name."""
    return ((entry or {}).get("run"), (entry or {}).get("step"))


def _is_limited(argv: list) -> bool:
    return any(flag in argv for flag in LIMITED)


class _NewestEntries:
    """A request leaves an entry before it is sent, one before a wait and
    one at its end. They are one write, and the newest stands for it: where
    the process was killed, that is an earlier one. Entries are met newest
    first. A command that sends several requests numbers them as the steps
    of one run."""

    def __init__(self):
        self.met: set = set()  # requests, by run and step
        self.runs: dict = {}  # those with an earlier step still to come
        # An entry of version 0.3.1 or earlier names no run: the two of a
        # write that was waited for are told by their command and path.
        self.ended: Counter = Counter()

    def run_of(self, entry: dict, argv: list) -> list[dict] | None:
        """The requests met so far of the run this entry belongs to, its
        own among them, last request first. None where a newer entry of
        the same request has been met."""
        if entry.get("run") is None:
            write = (tuple(map(str, argv)), str(entry.get("url")))
            if entry.get("task") == "waiting" and self.ended[write]:
                self.ended[write] -= 1
                return None
            self.ended[write] += entry.get("task") != "waiting"
            return [entry]
        name, step = str(entry["run"]), str(entry.get("step"))
        if (name, step) in self.met:
            return None
        self.met.add((name, step))
        run = self.runs.pop(name, [])
        run.append(entry)
        if step != "1":
            self.runs[name] = run
        return run


_JSON = json.JSONDecoder()


def _same_request(line: bytes, entry: dict, request: tuple | None) -> bool:
    """Whether an entry is of this very POST. The names of the files count:
    two uploads to one record differ in nothing else. Only an entry of the
    same path has its payload parsed, and the records after it are not."""
    if request is None or request[0] != "POST" or request[1] in PRINTS \
            or [entry.get("method"), entry.get("url")] != [*request[:2]]:
        return False
    try:
        rest = line.partition(b', "payload": ')[2].decode("utf-8")
        payload, end = _JSON.raw_decode(rest)
        names = ', "files": '
        return (payload == request[2] and rest.startswith(names, end)
                and _JSON.raw_decode(rest, end + len(names))[0] == request[3])
    except (ValueError, RecursionError):
        return False


def _from_the_end(f: BinaryIO) -> Iterator[bytes]:
    """The lines of a file, the last one first."""
    at = f.seek(0, os.SEEK_END)
    part: list[bytes] = []  # of the line that starts further up, its end first
    while at:
        size = min(BLOCK, at)
        at -= size
        f.seek(at)
        first, *lines = f.read(size).split(b"\n")
        if lines:
            yield lines.pop() + b"".join(reversed(part))
            yield from reversed(lines)
            part = []
        part.append(first)
    yield b"".join(reversed(part))


def _entry(line: bytes) -> dict | None:
    """The fields of an entry that matter here. They stand ahead of its
    payload and of the records it holds, which can be large and are not
    parsed. (A quote inside a text is written \\", so the name of the
    field is found nowhere else.) An entry of 0.3.1 or earlier has its
    outcome at the end and is parsed whole."""
    start, found, _ = line.partition(b', "payload": ')
    try:
        entry = json.loads(start + b"}") if found else None
        if not isinstance(entry, dict) or "outcome" not in entry:
            entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) else None


def _time(entry: dict | None) -> dt.datetime | None:
    try:
        # a time without a zone is taken for local time
        return dt.datetime.fromisoformat(entry["time"]).astimezone()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


# -- the checks ------------------------------------------------------------

def _clock(entry: dict, now: dt.datetime) -> str:
    when = _time(entry)
    return when.strftime("%H:%M" if when.date() == now.astimezone().date()
                         else "%Y-%m-%d %H:%M")


def _adds(entry: dict) -> bool:
    """Whether a request does more when it is sent twice. A PATCH leaves
    what one leaves, and a label or report may be rendered again."""
    return entry.get("method") == "POST" and entry.get("url") not in PRINTS


def held_back(found: Recent, now: dt.datetime, where: str) -> str | None:
    """Why the command must not be sent again: whether it was applied is
    not known, or it got part of the way, and what it had applied would be
    applied twice. `where` is what to read to find out about the last
    request. For a command that got part of the way the verb that adds what
    is missing comes first, where the entry names one: --resend sends all
    of it, and is for a new command that is meant."""
    last = found.last
    became = outcome(last) if last else None
    if became not in ("unknown", "refused"):
        return None
    doubt = became == "unknown"
    twice = any(_adds(e) and outcome(e) == "applied" for e in found.earlier)
    if not twice and not (doubt and _adds(last)):
        return None
    sent = f"this command was sent at {_clock(last, now)}"
    if not found.earlier:
        return (f"{sent} and may have been applied. Check {where}. If it was not applied, or if "
                "this is a new one, add --resend")
    done = ", ".join(f"{e.get('url')}{_pks(e)}" for e in found.earlier)
    done += " was applied" if len(found.earlier) == 1 else " were applied"
    state = f"may have been. Check {where}" if doubt else "was refused"
    way = f"`{last['add_with']}`" if last.get("add_with") else "a command of its own"
    return (f"{sent}: {done}, and {last.get('url')} {state}. Only the rest can be missing: "
            f"add it with {way}. If the rest is there and this is a new one, add --resend")


def nothing_held_back(found: Recent, now: dt.datetime) -> str | None:
    """Why --resend is refused: there is nothing it would send again. Taken
    without a word it would soon stand in a script for good, and the check
    it lifts would be off for every command."""
    if held_back(found, now, ""):
        return None
    return "--resend is given, but no request of this command is in doubt; leave it out"


def _pks(entry: dict) -> str:
    pks = entry.get("result_pks")
    return f" (pk {', '.join(map(str, pks))})" if isinstance(pks, list) and pks else ""


def sent_before(found: Recent, now: dt.datetime) -> str | None:
    """For a note: the same command, or a part of it, took effect not long
    ago."""
    did = _TOOK_EFFECT.get(outcome(found.taken)) if found.taken else None
    if did is None:
        return None
    at, pks = _clock(found.taken, now), _pks(found.taken)
    if found.refused is None:
        return f"the same command {did} at {at}{pks}"
    return (f"the same command got part of the way at {at}: {found.taken.get('url')}{pks} "
            f"{did.rstrip(',')}, and {found.refused.get('url')} was refused")


def overtaken(found: Recent, now: dt.datetime) -> str | None:
    """Why a command is not sent although the same one was applied. It
    otherwise is, with a note, but this one had looked already when that one
    was logged: whoever runs it was told nothing. Run again, it is told."""
    before = sent_before(found, now)
    if before is None or not _adds(found.taken):
        return None
    return f"{before}, after this one was started. If this is a new one, run it again"


def at_the_ceiling(found: Recent, most: float, argv: list) -> str | None:
    """Why no more may be written now. `most` is the number of writes in
    any 24 hours, math.inf for any number. A tenth of them may carry a flag
    of LIMITED. That more can be allowed is said to whoever runs this, and
    not how to an agent that has met the limit."""
    if most == math.inf:
        return None
    if most == 0:
        return ("the ceiling on writes is 0 here (INVENTREE_CLI_MAX_WRITES, or the set-up of "
                "this command), which allows dry runs only")
    if found.writes >= most:
        made, kind, limit = found.writes, "", f"{most} in that time"
    elif _is_limited(argv) and found.limited >= most // 10:
        made, kind = found.limited, f" with {' or '.join(LIMITED)}"
        limit = f"{most // 10} of those in that time, a tenth of its {most} writes"
    else:
        return None
    return (f"{made} write{'' if made == 1 else 's'}{kind} applied in the last 24 hours, and "
            f"this tool makes at most {limit}. Whoever runs this decides whether more are "
            "meant; INVENTREE_CLI_MAX_WRITES, or the set-up of this command, sets the number")
