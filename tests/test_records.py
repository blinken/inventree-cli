"""Verbs that apply to several record types: barcodes, tags and notes."""

import json
from unittest import mock

import pytest
import requests
from support import Recorder, refusal, sent

from inventree_cli import ApiError
from inventree_cli.testing import FakeClient, run

from test_client_write import client

PART = {"pk": 5, "name": "WIDGET-A", "barcode_hash": ""}


def found(model, pk, plugin="InvenTreeBarcode", **instance):
    return {model: {"pk": pk, "instance": instance}, "plugin": plugin}


def test_a_scan_names_the_record(capsys):
    run(FakeClient(**{"barcode/": found("stockitem", 42, serial="S100")}), "barcode", "scan", "abc")
    assert capsys.readouterr().out == "stockitem S100 (pk 42)\n"


def test_a_code_nothing_answers_to():
    assert refusal("barcode", "scan", "abc") == "no record has the barcode 'abc'"


def test_linking_a_barcode():
    assert sent("barcode", "link", "part", "pk:5", "abc", data={"part/5/": PART}) == (
        "barcode.link", "POST", "barcode/link/", {"barcode": "abc", "part": 5})


def test_a_code_from_a_supplier_plugin_can_still_be_linked():
    data = {"part/5/": PART, "barcode/": found("supplierpart", 9, plugin="DigiKey")}
    assert sent("barcode", "link", "part", "pk:5", "abc", data=data)[2] == "barcode/link/"


@pytest.mark.parametrize("record, scanned, message", [
    ({**PART, "barcode_hash": "0f"}, None,
     "part WIDGET-A (pk 5) already has a custom barcode, which linking would replace; "
     "unlink it in the web UI first"),
    ({"pk": 5, "name": "WIDGET-A"}, None,
     "the server does not say whether part WIDGET-A (pk 5) has a barcode; "
     "linking could replace one"),
    (PART, found("stockitem", 42), "that barcode already identifies stockitem pk 42"),
])
def test_links_that_are_refused(record, scanned, message):
    assert refusal("barcode", "link", "part", "pk:5", "abc",
                   data={"part/5/": record, "barcode/": scanned}) == message


def test_a_code_the_record_already_answers_to_is_not_sent(capsys):
    policy = Recorder()
    run(FakeClient(policy, **{"part/5/": PART, "barcode/": found("part", 5)}),
        "barcode", "link", "part", "pk:5", "abc")
    assert capsys.readouterr().out == \
        "no change: part WIDGET-A (pk 5) already answers to that barcode\n"
    assert policy.seen == []


def tagged(tags):
    return {"part/5/": lambda **params: {**PART, "tags": tags} if params else PART}


def test_adding_a_tag_keeps_the_others():
    assert sent("tag", "add", "part", "pk:5", "obsolete", "  Spare  part ",
                data=tagged(["stocked"])) == (
        "tag.add", "PATCH", "part/5/", {"tags": ["stocked", "obsolete", "Spare part"]})


def test_a_tag_already_there_in_another_case_is_no_change(capsys):
    policy = Recorder()
    run(FakeClient(policy, **tagged(["Stocked"])), "tag", "add", "part", "pk:5", "stocked")
    assert capsys.readouterr().out == "no change: part WIDGET-A (pk 5) already has stocked\n"
    assert policy.seen == []


def test_unknown_tags_are_never_overwritten():
    assert refusal("tag", "add", "part", "pk:5", "x", data={"part/5/": PART}) == \
        ("the server did not return the tags of part WIDGET-A (pk 5); adding one could "
         "remove the rest")


def test_showing_tags(capsys):
    run(FakeClient(**tagged(["a", "b"])), "tag", "show", "part", "pk:5")
    assert capsys.readouterr().out == "part WIDGET-A (pk 5): a, b\n"


def test_listing_tags_of_one_kind():
    c = FakeClient()
    run(c, "tag", "list", "--kind", "stock")
    assert c.lists == [("tag/", {"ordering": "name", "model_type": "stockitem"})]


ORDER = {"reference": "PO-0005", "pk": 5}


@pytest.mark.parametrize("noun, url, record, context", [
    ("part", "part/5/", PART, "part"),
    ("po", "order/po/5/", ORDER, "po"),
    ("so", "order/so/5/", {"pk": 5, "reference": "SO-0005"}, "so"),
    ("ro", "order/ro/5/", {"pk": 5, "reference": "RMA-0005"}, "ro"),
    ("build", "build/5/", {"pk": 5, "reference": "BO-0005"}, "build"),
])
def test_notes_are_replaced(noun, url, record, context):
    policy = Recorder()
    run(FakeClient(policy, **{url: record}), noun, "set-notes", "pk:5", "--notes", "new")
    event, given = policy.seen[0]
    assert (event, given["method"], given["url"], given["payload"]) == (
        f"{noun}.set-notes", "PATCH", url, {"notes": "new"})
    assert given[context] == record


def test_notes_are_compared_with_the_record_not_the_list_it_was_found_in(capsys):
    """The server leaves notes out of a list."""
    listed = {"pk": 5, "reference": "BO-0005"}
    policy = Recorder()
    run(FakeClient(policy, **{"build/": [listed], "build/5/": {**listed, "notes": "same"}}),
        "build", "set-notes", "BO-0005", "--notes", "same")
    assert capsys.readouterr().out == "no change: build BO-0005 notes already read as given\n"
    assert policy.seen == []


def http_error(status, body):
    return requests.exceptions.HTTPError(
        {"status_code": status, "body": body, "headers": {"AUTHORIZATION": "Token secret"}})


def test_the_lookup_reads_a_match_and_a_miss():
    c = client(False)
    c.api.request.return_value.json.return_value = {"plugin": "InvenTreeBarcode"}
    assert c.scan("abc") == {"plugin": "InvenTreeBarcode"}
    c.api.request.assert_called_once_with("barcode/", method="POST", json={"barcode": "abc"},
                                          params={"format": "json"})
    c.api.request.side_effect = http_error(400, json.dumps(
        {"plugin": "None", "barcode_hash": "0f", "error": "No match found"}))
    assert c.scan("abc") is None


def test_a_refused_lookup_is_an_error_without_the_token():
    c = client(False)
    c.api.request.side_effect = http_error(403, "no")
    with pytest.raises(ApiError) as e:
        c.scan("abc")
    assert str(e.value) == "POST barcode/: HTTP 403: no"


def test_a_failed_re_read_does_not_log_the_token(monkeypatch):
    from inventree_cli import api
    logged = []
    monkeypatch.setattr(api, "append_log", lambda path, entry: logged.append(entry))
    c = client(True)
    c.api.get.side_effect = [{"pk": 1}, http_error(500, "down")]
    c.api.request.return_value.json.return_value = {"pk": 1}
    c.write("PATCH", "part/1/", {}, target="x", record_url="part/1/")
    assert logged[0]["after"] == {"refetch_failed": "HTTP 500: down"}
    assert "secret" not in json.dumps(logged)
