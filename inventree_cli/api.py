"""Client wrapper: pagination, and the single write choke point."""

from __future__ import annotations

import datetime as dt
import getpass
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import requests
from inventree.api import InvenTreeAPI

from . import ApiError
from .config import Config
from .policy import Policy
from .validate import check_history_note


# Path segments of actions that destroy or withdraw records. write() refuses
# them whatever a verb, or a site's own noun, asks for.
FORBIDDEN = {"cancel", "merge", "delete", "delete-outputs", "disassemble", "unlink"}

# The server API version this tool is written against (InvenTree 1.7.7). The
# server ignores fields and filters it does not know, so a mismatch can show
# as a write that stores less than asked and reports success.
TESTED_API = 570

# Actions that record their note in an item's history.
_RECORDS_HISTORY = re.compile(r"stock/(?!test/)|build/\d+/|order/(po|ro)/\d+/receive/")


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


def _detail(e: Exception) -> dict:
    """The client raises HTTPError with a detail dict as its argument."""
    return e.args[0] if e.args and isinstance(e.args[0], dict) else {}


def _status(e: Exception):
    return _detail(e).get("status_code")


def _body(e: Exception) -> str:
    d = _detail(e)
    if not d:
        return str(e)
    return f"HTTP {d.get('status_code')}: {str(d.get('body', ''))[:600]}"


def _download_elsewhere(url: str, destination: Path):
    """A file the server keeps on another host, behind a signed URL. The
    library would send the API token there, so fetch it without."""
    where = "{0.scheme}://{0.netloc}{0.path}".format(urlsplit(url))  # no signature
    try:
        with requests.get(url, stream=True, timeout=60) as resp:
            if resp.status_code != 200:
                raise ApiError(f"download {where}: HTTP {resp.status_code}")
            with open(destination, "wb") as f:
                for chunk in resp.iter_content(65536):
                    f.write(chunk)
    except requests.exceptions.RequestException as e:
        raise ApiError(f"download {where}: {type(e).__name__}")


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
    falls under the much looser per-user limit."""
    api = InvenTreeAPI(config.server, token=config.token, connect=False)
    api.connected = True  # otherwise the first request runs the library's test
    try:
        details = api.get("")
    except Exception as e:
        raise ApiError(f"cannot connect to {config.server}: {_body(e)}")
    if not isinstance(details, dict) or details.get("server") != "InvenTree":
        raise ApiError(f"cannot connect to {config.server}: not an InvenTree server")
    api.server_details = details
    api.api_version = int(details.get("apiVersion") or 0)
    if api.api_version != TESTED_API:
        print(f"warning: the server is API {api.api_version}; this tool is written for "
              f"API {TESTED_API}. Check the result of any write", file=sys.stderr)
    return api


class Client:
    wait_seconds = 60.0  # the longest wait on the server's background worker
    poll_seconds = 1.0

    def __init__(self, config: Config, policy: Policy | None = None,
                 apply: bool = False, argv: list[str] | None = None, args=None):
        self.config = config
        self.policy = policy or Policy()
        self.apply = apply
        self.argv = argv or sys.argv[1:]
        self.args = args  # parsed command line; names the write for the policy
        self.api = connect(config)
        self.api_version = self.api.api_version

    # -- reads -----------------------------------------------------------

    def get(self, url: str, **params):
        try:
            return self.api.get(url, params=params)
        except requests.exceptions.HTTPError as e:
            raise ApiError(f"GET {url}: {_body(e)}")
        except requests.exceptions.RequestException as e:
            raise ApiError(f"GET {url}: {type(e).__name__}")

    def get_or_none(self, url: str):
        """GET a detail URL; None on 404 rather than an exception."""
        try:
            return self.api.get(url)
        except requests.exceptions.HTTPError as e:
            if _status(e) == 404:
                return None
            raise ApiError(f"GET {url}: {_body(e)}")
        except requests.exceptions.RequestException as e:
            raise ApiError(f"GET {url}: {type(e).__name__}")

    def list(self, url: str, limit: int = 200, **params) -> list[dict]:
        """Paginated list. Warns on stderr when truncated at `limit`."""
        out: list[dict] = []
        page = min(limit, 100)
        offset = 0
        total = None
        while len(out) < limit:
            resp = self.get(url, limit=page, offset=offset, **params)
            if isinstance(resp, list):  # unpaginated endpoint
                out.extend(resp)
                break
            total = resp.get("count", 0)
            results = resp.get("results") or []
            out.extend(results)
            offset += len(results)
            if not results or offset >= total:
                break
        out = out[:limit]  # the last page may run past the limit
        if total is not None and total > len(out):
            print(f"warning: {total} results, showing {len(out)} "
                  f"(raise --limit)", file=sys.stderr)
        return out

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
            raise ApiError(f"POST barcode/: {_body(e)}")
        except Exception as e:
            raise ApiError(f"POST barcode/: {e}")

    def download(self, url: str, destination: Path):
        target = urlsplit(url)
        if target.netloc and target[:2] != urlsplit(self.config.server)[:2]:
            return _download_elsewhere(url, destination)
        try:
            ok = self.api.downloadFile(url, str(destination), overwrite=True)
        except Exception as e:
            raise ApiError(f"download {url}: {_body(e)}")
        if not ok:
            raise ApiError(f"download {url}: failed")

    def options(self, url: str) -> dict:
        try:
            resp = self.api.request(url, method="OPTIONS")
        except Exception as e:
            raise ApiError(f"OPTIONS {url}: {_body(e)}")
        try:
            return resp.json()
        except Exception:
            raise ApiError(f"OPTIONS {url}: non-JSON response")

    # -- writes ----------------------------------------------------------

    def write(self, method: str, url: str, payload: dict, *,
              target: str, files: dict | None = None,
              record_url: str | list[str] | None = None,
              context: dict | None = None,
              created: Callable[[], list[dict]] | None = None,
              snapshot: dict | None = None, check: bool = True,
              done: Callable[[], bool] | None = None):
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
        """
        method = method.upper()
        if method not in ("POST", "PATCH"):
            raise ApiError(f"method {method} is not permitted by this tool")
        if FORBIDDEN & set(url.split("?")[0].split("/")):
            raise ApiError(f"{method} {url} is not permitted by this tool")
        if _RECORDS_HISTORY.match(url):
            check_history_note(payload.get("notes") or payload.get("note"))
        if check:
            self.policy.check(self.event, client=self, args=self.args, method=method,
                              url=url, payload=payload, **(context or {}))

        print(f"target:  {target}")
        print(f"request: {method} {url}")
        print("payload: " + json.dumps(payload, indent=2, ensure_ascii=False))
        if files:
            for k, (name, _) in files.items():
                print(f"file:    {k} = {name}")
        if not self.apply:
            print("dry run; re-run with --apply to send")
            return None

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

        # api.request() is used directly: the client's post()/patch()
        # swallow the error body and return None, which would hide the
        # server's validation message.
        try:
            resp = self.api.request(url, json=payload, files=files or {},
                                    method=method, params={"format": "json"})
        except requests.exceptions.HTTPError as e:
            body = _body(e)
            self._log(method, url, payload, files, before=shaped(before),
                      error=body, **extra)
            raise ApiError(f"{method} {url}: {body}")
        except Exception as e:
            self._log(method, url, payload, files, before=shaped(before),
                      error=str(e), **extra)
            raise ApiError(f"{method} {url}: {e}")
        # A successful action may answer with no body.
        try:
            resp = resp.json()
        except ValueError:
            resp = {}

        def waiting():
            self._log(method, url, payload, files, before=shaped(before), response=resp,
                      task="waiting", **extra)

        outcome, reason = self._settle(resp, done, waiting)
        if outcome != "done":
            extra["task"] = outcome
        dropped = _not_echoed(url, payload, resp) if method == "PATCH" else []
        if dropped:
            extra["not_echoed"] = dropped

        after = [self._reread(u) for u in urls]
        pks = [r.get("pk") for r in (resp if isinstance(resp, list) else [resp])
               if isinstance(r, dict) and r.get("pk") is not None]
        if not pks:
            pks = [r["pk"] for r in before if isinstance(r, dict) and r.get("pk") is not None]
        new = []
        if created:
            try:
                new = [r for r in created() if r.get("pk") not in existing]
            except Exception as e:  # the write succeeded; log what we have
                extra["created_lookup_failed"] = str(e)
        if new:
            extra["created"] = new
        self._log(method, url, payload, files, before=shaped(before),
                  after=shaped(after), response=resp, result_pks=pks, **extra)
        summary = f" pk {', '.join(str(p) for p in pks)}" if pks else ""
        if new:
            summary += f"; new pk {', '.join(str(r['pk']) for r in new)}"
        if dropped:
            raise ApiError(f"{method} {url}: the server accepted the request, but its "
                           f"answer has no {', '.join(dropped)}, so that was probably not "
                           "stored. Check the record before going on")
        if outcome == "failed":
            raise ApiError(f"{method} {url}: the server accepted the request, but its "
                           f"background task failed{reason}. Check the record before "
                           "trying again, as the server may retry the task")
        if outcome == "queued":
            print(f"queued{':' if summary else ''}{summary}; no result yet. Check the "
                  "record before relying on it")
        else:
            print(f"applied{':' if summary else ''}{summary}")
        return resp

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
            print("waiting for the server to finish", file=sys.stderr)
        try:
            if not self._wait_for(done or job_done):
                return "queued", ""
        except Exception as e:
            print(f"warning: cannot tell whether the server has finished: {e}",
                  file=sys.stderr)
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
        return f"{self.args.noun}.{self.args.verb}"

    def _log(self, method, url, payload, files, **extra):
        append_log(self.config.log, {
            "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "user": getpass.getuser(),
            "argv": self.argv,
            "event": self.event,
            "method": method,
            "url": url,
            "payload": payload,
            "files": [name for name, _ in (files or {}).values()],
            **extra,
        })


def append_log(path: Path, entry: dict):
    """One JSON line per applied (or failed) write. `before` and `after`
    hold the full record either side of the change, so a wrong write can
    be reversed from the log by hand."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
