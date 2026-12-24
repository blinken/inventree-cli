"""Verbs that apply to several record types: barcodes, tags and notes."""

import json
from unittest import mock

import pytest
import requests
from support import Recorder, applied, refusal, sent

from inventree_cli import ApiError
from inventree_cli.testing import FakeClient, refused, run

from test_client_write import client

PART = {"pk": 405, "name": "WIDGET-A", "barcode_hash": ""}


def found(model, pk, plugin="InvenTreeBarcode", **instance):
    return {model: {"pk": pk, "instance": instance}, "plugin": plugin}


def test_a_scan_names_the_record(capsys):
    run(FakeClient(**{"barcode/": found("stockitem", 608, serial="Q380")}),
        "barcode", "scan", "abc")
    assert capsys.readouterr().out == "stockitem Q380 (pk 608)\n"


def test_a_code_nothing_answers_to():
    assert refusal("barcode", "scan", "abc") == "no record has the barcode 'abc'"


def test_linking_a_barcode():
    assert sent("barcode", "link", "part", "pk:405", "abc", data={"part/405/": PART}) == (
        "barcode.link", "POST", "barcode/link/", {"barcode": "abc", "part": 405})


KINDS = [
    ("stock", "stock/405/", {"pk": 405, "serial": "Q380"}, "stockitem"),
    ("location", "stock/location/405/", {"pk": 405, "pathstring": "Stores/Shelf"},
     "stocklocation"),
    ("company", "company/405/", {"pk": 405, "name": "Acme"}, "company"),
    ("po", "order/po/405/", {"pk": 405, "reference": "PO-0008"}, "purchaseorder"),
    ("so", "order/so/405/", {"pk": 405, "reference": "SO-0015"}, "salesorder"),
    ("ro", "order/ro/405/", {"pk": 405, "reference": "RMA-0015"}, "returnorder"),
    ("to", "order/transfer-order/405/", {"pk": 405, "reference": "TO-0011"}, "transferorder"),
    ("build", "build/405/", {"pk": 405, "reference": "BO-0018"}, "build"),
]
LABELS = {"stock": "stock Q380 (pk 405)", "location": "location Stores/Shelf (pk 405)",
          "company": "company Acme (pk 405)", "po": "po PO-0008 (pk 405)",
          "so": "so SO-0015 (pk 405)", "ro": "ro RMA-0015 (pk 405)",
          "to": "to TO-0011 (pk 405)", "build": "build BO-0018 (pk 405)"}
# the server links no barcode to a company
SCANNED = [k for k in KINDS if k[0] != "company"]


@pytest.mark.parametrize("kind, url, record, model", SCANNED)
def test_each_kind_is_linked_under_the_servers_name_for_it(kind, url, record, model, capsys):
    record = {**record, "barcode_hash": ""}
    assert sent("barcode", "link", kind, "pk:405", "abc", data={url: record}) == (
        "barcode.link", "POST", "barcode/link/", {"barcode": "abc", model: 405})
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABELS[kind]}: custom barcode 'abc'")


@pytest.mark.parametrize("kind, url, record, model", SCANNED)
def test_an_applied_link_logs_the_record_either_side(kind, url, record, model, monkeypatch):
    record = {**record, "barcode_hash": ""}
    linked = {**record, "barcode_hash": "0f"}
    answer = {"success": f"Assigned barcode to {model} instance", model: {"pk": 405},
              "barcode_data": "abc", "barcode_hash": "0f"}
    c = applied(monkeypatch, "barcode", "link", kind, "pk:405", "abc", data={url: record},
                answer=answer, after={url: linked})
    assert c.sent == [("POST", "barcode/link/", {"barcode": "abc", model: 405}, {})]
    (entry,) = c.logged
    assert (entry["before"], entry["after"], entry["result_pks"]) == (record, linked, [405])


def test_a_company_takes_no_barcode(capsys):
    with pytest.raises(SystemExit):
        run(FakeClient(), "barcode", "link", "company", "pk:405", "abc")
    # argparse lists the choices differently from one Python version to the next
    assert capsys.readouterr().err.splitlines()[-1].startswith(
        "inventree-cli barcode link: error: argument kind: invalid choice: 'company' (")


def test_a_code_from_a_supplier_plugin_can_still_be_linked():
    data = {"part/405/": PART, "barcode/": found("supplierpart", 536, plugin="DigiKey")}
    assert sent("barcode", "link", "part", "pk:405", "abc", data=data)[2] == "barcode/link/"


@pytest.mark.parametrize("record, scanned, message", [
    ({**PART, "barcode_hash": "0f"}, None,
     "part WIDGET-A (pk 405) already has a custom barcode, which linking would replace; "
     "unlink it in the web UI first"),
    ({"pk": 405, "name": "WIDGET-A"}, None,
     "the server does not say whether part WIDGET-A (pk 405) has a barcode; "
     "linking could replace one"),
    (PART, found("stockitem", 608), "that barcode already identifies stockitem pk 608"),
])
def test_links_that_are_refused(record, scanned, message):
    assert refusal("barcode", "link", "part", "pk:405", "abc",
                   data={"part/405/": record, "barcode/": scanned}) == message


def test_a_code_the_record_already_answers_to_is_not_sent(capsys):
    policy = Recorder()
    run(FakeClient(policy, **{"part/405/": PART, "barcode/": found("part", 405)}),
        "barcode", "link", "part", "pk:405", "abc")
    assert capsys.readouterr().out == \
        "no change: part WIDGET-A (pk 405) already answers to that barcode\n"
    assert policy.seen == []


def tagged(tags, url="part/405/", record=PART):
    # the tags are returned only when asked for
    return {url: lambda **params: {**record, "tags": tags} if params == {"tags": "true"}
            else record}


def test_adding_a_tag_keeps_the_others():
    assert sent("tag", "add", "part", "pk:405", "obsolete", "  Spare  part ",
                data=tagged(["stocked"])) == (
        "tag.add", "PATCH", "part/405/", {"tags": ["stocked", "obsolete", "Spare part"]})


def test_a_tag_already_there_in_another_case_is_no_change(capsys):
    policy = Recorder()
    run(FakeClient(policy, **tagged(["Stocked"])), "tag", "add", "part", "pk:405", "stocked")
    assert capsys.readouterr().out == "no change: part WIDGET-A (pk 405) already has stocked\n"
    assert policy.seen == []


def test_unknown_tags_are_never_overwritten():
    assert refusal("tag", "add", "part", "pk:405", "x", data={"part/405/": PART}) == \
        ("the server did not return the tags of part WIDGET-A (pk 405); adding one could "
         "remove the rest")


def test_showing_tags(capsys):
    run(FakeClient(**tagged(["a", "b"])), "tag", "show", "part", "pk:405")
    assert capsys.readouterr().out == "part WIDGET-A (pk 405): a, b\n"


@pytest.mark.parametrize("kind, url, record, model", KINDS)
def test_each_kind_shows_and_takes_tags(kind, url, record, model, capsys):
    data = tagged(["stocked"], url, record)
    run(FakeClient(**data), "tag", "show", kind, "pk:405")
    assert capsys.readouterr().out == f"{LABELS[kind]}: stocked\n"
    assert sent("tag", "add", kind, "pk:405", "spare", data=data) == (
        "tag.add", "PATCH", url, {"tags": ["stocked", "spare"]})
    assert capsys.readouterr().out.splitlines()[0] == (
        f"target:  {LABELS[kind]}: add tag(s) spare")


@pytest.mark.parametrize("kind, url, record, model", KINDS)
def test_an_applied_tag_logs_the_tags_either_side(kind, url, record, model, monkeypatch):
    before, after = {**record, "tags": ["stocked"]}, {**record, "tags": ["stocked", "spare"]}
    c = applied(monkeypatch, "tag", "add", kind, "pk:405", "spare",
                data={**tagged(["stocked"], url, record), f"{url}?tags=true": before},
                answer=after, after={f"{url}?tags=true": after})
    assert c.sent == [("PATCH", url, {"tags": ["stocked", "spare"]}, {})]
    (entry,) = c.logged
    assert (entry["before"], entry["after"], entry["result_pks"]) == (before, after, [405])


def test_listing_tags_of_one_kind():
    c = FakeClient()
    run(c, "tag", "list", "--kind", "stock")
    assert c.lists == [("tag/", {"ordering": "name", "model_type": "stockitem"})]


ORDER = {"reference": "PO-0008", "pk": 405}


@pytest.mark.parametrize("noun, url, record, context, model", [
    ("part", "part/405/", PART, "part", "part.part"),
    ("po", "order/po/405/", ORDER, "po", "order.purchaseorder"),
    ("so", "order/so/405/", {"pk": 405, "reference": "SO-0015"}, "so", "order.salesorder"),
    ("ro", "order/ro/405/", {"pk": 405, "reference": "RMA-0015"}, "ro", "order.returnorder"),
    ("to", "order/transfer-order/405/", {"pk": 405, "reference": "TO-0011"}, "to",
     "order.transferorder"),
    ("build", "build/405/", {"pk": 405, "reference": "BO-0018"}, "build", "build.build"),
])
def test_a_first_note_is_created(noun, url, record, context, model):
    policy = Recorder()
    c = FakeClient(policy, **{url: record})
    run(c, noun, "set-notes", "pk:405", "--notes", "new")
    event, given = policy.seen[0]
    assert (event, given["method"], given["url"], given["payload"]) == (
        f"{noun}.set-notes", "POST", "note/",
        {"model_type": model, "model_id": 405, "title": "Note", "content": "<p>new</p>"})
    assert given[context] == record
    assert c.lists[-1] == ("note/", {"model_type": model, "model_id": 405,
                                     "template": "false"})


def note(pk, content, primary=True, model_id=405):
    return {"pk": pk, "model_id": model_id, "primary": primary, "content": content}


BUILD = {"pk": 405, "reference": "BO-0018"}


def test_the_primary_note_is_the_one_replaced(capsys):
    rows = [note(121, "<p>template</p>", model_id=None), note(122, "<p>side</p>", False),
            note(123, "<p>old</p>")]
    assert sent("build", "set-notes", "pk:405", "--notes", "new",
                data={"build/405/": BUILD, "note/": rows}) == (
        "build.set-notes", "PATCH", "note/123/", {"content": "<p>new</p>"})
    assert capsys.readouterr().out.splitlines()[0] == "current: old"


def test_a_note_that_already_reads_so_is_not_sent(capsys):
    policy = Recorder()
    run(FakeClient(policy, **{"build/405/": BUILD, "note/": [note(123, "<p>same</p>")]}),
        "build", "set-notes", "pk:405", "--notes", "same")
    assert capsys.readouterr().out == "no change: build BO-0018 notes already read as given\n"
    assert policy.seen == []


BOARD = {"pk": 401, "name": "WIDGET", "full_name": "WIDGET", "active": True,
         "assembly": True, "trackable": False}


def test_notes_given_to_a_new_build_are_a_second_request(capsys):
    policy = Recorder()
    run(FakeClient(policy, **{"part/401/": BOARD, "user/me/": {"pk": 1, "username": "tester"}}),
        "build", "create", "--part", "pk:401", "--quantity", "1", "--notes", "rush")
    # the policy sees the create, with the text in its args
    assert [event for event, _ in policy.seen] == ["build.create"]
    assert policy.seen[0][1]["args"].notes == "rush"
    assert "notes" not in policy.seen[0][1]["payload"]
    out = capsys.readouterr().out
    assert "request: POST note/\n" in out
    assert '"model_id": "<pk of the new build>"' in out
    assert '"content": "<p>rush</p>"' in out


def test_every_new_item_gets_its_note(monkeypatch, capsys):
    from inventree_cli import api, common
    monkeypatch.setattr(api, "append_log", lambda path, entry: None)
    policy = Recorder()
    c = client(True, policy)
    c.api.request.return_value.json.return_value = {"pk": 126}
    common.add_note(c, "stock.stockitem", [{"pk": 601}, {"pk": 602}], "x", "stock item",
                    "stock set-notes")
    assert [call.kwargs["json"]["model_id"] for call in c.api.request.call_args_list] == [601, 602]
    assert policy.seen == []


def test_a_note_that_fails_says_the_record_exists(monkeypatch):
    from inventree_cli import api, common
    monkeypatch.setattr(api, "append_log", lambda path, entry: None)
    c = client(True)
    c.api.request.side_effect = http_error(403, "no")
    with pytest.raises(ApiError) as e:
        common.add_note(c, "stock.stockitem", [{"pk": 601}, {"pk": 602}], "x", "stock item",
                        "stock set-notes")
    assert str(e.value) == (
        "stock item pk 601, 602 created, but the notes are not stored (POST note/: HTTP 403: "
        "no). Add them with `stock set-notes`; do not re-run the create")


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
    c.api.get.side_effect = [{"pk": 405}, http_error(500, "down")]
    c.api.request.return_value.json.return_value = {"pk": 405}
    c.write("PATCH", "part/405/", {}, target="x", record_url="part/405/")
    assert logged[0]["after"] == {"refetch_failed": "HTTP 500: down"}
    assert "secret" not in json.dumps(logged)


SO = {"pk": 72, "reference": "SO-0012", "status": 15}
SHIPMENT = {"pk": 91, "order": 72, "reference": "1"}
SHIPMENT_NOTES = ("so", "shipment-notes", "pk:72", "--shipment", "1", "--notes", "new")


def test_shipment_notes_are_the_shipments_note(capsys):
    data = {"order/so/72/": SO, "order/so/shipment/": [SHIPMENT],
            "note/": [note(125, "<p>old</p>", model_id=91)]}
    c = FakeClient(**data)
    assert sent(*SHIPMENT_NOTES, data=data) == (
        "so.shipment-notes", "PATCH", "note/125/", {"content": "<p>new</p>"})
    run(c, *SHIPMENT_NOTES)
    assert c.lists[-1] == ("note/", {"model_type": "order.salesordershipment",
                                     "model_id": 91, "template": "false"})


def test_a_build_is_shown_with_its_note_as_text(capsys):
    data = {"build/405/": {**BUILD, "part": 401}, "note/": [note(123, "<p>cut &amp; fit</p>")]}
    run(FakeClient(**data), "build", "show", "pk:405", "--json")
    assert json.loads(capsys.readouterr().out)["notes"] == "cut & fit"


def test_stock_is_shown_with_its_note_as_text(capsys):
    data = {"stock/405/": {"pk": 405, "part": 401}, "note/": [note(124, "<p>bagged</p>")]}
    run(FakeClient(**data), "stock", "show", "pk:405", "--json")
    assert json.loads(capsys.readouterr().out)["notes"] == "bagged"


@pytest.mark.parametrize("status, done", [(20, False), (40, True)])
def test_a_finish_is_done_once_the_build_is_complete(monkeypatch, status, done):
    from inventree_cli import validate
    monkeypatch.setattr(validate, "check_build_finish", lambda *args: None)
    c = FakeClient(**{"build/405/": {**BUILD, "status": status}})
    given = {}
    monkeypatch.setattr(c, "write", lambda *args, **kw: given.update(kw))
    run(c, "build", "finish", "pk:405")
    assert given["done"]() is done


@pytest.mark.parametrize("text, message", [
    ("x" * 50000, "the note is longer than 50000 characters as stored"),
    ("see expression (x)", "the server removes 'expression(' from a note; reword it"),
])
def test_a_note_the_server_would_not_keep_stops_the_create(text, message):
    policy = Recorder()
    c = FakeClient(policy, **{"part/401/": BOARD})
    assert refused(c, "build", "create", "--part", "pk:401", "--quantity", "1",
                   "--notes", text) == message
    assert policy.seen == []


def test_build_outputs_are_listed_by_serial_with_their_location(capsys):
    outputs = [{"pk": 642, "serial": "107", "location_detail": {"pathstring": "Cupboard"}},
               {"pk": 641, "serial": "98", "location_detail": {"pathstring": "Cupboard"}}]
    c = FakeClient(**{"build/405/": {**BUILD, "part": 401}, "stock/": outputs})
    run(c, "build", "show", "pk:405")
    assert [line.split() for line in capsys.readouterr().out.splitlines()[-2:]] == [
        ["641", "98", "Cupboard"], ["642", "107", "Cupboard"]]
    assert ("stock/", {"build": 405, "part_detail": "true", "location_detail": "true"}) in c.lists
