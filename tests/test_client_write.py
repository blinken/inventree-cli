"""The single write path (api.Client.write): a dry run sends nothing, only
POST and PATCH are possible, and an applied write is logged with the
record before and after. Then the client's own reads: a list a page at a
time, and OPTIONS. Then the log itself, connecting, what an answer to a
write means, text the server would change, lists read whole for a check,
and downloads."""

import argparse
import pathlib
from unittest import mock

import pytest
import requests

from inventree_cli import ApiError, CliError, SentError, api
from inventree_cli.api import Client
from inventree_cli.config import Config
from inventree_cli.policy import Policy

PACKAGE = pathlib.Path(api.__file__).parent

# how the refusal of a write that cannot be logged ends
OTHER_LOG = ("Unless the set-up of this command names the log, INVENTREE_CLI_LOG can name another "
             "file, one that is kept")


def client(apply, policy=None):
    c = Client.__new__(Client)  # no connection to the server
    c.config = Config(server="https://inventree.example", token="t", log=None)
    c.policy = policy or Policy()
    c.apply = apply
    c.argv = ["so", "shipment-ship", "SO-0012"]
    c.args = argparse.Namespace(noun="so", verb="shipment-ship")
    c.api = mock.Mock()
    c.api_version = 570
    return c


def test_dry_run_sends_nothing_and_reads_nothing(capsys):
    c = client(False)
    result = c.write("POST", "order/so/shipment/91/ship/", {"shipment_date": "2003-09-09"},
                     target="SO SO-0012 shipment 1: send", record_url="order/so/shipment/91/")
    assert result is None
    assert c.api.mock_calls == []
    out = capsys.readouterr().out
    assert "target:  SO SO-0012 shipment 1: send" in out
    assert "request: POST order/so/shipment/91/ship/" in out
    assert '"shipment_date": "2003-09-09"' in out
    assert out.rstrip().endswith("dry run; re-run with --apply to send")


@pytest.mark.parametrize("apply, end", [
    (False, "dry run; re-run with --apply to send\n"), (True, "applied: pk 71\n")])
def test_a_step_with_no_way_back_says_so_under_its_target(monkeypatch, capsys, apply, end):
    monkeypatch.setattr(api, "append_log", lambda path, entry: None)
    c = client(apply)
    c.api.request.return_value.json.return_value = {"pk": 71}
    c.write("POST", "order/po/71/complete/", {}, target="PO PO-0012 -> Complete",
            final="a Complete order is not opened again, here or in the web UI")
    assert capsys.readouterr() == (
        "target:  PO PO-0012 -> Complete\n"
        "warning: a Complete order is not opened again, here or in the web UI\n"
        "request: POST order/po/71/complete/\n"
        "payload: {}\n" + end, "")


@pytest.mark.parametrize("method", ["DELETE", "PUT", "GET", "delete", "HEAD"])
def test_only_post_and_patch_are_possible(method):
    for apply in (False, True):
        c = client(apply)
        with pytest.raises(ApiError) as e:
            c.write(method, "order/so/shipment/91/", {}, target="x")
        assert str(e.value) == f"method {method.upper()} is not permitted by this tool"
        assert c.api.mock_calls == []


def test_applied_write_is_sent_once_and_logged(monkeypatch, capsys):
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.get.side_effect = [{"pk": 91, "checked_by": None}, {"pk": 91, "checked_by": 7}]
    c.api.request.return_value.json.return_value = {"pk": 91, "checked_by": 7}
    result = c.write("PATCH", "order/so/shipment/91/", {"checked_by": 7},
                     target="SO SO-0012 shipment 1: checked", record_url="order/so/shipment/91/")
    assert result == {"pk": 91, "checked_by": 7}
    c.api.request.assert_called_once_with(
        "order/so/shipment/91/", json={"checked_by": 7}, files={}, method="PATCH",
        params={"format": "json"})
    assert len(logged) == 1
    entry = logged[0]
    assert entry["method"] == "PATCH"
    assert entry["url"] == "order/so/shipment/91/"
    assert entry["payload"] == {"checked_by": 7}
    assert entry["before"] == {"pk": 91, "checked_by": None}
    assert entry["after"] == {"pk": 91, "checked_by": 7}
    assert entry["argv"] == ["so", "shipment-ship", "SO-0012"]
    assert entry["event"] == "so.shipment-ship"
    assert (entry["outcome"], entry["server"], entry["api"]) == (
        "applied", "https://inventree.example", 570)
    assert "applied: pk 91" in capsys.readouterr().out


def test_a_server_refusal_is_logged_and_raised(monkeypatch):
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.get.return_value = {"pk": 91}
    c.api.request.side_effect = requests.exceptions.HTTPError(
        {"status_code": 400, "body": "boom"})
    with pytest.raises(ApiError) as e:
        c.write("POST", "order/so/shipment/91/ship/", {"shipment_date": "2003-09-09"},
                target="x", record_url="order/so/shipment/91/")
    assert str(e.value) == "POST order/so/shipment/91/ship/: HTTP 400: boom"
    assert (type(e.value), e.value.exit_code, c.went) == (ApiError, 2, False)
    assert [(entry["error"], entry["outcome"]) for entry in logged] == [
        ("HTTP 400: boom", "refused")]
    assert c.api.request.call_count == 1


class Recorder(Policy):
    def __init__(self, refuse=None):
        self.seen = []
        self.refuse = refuse

    def check(self, event, **given):
        self.seen.append((event, given))
        if self.refuse:
            raise CliError(self.refuse)


def test_the_policy_sees_every_write_with_what_the_verb_resolved():
    policy = Recorder()
    c = client(False, policy)
    shipment = {"pk": 91}
    c.write("POST", "order/so/shipment/91/ship/", {"shipment_date": "2003-09-09"},
            target="x", context={"shipment": shipment})
    assert policy.seen == [("so.shipment-ship", {
        "client": c, "args": c.args, "method": "POST",
        "url": "order/so/shipment/91/ship/", "lifted": [],
        "payload": {"shipment_date": "2003-09-09"}, "shipment": shipment})]


@pytest.mark.parametrize("apply", [False, True])
def test_a_write_the_policy_refuses_prints_and_sends_nothing(apply, capsys):
    c = client(apply, Recorder(refuse="not on a Friday"))
    with pytest.raises(CliError) as e:
        c.write("POST", "order/so/shipment/91/ship/", {}, target="x",
                record_url="order/so/shipment/91/")
    assert str(e.value) == "not on a Friday"
    assert c.api.mock_calls == []
    assert capsys.readouterr().out == ""


def test_no_module_deletes():
    """No verb can delete: the only mention of DELETE is the refusal."""
    for path in PACKAGE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for needle in ('"DELETE"', "'DELETE'", ".delete(", 'method="DELETE"'):
            assert needle not in text, f"{path.name} contains {needle}"


class FakeLibrary:
    """Stands in for inventree.api.InvenTreeAPI."""

    made = []
    answer = None
    history = []
    url = "https://inventree.example/api/"
    error = None

    def __init__(self, host, token=None, connect=True):
        self.args = (host, token, connect)
        self.connected = False
        self.calls = []
        FakeLibrary.made.append(self)

    def request(self, url, **kw):
        self.calls.append((url, self.connected))
        if FakeLibrary.error:
            raise FakeLibrary.error
        return mock.Mock(**{"json.return_value": FakeLibrary.answer,
                            "history": FakeLibrary.history, "url": FakeLibrary.url})


def test_connecting_asks_once_with_the_token(monkeypatch, capsys):
    monkeypatch.setattr(api, "InvenTreeAPI", FakeLibrary)
    FakeLibrary.answer = {"server": "InvenTree", "apiVersion": 570}
    lib = api.connect(Config(server="https://inventree.example", token="t", log=None))
    assert lib.args == ("https://inventree.example", "t", False)
    # connected before the request, so the library does not run its
    # anonymous connection test first
    assert lib.calls == [("", True)]
    assert (lib.api_version, lib.server_details["server"]) == (570, "InvenTree")
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("version", [511, 600])
def test_another_api_version_is_warned_about_and_not_refused(monkeypatch, capsys, version):
    monkeypatch.setattr(api, "InvenTreeAPI", FakeLibrary)
    FakeLibrary.answer = {"server": "InvenTree", "apiVersion": version}
    lib = api.connect(Config(server="https://inventree.example", token="t", log=None))
    assert lib.api_version == version
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == (f"warning: the server is API {version}; this tool is written for "
                       "API 570. Check the result of any write\n")


def test_connecting_to_something_else_is_refused(monkeypatch):
    monkeypatch.setattr(api, "InvenTreeAPI", FakeLibrary)
    FakeLibrary.answer = {"server": "Wiki"}
    with pytest.raises(ApiError) as e:
        api.connect(Config(server="https://inventree.example", token="t", log=None))
    assert str(e.value) == "cannot connect to https://inventree.example: not an InvenTree server"


def applied(monkeypatch, response):
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.request.return_value.json.return_value = response
    return c, logged


def test_an_action_without_a_pk_reports_the_records_it_changed(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {"items": [607]})
    c.api.get.side_effect = [{"pk": 607, "quantity": 5}, {"pk": 607, "quantity": 3}]
    c.write("POST", "stock/transfer/", {}, target="x", record_url="stock/607/")
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 607"
    assert logged[0]["result_pks"] == [607]


def test_several_records_are_each_logged_before_and_after(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    c.api.get.side_effect = [{"pk": 601, "n": 0}, {"pk": 602, "n": 0},
                             {"pk": 601, "n": 1}, {"pk": 602, "n": 1}]
    c.write("POST", "stock/transfer/", {}, target="x", record_url=["stock/601/", "stock/602/"])
    assert logged[0]["before"] == [{"pk": 601, "n": 0}, {"pk": 602, "n": 0}]
    assert logged[0]["after"] == [{"pk": 601, "n": 1}, {"pk": 602, "n": 1}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 601, 602"


def test_records_the_server_creates_are_found_and_logged(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    c.api.get.return_value = {"pk": 605}
    answers = [[{"pk": 605}], [{"pk": 605}, {"pk": 609}]]
    c.write("POST", "stock/transfer/", {}, target="x", record_url="stock/605/",
            created=lambda: answers.pop(0))
    assert logged[0]["created"] == [{"pk": 609}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 605; new pk 609"


def test_a_success_with_no_body_is_not_logged_as_a_failure(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    c.api.request.return_value.json.side_effect = ValueError("no body")
    c.api.request.return_value.content = b""
    assert c.write("POST", "order/po/71/hold/", {}, target="x") == {}
    assert "error" not in logged[0]
    assert logged[0]["outcome"] == "applied"
    assert capsys.readouterr().out.splitlines()[-1] == "applied"


NOT_JSON = ("'Response content-type is not JSON - "
            "'https://inventree.example/api/order/po/' - 'text/html'")


@pytest.mark.parametrize("cut_short, reason", [
    (False, NOT_JSON),
    (True, "Expecting ',' delimiter: line 1 column 10 (char 9)"),
])
def test_a_success_that_cannot_be_read_may_have_been_applied(monkeypatch, cut_short, reason):
    """The library refuses any other content type as an error of its own."""
    c, logged = applied(monkeypatch, {})
    if cut_short:
        c.api.request.return_value.json.side_effect = ValueError(reason)
        c.api.request.return_value.content = b'{"pk": 71'
    else:
        c.api.request.side_effect = requests.exceptions.InvalidJSONError(reason)
    with pytest.raises(SentError) as e:
        c.write("POST", "order/po/", {}, target="x")
    assert str(e.value) == (
        f"POST order/po/: the server's answer cannot be read ({reason}). It may have applied "
        "the request: check the record before sending it again")
    assert (e.value.exit_code, c.went) == (3, True)
    assert [(entry["error"], entry["outcome"]) for entry in logged] == [(reason, "unknown")]


def test_a_deleted_record_is_logged_as_deleted_with_what_it_held(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {})
    gone = requests.exceptions.HTTPError({"status_code": 404, "body": "not found"})
    c.api.get.side_effect = [{"pk": 605, "quantity": 1}, gone]
    c.write("POST", "stock/remove/", {}, target="x", record_url="stock/605/",
            snapshot={"history": [{"pk": 105}]})
    assert logged[0]["after"] == {"deleted": True}
    assert logged[0]["snapshot"] == {"history": [{"pk": 105}]}


@pytest.mark.parametrize("url", ["order/po/71/cancel/", "stock/merge/",
                                 "build/73/delete-outputs/", "barcode/unlink/",
                                 "stock/601/disassemble/"])
def test_destructive_endpoints_are_refused(url):
    for apply in (False, True):
        c = client(apply)
        with pytest.raises(ApiError) as e:
            c.write("POST", url, {}, target="x")
        assert str(e.value) == f"POST {url} is not permitted by this tool"
        assert c.api.mock_calls == []


@pytest.mark.parametrize("url, key", [
    ("stock/remove/", "notes"), ("stock/601/install/", "note"),
    ("build/73/consume/", "notes"), ("order/po/71/receive/", "note"),
])
def test_a_history_note_too_long_is_refused_before_the_policy(url, key):
    policy = Recorder()
    c = client(True, policy)
    with pytest.raises(CliError) as e:
        c.write("POST", url, {key: "x" * 513}, target="x")
    assert str(e.value) == (
        "notes are longer than 512 characters, the most the server records in history")
    assert policy.seen == [] and c.api.mock_calls == []


@pytest.mark.parametrize("url", ["order/po-line/", "stock/test/"])
def test_other_notes_are_not_history_notes(url):
    assert client(False).write("POST", url, {"notes": "x" * 513}, target="x") is None


def test_a_field_the_answer_does_not_hold_is_not_reported_as_stored(monkeypatch, capsys):
    """The server ignores a field it does not know and still answers 200."""
    c, logged = applied(monkeypatch, {"pk": 605, "batch": "B7"})
    with pytest.raises(ApiError) as e:
        c.write("PATCH", "stock/605/", {"batch": "B7", "notes": "x"}, target="x")
    assert str(e.value) == (
        "PATCH stock/605/: the server accepted the request, but its answer has no notes, "
        "so that was probably not stored. Check the record before going on")
    assert (type(e.value), e.value.exit_code) == (SentError, 3)
    assert (logged[0]["not_echoed"], logged[0]["outcome"]) == (["notes"], "not-stored")
    assert "applied" not in capsys.readouterr().out


@pytest.mark.parametrize("url, payload, answer", [
    ("stock/605/", {"checked_by": None}, {"pk": 605, "checked_by": None}),
    ("part/405/bom-validate/", {"valid": True}, {"bom_validated": True}),
])
def test_fields_the_guard_accepts(monkeypatch, url, payload, answer):
    c, logged = applied(monkeypatch, answer)
    c.write("PATCH", url, payload, target="x")
    assert "not_echoed" not in logged[0]


def task(complete, success, task_id="555"):
    return {"task_id": task_id, "exists": bool(task_id), "pending": not complete,
            "complete": complete, "success": success, "http_status": 200}


def deferred(monkeypatch, first, *later):
    c, logged = applied(monkeypatch, first)
    c.poll_seconds = 0
    c.api.get.side_effect = list(later)
    return c, logged


def test_a_background_task_is_waited_for_before_the_record_is_read(monkeypatch, capsys):
    c, logged = deferred(monkeypatch, task(False, False), {"pk": 73, "completed": 0},
                         task(False, False), task(True, True), {"pk": 73, "completed": 2})
    c.write("POST", "build/73/complete/", {}, target="x", record_url="build/73/")
    assert [call.args[0] for call in c.api.get.call_args_list] == [
        "build/73/", "background-task/555/", "background-task/555/", "build/73/"]
    # logged once before the wait, and again with the outcome
    assert [entry.get("task") for entry in logged] == ["waiting", None]
    assert [entry["outcome"] for entry in logged] == ["queued", "applied"]
    assert logged[1]["after"] == {"pk": 73, "completed": 2}
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 73"


def test_a_task_still_running_is_said_to_be_queued(monkeypatch, capsys):
    c, logged = deferred(monkeypatch, task(False, False), task(False, False))
    c.wait_seconds = 0
    c.write("POST", "build/73/consume/", {}, target="x")
    assert (logged[-1]["task"], logged[-1]["outcome"]) == ("queued", "queued")
    assert capsys.readouterr().out.splitlines()[-1] == (
        "queued; no result yet: do not send it again; check build/73/")


@pytest.mark.parametrize("url, record_url, where", [
    ("build/73/complete/", "build/73/", "build/73/"),
    ("build/73/auto-allocate/", "build/line/?build=73&limit=1000", "build/line/?build=73"),
    ("stock/transfer/", ["stock/601/", "stock/602/", "stock/601/"], "stock/601/, stock/602/"),
    ("stock/transfer/", [f"stock/{n}/" for n in range(601, 606)],
     "stock/601/, stock/602/, stock/603/ and 2 more"),
    # no record named: a create, in its list; an action, on its record
    ("order/po/", None, "order/po/"),
    ("part/405/bom-copy/", None, "part/405/"),
    ("part/stocktake/generate/", None, "part/stocktake/"),
])
def test_what_to_look_at_is_named_by_its_path(url, record_url, where):
    assert api.where_to_look(url, record_url) == where


def test_a_render_still_waited_for_is_looked_up_under_its_own_number(monkeypatch, capsys):
    c, logged = deferred(monkeypatch, rendering(False), rendering(False))
    c.wait_seconds = 0
    c.write("POST", "report/print/", {}, target="x")
    assert capsys.readouterr().out.splitlines()[-1] == (
        "queued: pk 141; no result yet: do not send it again; check data-output/141/")


@pytest.mark.parametrize("answers", [
    [task(False, False), task(True, False)],
    # the server could not queue it at all, and still answered 200
    [task(True, False, task_id="")],
])
def test_a_failed_task_is_an_error_and_is_logged(monkeypatch, capsys, answers):
    c, logged = deferred(monkeypatch, *answers)
    with pytest.raises(ApiError) as e:
        c.write("POST", "build/73/scrap-outputs/", {}, target="x")
    assert str(e.value) == (
        "POST build/73/scrap-outputs/: the server accepted the request, but its "
        "background task failed. Check the record before trying again, as the server "
        "may retry the task")
    assert (type(e.value), e.value.exit_code) == (SentError, 3)
    assert (logged[-1]["task"], logged[-1]["outcome"]) == ("failed", "failed")
    assert "applied" not in capsys.readouterr().out


def test_work_done_at_once_is_not_polled(monkeypatch, capsys):
    """A server without a background worker."""
    c, logged = deferred(monkeypatch, task(True, True, task_id=""))
    c.write("POST", "build/73/auto-allocate/", {}, target="x")
    assert c.api.get.call_args_list == []
    assert capsys.readouterr().out.splitlines()[-1] == "applied"


def test_a_task_that_cannot_be_followed_is_still_logged(monkeypatch, capsys):
    c, logged = deferred(monkeypatch, task(False, False),
                         requests.exceptions.ConnectionError("gone"))
    c.write("POST", "build/73/consume/", {}, target="x")
    assert (logged[-1]["task"], logged[-1]["outcome"]) == ("queued", "queued")
    assert capsys.readouterr().err == (
        "waiting for the server to finish\n"
        "warning: cannot tell whether the server has finished: GET background-task/555/: "
        "gone\n")


def test_a_write_is_logged_before_anything_is_waited_for(monkeypatch):
    """So that stopping the process during the wait loses no record."""
    c, logged = deferred(monkeypatch, task(False, False), KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        c.write("POST", "build/73/consume/", {}, target="x")
    assert [(entry["task"], entry["outcome"], entry["response"]["task_id"])
            for entry in logged] == [("waiting", "queued", "555")]


def rendering(complete, output=None, errors=None):
    return {"pk": 141, "complete": complete, "output": output, "errors": errors}


def test_a_report_is_waited_for_like_any_other_work(monkeypatch, capsys):
    c, logged = deferred(monkeypatch, rendering(False),
                         rendering(True, "/media/a.pdf"))
    c.write("POST", "report/print/", {}, target="x")
    assert [call.args[0] for call in c.api.get.call_args_list] == ["data-output/141/"]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 141"


def test_a_render_that_fails_says_why(monkeypatch):
    c, logged = deferred(monkeypatch, rendering(False),
                         rendering(False, errors={"error": "no template"}))
    with pytest.raises(ApiError) as e:
        c.write("POST", "report/print/", {}, target="x")
    assert str(e.value) == (
        "POST report/print/: the server accepted the request, but its background task "
        "failed ({'error': 'no template'}). Check the record before trying again, as "
        "the server may retry the task")
    assert logged[-1]["task"] == "failed"


def test_completing_outputs_waits_for_the_server(monkeypatch, capsys):
    from inventree_cli import validate
    from inventree_cli.testing import FakeClient, run

    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    monkeypatch.setattr(validate, "check_build_complete_outputs", lambda *args: None)
    output = {"pk": 641, "serial": "Q361", "is_building": True}
    c = FakeClient(**{
        "build/73/": {"pk": 73, "reference": "BO-0013", "status": 20, "part": 401},
        "stock/": [output], "stock/location/203/": {"pk": 203, "pathstring": "Shelf"},
        "background-task/555/": task(True, True)})
    c.apply, c.api = True, mock.Mock()
    c.api.request.return_value.json.return_value = task(False, False)
    run(c, "build", "complete-outputs", "pk:73", "--outputs", "Q361",
        "--location", "pk:203")
    assert [entry.get("task") for entry in logged] == ["waiting", None]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 73"


@pytest.mark.parametrize("read", ["get", "get_or_none"])
def test_a_lost_connection_is_an_error_not_a_traceback(read):
    c = client(False)
    c.api.get.side_effect = requests.exceptions.ConnectionError("gone")
    with pytest.raises(ApiError) as e:
        getattr(c, read)("part/401/")
    assert str(e.value) == "GET part/401/: gone"


ROWS = [{"pk": n} for n in range(1, 251)]


def listing(total):
    """A client whose server holds the first `total` of ROWS and pages them
    as InvenTree does."""
    def get(url, params):
        start = params["offset"]
        return {"count": total, "next": None, "previous": None,
                "results": ROWS[:total][start:start + params["limit"]]}

    c = client(False)
    c.api.get.side_effect = get
    return c


def test_a_list_is_read_a_page_at_a_time_and_joined(capsys):
    c = listing(250)
    assert c.list("part/", limit=500, IPN="WIDGET-01") == ROWS
    assert c.api.get.call_args_list == [
        mock.call("part/", params={"limit": 100, "offset": offset, "IPN": "WIDGET-01"})
        for offset in (0, 100, 200)]
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("total, limit, asked, warning", [
    (250, 20, [(20, 0)], "warning: 250 results, showing 20 (raise --limit)\n"),
    (250, 100, [(100, 0)], "warning: 250 results, showing 100 (raise --limit)\n"),
    # the second page runs past the limit
    (250, 150, [(100, 0), (100, 100)], "warning: 250 results, showing 150 (raise --limit)\n"),
    (180, 150, [(100, 0), (100, 100)], "warning: 180 results, showing 150 (raise --limit)\n"),
    (150, 150, [(100, 0), (100, 100)], ""),
    (20, 20, [(20, 0)], ""),
])
def test_a_list_stops_at_the_limit_and_says_what_is_left_out(capsys, total, limit, asked,
                                                             warning):
    c = listing(total)
    c.args.limit = limit  # as a list verb passes --limit
    assert c.list("stock/", limit=limit) == ROWS[:limit]
    assert c.api.get.call_args_list == [
        mock.call("stock/", params={"limit": size, "offset": offset})
        for size, offset in asked]
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", warning)


def as_json(total, limit=200, given=False):
    """A client of a command run with --json."""
    c = listing(total)
    c.args.json, c.args.limit, c.args.limit_given = True, limit, given
    return c


def test_json_without_a_limit_holds_the_whole_list(capsys):
    c = as_json(250)
    assert c.list("part/", limit=200) == ROWS
    assert [call.kwargs["params"]["offset"] for call in c.api.get.call_args_list] == [0, 100, 200]
    assert capsys.readouterr() == ("", "")


def test_nor_is_a_list_with_a_default_of_its_own_cut(capsys):
    c = as_json(250)
    assert c.list("part/category/", limit=220) == ROWS
    assert capsys.readouterr() == ("", "")


def test_json_that_would_hold_part_of_a_list_is_refused_after_a_page(monkeypatch, capsys):
    monkeypatch.setattr(api, "LIST_ALL", 240)
    c = as_json(250)
    with pytest.raises(CliError) as e:
        c.list("part/", limit=200)
    assert str(e.value) == (
        "GET part/: the server holds 250 records, and --json without --limit reads at most "
        "240, since part of a list would read as all of it. Give --limit 250 to read all of "
        "them, or a filter")
    assert type(e.value) is CliError
    assert c.api.get.call_count == 1
    assert capsys.readouterr() == ("", "")


def test_json_with_a_limit_is_cut_there_as_a_table_is(monkeypatch, capsys):
    monkeypatch.setattr(api, "LIST_ALL", 100)
    assert as_json(250, limit=200, given=True).list("part/", limit=200) == ROWS[:200]
    assert as_json(250, limit=250, given=True).list("part/", limit=250) == ROWS
    assert capsys.readouterr() == (
        "", "warning: 250 results, showing 200 (raise --limit)\n")


def test_a_list_fixed_in_code_below_the_default_is_cut_with_json_too(capsys):
    assert as_json(250).list("part/", limit=20) == ROWS[:20]
    assert capsys.readouterr() == ("", "warning: 250 results, showing 20\n")


def test_json_does_not_hold_a_list_that_shrank_while_it_was_read():
    c = as_json(150)
    c.api.get.side_effect = [{"count": 150, "results": ROWS[:100]},
                             {"count": 150, "results": []}]
    with pytest.raises(ApiError) as e:
        c.list("stock/", limit=200)
    assert str(e.value) == "GET stock/: the server sent 100 of 150 records"


@pytest.mark.parametrize("args, default, shown, warning", [
    # a table: at --limit, else at the default of the verb
    ({"json": False, "limit": 200, "limit_given": False}, None, 200,
     "warning: 250 results, showing 200 (raise --limit)\n"),
    ({"json": False, "limit": 200, "limit_given": False}, 240, 240,
     "warning: 250 results, showing 240 (raise --limit)\n"),
    ({"json": False, "limit": 7, "limit_given": True}, 240, 7,
     "warning: 250 results, showing 7 (raise --limit)\n"),
    ({"json": False, "limit": 250, "limit_given": True}, 240, 250, ""),
    # --json: whole, or as many as were asked for
    ({"json": True, "limit": 200, "limit_given": False}, 240, 250, ""),
    ({"json": True, "limit": 7, "limit_given": True}, 240, 7,
     "warning: 250 results, showing 7 (raise --limit)\n"),
])
def test_rows_a_verb_picked_out_are_cut_as_a_list_is(capsys, args, default, shown, warning):
    c = client(False)
    vars(c.args).update(args)
    assert c.cut(ROWS, default) == ROWS[:shown]
    assert capsys.readouterr() == ("", warning)


def test_a_list_of_nothing_is_asked_for_once(capsys):
    c = listing(0)
    assert c.list("stock/", limit=50, serial="Q361") == []
    c.api.get.assert_called_once_with(
        "stock/", params={"limit": 50, "offset": 0, "serial": "Q361"})
    assert capsys.readouterr().err == ""


def test_an_endpoint_that_does_not_page_is_read_once(capsys):
    """A few endpoints answer with a bare list whatever limit is asked."""
    c = client(False)
    c.api.get.return_value = [{"slug": "label-printer"}, {"slug": "scale"}]
    assert c.list("machine/types/", limit=200) == [{"slug": "label-printer"},
                                                   {"slug": "scale"}]
    c.api.get.assert_called_once_with("machine/types/", params={"limit": 100, "offset": 0})
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("error, text", [
    (requests.exceptions.ConnectionError("gone"), "gone"),
    (requests.exceptions.HTTPError({"status_code": 500, "body": "Server Error"}),
     "HTTP 500: Server Error"),
])
def test_a_list_lost_part_way_is_an_error_and_not_a_short_list(error, text):
    c = client(False)
    c.api.get.side_effect = [{"count": 250, "results": ROWS[:100]}, error]
    with pytest.raises(ApiError) as e:
        c.list("part/", limit=500)
    assert str(e.value) == f"GET part/: {text}"
    assert c.api.get.call_count == 2


def test_options_asks_the_endpoint_what_it_takes():
    c = client(False)
    answer = {"name": "Purchase Order List",
              "actions": {"POST": {"reference": {"default": "PO-0013"}}}}
    c.api.request.return_value.json.return_value = answer
    assert c.options("order/po/") == answer
    c.api.request.assert_called_once_with("order/po/", method="OPTIONS")
    assert c.api.get.call_args_list == []


@pytest.mark.parametrize("error, text", [
    (requests.exceptions.ConnectionError("gone"), "gone"),
    (requests.exceptions.HTTPError({"status_code": 403, "body": "denied",
                                    "headers": {"AUTHORIZATION": "Token t"}}),
     "HTTP 403: denied"),
])
def test_options_refused_or_lost_is_an_error_without_the_token(error, text):
    c = client(False)
    c.api.request.side_effect = error
    with pytest.raises(ApiError) as e:
        c.options("order/po/")
    assert str(e.value) == f"OPTIONS order/po/: {text}"


def test_an_options_answer_that_is_not_json_is_an_error():
    c = client(False)
    c.api.request.return_value.json.side_effect = ValueError("no body")
    with pytest.raises(ApiError) as e:
        c.options("order/po/")
    assert str(e.value) == "OPTIONS order/po/: non-JSON response"


# -- the write log ---------------------------------------------------------

def unwritable(tmp_path, how):
    """A log path that cannot be written, and the reason the system gives."""
    if how == "under a file":
        (tmp_path / "state").write_text("")
        return tmp_path / "state" / "writes.jsonl", f"File exists ({tmp_path / 'state'})"
    return tmp_path, "Is a directory"


@pytest.mark.parametrize("how", ["under a file", "a folder"])
def test_a_write_that_cannot_be_logged_is_not_sent(tmp_path, capsys, how):
    c = client(True)
    c.config.log, reason = unwritable(tmp_path, how)
    with pytest.raises(ApiError) as e:
        c.write("POST", "stock/add/", {"items": [{"pk": 607, "quantity": 1}]}, target="x",
                record_url="stock/607/")
    assert str(e.value) == (
        f"cannot write the log {c.config.log}: {reason}; nothing was sent. " + OTHER_LOG)
    assert e.value.exit_code == 2
    assert c.api.mock_calls == []
    assert "applied" not in capsys.readouterr().out


@pytest.mark.parametrize("how", ["a device", "a pipe"])
def test_a_log_that_would_not_be_kept_is_refused(tmp_path, how):
    """A pipe would also hold the tool up until something read from it."""
    import os
    c = client(True)
    c.config.log = pathlib.Path("/dev/null") if how == "a device" else tmp_path / "pipe"
    if how == "a pipe":
        os.mkfifo(c.config.log)
    with pytest.raises(ApiError) as e:
        c.write("POST", "stock/add/", {}, target="x")
    assert str(e.value) == (
        f"cannot write the log {c.config.log}: it is not a regular file, so nothing would be "
        "kept; nothing was sent. " + OTHER_LOG)
    assert (e.value.exit_code, c.api.mock_calls) == (2, [])


@pytest.mark.parametrize("method, url", [("POST", "stock/add/"), ("PATCH", "stock/607/"),
                                         ("POST", "label/print/")])
def test_a_write_is_in_the_log_before_it_is_sent(tmp_path, method, url):
    """A process that is killed leaves it, and what the record held."""
    import json
    c = client(True)
    c.config.log = tmp_path / "writes.jsonl"
    c.api.get.return_value = {"pk": 607, "quantity": 5}
    held = []

    def request(*given, **more):
        held.append([json.loads(line) for line in c.config.log.read_text().splitlines()])
        return mock.Mock(**{"json.return_value": {"pk": 607, "quantity": 6}})
    c.api.request.side_effect = request
    c.write(method, url, {"quantity": 6}, target="x", record_url="stock/607/",
            snapshot={"notes": []})
    ((entry,),) = held
    assert {k: entry[k] for k in ("task", "outcome", "url", "payload", "before", "snapshot")} == {
        "task": "sending", "outcome": "unknown", "url": url, "payload": {"quantity": 6},
        "before": {"pk": 607, "quantity": 5}, "snapshot": {"notes": []}}


def test_a_write_the_log_has_no_room_for_is_not_sent(tmp_path, monkeypatch):
    """A file on a full disk can still be opened."""
    def full(path, entry):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(api, "append_log", full)
    c = client(True)
    c.config.log = tmp_path / "writes.jsonl"
    with pytest.raises(ApiError) as e:
        c.write("PATCH", "stock/607/", {"batch": "B7"}, target="x")
    assert str(e.value) == (
        f"cannot write the log {c.config.log}: No space left on device; nothing was sent. "
        + OTHER_LOG)
    assert (type(e.value), c.went, c.api.mock_calls) == (ApiError, False, [])


@pytest.mark.parametrize("held, text", [
    ("", '{"n": 2}\n'), ('{"n": 1}\n', '{"n": 1}\n{"n": 2}\n'),
    ('{"n": 1}\n{"tim', '{"n": 1}\n{"tim\n{"n": 2}\n'),
])
def test_an_entry_does_not_share_the_line_of_one_cut_short(tmp_path, held, text):
    log = tmp_path / "writes.jsonl"
    log.write_text(held)
    api.append_log(log, {"n": 2})
    assert log.read_text() == text


def test_a_log_lost_between_two_requests_does_not_say_that_nothing_was_sent(tmp_path):
    c = client(True)
    c.config.log = tmp_path / "writes.jsonl"
    c.api.request.return_value.json.return_value = {"pk": 8}
    c.write("POST", "company/part/manufacturer/", {}, target="x")
    c.config.log = tmp_path
    with pytest.raises(ApiError) as e:
        c.write("POST", "company/part/", {}, target="x")
    assert str(e.value) == (
        f"cannot write the log {tmp_path}: Is a directory; this request was not sent. "
        + OTHER_LOG)
    assert (c.api.request.call_count, c.went) == (1, True)


def test_a_dry_run_does_not_touch_the_log(tmp_path):
    c = client(False)
    c.config.log = tmp_path / "state" / "writes.jsonl"
    c.write("POST", "stock/add/", {}, target="x")
    assert list(tmp_path.iterdir()) == []


def test_a_log_that_fails_after_sending_still_says_what_was_applied(monkeypatch, capsys,
                                                                    tmp_path):
    """The server has the change by then, so the entry goes to stderr."""
    monkeypatch.chdir(tmp_path)
    def fills_up(path, entry):
        if entry.get("task") != "sending":
            raise OSError(28, "No space left on device")
    monkeypatch.setattr(api, "append_log", fills_up)
    monkeypatch.setattr(api, "_user", lambda: "alice")
    monkeypatch.setattr(api, "_now", lambda: "2003-09-09T10:00:00+00:00")
    monkeypatch.setattr(api.secrets, "token_hex", lambda size: "5d41402abc4b")
    c = client(True)
    c.config.log = pathlib.Path("writes.jsonl")
    monkeypatch.setattr(api, "check_log", lambda path, went=False: None)
    c.api.get.side_effect = [{"pk": 607, "quantity": 5}, {"pk": 607, "quantity": 6}]
    c.api.request.return_value.json.return_value = {}
    with pytest.raises(ApiError) as e:
        c.write("POST", "stock/add/", {"notes": "Ω"}, target="x", record_url="stock/607/")
    assert str(e.value) == (
        "POST stock/add/: applied, but not logged: cannot write writes.jsonl ([Errno 28] No "
        "space left on device). The entry is printed above; do not send the request again")
    assert (type(e.value), e.value.exit_code) == (SentError, 3)
    out = capsys.readouterr()
    assert out.out.splitlines()[-1] == "applied: pk 607"
    assert out.err == (
        "warning: cannot write the log writes.jsonl: [Errno 28] No space left on device. "
        "The entry it should hold:\n"
        '{"time": "2003-09-09T10:00:00+00:00", "user": "alice", '
        '"server": "https://inventree.example", "api": 570, "run": "5d41402abc4b", "step": 1, '
        '"argv": ["so", "shipment-ship", "SO-0012"], "event": "so.shipment-ship", '
        '"method": "POST", "url": "stock/add/", "look_at": "stock/607/", '
        '"outcome": "applied", "result_pks": [607], '
        '"payload": {"notes": "Ω"}, "files": [], '
        '"before": {"pk": 607, "quantity": 5}, "after": {"pk": 607, "quantity": 6}, '
        '"response": {}}\n')


def test_a_log_that_fails_does_not_hide_the_servers_refusal(monkeypatch, capsys):
    def full(path, entry):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(api, "append_log", full)
    c = client(True)
    c.api.request.side_effect = requests.exceptions.HTTPError(
        {"status_code": 400, "body": '{"quantity": ["Must be above zero"]}'})
    with pytest.raises(ApiError) as e:
        c.write("POST", "stock/add/", {}, target="x")
    assert str(e.value) == 'POST stock/add/: HTTP 400: {"quantity": ["Must be above zero"]}'
    assert capsys.readouterr().err.startswith("warning: cannot write the log None: ")


@pytest.mark.parametrize("error", [KeyError("getpwuid(): uid not found: 1234"),
                                   OSError("No username set in the environment")])
def test_an_account_without_a_name_is_logged_by_its_number(monkeypatch, error):
    """A container often runs under a uid that has no passwd entry."""
    import getpass
    import os

    def nameless():
        raise error
    monkeypatch.setattr(getpass, "getuser", nameless)
    c, logged = applied(monkeypatch, {"pk": 91})
    c.write("POST", "order/po/71/hold/", {}, target="x")
    assert [entry["user"] for entry in logged] == [str(os.getuid())]


def test_the_log_and_its_folder_are_private_from_the_start(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(os, "chmod", lambda path, mode: None)
    held = os.umask(0)
    try:
        log = tmp_path / "state" / "inventree-cli" / "writes.jsonl"
        api.append_log(log, {"url": "stock/add/"})
    finally:
        os.umask(held)
    assert [oct(p.stat().st_mode & 0o777) for p in (log, log.parent)] == ["0o600", "0o700"]


@pytest.mark.parametrize("found, left", [
    # what a loose umask leaves behind
    (0o644, "0o600"), (0o640, "0o600"), (0o604, "0o600"),
    # writable by its group: shared on purpose
    (0o660, "0o660"), (0o664, "0o660"), (0o666, "0o660"), (0o620, "0o620"),
])
def test_a_wider_log_is_narrowed_before_a_write(tmp_path, found, left):
    log = tmp_path / "writes.jsonl"
    log.write_text("")
    log.chmod(found)
    api.check_log(log)
    assert oct(log.stat().st_mode & 0o777) == left
    assert log.read_text() == ""


@pytest.mark.parametrize("found, warning", [
    (0o640, "cannot make the log {log} private to its owner"),
    (0o664, "cannot close the log {log} to accounts outside its group"),
    (0o660, None),
])
def test_a_log_whose_mode_cannot_be_set_is_warned_about(tmp_path, monkeypatch, capsys, found,
                                                        warning):
    import os

    def not_the_owner(path, mode):
        raise PermissionError(1, "Operation not permitted")
    log = tmp_path / "writes.jsonl"
    log.write_text("")
    log.chmod(found)
    monkeypatch.setattr(os, "chmod", not_the_owner)
    api.check_log(log)
    assert capsys.readouterr().err == (
        f"warning: {warning.format(log=log)}: Operation not permitted\n" if warning else "")


def test_an_entry_is_one_line_however_it_is_split(tmp_path):
    """str.splitlines() also breaks at the Unicode line separators."""
    import json
    log = tmp_path / "writes.jsonl"
    payload = {"notes": "first\u2028second\x85third\u2029fourth, 10kΩ"}
    api.append_log(log, {"payload": payload})
    text = log.read_bytes().decode("utf-8")
    assert text == ('{"payload": {"notes": "first\\u2028second\\u0085third\\u2029fourth, '
                    '10kΩ"}}\n')
    assert [json.loads(line) for line in text.splitlines()] == [{"payload": payload}]


def test_the_log_is_utf8_whatever_the_locale(tmp_path):
    """A log opened in the locale's encoding cannot take every name."""
    import json
    import subprocess
    import sys
    log = tmp_path / "writes.jsonl"
    done = subprocess.run(
        [sys.executable, "-c",
         "import sys, pathlib; from inventree_cli.api import append_log; "
         "append_log(pathlib.Path(sys.argv[1]), {'description': '10k\\u03a9'})", str(log)],
        env={"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"},
        capture_output=True, text=True, check=False, cwd=PACKAGE.parent)
    assert (done.returncode, done.stderr) == (0, "")
    assert json.loads(log.read_bytes().decode("utf-8")) == {"description": "10kΩ"}


def test_the_log_takes_a_command_line_that_is_no_text(tmp_path):
    """A file name in another encoding, given to -o."""
    import json
    log = tmp_path / "writes.jsonl"
    api.append_log(log, {"argv": ["-o", "caf\udce9.pdf", "Ω"]})
    assert log.read_bytes() == '{"argv": ["-o", "caf\\udce9.pdf", "Ω"]}\n'.encode()
    assert json.loads(log.read_bytes()) == {"argv": ["-o", "caf\udce9.pdf", "Ω"]}


# -- connecting ------------------------------------------------------------

@pytest.fixture
def library(monkeypatch):
    monkeypatch.setattr(api, "InvenTreeAPI", FakeLibrary)
    monkeypatch.setattr(FakeLibrary, "answer", {"server": "InvenTree", "apiVersion": 570})
    return FakeLibrary


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_host_that_redirects_is_refused(library, monkeypatch, status):
    """A redirected POST arrives as a GET, and reads would hide it."""
    monkeypatch.setattr(library, "history", [mock.Mock(status_code=status)])
    monkeypatch.setattr(library, "url", "https://inventree.example/api/")
    with pytest.raises(ApiError) as e:
        api.connect(Config(server="http://inventree.example", token="t", log=None))
    assert str(e.value) == ("INVENTREE_API_HOST redirects to https://inventree.example/; "
                            "set it to that address")


SECRET = "http://alice:hunter2@inventree.example"


@pytest.mark.parametrize("server, error, message", [
    (SECRET, None, "cannot connect to http://inventree.example: not an InvenTree server"),
    (SECRET, requests.exceptions.InvalidURL(f"Failed to parse: {SECRET}/api/"),
     "cannot connect to http://inventree.example: Failed to parse: http://inventree.example/api/"),
    ("alice:hunter2@inventree.example", requests.exceptions.InvalidSchema(
        "Host 'alice:hunter2@inventree.example' supplied without valid scheme"),
     "cannot connect to inventree.example: Host 'inventree.example' supplied without valid "
     "scheme"),
])
def test_a_password_in_the_address_is_not_shown(library, monkeypatch, server, error, message):
    monkeypatch.setattr(library, "error", error)
    monkeypatch.setattr(library, "answer", {"server": "Wiki"})
    with pytest.raises(ApiError) as e:
        api.connect(Config(server=server, token="inv-abc", log=None))
    assert str(e.value) == message


def test_nor_where_the_server_redirects(library, monkeypatch):
    monkeypatch.setattr(library, "history", [mock.Mock(status_code=301)])
    monkeypatch.setattr(library, "url", f"{SECRET}/inventree/api/")
    with pytest.raises(ApiError) as e:
        api.connect(Config(server=SECRET, token="t", log=None))
    assert str(e.value) == ("INVENTREE_API_HOST redirects to http://inventree.example/inventree/; "
                            "set it to that address")


@pytest.mark.parametrize("given, timeout", [(None, (10.0, 100.0)), (30.0, (10.0, 30.0)),
                                            (2.5, (2.5, 2.5))])
def test_every_request_waits_as_long_as_configured(library, given, timeout):
    lib = api.connect(Config(server="https://inventree.example", token="t", log=None,
                             timeout=given))
    assert lib.timeout == timeout


def test_a_token_the_transport_quotes_is_not_printed(library, monkeypatch):
    """requests names the header it will not send, token and all."""
    token = "inv-secret\r"
    monkeypatch.setattr(library, "error", requests.exceptions.InvalidHeader(
        "Invalid leading whitespace, reserved character(s), or return character(s) in "
        f"header value: {'Token ' + token!r}"))
    with pytest.raises(ApiError) as e:
        api.connect(Config(server="https://inventree.example", token=token, log=None))
    assert str(e.value) == (
        "cannot connect to https://inventree.example: Invalid leading whitespace, reserved "
        "character(s), or return character(s) in header value: 'Token ***'")
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_a_host_without_a_scheme_is_an_error_not_a_traceback():
    """The library refuses it when it is built, before any request."""
    with pytest.raises(ApiError) as e:
        api.connect(Config(server="inventree.example", token="inv-abc", log=None))
    assert str(e.value) == ("cannot connect to inventree.example: Host 'inventree.example' "
                            "supplied without valid scheme")


# -- what the answer to a write means ---------------------------------------

@pytest.mark.parametrize("status", [301, 302, 303])
def test_a_redirected_write_is_not_reported_as_applied(monkeypatch, capsys, status):
    c, logged = applied(monkeypatch, [{"pk": 7, "code": "OLD"}])
    c.api.request.return_value.history = [mock.Mock(status_code=status)]
    c.api.request.return_value.url = "https://inventree.example/api/project-code/?format=json"
    with pytest.raises(ApiError) as e:
        c.write("POST", "project-code/", {"code": "NEW"}, target="x")
    assert str(e.value) == (
        "POST project-code/: the server redirected the request to "
        "https://inventree.example/api/project-code/, which turns a write into a read, so "
        "nothing was applied. Set INVENTREE_API_HOST to the address the server answers at")
    assert (type(e.value), e.value.exit_code, c.went) == (ApiError, 2, False)
    assert [(entry["error"], entry["outcome"], "response" in entry) for entry in logged] == [
        (f"redirected (HTTP {status}) to https://inventree.example/api/project-code/; "
         "not applied", "refused", False)]
    assert "applied" not in capsys.readouterr().out


def test_a_password_in_the_address_is_not_logged(monkeypatch):
    c, logged = applied(monkeypatch, {})
    c.api.request.return_value.history = [mock.Mock(status_code=302)]
    c.api.request.return_value.url = f"{SECRET}/api/order/po/?format=json"
    with pytest.raises(ApiError) as e:
        c.write("POST", "order/po/", {}, target="x")
    assert str(e.value) == (
        "POST order/po/: the server redirected the request to "
        "http://inventree.example/api/order/po/, which turns a write into a read, so nothing "
        "was applied. Set INVENTREE_API_HOST to the address the server answers at")
    c.api.request.side_effect = requests.exceptions.InvalidJSONError(
        f"'Response content-type is not JSON - '{SECRET}/api/order/po/' - 'text/html'")
    with pytest.raises(SentError):
        c.write("POST", "order/po/", {}, target="x")
    assert [entry["error"] for entry in logged] == [
        "redirected (HTTP 302) to http://inventree.example/api/order/po/; not applied",
        "'Response content-type is not JSON - 'http://inventree.example/api/order/po/' - "
        "'text/html'"]


def test_the_library_prints_no_line_of_its_own_for_a_failed_request(tmp_path):
    """With no handler set up, Python prints a library's errors on stderr."""
    import subprocess
    import sys
    done = subprocess.run(
        [sys.executable, "-c", "import logging, inventree_cli.api; "
         f"logging.getLogger('inventree').critical('POST @ {SECRET}/api/')"],
        capture_output=True, text=True, check=False, cwd=PACKAGE.parent)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_a_redirect_that_keeps_the_request_whole_is_applied(monkeypatch, capsys):
    c, logged = applied(monkeypatch, {"pk": 8})
    c.api.request.return_value.history = [mock.Mock(status_code=308)]
    c.write("POST", "project-code/", {"code": "NEW"}, target="x")
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 8"
    assert "error" not in logged[0]


@pytest.mark.parametrize("error, reason", [
    (requests.exceptions.ReadTimeout("Read timed out. (read timeout=100.0)"),
     "Read timed out. (read timeout=100.0)"),
    (requests.exceptions.ConnectionError("Connection aborted."), "Connection aborted."),
    (requests.exceptions.ChunkedEncodingError("Connection broken"), "Connection broken"),
    (requests.exceptions.HTTPError({"status_code": 504, "body": "Gateway Time-out"}),
     "HTTP 504: Gateway Time-out"),
    (requests.exceptions.HTTPError({"status_code": 502, "body": "Bad Gateway"}),
     "HTTP 502: Bad Gateway"),
    # nothing is known of how far it got
    (RuntimeError("boom"), "boom"),
])
def test_a_write_with_no_answer_may_have_been_applied(monkeypatch, error, reason):
    """The server carries on after the client stops waiting."""
    c, logged = applied(monkeypatch, {})
    c.api.get.return_value = {"pk": 607, "quantity": 5}
    c.api.request.side_effect = error
    with pytest.raises(ApiError) as e:
        c.write("POST", "stock/add/", {}, target="x", record_url="stock/607/")
    assert str(e.value) == (
        f"POST stock/add/: no answer from the server ({reason}). It may still have applied "
        "the request: check the record before sending it again")
    assert (type(e.value), e.value.exit_code, c.went) == (SentError, 3, True)
    assert [(entry["error"], entry["outcome"], entry["before"]) for entry in logged] == [
        (reason, "unknown", {"pk": 607, "quantity": 5})]
    assert c.api.get.call_count == 1


@pytest.mark.parametrize("status", [500, 503, 520])
def test_a_server_that_failed_may_have_applied_part_of_a_write(monkeypatch, status):
    """Its views save first and build the answer afterwards, and an error
    there is answered with a 500 (1.7.7 source, 2026-12-26)."""
    c, logged = applied(monkeypatch, {})
    c.api.request.side_effect = requests.exceptions.HTTPError(
        {"status_code": status, "body": "Server Error"})
    with pytest.raises(SentError) as e:
        c.write("POST", "order/po/", {}, target="x")
    assert str(e.value) == (
        f"POST order/po/: the server failed while it worked on the request (HTTP {status}: "
        "Server Error). It may have applied all or part of it: check the record before "
        "sending it again")
    assert [(entry["error"], entry["outcome"]) for entry in logged] == [
        (f"HTTP {status}: Server Error", "unknown")]


def refused_connection():
    """What the transport raises where nothing listens at the address."""
    from urllib3.exceptions import MaxRetryError, NewConnectionError
    return requests.exceptions.ConnectionError(MaxRetryError(
        None, "/api/stock/add/", NewConnectionError(None, "Connection refused")))


@pytest.mark.parametrize("error, reason", [
    (requests.exceptions.ConnectTimeout("timed out connecting"), "timed out connecting"),
    (requests.exceptions.HTTPError({"status_code": 400, "body": "no"}), "HTTP 400: no"),
    (requests.exceptions.HTTPError({"status_code": 429, "body": "slow"}), "HTTP 429: slow"),
    (refused_connection(), str(refused_connection())),
    # the transport's own error for a payload that it cannot write as JSON
    (requests.exceptions.InvalidJSONError("Out of range float values are not JSON compliant"),
     "Out of range float values are not JSON compliant"),
])
def test_a_write_that_was_not_taken_is_a_plain_failure(monkeypatch, error, reason):
    c, logged = applied(monkeypatch, {})
    c.api.request.side_effect = error
    with pytest.raises(ApiError) as e:
        c.write("POST", "stock/add/", {}, target="x")
    assert str(e.value) == f"POST stock/add/: {reason}"
    assert (type(e.value), e.value.exit_code, c.went) == (ApiError, 2, False)
    assert [(entry["error"], entry["outcome"]) for entry in logged] == [(reason, "refused")]


def test_a_refusal_after_a_request_that_was_applied_leaves_the_mark(monkeypatch):
    """main() reads the mark: the command cannot simply be run again."""
    c, logged = applied(monkeypatch, {"pk": 8})
    c.write("POST", "company/part/manufacturer/", {}, target="x")
    c.api.request.side_effect = requests.exceptions.HTTPError({"status_code": 400, "body": "no"})
    with pytest.raises(ApiError) as e:
        c.write("POST", "company/part/", {}, target="x")
    assert (type(e.value), c.went) == (ApiError, True)
    assert [entry["outcome"] for entry in logged] == ["applied", "refused"]


def test_a_dry_run_leaves_no_mark():
    c = client(False)
    c.write("POST", "stock/add/", {}, target="x")
    assert c.went is False


class Gone:
    """stdout, once its reader has gone."""

    def write(self, text):
        return len(text)

    def flush(self):
        raise BrokenPipeError(32, "Broken pipe")


def test_a_write_whose_plan_nobody_can_read_is_not_sent(monkeypatch):
    c = client(True)
    monkeypatch.setattr("sys.stdout", Gone())
    with pytest.raises(BrokenPipeError):
        c.write("POST", "stock/add/", {}, target="x", record_url="stock/607/")
    assert (c.api.mock_calls, c.went) == ([], False)


class Full:
    """stdout as a file on a full disk, which says so at the first write or,
    where the text fits the buffer, once it is flushed."""

    def __init__(self, at):
        self.at = at

    def write(self, text):
        if self.at == "write":
            raise OSError(28, "No space left on device")
        return len(text)

    def flush(self):
        raise OSError(28, "No space left on device")


@pytest.mark.parametrize("at", ["write", "flush"])
def test_a_plan_that_cannot_be_written_is_no_fault_of_the_tool(monkeypatch, at):
    c, _ = applied(monkeypatch, {"pk": 8})
    out = Full(at)
    with monkeypatch.context() as m, pytest.raises(ApiError) as e:
        m.setattr("sys.stdout", out)
        c.write("POST", "stock/add/", {}, target="x")
    assert str(e.value) == ("cannot write the output: No space left on device; nothing was sent")
    assert (type(e.value), c.api.mock_calls) == (ApiError, [])
    c.write("POST", "company/part/manufacturer/", {}, target="x")
    with monkeypatch.context() as m, pytest.raises(ApiError) as e:
        m.setattr("sys.stdout", out)
        c.write("POST", "company/part/", {}, target="x")
    assert str(e.value) == (
        "cannot write the output: No space left on device; this request was not sent")


def test_a_program_started_without_a_stdout_can_write(monkeypatch):
    c, logged = applied(monkeypatch, {"pk": 8})
    monkeypatch.setattr("sys.stdout", None)
    assert c.write("POST", "stock/add/", {}, target="x") == {"pk": 8}
    assert [entry["outcome"] for entry in logged] == ["applied"]


def test_a_long_refusal_is_cut_on_screen_and_whole_in_the_log(monkeypatch):
    body = "serial numbers already in use: " + ", ".join(f"SN{n:06d}" for n in range(200))
    c, logged = applied(monkeypatch, {})
    c.api.request.side_effect = requests.exceptions.HTTPError({"status_code": 400,
                                                               "body": body})
    with pytest.raises(ApiError) as e:
        c.write("POST", "stock/", {}, target="x")
    assert len(body) == 2029 and api.ERROR_BODY_CHARS == 600
    assert str(e.value) == f"POST stock/: HTTP 400: {body[:600]}..."
    assert logged[0]["error"] == f"HTTP 400: {body}"


def test_an_interrupt_while_the_request_is_out_is_logged(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    c, logged = applied(monkeypatch, {})
    c.config.log = pathlib.Path("writes.jsonl")
    monkeypatch.setattr(api, "check_log", lambda path, went=False: None)
    c.api.request.side_effect = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        c.write("POST", "stock/add/", {"items": []}, target="x")
    assert [(entry.get("task"), entry.get("error"), entry["outcome"], entry["payload"])
            for entry in logged] == [("sending", None, "unknown", {"items": []}),
                                     (None, "interrupted", "unknown", {"items": []})]
    assert capsys.readouterr().err == (
        "interrupted: POST stock/add/ was sent and may have been applied. Check the record "
        "before sending it again; what is known is in writes.jsonl\n")


def test_an_interrupt_after_the_answer_logs_the_answer(monkeypatch):
    c, logged = applied(monkeypatch, {"pk": 607})
    c.api.get.side_effect = [{"pk": 607, "quantity": 5}, KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        c.write("POST", "stock/add/", {}, target="x", record_url="stock/607/")
    assert [(entry["error"], entry["response"], entry["outcome"]) for entry in logged] == [
        ("interrupted", {"pk": 607}, "unknown")]


# -- what the server stored -------------------------------------------------

@pytest.mark.parametrize("sent, got", [
    (5.0, "5.000000"), ("2.50", "2.500000"), (0.1 + 0.2, 0.3), (1.0000004, 1.0), (7, "7"),
    (" B7 ", "B7"), ("", None), (None, ""), (401, {"pk": 401, "name": "WIDGET-A"}),
    ([57, 58], [58, 57]), ({"line1": "1 Road"}, "1 Road"),
    ("2003-07-02T12:00:00", "2003-07-02 12:00"), ("2003-07-02", "2003-07-02T00:00:00Z"),
    (True, "True"), ("yes", "True"), ("true", True), ("off", "False"), (False, False),
])
def test_a_value_the_server_writes_another_way_is_the_same_value(sent, got):
    assert api.differs(sent, got) is False


@pytest.mark.parametrize("sent, got", [
    (5.0, "4.000000"), (0.000002, 0.0), ("B7", "b7"), ("B7", None), (None, 0), (7, ""),
    ("007", "7"), ("2003-07-02", "2003-07-03T00:00:00Z"), (True, False), ("yes", "False"),
    ("yes", "yes please"), (True, None), (True, 5), (1e30, float("nan")), (1e30, 1e29),
])
def test_a_value_the_server_changed_is_not(sent, got):
    assert api.differs(sent, got) is True


@pytest.mark.parametrize("method, url, answer", [
    ("PATCH", "stock/605/", {"pk": 605, "batch": "B7", "packaging": None, "quantity": 4.0}),
    ("POST", "stock/location/", {"pk": 12, "batch": "B7", "packaging": "", "quantity": 4.0}),
])
def test_a_value_stored_differently_is_a_warning_and_is_logged(monkeypatch, capsys, method, url,
                                                               answer):
    c, logged = applied(monkeypatch, answer)
    c.write(method, url, {"batch": "B7", "packaging": "", "quantity": 5.0},
            target="x")
    out = capsys.readouterr()
    assert out.out.splitlines()[-1] == f"applied: pk {answer['pk']}"
    assert out.err == "warning: the server stored quantity as 4.0, not 5.0\n"
    assert (logged[0]["stored_as"], logged[0]["outcome"]) == ({"quantity": 4.0}, "applied")


@pytest.mark.parametrize("url, payload, answer", [
    # an action, whose answer is no record
    ("stock/607/serialize/", {"quantity": 5}, {"quantity": 1}),
    ("stock/", {"quantity": 5}, [{"pk": 1, "quantity": 1.0}]),
    ("report/print/", {"items": [1], "template": 4}, {"pk": 141, "complete": True,
                                                      "output": "/media/a.pdf", "template": 5}),
    # the server writes the HTML of a note out again
    ("note/", {"content": "a & b"}, {"pk": 126, "content": "a &amp; b"}),
])
def test_an_answer_that_is_not_the_record_sent_is_not_compared(monkeypatch, capsys, url,
                                                               payload, answer):
    c, logged = applied(monkeypatch, answer)
    c.write("POST", url, payload, target="x")
    assert capsys.readouterr().err == ""
    assert "stored_as" not in logged[0]


# -- text the server would change ------------------------------------------

@pytest.mark.parametrize("url, payload, message", [
    ("stock/remove/", {"notes": "dropped in goods-in\nsee photo"},
     "notes holds a line break"),
    ("order/po/71/", {"description": "Q1 restock\tframes"}, "description holds a tab"),
    ("company/", {"name": "Acme", "address": {"line1": "1 Road\r"}},
     "address.line1 holds a carriage return"),
    ("part/405/", {"description": "red \x1b[31m"},
     "description holds the control character '\\x1b'"),
    ("part/405/", {"keywords": "a\u202eb"}, "keywords holds the control character '\\u202e'"),
    ("note/", {"title": "a\nb", "content": "x"}, "title holds a line break"),
])
def test_text_the_server_would_strip_is_refused_before_the_policy(url, payload, message,
                                                                 capsys):
    policy = Recorder()
    c = client(True, policy)
    with pytest.raises(CliError) as e:
        c.write("POST", url, payload, target="x")
    assert str(e.value) == (
        f"{message}. The server removes line breaks, tabs and control characters from text "
        "and still reports success, so this is not sent: put the text on one line")
    assert e.value.exit_code == 1
    assert policy.seen == [] and c.api.mock_calls == []
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("payload, files, message", [
    ({"code": "caf\udce9"}, None, "code is not valid UTF-8 text, so it is not sent"),
    ({"items": [{"pk": 7, "batch": "\udcff"}]}, None,
     "items.batch is not valid UTF-8 text, so it is not sent"),
    ({}, {"attachment": ("caf\udce9.pdf", None)},
     "the file name 'caf\\udce9.pdf' is not valid UTF-8 text, so it is not sent"),
])
def test_text_that_is_not_utf8_is_refused_before_the_plan(capsys, payload, files, message):
    """The transport fails at it, or sends an escape in its place."""
    policy = Recorder()
    c = client(True, policy)
    with pytest.raises(CliError) as e:
        c.write("POST", "barcode/link/", payload, target="x", files=files)
    assert (str(e.value), e.value.exit_code) == (message, 1)
    assert (policy.seen, c.api.mock_calls, capsys.readouterr().out) == ([], [], "")


@pytest.mark.parametrize("url, payload", [
    ("note/", {"content": "<p>first</p>\n<p>second</p>"}),
    ("note/126/", {"content": "a\tb"}),
    ("barcode/link/", {"barcode": "[)>\x1e06\x1dP123\x04"}),
    # the server cleans strings in a mapping, not those in a list
    ("stock/add/", {"items": [{"pk": 607, "batch": "a\nb"}]}),
    ("part/405/", {"description": "résumé 10kΩ — plain text", "active": True, "pk": 4}),
])
def test_text_the_server_keeps_is_sent(url, payload):
    assert client(False).write("POST", url, payload, target="x") is None


# -- lists a check decides on, and probes ----------------------------------

def test_the_limit_flag_is_named_only_where_it_was_used(capsys):
    """A list read with a limit fixed in code is not helped by --limit."""
    c = listing(250)
    c.args.limit = 200
    assert c.list("stock/", limit=20) == ROWS[:20]
    assert capsys.readouterr().err == "warning: 250 results, showing 20\n"


def test_a_list_that_does_not_page_and_runs_past_the_limit_says_so(capsys):
    c = client(False)
    c.api.get.return_value = ROWS[:30]
    assert c.list("machine/types/", limit=20) == ROWS[:20]
    assert capsys.readouterr().err == "warning: 30 results, showing 20\n"


@pytest.mark.parametrize("limit", [0, -1])
def test_a_limit_below_one_is_refused_and_not_read_as_no_records(limit):
    c = listing(250)
    for read in (c.list, c.list_all):
        with pytest.raises(CliError) as e:
            read("part/", limit=limit)
        assert str(e.value) == f"a list cannot be limited to {limit} records; the least is 1"
        assert type(e.value) is CliError
    assert c.api.get.call_args_list == []


def test_every_row_is_read_for_a_check(capsys):
    c = listing(250)
    assert c.list_all("bom/", limit=250, part=405) == ROWS
    assert c.api.get.call_args_list == [
        mock.call("bom/", params={"limit": 100, "offset": offset, "part": 405})
        for offset in (0, 100, 200)]
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")


def test_a_check_is_not_given_part_of_a_list(capsys):
    c = listing(250)
    with pytest.raises(CliError) as e:
        c.list_all("bom/", limit=200, part=405)
    assert str(e.value) == (
        "GET bom/: the server holds 250 records and this command reads at most 200 before "
        "it decides. Refused, because it would decide on part of them")
    assert type(e.value) is CliError
    # the first page says how many there are
    c.api.get.assert_called_once_with("bom/", params={"limit": 100, "offset": 0, "part": 405})
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")


def test_a_check_reads_far_more_than_a_page_by_default():
    assert api.LIST_ALL == 5000
    c = listing(250)
    assert c.list_all("bom/") == ROWS


def test_a_bare_list_past_the_limit_is_refused_for_a_check():
    c = client(False)
    c.api.get.return_value = ROWS[:30]
    assert c.list_all("machine/types/", limit=30) == ROWS[:30]
    with pytest.raises(CliError) as e:
        c.list_all("machine/types/", limit=29)
    assert str(e.value) == (
        "GET machine/types/: the server holds 30 records and this command reads at most 29 "
        "before it decides. Refused, because it would decide on part of them")


def test_a_list_that_shrinks_while_it_is_read_is_an_error_for_a_check():
    c = client(False)
    c.api.get.side_effect = [{"count": 150, "results": ROWS[:100]},
                             {"count": 150, "results": []}]
    with pytest.raises(ApiError) as e:
        c.list_all("stock/", limit=200)
    assert str(e.value) == "GET stock/: the server sent 100 of 150 records"


@pytest.mark.parametrize("answer, found", [
    ({"count": 37, "results": [{"pk": 1}]}, True), ({"count": 0, "results": []}, False),
    ([{"pk": 1}], True), ([], False),
])
def test_a_probe_asks_for_one_row_and_says_nothing(capsys, answer, found):
    c = client(False)
    c.api.get.return_value = answer
    assert c.exists("stock/", part=405) is found
    c.api.get.assert_called_once_with("stock/", params={"limit": 1, "part": 405})
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")


@pytest.mark.parametrize("answer, count", [
    ({"count": 37, "results": [{"pk": 1}]}, 37), ({"count": 0, "results": []}, 0),
    ([{"pk": 1}, {"pk": 2}], 2),
])
def test_a_count_reads_one_row(answer, count):
    c = client(False)
    c.api.get.return_value = answer
    assert c.count("build/item/", build=73) == count
    c.api.get.assert_called_once_with("build/item/", params={"limit": 1, "build": 73})


def test_the_fake_client_refuses_a_long_list_as_the_real_one_does():
    from inventree_cli.testing import FakeClient
    c = FakeClient(**{"bom/": [{"pk": n} for n in range(1, 4)],
                      "stock/": lambda **params: [{"pk": 601}] if params == {"part": 405} else []})
    assert c.list_all("bom/", limit=3, part=405) == [{"pk": 1}, {"pk": 2}, {"pk": 3}]
    with pytest.raises(CliError) as e:
        c.list_all("bom/", limit=2, part=405)
    assert str(e.value) == (
        "GET bom/: the server holds 3 records and this command reads at most 2 before it "
        "decides. Refused, because it would decide on part of them")
    assert c.list_all("bom/") == [{"pk": 1}, {"pk": 2}, {"pk": 3}]
    assert (c.exists("stock/", part=405), c.exists("stock/", part=406)) == (True, False)
    assert c.exists("company/") is False
    assert c.lists == [("bom/", {"part": 405}), ("bom/", {"part": 405}), ("bom/", {}),
                       ("stock/", {"part": 405}), ("stock/", {"part": 406}), ("company/", {})]


@pytest.mark.parametrize("answer, count", [
    ([{"pk": 96}, {"pk": 97}], 2), ([], 0), ({"count": 7200, "results": [{"pk": 96}]}, 7200)])
def test_the_fake_client_counts_what_it_was_given(answer, count):
    """An answer may be a function that names the filters it expects."""
    from inventree_cli.testing import FakeClient
    c = FakeClient(**{"build/item/": lambda build=None, tracked=None: answer})
    assert c.count("build/item/", build=73) == count
    assert c.count("stock/") == 0
    assert c.lists == []


@pytest.mark.parametrize("read", ["list_all", "exists", "count"])
def test_the_new_reads_are_held_to_the_schema(read):
    from inventree_cli.testing import FakeClient
    with pytest.raises(AssertionError) as e:
        getattr(FakeClient(), read)("part/", colour="red")
    assert str(e.value).splitlines()[0] == "GET part/ has no filter ['colour']"
    with pytest.raises(AssertionError) as e:
        getattr(FakeClient(), read)("parts/")
    assert str(e.value).splitlines()[0] == "the server has no GET parts/"


@pytest.mark.parametrize("read, sent", [
    ("get", {"url": "x", "self": "y"}),
    ("list", {"limit": 100, "offset": 0, "url": "x", "self": "y"}),
    ("list_all", {"limit": 100, "offset": 0, "url": "x", "self": "y"}),
    ("exists", {"limit": 1, "url": "x", "self": "y"}),
])
def test_a_filter_may_have_the_name_of_an_argument(read, sent):
    c = client(False)
    c.api.get.return_value = []
    getattr(c, read)("part/", url="x", self="y")
    c.api.get.assert_called_once_with("part/", params=sent)


@pytest.mark.parametrize("read", ["get", "get_or_none"])
def test_an_answer_that_is_not_json_is_not_read_as_no_record(read):
    """The library gives None for a body it cannot parse."""
    c = client(False)
    c.api.get.return_value = None
    with pytest.raises(ApiError) as e:
        getattr(c, read)("part/401/")
    assert str(e.value) == "GET part/401/: the server's answer cannot be read as JSON"


def test_only_a_404_reads_as_no_record():
    c = client(False)
    c.api.get.side_effect = requests.exceptions.HTTPError({"status_code": 404, "body": "x"})
    assert c.get_or_none("part/401/") is None
    c.api.get.side_effect = requests.exceptions.HTTPError({"status_code": 403, "body": "no"})
    with pytest.raises(ApiError) as e:
        c.get_or_none("part/401/")
    assert str(e.value) == "GET part/401/: HTTP 403: no"


# -- downloads -------------------------------------------------------------

def elsewhere(monkeypatch, chunks, status=200):
    response = mock.MagicMock(status_code=status)
    response.__enter__.return_value = response
    response.iter_content.return_value = chunks
    get = mock.Mock(return_value=response)
    monkeypatch.setattr(api.requests, "get", get)
    return get


@pytest.mark.parametrize("url", ["///files.example/signed/c.pdf",
                                 "/\t//files.example/signed/c.pdf"])
def test_a_url_the_library_would_resolve_to_another_host_gets_no_token(url, monkeypatch,
                                                                       tmp_path):
    """The library drops one leading slash and joins the rest to the server's address."""
    get = elsewhere(monkeypatch, [b"%PDF"])
    c = client(True)
    c.download(url, tmp_path / "c.pdf")
    get.assert_called_once_with("https://files.example/signed/c.pdf", stream=True, timeout=60)
    assert c.api.mock_calls == []
    assert (tmp_path / "c.pdf").read_bytes() == b"%PDF"


def test_a_download_cut_short_leaves_no_file(monkeypatch, tmp_path):
    def stream(size):
        yield b"%PDF-1.7 a"
        raise requests.exceptions.ChunkedEncodingError("Connection broken")
    elsewhere(monkeypatch, None).return_value.iter_content.side_effect = stream
    with pytest.raises(ApiError) as e:
        client(True).download("https://files.example/a.pdf?sig=secret", tmp_path / "a.pdf")
    assert str(e.value) == "download https://files.example/a.pdf: ChunkedEncodingError"
    assert list(tmp_path.iterdir()) == []


def test_a_finished_download_replaces_the_file_in_one_step(monkeypatch, tmp_path):
    seen = []

    def stream(size):
        seen.append(sorted(p.name for p in tmp_path.iterdir()))
        yield b"new"
    elsewhere(monkeypatch, None).return_value.iter_content.side_effect = stream
    (tmp_path / "a.pdf").write_bytes(b"old")
    client(True).download("https://files.example/a.pdf", tmp_path / "a.pdf")
    assert seen == [["a.pdf", "a.pdf.part"]]
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == {"a.pdf": b"new"}


def test_a_folder_that_is_missing_is_an_error_on_either_host(monkeypatch, tmp_path):
    elsewhere(monkeypatch, [b"%PDF"])
    out = tmp_path / "missing" / "a.pdf"
    with pytest.raises(ApiError) as e:
        client(True).download("https://files.example/a.pdf?sig=secret", out)
    assert str(e.value) == (
        f"download https://files.example/a.pdf: cannot write {out}: FileNotFoundError")


@pytest.mark.parametrize("url", ["/media/a.pdf", "https://files.example/a.pdf"])
def test_a_download_is_not_put_inside_a_folder_under_another_name(url, monkeypatch, tmp_path):
    get = elsewhere(monkeypatch, [b"%PDF"])
    c = client(True)
    with pytest.raises(ApiError) as e:
        c.download(url, tmp_path)
    assert str(e.value) == f"download {url}: {tmp_path} is a directory; name the file to write"
    assert c.api.mock_calls == [] and get.mock_calls == []


def test_a_download_the_library_cuts_short_leaves_no_new_file(tmp_path):
    def cut(url, destination, overwrite):
        pathlib.Path(destination).write_bytes(b"%PDF-1.7 a")
        raise requests.exceptions.ChunkedEncodingError("Connection broken")
    c = client(True)
    c.api.downloadFile.side_effect = cut
    with pytest.raises(ApiError) as e:
        c.download("/media/a.pdf", tmp_path / "a.pdf")
    assert str(e.value) == "download /media/a.pdf: Connection broken"
    assert list(tmp_path.iterdir()) == []


def test_nor_does_it_harm_a_good_file_that_is_there(tmp_path):
    def cut(url, destination, overwrite):
        pathlib.Path(destination).write_bytes(b"%PDF-1.7 a")
        raise requests.exceptions.ChunkedEncodingError("Connection broken")
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.7 whole")
    c = client(True)
    c.api.downloadFile.side_effect = cut
    with pytest.raises(ApiError) as e:
        c.download("/media/a.pdf", tmp_path / "a.pdf")
    assert str(e.value) == "download /media/a.pdf: Connection broken"
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == {"a.pdf": b"%PDF-1.7 whole"}


def test_a_page_in_place_of_a_file_is_said_to_be_one(tmp_path):
    """The library saves no HTML from outside the report and label folders."""
    c = client(True)
    c.api.downloadFile.return_value = False
    with pytest.raises(ApiError) as e:
        c.download("/media/attachments/part/405/datasheet.pdf", tmp_path / "datasheet.html")
    assert str(e.value) == (
        "download /media/attachments/part/405/datasheet.pdf: the server answered with an "
        "HTML page, which is not saved. It is a login page, or the file is itself HTML. "
        "Download it in the web UI")
    assert c.saved == ()


@pytest.mark.parametrize("server, url, asked", [
    ("https://inventree.example", "/media/attachments/part/405/report.html",
     "https://inventree.example/media/attachments/part/405/report.html"),
    ("https://inventree.example/api/", "/media/a/REPORT.HTM",
     "https://inventree.example/media/a/REPORT.HTM"),
    ("https://acme.example/inventree", "https://acme.example/inventree/media/report.html",
     "https://acme.example/inventree/media/report.html"),
    ("https://acme.example/inventree", "/media/report.html",
     "https://acme.example/inventree/media/report.html"),
])
def test_a_file_named_as_html_is_saved(monkeypatch, tmp_path, server, url, asked):
    """The token goes with it, as the library sends it, and to no address
    that the server might redirect to."""
    get = elsewhere(monkeypatch, [b"<html>", b"</html>"])
    c = client(True)
    c.config.server = server
    out = tmp_path / "saved.html"
    c.download(url, out)
    get.assert_called_once_with(asked, stream=True, timeout=60, allow_redirects=False,
                                headers={"AUTHORIZATION": "Token t"})
    assert (out.read_bytes(), c.saved, c.api.mock_calls) == (
        b"<html></html>", (str(out),), [])


def test_a_file_named_as_html_on_another_host_gets_no_token(monkeypatch, tmp_path):
    get = elsewhere(monkeypatch, [b"<html>"])
    c = client(True)
    c.download("https://files.example/report.html?sig=secret", tmp_path / "report.html")
    get.assert_called_once_with("https://files.example/report.html?sig=secret", stream=True,
                                timeout=60)
    assert c.saved == (str(tmp_path / "report.html"),)


@pytest.mark.parametrize("status, message", [
    (302, "the server answered with an HTML page, which is not saved. It is a login page, or "
          "the file is itself HTML. Download it in the web UI"),
    (307, "the server answered with an HTML page, which is not saved. It is a login page, or "
          "the file is itself HTML. Download it in the web UI"),
    (403, "HTTP 403"),
])
def test_a_page_the_server_sends_elsewhere_for_is_not_saved(monkeypatch, tmp_path, status,
                                                            message):
    elsewhere(monkeypatch, [b"<html>login</html>"], status=status)
    c = client(True)
    with pytest.raises(ApiError) as e:
        c.download("/media/report.html", tmp_path / "report.html")
    assert str(e.value) == f"download /media/report.html: {message}"
    assert (list(tmp_path.iterdir()), c.saved) == ([], ())


def test_a_page_whose_transfer_fails_shows_no_token(monkeypatch, tmp_path):
    get = elsewhere(monkeypatch, [])
    get.side_effect = requests.exceptions.InvalidHeader("header value: 'Token t'")
    with pytest.raises(ApiError) as e:
        client(True).download("/media/report.html", tmp_path / "report.html")
    assert str(e.value) == "download /media/report.html: InvalidHeader"
    assert e.value.__cause__ is None


# -- the module itself -----------------------------------------------------

def test_no_annotation_leans_on_the_method_named_list():
    """Client.list hides the builtin for the rest of the class body, so an
    annotation there that subscripts `list` imports only while annotations
    are left unevaluated."""
    source = (PACKAGE / "api.py").read_text(encoding="utf-8")
    line = "from __future__ import annotations\n"
    assert source.count(line) == 1
    exec(compile(source.replace(line, "\n"), "api.py", "exec"),  # noqa: S102 - our own source
         {"__name__": "inventree_cli.api", "__package__": "inventree_cli"})


def test_a_client_built_without_the_command_line_says_so():
    c = client(False)
    c.args = None
    with pytest.raises(TypeError) as e:
        c.write("POST", "stock/add/", {}, target="x")
    assert str(e.value) == ("this Client was built without args, the parsed command line, "
                            "which names a write for the policy and the log")


@pytest.mark.parametrize("call", [lambda c: c.scan("abc"), lambda c: c.options("order/po/")])
def test_a_fault_in_the_library_is_not_dressed_as_an_api_error(call):
    c = client(False)
    c.api.request.side_effect = TypeError("unsupported operand")
    with pytest.raises(TypeError) as e:
        call(c)
    assert str(e.value) == "unsupported operand"


def test_an_error_keeps_its_cause():
    c = client(False)
    gone = requests.exceptions.ConnectionError("gone")
    c.api.get.side_effect = c.api.request.side_effect = gone
    for call in (lambda: c.get("part/"), lambda: c.get_or_none("part/401/"),
                 lambda: c.scan("abc"), lambda: c.options("order/po/")):
        with pytest.raises(ApiError) as e:
            call()
        assert e.value.__cause__ is gone


# -- what is printed -------------------------------------------------------

def test_a_record_cannot_write_lines_of_its_own_into_the_plan(capsys):
    """The target and the payload are what the operator reads before --apply."""
    c = client(False)
    c.write("POST", "order/po/71/hold/",
            {"items": [{"batch": "B7\x9b2K\u2028applied: pk 9"}]},
            target="PO PO-0012 (Acme Ltd, Pending)\napplied: pk 12\r\x1b[1A\x1b[2K -> On Hold",
            files={"attachment": ("a\nb.pdf", None)})
    assert capsys.readouterr().out == (
        "target:  PO PO-0012 (Acme Ltd, Pending)\\napplied: pk 12\\r\\x1b[1A\\x1b[2K -> On Hold\n"
        "request: POST order/po/71/hold/\n"
        "payload: {\n"
        '  "items": [\n'
        "    {\n"
        '      "batch": "B7\\x9b2K\\u2028applied: pk 9"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "file:    attachment = a\\nb.pdf\n"
        "dry run; re-run with --apply to send\n")


def test_a_warning_shows_control_characters_in_the_servers_words(monkeypatch, capsys):
    c, logged = deferred(monkeypatch, task(False, False), requests.exceptions.HTTPError(
        {"status_code": 500, "body": "down\x1b[2Kapplied"}))
    c.write("POST", "build/73/consume/", {}, target="x")
    assert capsys.readouterr().err == (
        "waiting for the server to finish\n"
        "warning: cannot tell whether the server has finished: GET background-task/555/: "
        "HTTP 500: down\\x1b[2Kapplied\n")
