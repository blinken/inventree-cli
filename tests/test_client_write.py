"""The single write path (api.Client.write): a dry run sends nothing, only
POST and PATCH are possible, and an applied write is logged with the
record before and after. Then the client's own reads: a list a page at a
time, and OPTIONS."""

import argparse
import pathlib
from unittest import mock

import pytest
import requests

from inventree_cli import ApiError, CliError, api
from inventree_cli.api import Client
from inventree_cli.config import Config
from inventree_cli.policy import Policy

PACKAGE = pathlib.Path(api.__file__).parent


def client(apply, policy=None):
    c = Client.__new__(Client)  # no connection to the server
    c.config = Config(server="https://inventree.example", token="t",
                      log=pathlib.Path("unused.log"))
    c.policy = policy or Policy()
    c.apply = apply
    c.argv = ["so", "shipment-ship", "SO-0012"]
    c.args = argparse.Namespace(noun="so", verb="shipment-ship")
    c.api = mock.Mock()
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
    assert "applied: pk 91" in capsys.readouterr().out


def test_a_server_refusal_is_logged_and_raised(monkeypatch):
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.get.return_value = {"pk": 91}
    c.api.request.side_effect = RuntimeError("boom")
    with pytest.raises(ApiError) as e:
        c.write("POST", "order/so/shipment/91/ship/", {"shipment_date": "2003-09-09"},
                target="x", record_url="order/so/shipment/91/")
    assert str(e.value) == "POST order/so/shipment/91/ship/: boom"
    assert len(logged) == 1 and logged[0]["error"] == "boom"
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
        "url": "order/so/shipment/91/ship/",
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

    def __init__(self, host, token=None, connect=True):
        self.args = (host, token, connect)
        self.connected = False
        self.calls = []
        FakeLibrary.made.append(self)

    def get(self, url, **kw):
        self.calls.append((url, self.connected))
        return FakeLibrary.answer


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
    assert c.write("POST", "order/po/71/hold/", {}, target="x") == {}
    assert "error" not in logged[0]
    assert capsys.readouterr().out.splitlines()[-1] == "applied"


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
    assert logged[0]["not_echoed"] == ["notes"]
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
    assert logged[1]["after"] == {"pk": 73, "completed": 2}
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 73"


def test_a_task_still_running_is_said_to_be_queued(monkeypatch, capsys):
    c, logged = deferred(monkeypatch, task(False, False), task(False, False))
    c.wait_seconds = 0
    c.write("POST", "build/73/consume/", {}, target="x")
    assert logged[-1]["task"] == "queued"
    assert capsys.readouterr().out.splitlines()[-1] == (
        "queued; no result yet. Check the record before relying on it")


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
    assert logged[-1]["task"] == "failed"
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
    assert logged[-1]["task"] == "queued"
    assert capsys.readouterr().err == (
        "waiting for the server to finish\n"
        "warning: cannot tell whether the server has finished: GET background-task/555/: "
        "ConnectionError\n")


def test_a_write_is_logged_before_anything_is_waited_for(monkeypatch):
    """So that stopping the process during the wait loses no record."""
    c, logged = deferred(monkeypatch, task(False, False), KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        c.write("POST", "build/73/consume/", {}, target="x")
    assert [(entry["task"], entry["response"]["task_id"]) for entry in logged] == [
        ("waiting", "555")]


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
    assert str(e.value) == "GET part/401/: ConnectionError"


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
    assert c.list("stock/", limit=limit) == ROWS[:limit]
    assert c.api.get.call_args_list == [
        mock.call("stock/", params={"limit": size, "offset": offset})
        for size, offset in asked]
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", warning)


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
    (requests.exceptions.ConnectionError("gone"), "ConnectionError"),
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
