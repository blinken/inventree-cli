"""Command-line entry point."""

import argparse
import contextlib
import os
import re
import signal
import sys
import threading
import traceback
from importlib.metadata import entry_points

from . import ApiError, CliError, SentError, validate
from . import (cmd_attachment, cmd_barcode, cmd_build, cmd_category, cmd_company, cmd_get,
               cmd_location, cmd_part, cmd_po, cmd_project, cmd_ro, cmd_so, cmd_stock, cmd_tag,
               cmd_test, cmd_to)
from .api import Client
from .config import Config
from .output import Held, emit_json, tell
from .policy import Policy

MODULES = {"part": cmd_part, "category": cmd_category, "stock": cmd_stock, "test": cmd_test,
           "company": cmd_company, "po": cmd_po, "build": cmd_build,
           "so": cmd_so, "ro": cmd_ro, "location": cmd_location, "project": cmd_project,
           "attachment": cmd_attachment, "barcode": cmd_barcode, "tag": cmd_tag, "get": cmd_get,
           "to": cmd_to}

DESCRIPTION = ("Command-line tool for InvenTree. Writes are dry runs unless "
               "--apply is given; there are no delete verbs.")

DEFAULTS = {"json": False, "wide": False, "limit": 200, "apply": False, "resend": False}

# Exit codes beside those of the errors (CliError and its subclasses). The
# last two are what a shell reports for a command ended by Ctrl-C and by a
# closed pipe: 128 plus SIGINT and SIGPIPE.
CRASHED = 4
INTERRUPTED = 130
CLOSED_PIPE = 141
SENT_CODE = SentError.exit_code

SENT = "a write had been sent: check the record before repeating the command"
READER_GONE = "the reader of the output has gone"

# Where a site package declares its Policy subclass.
POLICY_GROUP = "inventree_cli.policy"


class Parser(argparse.ArgumentParser):
    """A flag has to be spelt out. argparse otherwise takes any beginning
    of a flag that fits only one on that verb, which is a guess: --a for
    --apply, --all for --allow-delete, --supplier for --supplier-reference.
    The parsers of nouns and verbs are made by add_subparsers(), which
    uses the class of the parser it is called on, so the rule reaches
    them all, and a noun a site adds."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)


def _limit(text: str) -> int:
    """0 reads as "no limit" to some; the lists would take it as none and
    ask the server for nothing."""
    try:
        limit = int(text)
    except ValueError:
        limit = 0
    if limit < 1:
        raise argparse.ArgumentTypeError(f"must be a whole number, 1 or more, not {text!r}")
    return limit


class _Limit(argparse.Action):
    """Notes with the number that it was given, as `limit_given`: 200 may
    be asked for or be the default, and --json treats the two apart."""

    def __call__(self, parser, namespace, values, option_string=None):
        namespace.limit = values
        namespace.limit_given = True


def _common(defaults: bool) -> argparse.ArgumentParser:
    """Global flags, accepted before the noun or after the verb. The verb
    copy uses SUPPRESS defaults so it cannot clobber a value given before
    the noun."""
    p = Parser(add_help=False)
    d = (lambda k: DEFAULTS[k]) if defaults else (lambda k: argparse.SUPPRESS)
    p.add_argument("--json", action="store_true", default=d("json"),
                   help="raw API objects; for a write, one object with its outcome")
    p.add_argument("--wide", action="store_true", default=d("wide"),
                   help="no column truncation")
    p.add_argument("--limit", type=_limit, action=_Limit, default=d("limit"),
                   help="list size cap, 1 or more (default 200, or 500 for locations, "
                        "categories, project codes and the rows of a build; with --json the "
                        "whole list, up to 5000 records)")
    p.add_argument("--apply", action="store_true", default=d("apply"),
                   help="send the write (otherwise print the payload only)")
    p.add_argument("--resend", action="store_true", default=d("resend"),
                   help="send a command that is held back because its first outcome is not "
                        "known: once the record shows that it was not applied, or as a new one")
    if defaults:
        p.set_defaults(limit_given=False)
    return p


def build_parser(modules=None, prog="inventree-cli", description=DESCRIPTION):
    modules = MODULES if modules is None else modules
    ap = Parser(prog=prog, parents=[_common(True)], description=description)
    sub = ap.add_subparsers(dest="noun", required=True)
    common = _common(False)
    for m in modules.values():
        m.register(sub, common)
    return ap


class Stopped(KeyboardInterrupt):
    """Ended by a signal other than that of Ctrl-C. Client.write() treats
    the two alike: it logs that the request had gone, and says so."""

    def __init__(self, number: int):
        super().__init__(f"signal {number}")
        self.exit_code = 128 + number  # as a shell reports it


@contextlib.contextmanager
def _ended_by_signals():
    """SIGTERM and SIGHUP raise Stopped, where they would have ended the
    process: `timeout`, a CI job and an agent's harness all send one, and a
    write can be waited for longer than they wait. One that is ignored, as
    under nohup, or that the calling program handles is left as it is."""
    signals = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name)]
    main_thread = threading.current_thread() is threading.main_thread()
    ours = [n for n in signals if main_thread and signal.getsignal(n) == signal.SIG_DFL]

    def stop(number, frame):
        for n in ours:  # a second one must not cut the log entry short
            signal.signal(n, signal.SIG_IGN)
        raise Stopped(number)

    for n in ours:
        signal.signal(n, stop)
    try:
        yield
    finally:
        for n in ours:
            signal.signal(n, signal.SIG_DFL)


def _installed_policy() -> Policy | None:
    """The policy that a package installed beside this one declares, so
    that the generic command keeps to the rules of the site too."""
    found = list(entry_points(group=POLICY_GROUP))
    packages = sorted(point.dist.name for point in found)
    if len(found) > 1:
        raise ApiError(f"more than one site policy is installed, by {' and '.join(packages)}. "
                       "Uninstall all but one; nothing was read or sent")
    if not found:
        return None
    try:
        policy = found[0].load()()
        if not isinstance(policy, Policy):
            raise TypeError(f"{found[0].value} is not a subclass of inventree_cli.policy.Policy")
    except Exception as e:
        raise ApiError(f"the site policy of {packages[0]} cannot be loaded "
                       f"({type(e).__name__}: {e}). Repair or uninstall that package; nothing "
                       "was read or sent") from e
    policy.package = packages[0]
    return policy


def _says_that_it_writes(parser, words) -> bool:
    """Whether the help of a verb marks it as one that writes, as that of
    every such verb here does. Asked where a command ended before it had
    shown what it does."""
    told = ""
    for word in words:
        verbs = next((x for x in parser._actions if isinstance(x, argparse._SubParsersAction)),
                     None)
        if verbs is None:  # a noun of a site, whose verb is a plain argument
            break
        told = next((x.help or "" for x in verbs._get_subactions() if x.dest == word), "")
        parser = verbs.choices[word]
    return re.search(r"\(.*write", told) is not None


def main(argv=None, *, config=None, policy=None, modules=None,
         prog="inventree-cli", description=DESCRIPTION):
    """Run one command.

    A site with rules of its own calls this from its own entry point with
    a Policy subclass, and with `modules` extended by any nouns it adds.
    `config` is a Config or a function returning one; a function is only
    called once the arguments have parsed, so --help needs no token. What
    it leaves open, and a lower ceiling on writes, come from the environment.
    Without a `policy`, one that an installed package declares under the
    entry point group `inventree_cli.policy` is used.

    Returns the exit code: 0 done, 1 refused, 2 usage, configuration,
    connection or a refusal by the server, 3 a request was applied or may
    have been and the command did not end well, 4 a fault of the tool with
    nothing sent, 141 a reader that has gone, and 128 plus the number of a
    signal that ended it.
    """
    modules = MODULES if modules is None else modules
    # A name that the encoding of stdout has no character for, as on a pipe
    # under Windows, is shown with an escape in its place.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = build_parser(modules, prog, description)
    try:
        a = parser.parse_args(argv)
    except SystemExit:  # --help, or a usage error
        for stream in (sys.stdout, sys.stderr):
            _flushed(stream)
        raise

    held = Held() if a.json else None
    c, code, error, trace = None, 0, None, ""
    try:
        with (_ended_by_signals(),
              contextlib.redirect_stdout(held) if held else contextlib.nullcontext()):
            if policy is None:
                policy = _installed_policy()
            if callable(config):
                config = config()
            config = (config or Config.from_environment()).held_to(os.environ)
            validate.add_stock_status(config.stock_status)
            c = Client(config, policy, apply=a.apply,
                       argv=argv or sys.argv[1:], args=a)
            modules[a.noun].run(c, a)
    except CliError as e:
        code, error = e.exit_code, str(e)
    except BrokenPipeError:
        code = CLOSED_PIPE
    except KeyboardInterrupt as e:
        code, error = getattr(e, "exit_code", INTERRUPTED), "interrupted"
    except Exception:
        code, error = CRASHED, f"{prog} failed (this is a bug)"
        trace = traceback.format_exc()
    return _end(c, a, parser, held, code, error, trace)


def _end(c, a, parser, held, code: int, error: str | None, trace: str) -> int:
    """Print what a command has left to say and settle its exit code. Once
    a request of it was applied, or may have been, no failure ends as if
    nothing had been sent."""
    went = getattr(c, "went", False)
    words = [word for word in (a.noun, getattr(a, "verb", None)) if word]
    kept = held.taken() if held else ""
    writes = held is not None and (
        held.writes or bool(getattr(c, "saved", ()))
        or (not held.json and _says_that_it_writes(parser, words)))
    outcome = _outcome(c, held, code)

    signalled = code > 128 and code != CLOSED_PIPE
    note = SENT if went and error and not signalled and code not in (SENT_CODE, CRASHED) else None
    if code == CRASHED:
        error += f"; {SENT if went else 'nothing was sent'}"
    if code == CLOSED_PIPE and went:
        error = f"{READER_GONE}; {SENT}"
    if went and not signalled and (code or outcome != "applied"):
        code = SENT_CODE

    if writes and kept:
        tell(kept.rstrip("\n"))
    # The plan goes out before the error, and Python would find out only as
    # it exits that the reader has gone, as in `... | head`, and end with a
    # message of its own and code 120.
    try:
        if writes:
            emit_json({"event": ".".join(words), "outcome": outcome,
                       "pks": list(dict.fromkeys(pk for r in getattr(c, "about", ())
                                                 for pk in r["pks"])),
                       "requests": _requests(c), "files": list(getattr(c, "saved", ())),
                       "error": error})
        elif kept:
            print(kept, end="")
        if sys.stdout is not None:
            sys.stdout.flush()
    except OSError as e:
        gone = isinstance(e, BrokenPipeError)
        if not code:
            code = SENT_CODE if went else CLOSED_PIPE if gone else ApiError.exit_code
            error = READER_GONE if gone else f"cannot write the output: {e.strerror or e}"
            error = f"{error}; {SENT}" if went else None if gone else error
        _discard(sys.stdout)
    if trace:
        tell(trace.rstrip("\n"))
    if error and not signalled:
        tell(f"error: {error}")
    if note:
        tell(f"note: {note}")
    _flushed(sys.stderr)
    return code


def _requests(c) -> list[dict]:
    return list(getattr(c, "requests", ()))


def _outcome(c, held, code: int) -> str:
    """What a command came to, for --json: the least certain of its
    requests, in the words of the log (Client.write). Three words are for
    a command alone. It is "incomplete" where a request was applied and
    the command then ended with an error, "no-change" where there was
    nothing to send, and "dry-run" without --apply. It is "refused" where
    none of its requests was applied."""
    each = [r["outcome"] for r in _requests(c)]
    for word in ("unknown", "failed", "not-stored", "queued", "applied"):
        if word in each:
            return "incomplete" if word == "applied" and code else word
    if code:
        return "refused"
    if held and held.unchanged:
        return "no-change"
    if not c.apply:
        return "dry-run"
    return "applied" if c.saved else "no-change"


def _discard(stream):
    """Send what a stream still has to flush nowhere."""
    # Where it is not a file, nothing is flushed to a pipe at exit.
    with contextlib.suppress(OSError, ValueError, AttributeError):
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())


def _flushed(stream):
    """Flush a stream that may be lost. Python does so as it exits, and
    where that fails it puts 120 in the place of the exit code."""
    try:
        if stream is not None:
            stream.flush()
    except OSError:
        _discard(stream)


if __name__ == "__main__":
    sys.exit(main())
