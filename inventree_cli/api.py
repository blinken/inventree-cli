"""Client wrapper: pagination, and the single write choke point."""

# Needed by no annotation below, and it must stay that way: see Rows.
from __future__ import annotations

import contextlib
import datetime as dt
import getpass
import json
import logging
import os
import re
import secrets
import stat
import sys
import time
import traceback
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

import requests
from inventree.api import InvenTreeAPI
from urllib3.exceptions import NewConnectionError

from . import ApiError, CliError, SentError, recent
from .config import MAX_WRITES, WAIT, Config
from .output import plain, printable, tell, writing
from .policy import Policy, lifted
from .validate import check_history_note, check_utf8

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

# The library logs every failed request with its address, which may hold a
# password. With no handler anywhere Python prints that on stderr, next to
# what is said of it here. A program that has set up logging still gets it.
logging.getLogger("inventree").addHandler(logging.NullHandler())

# Path segments of actions that destroy or withdraw records. write() refuses
# them whatever a verb, or a site's own noun, asks for.
FORBIDDEN = {"cancel", "merge", "delete", "delete-outputs", "disassemble", "unlink"}

# The server API version this tool is written against (InvenTree 1.7.7). The
# server ignores fields and filters it does not know, so a mismatch can show
# as a write that stores less than asked and reports success.
TESTED_API = 570

# Seconds. An answer is waited for longer than the 90 the server's own front
# end allows a request (gunicorn's timeout in its container, 1.7.7), so that
# a write the server is still working on is not given up on first.
CONNECT_SECONDS = 10.0
ANSWER_SECONDS = 100.0
DOWNLOAD_SECONDS = 60
DOWNLOAD_CHUNK = 65536
# How long another command is waited for that has the log locked. It has it
# for as long as reading the last day of the log takes.
LOCK_SECONDS = 10.0
LOCK_POLL = 0.02

PAGE = 100  # rows asked for at a time
# The most rows list_all() reads before it refuses. Nothing on the command
# line raises a limit fixed in code, so this one is far above what a check
# expects to meet.
LIST_ALL = 5000
# Of a server's refusal, what is shown on screen. The log holds all of it.
ERROR_BODY_CHARS = 600

# Client.list hides the builtin `list` for the rest of the class body, so
# the annotations there use these names.
Rows = list[dict]
Urls = str | list[str] | None

# Actions that record their note in an item's history.
_RECORDS_HISTORY = re.compile(r"stock/(?!test/)|build/\d+/|order/(po|ro)/\d+/receive/")

# What the server takes out of a string before it stores it: control
# characters, the marks that change the direction of text, and line breaks
# (remove_non_printable_characters in InvenTree/helpers.py, 1.7.7, read
# 2026-12-25).
_REMOVED = re.compile("[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e]")
_REMOVED_NAMES = {"\n": "a line break", "\r": "a carriage return", "\t": "a tab"}


def _check_text(url: str, payload: dict, prefix: str = ""):
    """Refuse text the server would store differently from the payload
    shown. Its create and update views clean every string at the top of
    the request and in a mapping within it (CleanBase in
    InvenTree/mixins.py), then answer as if nothing had been changed. The
    content of a note is exempt there, and the barcode views do not clean:
    a barcode holds separators of its own."""
    path = url.split("?", maxsplit=1)[0]
    if path.startswith("barcode/"):
        return
    for key, value in payload.items():
        if isinstance(value, dict):
            _check_text(url, value, f"{prefix}{key}.")
        elif isinstance(value, str) and not (key == "content" and path.startswith("note/")):
            found = _REMOVED.search(value)
            if found:
                what = _REMOVED_NAMES.get(found[0]) or f"the control character {found[0]!r}"
                raise CliError(
                    f"{prefix}{key} holds {what}. The server removes line breaks, tabs and "
                    "control characters from text and still reports success, so this is "
                    "not sent: put the text on one line")


def _check_encodes(value, name: str):
    """Refuse text that is not valid UTF-8 (validate.check_utf8) wherever
    it stands in a payload."""
    if isinstance(value, dict):
        for key, inner in value.items():
            _check_encodes(inner, f"{name}.{key}" if name else str(key))
    elif isinstance(value, list):
        for inner in value:
            _check_encodes(inner, name)
    elif isinstance(value, str):
        check_utf8(value, name)


def _is_task(resp) -> bool:
    """The answer for work handed to the server's background worker."""
    return isinstance(resp, dict) and "task_id" in resp and "complete" in resp


def _is_output(resp) -> bool:
    """The answer for a label or report, which may still be rendering."""
    return isinstance(resp, dict) and {"pk", "complete", "output"} <= resp.keys()


def _finished(job: dict) -> bool:
    return bool(job.get("complete") or job.get("errors"))


def _not_echoed(url: str, payload: dict, resp) -> list[str]:
    """Fields a PATCH sent that its answer does not hold. The server ignores
    a field it does not know and still reports success."""
    if not isinstance(resp, dict) or not resp or _is_task(resp):
        return []
    # taken by the server but never sent back
    write_only = {"valid"} if url.endswith("/bom-validate/") else set()
    return [k for k in payload if k not in resp and k not in write_only]


# A price has six decimal places, the most the server keeps. Text such as
# 007 is a code, whose zeros count.
HALF_OF_THE_SIXTH_PLACE = Decimal("0.0000005")
_NUMBER = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?")
_DATE = re.compile(r"\d{4}-\d\d-\d\d(?!\d)")
# The server reads and writes a yes-or-no value in a text field with these
# (str2bool in InvenTree/helpers.py, 1.7.7, read 2026-12-26).
_YES = {"1", "y", "yes", "t", "true", "ok", "on"}
_NO = {"0", "n", "no", "none", "f", "false", "off"}


def differs(sent, stored) -> bool:
    """Whether the server's answer holds another value than was sent. The
    same value may come back in another form: a number as text, a date
    with a time, nothing as "", a record in place of its pk. A list or a
    record is not looked into."""
    if isinstance(sent, dict | list) or isinstance(stored, dict | list):
        return False
    one, other = ("" if v is None else plain(v) if isinstance(v, float) else str(v).strip()
                  for v in (sent, stored))
    if one == other:
        return False
    if {one, other} & {"True", "False"} and {one.lower(), other.lower()} <= _YES | _NO:
        return (one.lower() in _YES) != (other.lower() in _YES)
    if _NUMBER.fullmatch(one) and _NUMBER.fullmatch(other):
        return abs(Decimal(one) - Decimal(other)) >= HALF_OF_THE_SIXTH_PLACE
    if _DATE.match(one) and _DATE.match(other):
        return one[:10] != other[:10]
    return True


def _stored_as(method: str, url: str, payload: dict, answer) -> dict:
    """What the server stored in place of a value it was sent, by field,
    where its answer is the record written: that of a PATCH, or a create,
    whose answer has a pk. The content of a note is left out, since the
    server writes its HTML out again."""
    if not isinstance(answer, dict) or _is_task(answer) or _is_output(answer) \
            or (method == "POST" and answer.get("pk") is None):
        return {}
    return {k: answer[k] for k, v in payload.items()
            if k in answer and not (k == "content" and url.startswith("note/"))
            and differs(v, answer[k])}


def where_to_look(url: str, record_url: Urls = None) -> str:
    """The path to read to find out what became of a write: that of the
    records it changes, else of the record it is an action on, else of the
    list that it adds to."""
    named = record_url if isinstance(record_url, list) else [record_url] if record_url else []
    if not named:
        on_a_record = re.match(r"(.+/\d+/)[^/]+/$", url)
        return on_a_record[1] if on_a_record else url.removesuffix("generate/")
    paths = list(dict.fromkeys(re.sub(r"[?&]limit=\d+$", "", u) for u in named))
    more = f" and {len(paths) - 3} more" if len(paths) > 3 else ""
    return ", ".join(paths[:3]) + more


def _one_line(text: str) -> str:
    """Text from a record, for a line of the plan: a line break in a name
    would otherwise start a line that reads as the tool's own."""
    return printable(text).replace("\n", "\\n")


def _detail(e: Exception) -> dict:
    """The client raises HTTPError with a detail dict as its argument."""
    return e.args[0] if e.args and isinstance(e.args[0], dict) else {}


def _status(e: Exception):
    return _detail(e).get("status_code")


def _shown(text: str) -> str:
    """Text with the name and password that an address in it may hold taken
    out: an address, or an error of the transport that quotes one."""
    return re.sub(r"(?:(?<=//)|^)[^/\s'\"?#]*@", "", text)


def _body(e: Exception, whole: bool = False) -> str:
    """What went wrong, cut to a length fit for the screen unless `whole`."""
    d = _detail(e)
    if not d:
        return _shown(str(e))
    body = str(d.get("body", ""))
    if not whole and len(body) > ERROR_BODY_CHARS:
        body = body[:ERROR_BODY_CHARS] + "..."
    return f"HTTP {d.get('status_code')}: {body}"


def _hide(text: str, secret: str) -> str:
    """`text` without the token. The transport quotes a header it will not
    send, as it is and as Python writes it out."""
    for form in sorted({secret, secret.strip(), repr(secret)[1:-1]}, key=len, reverse=True):
        if form:
            text = text.replace(form, "***")
    return text


# How the library refuses an answer that is no JSON. It raises the class
# that the transport has for a payload it cannot write as JSON, so the two
# are told apart by the text (0.25.1).
_NOT_JSON = "content-type is not JSON"


def _not_taken(e: Exception) -> bool:
    """Whether a request that raised is known not to have been applied: it
    was refused, never left, or found no server. After anything else the
    server may have applied it."""
    if isinstance(e, requests.exceptions.HTTPError):
        return 400 <= (_status(e) or 0) < 500
    if isinstance(e, requests.exceptions.InvalidJSONError):
        return _NOT_JSON not in str(e)
    if isinstance(e, requests.exceptions.ConnectTimeout):
        return True
    cause = e.args[0] if isinstance(e, requests.exceptions.ConnectionError) and e.args else None
    return isinstance(getattr(cause, "reason", None), NewConnectionError)


def _in_doubt(e: Exception, unreadable: bool = False) -> str:
    """What is said of a write that may have been applied. The server
    saves a record before it builds the answer, and not in one transaction
    (1.7.7 source, 2026-12-26), so a fault of its own can follow the save.
    502 and 504 come from a proxy that got no answer from it."""
    status = _status(e) or 0
    if unreadable or _NOT_JSON in str(e):
        what = f"the server's answer cannot be read ({_body(e)}). It may have applied the request"
    elif status >= 500 and status not in (502, 504):
        what = (f"the server failed while it worked on the request ({_body(e)}). It may have "
                "applied all or part of it")
    else:
        what = (f"no answer from the server ({_body(e)}). It may still have applied the "
                "request")
    return f"{what}: check the record before sending it again"


def _redirected(resp) -> int | None:
    """The status of a redirect that the transport followed by sending
    something else: after 301, 302 or 303 a POST goes out again as a GET
    and a PATCH without its body. 307 and 308 repeat the request whole."""
    history = getattr(resp, "history", None)
    for earlier in history if isinstance(history, list) else []:
        if earlier.status_code in (301, 302, 303):
            return earlier.status_code
    return None


def _answered(url: str, answer):
    """The library gives None for a body it cannot read as JSON, which a
    caller would take for a record that is not there."""
    if answer is None:
        raise ApiError(f"GET {url}: the server's answer cannot be read as JSON")
    return answer


def partial_list(url: str, total: int, limit: int) -> str:
    """Why list_all() refuses. testing.FakeClient says the same."""
    return (f"GET {url}: the server holds {total} records and this command reads at most "
            f"{limit} before it decides. Refused, because it would decide on part of them")


def _all_there(url: str, rows: Rows, total: int) -> Rows:
    if len(rows) < total:
        raise ApiError(f"GET {url}: the server sent {len(rows)} of {total} records")
    return rows


def _warn_cut(total: int, shown: int, raise_limit: bool):
    tell(f"warning: {total} results, showing {shown}"
         f"{' (raise --limit)' if raise_limit else ''}")


def _unsigned(url: str) -> str:
    return _shown("{0.scheme}://{0.netloc}{0.path}".format(urlsplit(url)))


def _discard(path: Path):
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def _part(destination: Path) -> Path:
    """Where a file is written until it is whole, so that a transfer cut
    short does not take the place of a good file."""
    return destination.with_name(destination.name + ".part")


PAGE_NOT_SAVED = ("the server answered with an HTML page, which is not saved. It is a login "
                  "page, or the file is itself HTML. Download it in the web UI")


def _fetch(url: str, destination: Path, where: str, **given):
    """Save a file that the library is not asked for. `where` names it in a
    message, and `given` goes to the transport."""
    part = _part(destination)
    try:
        with requests.get(url, stream=True, timeout=DOWNLOAD_SECONDS, **given) as resp:
            if "allow_redirects" in given and 300 <= resp.status_code < 400:
                raise ApiError(f"download {where}: {PAGE_NOT_SAVED}")
            if resp.status_code != 200:
                raise ApiError(f"download {where}: HTTP {resp.status_code}")
            with open(part, "wb") as f:
                for chunk in resp.iter_content(DOWNLOAD_CHUNK):
                    f.write(chunk)
        os.replace(part, destination)
    except requests.exceptions.RequestException as e:
        # neither its text nor the error itself: they hold the signed URL,
        # or the header with the token
        raise ApiError(f"download {where}: {type(e).__name__}") from None
    except OSError as e:
        raise ApiError(f"download {where}: cannot write {destination}: "
                       f"{type(e).__name__}") from e
    finally:
        _discard(part)


def _no_match(e: Exception) -> bool:
    try:
        body = json.loads(_detail(e).get("body", ""))
        return "barcode_hash" in body and body.get("plugin") in (None, "None")
    except (ValueError, TypeError):
        return False


def connect(config: Config) -> InvenTreeAPI:
    """The library's own connection test asks for api/ without the token.
    The server throttles anonymous requests hard (20 a minute by default),
    and a command-line tool connects once per command, so a script soon
    runs into it. The same request is made here with the token, which
    falls under the much looser per-user limit.

    An address that redirects is refused. The transport follows a redirect
    by sending a POST again as a GET, so every read would work and every
    write would be answered, and reported, without having been made."""
    wait = config.timeout or ANSWER_SECONDS
    try:
        # the library refuses a malformed address as it is built
        api = InvenTreeAPI(config.server, token=config.token, connect=False)
        api.connected = True  # otherwise the first request runs the library's test
        # Set here: left alone, the library hands the transport
        # INVENTREE_API_TIMEOUT as text, which the transport refuses.
        api.timeout = (min(CONNECT_SECONDS, wait), wait)
        resp = api.request("", method="GET")
        details = resp.json()
    except Exception as e:
        # The transport's error can quote the token, so the token is taken
        # out of the text and the error is not kept as the cause.
        server = _shown(config.server)
        said = _hide(_body(e).replace(config.server, server), config.token)
        raise ApiError(f"cannot connect to {server}: {said}") from None
    if resp.history:
        raise ApiError("INVENTREE_API_HOST redirects to "
                       f"{_shown(re.sub('api/$', '', resp.url))}; set it to that address")
    if not isinstance(details, dict) or details.get("server") != "InvenTree":
        raise ApiError(f"cannot connect to {_shown(config.server)}: not an InvenTree server")
    api.server_details = details
    api.api_version = int(details.get("apiVersion") or 0)
    if api.api_version != TESTED_API:
        tell(f"warning: the server is API {api.api_version}; this tool is written for "
             f"API {TESTED_API}. Check the result of any write")
    return api


class Seen(NamedTuple):
    """What a command found in the log, for when it looks again."""

    size: int | None  # of the log; None where there is none to look into
    last: tuple  # the request that --resend was given for
    taken: tuple  # the one that took effect


class Client:
    # The longest wait on the server's background worker. A client made
    # from a Config takes the one named there.
    wait_seconds = 60.0
    poll_seconds = 1.0
    api_version: int | None = None
    # What this command has asked of the server so far, for main(): each
    # write as it was printed, with its outcome, and the files saved here.
    # `about` leaves out the writes made on the side: see write().
    requests: tuple[dict, ...] = ()
    about: tuple[dict, ...] = ()
    saved: tuple[str, ...] = ()
    # What the log calls this command, for the entries of all its requests.
    run_id = ""

    def __init__(self, config: Config, policy: Policy | None = None,
                 apply: bool = False, argv: list[str] | None = None, args=None):
        self.config = config
        self.policy = policy or Policy()
        self.apply = apply
        self.argv = argv or sys.argv[1:]
        self.args = args  # parsed command line; names the write for the policy
        self.wait_seconds = WAIT if config.wait is None else config.wait
        self.api = connect(config)
        self.api_version = self.api.api_version

    # -- reads -----------------------------------------------------------

    # The path is positional only, so that a filter may be called `url`.

    def get(self, url: str, /, **params):
        try:
            answer = self.api.get(url, params=params)
        except requests.exceptions.HTTPError as e:
            raise ApiError(f"GET {url}: {_body(e)}") from e
        except requests.exceptions.RequestException as e:
            raise ApiError(f"GET {url}: {_body(e)}") from e
        return _answered(url, answer)

    def get_or_none(self, url: str):
        """GET a detail URL; None on 404 rather than an exception."""
        try:
            answer = self.api.get(url)
        except requests.exceptions.HTTPError as e:
            if _status(e) == 404:
                return None
            raise ApiError(f"GET {url}: {_body(e)}") from e
        except requests.exceptions.RequestException as e:
            raise ApiError(f"GET {url}: {_body(e)}") from e
        return _answered(url, answer)

    def list(self, url: str, /, limit: int = 200, **params) -> list[dict]:
        """Paginated list, for display. Warns on stderr when cut at
        `limit`, and names --limit where a higher one would show more. A
        list that a check decides on is read with list_all().

        With --json and no --limit the list is whole or refused, since a
        script takes a record that is not in it for one that is not on the
        server. That holds for every list as long as the default of
        --limit or longer; a shorter one is fixed in code as an excerpt."""
        asked = getattr(self.args, "limit", None)
        if self._whole() and asked is not None and limit >= asked:
            most = max(limit, LIST_ALL)
            out, total = self._rows(url, most, params, whole=True)
            if total > most:
                raise CliError(
                    f"GET {url}: the server holds {total} records, and --json without "
                    f"--limit reads at most {most}, since part of a list would read as all "
                    f"of it. Give --limit {total} to read all of them, or a filter")
            return _all_there(url, out, total)
        out, total = self._rows(url, limit, params)
        if total > len(out):
            given = getattr(self.args, "limit_given", True)
            raised = asked is not None and (limit == asked or (limit > asked and not given))
            _warn_cut(total, len(out), raised)
        return out

    def cut(self, rows: Rows, default: int | None = None) -> Rows:
        """Rows that a verb read whole and picked out itself, cut for
        display as list() cuts what it reads: at --limit, or at `default`
        where the verb has one of its own and --limit was not given."""
        if self._whole():
            return rows
        given = getattr(self.args, "limit_given", True)
        limit = self.args.limit if given or default is None else default
        if len(rows) > limit:
            _warn_cut(len(rows), limit, True)
        return rows[:limit]

    def _whole(self) -> bool:
        """Whether what is shown must hold every row: --json, no --limit."""
        return bool(getattr(self.args, "json", False)
                    and not getattr(self.args, "limit_given", True))

    def list_all(self, url: str, /, limit: int = LIST_ALL, **params) -> Rows:
        """Every row, for a list that a check decides on. Where the server
        holds more than `limit` the command is refused, since a check that
        saw part of a list would pass what the rest forbids. Nothing is
        printed and no part of a list is returned."""
        out, total = self._rows(url, limit, params, whole=True)
        if total > limit:
            raise CliError(partial_list(url, total, limit))
        return _all_there(url, out, total)

    def exists(self, url: str, /, **params) -> bool:
        """Whether any record matches. One row is asked for, and nothing
        is said about the others."""
        resp = self.get(url, limit=1, **params)
        return bool(resp if isinstance(resp, list) else resp.get("results"))

    def count(self, url: str, /, **params) -> int:
        """How many records match. One row is asked for."""
        resp = self.get(url, limit=1, **params)
        return len(resp) if isinstance(resp, list) else (resp or {}).get("count", 0)

    def _rows(self, url: str, limit: int, params: dict,
              whole: bool = False) -> tuple[Rows, int]:
        """Up to `limit` rows, read a page at a time, and how many the
        server holds. With `whole`, reading stops once that is known to be
        more than `limit`."""
        if limit < 1:
            raise CliError(f"a list cannot be limited to {limit} records; the least is 1")
        out: Rows = []
        page = min(limit, PAGE)
        offset = 0
        total = 0
        while len(out) < limit:
            resp = self.get(url, limit=page, offset=offset, **params)
            if isinstance(resp, list):  # unpaginated endpoint
                out.extend(resp)
                total = len(out)
                break
            total = resp.get("count", 0)
            if whole and total > limit:
                break
            results = resp.get("results") or []
            out.extend(results)
            offset += len(results)
            if not results or offset >= total:
                break
        return out[:limit], total  # the last page may run past the limit

    def scan(self, barcode: str) -> dict | None:
        """What a barcode identifies, or None. The server takes the lookup
        by POST but changes no record, so it is not a write() and needs no
        --apply. A server set to keep scan results records the scan."""
        try:
            return self.api.request("barcode/", method="POST", json={"barcode": barcode},
                                    params={"format": "json"}).json()
        except requests.exceptions.HTTPError as e:
            if _status(e) == 400 and _no_match(e):
                return None
            raise ApiError(f"POST barcode/: {_body(e)}") from e
        except (requests.exceptions.RequestException, ValueError) as e:
            raise ApiError(f"POST barcode/: {_body(e)}") from e

    def download(self, url: str, destination: Path):
        """Save a file the server names, replacing one of that name once it
        is whole. A transfer that fails leaves things as they were."""
        # Resolved as the library resolves it (one leading slash dropped,
        # the rest joined to the server's address without its api/), so
        # that the host compared here is the host that would be asked.
        base = re.sub(r"(/api)?/*$", "/", self.config.server, count=1)
        full = urljoin(base, url[1:] if url.startswith("/") else url)
        elsewhere = urlsplit(full)[:2] != urlsplit(self.config.server)[:2]
        if destination.is_dir():
            # the library would save inside it, under the name in the URL
            raise ApiError(f"download {_unsigned(full) if elsewhere else url}: {destination} "
                           "is a directory; name the file to write")
        if elsewhere:
            # Behind a signed URL. The library would send the API token
            # there, so it is fetched without.
            _fetch(full, destination, _unsigned(full))
        elif urlsplit(full).path.lower().endswith((".html", ".htm")):
            # The library refuses every page, in case it is a login page.
            # This one is a page by its name, and what tells the two apart
            # is a redirect. That is not followed: the token would go along.
            _fetch(full, destination, url, allow_redirects=False,
                   headers={"AUTHORIZATION": f"Token {self.config.token}"})
        else:
            self._download(url, destination)
        self.saved = (*self.saved, str(destination))

    def _download(self, url: str, destination: Path):
        part = _part(destination)
        try:
            ok = self.api.downloadFile(url, str(part), overwrite=True)
            if ok:
                os.replace(part, destination)
        except Exception as e:  # a local failure as well as the server's
            raise ApiError(f"download {url}: {_body(e)}") from e
        finally:
            _discard(part)
        if not ok:
            # The library's guard against saving a login page (0.25.1).
            raise ApiError(f"download {url}: {PAGE_NOT_SAVED}")

    def options(self, url: str) -> dict:
        try:
            resp = self.api.request(url, method="OPTIONS")
        except requests.exceptions.RequestException as e:
            raise ApiError(f"OPTIONS {url}: {_body(e)}") from e
        try:
            return resp.json()
        except ValueError as e:
            raise ApiError(f"OPTIONS {url}: non-JSON response") from e

    # -- writes ----------------------------------------------------------

    def write(self, method: str, url: str, payload: dict, *,
              target: str, files: dict | None = None,
              record_url: Urls = None,
              context: dict | None = None,
              created: Callable[[], Rows] | None = None,
              snapshot: dict | None = None, check: bool = True,
              done: Callable[[], bool] | None = None, final: str | None = None,
              aside: bool = False, add_with: str | None = None):
        """The only path to the server for POST or PATCH.

        The site policy sees the write first and may refuse it; `context`
        is what the verb passes it. Then the resolved target and the exact
        payload are printed. Without --apply this is the end of the
        command. With --apply the request is sent and the result appended
        to the write log.

        `record_url` names the record the write modifies, or a list of
        them. Each is fetched from the server immediately before the
        request and again after it, and both copies go into the log entry
        as `before` and `after`, so a wrong change can be reversed by hand
        from the log. A create has no record_url; the log's `response`
        holds the created record.

        `created` lists the records an action may add to, for actions
        whose response does not name what they made; whatever is new after
        the request is logged as `created`. `snapshot` is logged as given,
        for what the write is about to destroy. `check=False` is only for
        the request that completes a write the policy has already seen.

        Work the server defers to its background worker is waited for. It
        names the task in most such answers; where it does not, `done` says
        whether the work shows yet.

        `final` says what cannot be taken back, for a step that closes a
        record for good. It is printed as a warning under the target.

        `aside` marks a request that is not about the record the command
        is about, such as the note of one just created. Its pks stand
        beside it in the output of --json, and not at the top. `add_with`
        names the verb that makes the same request by itself, for a
        command that got no further: recent.py names it to whoever runs
        the command again.

        A write is logged before it is sent, and again with what became of
        it. One that cannot be logged is not sent. Nor is the first of a
        command that is over the ceiling, or that was sent before and got
        part of the way or to an end that is not known (recent.py). That is
        looked up before anything is read for the log, and again as the
        entry is written, for a command started at the same moment. Every
        entry of the log has an `outcome`: "refused", "applied", "queued",
        "failed" (the server's background task), "not-stored" (a field is
        missing from the answer) or "unknown" (the server may have applied
        it, which is what the entry before the request says).
        """
        writing()
        method = method.upper()
        if method not in ("POST", "PATCH"):
            raise ApiError(f"method {method} is not permitted by this tool")
        if FORBIDDEN & set(url.split("?", maxsplit=1)[0].split("/")):
            raise ApiError(f"{method} {url} is not permitted by this tool")
        if _RECORDS_HISTORY.match(url):
            check_history_note(payload.get("notes") or payload.get("note"))
        _check_encodes(payload, "")
        for name, _ in (files or {}).values():
            check_utf8(name, f"the file name {name!r}")
        _check_text(url, payload)
        if check:
            self._ask_policy(method, url, payload, context)

        with self._plan():
            print(f"target:  {_one_line(target)}")
            if final:
                print(f"warning: {_one_line(final)}")
            print(f"request: {method} {url}")
            print("payload: " + printable(json.dumps(payload, indent=2, ensure_ascii=False)))
            if files:
                for k, (name, _) in files.items():
                    print(f"file:    {k} = {_one_line(name)}")
        first = not self.requests
        # Changed below as the answer comes in, so that it is right however
        # the command ends.
        this = {"method": method, "url": url, "target": target, "payload": payload,
                "outcome": "refused" if self.apply else "dry-run", "pks": [], "created": [],
                "response": None}
        self.requests = (*self.requests, this)
        if not aside:
            self.about = (*self.about, this)
        sent = {"payload": payload, "files": [name for name, _ in (files or {}).values()]}
        # A command that sends two requests is not stopped between them.
        request = (method, url, *json.loads(log_line(sent)).values()) if first else None
        seen = self._look_back(request) if first else None
        if not self.apply:
            print("dry run; re-run with --apply to send")
            return None

        # The plan has to be out before the request is: whoever reads it
        # may have gone, and this process may not live to print it later.
        with self._plan():
            if sys.stdout is not None:
                sys.stdout.flush()
        # Whatever the log needs is found before the request, and not
        # after it, when the server already has the change.
        self.run_id = self.run_id or secrets.token_hex(6)
        head = {"user": _user(), "server": self.config.origin, "api": self.api_version,
                "run": self.run_id, "step": len(self.requests), "argv": self.argv,
                "event": self.event, "method": method, "url": url,
                "look_at": where_to_look(url, record_url),
                **({"add_with": add_with} if add_with else {})}
        check_log(self.config.log, self.went)

        # The before-state is read from the server now, not taken from
        # the object the verb resolved earlier, so the log holds what the
        # database held at the moment of the write.
        many = isinstance(record_url, list)
        urls = record_url if many else [record_url] if record_url else []
        before = [self.get(u) for u in urls]
        existing = {r.get("pk") for r in created()} if created else set()
        extra = {"snapshot": snapshot} if snapshot is not None else {}

        def shaped(records):
            return records if many else records[0] if records else None

        entries, unlogged = 0, None

        def made(outcome, **more):
            """What recent.py reads stands ahead of the payload."""
            more = {**more, **extra}
            told = {k: more.pop(k) for k in ("task", "result_pks") if k in more}
            return {"time": _now(), **head, "outcome": outcome, **told, **sent,
                    "before": shaped(before), **more}

        def log(outcome, **more):
            """An entry that cannot be written goes to stderr: the request
            has gone by now, and what the log would have held matters more
            than ending here."""
            nonlocal entries, unlogged
            entries += 1
            entry = made(outcome, **more)
            try:
                append_log(self.config.log, entry)
            except Exception as e:
                unlogged = e
                tell(f"warning: cannot write the log {self.config.log}: {e}. The entry "
                     f"it should hold:\n{log_line(entry)}")

        # The first entry stands where no other follows: the process was
        # killed, or the disk filled up. It also proves that there is room
        # for one, which opening the log does not.
        if self.config.log is not None:
            try:
                with _locked(self.config.log) if first else contextlib.nullcontext():
                    if first:
                        self._look_back(request, seen)
                    append_log(self.config.log, made("unknown", task="sending"))
            except OSError as e:
                raise _no_log(self.config.log, e, self.went) from e

        answer = None  # what the server said, once it has
        try:
            # api.request() is used directly: the client's post()/patch()
            # swallow the error body and return None, which would hide the
            # server's validation message.
            this["outcome"] = "unknown"
            try:
                resp = self.api.request(url, json=payload, files=files or {},
                                        method=method, params={"format": "json"})
            except Exception as e:
                if _not_taken(e):
                    this["outcome"] = "refused"
                log(this["outcome"], error=_body(e, whole=True))
                if this["outcome"] == "refused":
                    raise ApiError(f"{method} {url}: {_body(e)}") from e
                raise SentError(f"{method} {url}: {_in_doubt(e)}") from e
            status = _redirected(resp)
            if status:
                where = _shown(resp.url.split("?")[0])
                this["outcome"] = "refused"
                log("refused", error=f"redirected (HTTP {status}) to {where}; not applied")
                raise ApiError(
                    f"{method} {url}: the server redirected the request to {where}, which "
                    "turns a write into a read, so nothing was applied. Set "
                    "INVENTREE_API_HOST to the address the server answers at")
            try:
                answer = resp.json()
            except ValueError as e:
                if resp.content:
                    log("unknown", error=str(e))
                    raise SentError(f"{method} {url}: {_in_doubt(e, unreadable=True)}") from e
                answer = {}  # a successful action may answer with no body
            this["response"] = answer
            this["pks"] = pks = [
                r.get("pk") for r in (answer if isinstance(answer, list) else [answer])
                if isinstance(r, dict) and r.get("pk") is not None]

            def waiting():
                log("queued", response=answer, task="waiting")

            outcome, reason = self._settle(answer, done, waiting)
            if outcome != "done":
                extra["task"] = outcome
            dropped = _not_echoed(url, payload, answer) if method == "PATCH" else []
            if dropped:
                extra["not_echoed"] = dropped
            other = _stored_as(method, url, payload, answer)
            if other:
                extra["stored_as"] = other

            after = [self._reread(u) for u in urls]
            if not pks:
                pks = [r["pk"] for r in before
                       if isinstance(r, dict) and r.get("pk") is not None]
            new = []
            if created:
                try:
                    new = [r for r in created() if r.get("pk") not in existing]
                except Exception as e:  # the write succeeded; log what we have
                    extra["created_lookup_failed"] = str(e)
            if new:
                extra["created"] = new
            this.update(pks=pks, created=new, outcome=(
                "failed" if outcome == "failed" else "not-stored" if dropped
                else "queued" if outcome == "queued" else "applied"))
            log(this["outcome"], after=shaped(after), response=answer, result_pks=pks)
        except KeyboardInterrupt:
            # Stopped with the request out. An entry made before a wait
            # says so already.
            this["outcome"] = "unknown"
            if not entries:
                log("unknown", error="interrupted",
                    **({} if answer is None else {"response": answer}))
            tell(f"interrupted: {method} {url} was sent and may have been applied. Check "
                 f"the record before sending it again; what is known is in {self.config.log}")
            raise
        for field, value in other.items():
            tell(f"warning: the server stored {field} as {value!r}, not {payload[field]!r}")
        summary = f" pk {', '.join(str(p) for p in pks)}" if pks else ""
        if new:
            summary += f"; new pk {', '.join(str(r['pk']) for r in new)}"
        if outcome == "failed":
            raise SentError(f"{method} {url}: the server accepted the request, but its "
                            f"background task failed{reason}. Check the record before "
                            "trying again, as the server may retry the task")
        if dropped:
            raise SentError(f"{method} {url}: the server accepted the request, but its "
                            f"answer has no {', '.join(dropped)}, so that was probably not "
                            "stored. Check the record before going on")
        if outcome == "queued":
            look = f"data-output/{answer['pk']}/" if _is_output(answer) else \
                where_to_look(url, record_url)
            print(f"queued{':' if summary else ''}{summary}; no result yet: do not send it "
                  f"again; check {look}")
        else:
            print(f"applied{':' if summary else ''}{summary}")
        if unlogged is not None:
            raise SentError(f"{method} {url}: {'queued' if outcome == 'queued' else 'applied'}"
                            f", but not logged: cannot write {self.config.log} ({unlogged}). "
                            "The entry is printed above; do not send the request again")
        return answer

    @property
    def went(self) -> bool:
        """Whether a request of this command was applied, or may have been.
        After that main() ends no failure as if nothing had been sent."""
        return any(r["outcome"] not in ("dry-run", "refused") for r in self.requests)

    @property
    def _not_sent(self) -> str:
        """How a refusal ends that comes before a request goes."""
        return "this request was not sent" if self.went else "nothing was sent"

    @contextlib.contextmanager
    def _plan(self):
        """While the plan is printed. A reader that has gone ends the
        command quietly in main(); a full disk is said to be one."""
        try:
            yield
        except BrokenPipeError:
            raise
        except OSError as e:
            raise ApiError(f"cannot write the output: {e.strerror or e}; {self._not_sent}") from e

    def _ask_policy(self, method: str, url: str, payload: dict, context: dict | None):
        # A policy that was found installed was not chosen by whoever runs
        # the command, so they are told whose rule, or whose fault, it is.
        package = getattr(self.policy, "package", None)
        event = self.event
        try:
            self.policy.check(event, client=self, args=self.args, method=method,
                              url=url, payload=payload, lifted=lifted(self.args),
                              **(context or {}))
        except Exception as e:
            if isinstance(e, CliError) and not isinstance(e, ApiError):
                if package:
                    e.args = (f"{e} (a rule of the installed package {package})",)
                raise
            # A read that the policy made has failed, or the policy itself.
            what = str(e) if isinstance(e, ApiError) else f"{type(e).__name__}: {e}"
            if not isinstance(e, ApiError):
                tell(traceback.format_exc().rstrip("\n"))
            raise ApiError(f"the site policy{f' of {package}' if package else ''} failed on "
                           f"{event} ({what}); {self._not_sent}") from e

    def _look_back(self, request: tuple, seen: Seen | None = None) -> Seen:
        """Hold the command to what the log says was written lately. A dry
        run is told what --apply would meet. A log that cannot be read
        stops nothing: whether it can be written is checked elsewhere.

        With what was `seen` the first time it looks again, if there is
        more in the log by now. The same command found there was started at
        the same moment, and is not sent a second time whatever came of it.
        Nor does --resend send it, given for one that was in doubt before."""
        now, found, size = None, recent.Recent(), None
        if self.config.log is not None:
            now = dt.datetime.fromisoformat(_now())
            size = _size(self.config.log)
            if seen and seen.size in (None, size):
                return seen
            try:
                found = recent.read(self.config.log, now, _user(), self.config.origin,
                                    self.argv, request)
            except OSError as e:
                size = None
                tell(f"warning: cannot read the log {self.config.log}: {e.strerror or e}. "
                     "What was written in the last 24 hours is not counted")
        last = found.last or {}
        in_doubt, taken = recent.name_of(found.last), recent.name_of(found.taken)
        held = recent.held_back(found, now, str(last.get("look_at") or where_to_look(
            str(last.get("url")))))
        again = held
        if getattr(self.args, "resend", False) and not (
                held and seen and seen.last != in_doubt):
            again = recent.nothing_held_back(found, now) if size is not None else None
        if seen and not again and seen.taken != taken:
            again = recent.overtaken(found, now)
        most = MAX_WRITES if self.config.max_writes is None else self.config.max_writes
        for reason in (again, recent.at_the_ceiling(found, most, self.argv)):
            if reason and self.apply:
                raise CliError(f"{reason}. Nothing was sent")
            if reason:
                print(f"note: {printable(reason)}")
        before = None if held or seen else recent.sent_before(found, now)
        if before:
            print(f"note: {printable(before)}")
        return Seen(size, in_doubt, taken)

    def _settle(self, resp, done: Callable[[], bool] | None,
                waiting: Callable[[], None]) -> tuple[str, str]:
        """The outcome of work the server may still be doing: "done",
        "queued" (not finished in time, or not known) or "failed", with the
        server's reason where it gives one.

        `waiting` is called before any wait. The request has been accepted
        by then, so it is logged first in case the process is stopped."""
        job, progress = None, None
        if done is None and _is_task(resp):
            job, progress = resp, f"background-task/{resp['task_id']}/"
        elif done is None and _is_output(resp):
            job, progress = resp, f"data-output/{resp['pk']}/"
        if job is None and done is None:
            return "done", ""

        def job_done():
            nonlocal job
            if not _finished(job):
                job = self.get(progress)
            return _finished(job)

        if done or not _finished(job):
            waiting()
            tell("waiting for the server to finish")
        try:
            if not self._wait_for(done or job_done):
                return "queued", ""
        except Exception as e:
            tell(f"warning: cannot tell whether the server has finished: {e}")
            return "queued", ""
        if job is None:
            return "done", ""
        if _is_task(job):
            return ("done" if job.get("success") else "failed"), ""
        if job.get("errors") and not job.get("complete"):
            return "failed", f" ({job['errors']})"
        return "done", ""

    def _wait_for(self, done: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + self.wait_seconds
        while not done():
            if time.monotonic() >= deadline:
                return False
            time.sleep(self.poll_seconds)
        return True

    def _reread(self, url: str):
        try:
            return self.api.get(url)
        except requests.exceptions.HTTPError as e:
            if _status(e) == 404:
                return {"deleted": True}
            # not str(e): the library's detail holds the request headers
            return {"refetch_failed": _body(e)}
        except Exception as e:
            return {"refetch_failed": str(e)}

    @property
    def event(self) -> str:
        """The command being run, as "<noun>.<verb>"."""
        if self.args is None:
            raise TypeError("this Client was built without args, the parsed command line, "
                            "which names a write for the policy and the log")
        return f"{self.args.noun}.{self.args.verb}"


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _user() -> str:
    """Who is writing, for the log. An account without a name, such as a
    uid with no passwd entry in a container, is logged by its number."""
    try:
        return getpass.getuser()
    except Exception:  # KeyError before Python 3.13, OSError from it
        return str(os.getuid()) if hasattr(os, "getuid") else "unknown"


def _open_log(path: Path):
    """The log, open to append to. It holds whole records, so it and its
    directory are made for their owner alone, and not narrowed afterwards.
    UTF-8 whatever the locale, which may be unable to encode a name."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The command line may hold a byte that is no text in any encoding. It
    # is written as the \\udc.. escape that JSON reads back as it was.
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a",
                     encoding="utf-8", errors="backslashreplace")


def _no_log(path: Path, e: OSError, went: bool) -> ApiError:
    # the fault may lie in a directory above the log
    above = f" ({e.filename})" if e.filename and str(e.filename) != str(path) else ""
    return ApiError(f"cannot write the log {path}: {e.strerror or e}{above}; "
                    f"{'this request was not' if went else 'nothing was'} sent. "
                    "Unless the set-up of this command names the log, INVENTREE_CLI_LOG can name "
                    "another file, one that is kept")


def check_log(path: Path | None, went: bool = False):
    """Called before a write is sent, for one that cannot be logged is not
    made. A path of None is a client that keeps no log, as
    testing.FakeClient does. `went` says that the command has sent a
    request already."""
    if path is None:
        return
    # A device or a pipe would take the entries and keep none. It is not
    # opened to find out: opening a pipe waits for its reader.
    try:
        lost = not stat.S_ISREG(path.stat().st_mode) and not path.is_dir()
    except OSError:
        lost = False  # not there yet, or found out below
    try:
        if lost:
            raise OSError("it is not a regular file, so nothing would be kept")
        _open_log(path).close()
    except OSError as e:
        raise _no_log(path, e, went) from e
    _narrow(path)


def _narrow(path: Path):
    """Close a log to those who have no business in it. One its group may
    write is shared on purpose, and a colleague shut out of it could write
    nothing at all; any other that is open to them was left so by a loose
    umask or by an earlier version."""
    mode = stat.S_IMODE(path.stat().st_mode)
    shared = mode & stat.S_IWGRP
    wanted = mode & ~0o007 if shared else 0o600
    try:
        if mode & 0o077 and mode != wanted:
            os.chmod(path, wanted)
    except OSError as e:
        what = (f"close the log {path} to accounts outside its group" if shared
                else f"make the log {path} private to its owner")
        tell(f"warning: cannot {what}: {e.strerror or e}")


def log_line(entry: dict) -> str:
    """An entry as one line of JSON. Text is left readable, without \\u
    escapes, but for the three characters above ASCII at which
    str.splitlines() ends a line."""
    line = json.dumps(entry, ensure_ascii=False, default=str)
    return (line.replace("\x85", "\\u0085").replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


def _size(path: Path) -> int:
    with contextlib.suppress(OSError):
        return path.stat().st_size
    return 0


@contextlib.contextmanager
def _locked(path: Path):
    """While this lasts, no other command looks into the log and then writes
    to it. Two that are started at the same moment would otherwise both
    find nothing there. It is a help and no condition: a system or a file
    system that has no such lock does without, and so does a command that
    waits in vain, as one does whose own script has locked the log."""
    with _open_log(path) as f:
        end = time.monotonic() + LOCK_SECONDS
        while fcntl:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    tell(f"warning: another program keeps the log {path} locked, so a command "
                         "started at the same moment as this one goes unnoticed")
                    break
                time.sleep(LOCK_POLL)
            except OSError:
                break
        yield


def _cut_short(path: Path) -> bool:
    """Whether the last entry of a log ends in the middle of a line, as one
    does that was written to a full disk."""
    with contextlib.suppress(OSError), open(path, "rb") as f:
        f.seek(-1, os.SEEK_END)
        return f.read(1) != b"\n"
    return False


def append_log(path: Path, entry: dict):
    """One JSON line before a write is sent and one with what became of it,
    refused ones included. `before` and `after` hold the full record either
    side of the change, so a wrong write can be reversed from the log by
    hand. An entry never shares the line of one that was cut short, where
    neither could be read."""
    line = log_line(entry) + "\n"
    if _cut_short(path):
        line = "\n" + line
    with _open_log(path) as f:
        f.write(line)
