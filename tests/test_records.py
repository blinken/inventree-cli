"""Verbs that apply to several record types: barcodes, tags and notes."""

import json

import pytest
import requests
from support import Recorder, applied, refusal, sent

from inventree_cli import ApiError, CliError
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


def test_asking_whether_the_server_keeps_notes_warns_of_nothing(capsys):
    from inventree_cli import common
    c = client(False)
    c.api.get.return_value = {"count": 1234, "results": [{"pk": 121}]}
    common.check_new_note(c, "rush")
    assert capsys.readouterr().err == ""
    c.api.get.assert_called_once_with("note/", params={"limit": 1})


def test_a_scan_that_names_no_record_is_an_error():
    answer = {"plugin": "AcmeBarcode", "error": "Supplier part not found",
              "barcode_data": "abc", "barcode_hash": "0f"}
    for flags in ((), ("--json",)):
        assert refusal("barcode", "scan", "abc", *flags, data={"barcode/": answer}) == (
            "the barcode 'abc' names no record; plugin AcmeBarcode says: Supplier part not found")
    assert refusal("barcode", "scan", "abc", data={"barcode/": {"plugin": "AcmeBarcode"}}) == (
        "the barcode 'abc' names no record; plugin AcmeBarcode gives no reason")


def test_tags_the_server_did_not_send_are_not_shown_as_none():
    assert refusal("tag", "show", "part", "pk:405", data={"part/405/": PART}) == (
        "the server did not return the tags of part WIDGET-A (pk 405)")


def test_a_record_without_tags_says_so(capsys):
    run(FakeClient(**tagged([])), "tag", "show", "part", "pk:405")
    assert capsys.readouterr().out == "part WIDGET-A (pk 405): no tags\n"


def test_a_tag_longer_than_the_server_stores_is_refused():
    assert refusal("tag", "add", "part", "pk:405", "spare", "x" * 101,
                   data=tagged(["stocked"])) == (
        "the tag 'xxxxxxxxxxxxxxxxxxxx…' is 101 characters long; the server stores at most 100")
    assert sent("tag", "add", "part", "pk:405", "x" * 100, data=tagged([]))[3] == {
        "tags": ["x" * 100]}


def test_a_barcode_longer_than_the_server_stores_is_refused():
    class Unscanned(FakeClient):
        def scan(self, barcode):
            raise AssertionError("a code that cannot be linked is not looked up")

    assert refused(Unscanned(**{"part/405/": PART}), "barcode", "link", "part", "pk:405",
                   "x" * 501) == (
        "the barcode is 501 characters long; the server stores at most 500 on a record")
    assert sent("barcode", "link", "part", "pk:405", "x" * 500,
                data={"part/405/": PART})[3] == {"barcode": "x" * 500, "part": 405}


def test_a_stock_item_is_named_by_its_serial_and_not_its_suppliers_number(capsys):
    item = {"pk": 405, "serial": "Q380", "SKU": "ACME-778", "barcode_hash": ""}
    sent("barcode", "link", "stock", "pk:405", "abc", data={"stock/405/": item})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  stock Q380 (pk 405): custom barcode 'abc'")
    run(FakeClient(**{"barcode/": found("stockitem", 405, serial="", SKU="ACME-778")}),
        "barcode", "scan", "abc")
    assert capsys.readouterr().out == "stockitem pk 405\n"
    run(FakeClient(**{"barcode/": found("supplierpart", 536, SKU="ACME-778")}),
        "barcode", "scan", "abc")
    assert capsys.readouterr().out == "supplierpart ACME-778 (pk 536)\n"


def test_text_from_the_server_cannot_drive_the_terminal(capsys):
    run(FakeClient(**tagged(["spare\x1b[2J"])), "tag", "show", "part", "pk:405")
    assert capsys.readouterr().out == "part WIDGET-A (pk 405): spare\\x1b[2J\n"
    run(FakeClient(**{"barcode/": found("part", 405, name="WIDGET\x1b[2J")}),
        "barcode", "scan", "abc")
    assert capsys.readouterr().out == "part WIDGET\\x1b[2J (pk 405)\n"
    run(FakeClient(**{"build/405/": BUILD, "note/": [note(123, "<p>old\x1b[2J</p>")]}),
        "build", "set-notes", "pk:405", "--notes", "new")
    assert capsys.readouterr().out.splitlines()[0] == "current: old\\x1b[2J"


# -- a list that a check decides on is read whole, or the command refused --

SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "parent": 201}


def many(**row):
    return [{"pk": n, **row} for n in range(1000, 6001)]


@pytest.mark.parametrize("argv, data, url", [
    (("location", "create", "--name", "Bin", "--like", "pk:203"),
     {"stock/location/203/": SHELF, "stock/location/": many(parent=201)}, "stock/location/"),
    (("location", "set", "pk:203", "--name", "Bin"),
     {"stock/location/203/": SHELF, "stock/location/": many(parent=201)}, "stock/location/"),
    (("location", "set", "pk:203", "--type", "Bin"),
     {"stock/location/203/": SHELF, "stock/location-type/": many(name="Rack")},
     "stock/location-type/"),
    (("project", "create", "--code", "P-1", "--description", "d"),
     {"project-code/": many(code="P-0")}, "project-code/"),
    (("build", "set-notes", "pk:405", "--notes", "new"),
     {"build/405/": BUILD, "note/": many(model_id=7)}, "note/"),
    (("part", "label", "pk:405", "--template", "Small"),
     {"part/405/": PART, "label/template/": many(name="Other", enabled=True)},
     "label/template/"),
    (("build", "pdf", "pk:405"),
     {"build/405/": BUILD, "report/template/": many(name="Other", enabled=True)},
     "report/template/"),
])
def test_a_check_does_not_decide_on_part_of_a_list(argv, data, url):
    assert refusal(*argv, data=data) == (
        f"GET {url}: the server holds 5001 records and this command reads at most 5000 "
        "before it decides. Refused, because it would decide on part of them")


# -- steps the order nouns share ------------------------------------------------

def test_a_new_order_takes_the_reference_given_or_the_next_in_sequence(monkeypatch):
    from inventree_cli import common
    taken = {"order/ro/": lambda reference=None: [{"pk": 77}] if reference == "RMA-0012" else []}
    c = FakeClient(**taken)
    assert common.next_reference(c, "order/ro/", None, "RO") == "NEXT-1"
    assert common.next_reference(c, "order/ro/", "RMA-0013", "RO") == "RMA-0013"
    assert c.lists == [("order/ro/", {"reference": "NEXT-1"}),
                       ("order/ro/", {"reference": "RMA-0013"})]
    with pytest.raises(CliError) as e:
        common.next_reference(c, "order/ro/", "RMA-0012", "RO")
    assert str(e.value) == "RO reference RMA-0012 already exists"
    with pytest.raises(CliError) as e:
        common.next_reference(c, "build/", " ", "build")
    assert str(e.value) == "--reference is empty; leave it out to take the next in sequence"
    monkeypatch.setattr(FakeClient, "options", lambda self, url: {"actions": {}})
    with pytest.raises(CliError) as e:
        common.next_reference(c, "build/", None, "build")
    assert str(e.value) == "could not determine next build reference; give --reference"


def test_the_price_of_a_new_line_is_in_the_currency_given_else_the_sites():
    import argparse
    from inventree_cli import common
    from inventree_cli.config import Config
    site = Config(server="https://inventree.example", token="unused", log=None,
                  currency="EUR")
    priced = argparse.Namespace(price=1.5, currency=None)
    assert common.price_fields(FakeClient(), priced, "price") == {"price": 1.5}
    assert common.price_fields(FakeClient(config=site), priced, "sale_price") == {
        "sale_price": 1.5, "sale_price_currency": "EUR"}
    dollars = argparse.Namespace(price=0.0, currency="USD")
    assert common.price_fields(FakeClient(config=site), dollars, "price") == {
        "price": 0.0, "price_currency": "USD"}
    assert common.price_fields(FakeClient(config=site),
                               argparse.Namespace(price=None, currency=None), "price") == {}
    with pytest.raises(CliError) as e:
        common.price_fields(FakeClient(), argparse.Namespace(price=1.5, currency=" "), "price")
    assert str(e.value) == "--currency is empty"


def args(**given):
    import argparse
    return argparse.Namespace(**given)


def test_a_price_on_an_order_is_in_the_orders_currency_before_the_configured_one():
    from inventree_cli import common
    from inventree_cli.config import Config
    site = Config(server="https://inventree.example", token="unused", log=None,
                  currency="GBP")
    c = FakeClient(config=site, **{"company/512/": {"pk": 512, "currency": "SEK"}})
    asked, none = args(price=5.0, currency=None), args(price=None, currency=None)
    dollars = {"supplier": 512, "order_currency": "USD"}
    assert common.price_fields(c, asked, "purchase_price", order=dollars) == {
        "purchase_price": 5.0, "purchase_price_currency": "USD"}
    # the order's company is read only where the order names no currency
    c.data["company/512/"] = None
    assert common.line_currency(c, asked, dollars) == "USD"
    c.data["company/512/"] = {"pk": 512, "currency": "SEK"}
    for order in ({"supplier": 512}, {"customer": 512, "order_currency": ""}):
        assert common.line_currency(c, asked, order) == "SEK"
    assert common.line_currency(c, asked, {}) == "GBP"
    assert common.price_fields(c, asked, "price", company={"currency": "SEK"}) == {
        "price": 5.0, "price_currency": "SEK"}
    assert common.price_fields(c, args(price=5.0, currency="CHF"), "price", order=dollars) == {
        "price": 5.0, "price_currency": "CHF"}

    # with no price there is no currency to find
    class Unread(FakeClient):
        def get_or_none(self, url):
            raise AssertionError(f"{url} is not needed")
    assert common.price_fields(Unread(), none, "price", order={"supplier": 512}) == {}


HELD = '<h2>Plan</h2><p>cut</p><img src="/media/notes/a.png">'


def test_a_line_is_added_to_a_note_and_the_rest_stays(capsys):
    data = {"build/405/": BUILD, "note/": [note(123, HELD)]}
    policy = Recorder()
    run(FakeClient(policy, **data), "build", "set-notes", "pk:405", "--append", "Unit 3 reworked")
    (event, given), = policy.seen
    assert (event, given["method"], given["url"], given["payload"]) == (
        "build.set-notes", "PATCH", "note/123/",
        {"content": HELD + "<p>Unit 3 reworked</p>"})
    assert (given["args"].notes, given["args"].append) == (None, "Unit 3 reworked")
    assert capsys.readouterr().out.splitlines()[:3] == [
        "current: Plan", "cut", "target:  build BO-0018: text added to the notes"]
    # after a lost answer the same command adds nothing
    again = {"build/405/": BUILD, "note/": [note(123, HELD + "<p>Unit 3 reworked</p>")]}
    run(FakeClient(policy, **again), "build", "set-notes", "pk:405", "--append",
        "Unit 3 reworked")
    assert capsys.readouterr().out == (
        "no change: build BO-0018 notes already end with that text\n")
    assert len(policy.seen) == 1


def test_a_first_line_makes_the_note():
    assert sent("build", "set-notes", "pk:405", "--append", "first",
                data={"build/405/": BUILD}) == (
        "build.set-notes", "POST", "note/",
        {"model_type": "build.build", "model_id": 405, "title": "Note",
         "content": "<p>first</p>"})


def test_a_replacement_says_that_it_drops_the_formatting(capsys):
    for held, target in [("<h2>Plan</h2>", "build BO-0018: notes replaced; the formatting of "
                                           "the old note is dropped"),
                         ("<p>Plan</p>", "build BO-0018: notes replaced")]:
        sent("build", "set-notes", "pk:405", "--notes", "new",
             data={"build/405/": BUILD, "note/": [note(123, held)]})
        assert capsys.readouterr().out.splitlines()[1] == f"target:  {target}"


@pytest.mark.parametrize("flags, message", [
    ((), "one of the arguments --notes --append is required"),
    (("--notes", "a", "--append", "b"),
     "argument --append: not allowed with argument --notes"),
])
def test_notes_are_replaced_or_added_to(flags, message, capsys):
    with pytest.raises(SystemExit):
        run(FakeClient(), "build", "set-notes", "pk:405", *flags)
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"inventree-cli build set-notes: error: {message}")


@pytest.mark.parametrize("noun, url, reference, label, held", [
    ("po", "order/po/405/", "PO-0014", "PO PO-0014", "Cancelled; a hold needs Pending or Placed"),
    ("so", "order/so/405/", "SO-0015", "SO SO-0015",
     "Cancelled; a hold needs Pending or In Progress"),
    ("ro", "order/ro/405/", "RMA-0015", "return order RMA-0015",
     "Cancelled; a hold needs Pending or In Progress"),
    ("to", "order/transfer-order/405/", "TO-0011", "transfer order TO-0011",
     "Cancelled; a hold needs Pending or Issued"),
    ("build", "build/405/", "BO-0018", "build BO-0018",
     "Complete; a hold needs Pending or Production"),
])
def test_a_hold_on_what_is_on_hold_is_no_change(noun, url, reference, label, held, capsys):
    policy = Recorder()
    record = {"pk": 405, "reference": reference, "status": 25}
    run(FakeClient(policy, **{url: record}), noun, "hold", "pk:405")
    assert capsys.readouterr().out == f"no change: {label} is already On Hold\n"
    assert policy.seen == []
    assert refusal(noun, "hold", "pk:405",
                   data={url: {**record, "status": 40}}) == f"{label} is {held}"


def test_a_note_that_is_no_text_is_refused_before_its_record_is_made():
    """The note goes as a second request, once the record is there."""
    policy = Recorder()
    c = FakeClient(policy, **{"part/405/": {**PART, "active": True, "assembly": True}})
    assert refused(c, "build", "create", "--part", "pk:405", "--quantity", "1", "--notes",
                   "caf\udce9") == "the note is not valid UTF-8 text, so it is not sent"
    assert policy.seen == []


SMITH = {"pk": 513, "name": "Smith & Jones", "tags": []}


def test_a_write_to_a_company_takes_its_whole_name(capsys):
    data = {"company/": [SMITH], "company/513/": SMITH}
    assert refusal("tag", "add", "company", "Smith", "spare", data=data) == (
        "company 'Smith' is not the whole name of a company; it is part of: pk 513: Smith & "
        "Jones. Give the whole name or pk:<n>")
    assert sent("tag", "add", "company", "smith & jones", "spare", data=data)[2] == "company/513/"
    capsys.readouterr()
    run(FakeClient(**data), "tag", "show", "company", "Smith")
    assert capsys.readouterr().out == "company Smith & Jones (pk 513): no tags\n"


def test_a_project_code_comes_with_its_text_for_the_target():
    from inventree_cli import common
    shed = {"pk": 301, "code": "GLOBEX-SHED", "active": False}
    c = FakeClient(**{"project-code/": [shed]})
    assert common.project_code(c, "GLOBEX-SHED") == (
        shed, ", project code GLOBEX-SHED (inactive)")
    assert common.project_code(c, None) == (None, "")


def test_a_setting_that_cannot_be_read_is_none():
    from inventree_cli import common

    class Closed(FakeClient):
        def get_or_none(self, url):
            raise ApiError("GET settings/: HTTP 403: no")
    assert common.setting(Closed(), "STOCK_ENFORCE_BOM_INSTALLATION") is None
    assert common.setting(FakeClient(), "STOCK_ENFORCE_BOM_INSTALLATION") is None
    c = FakeClient(**{"settings/global/STOCK_ENFORCE_BOM_INSTALLATION/": {"value": "False"}})
    assert common.setting(c, "STOCK_ENFORCE_BOM_INSTALLATION") == "False"


CLOSED = [("po", "PO", "PURCHASEORDER_EDIT_COMPLETED_ORDERS", " (Complete)"),
          ("so", "SO", "SALESORDER_EDIT_COMPLETED_ORDERS", " (Complete)"),
          ("ro", "return order", "RETURNORDER_EDIT_COMPLETED_ORDERS", " (Complete)")]


@pytest.mark.parametrize("noun, what, setting, text", CLOSED)
def test_a_complete_order_is_corrected_on_the_servers_own_setting(noun, what, setting, text):
    from inventree_cli import common
    order = {"pk": 405, "reference": "X-0014", "status": 30}

    class Unread(FakeClient):
        def get_or_none(self, url):
            raise AssertionError("the setting is not needed for an open order")
    assert common.check_correctable(Unread(), noun, {**order, "status": 25}) == ""
    c = FakeClient(**{f"settings/global/{setting}/": {"value": "True"}})
    assert common.check_correctable(c, noun, order) == text
    for given, quantities, message in [
            (FakeClient(**{f"settings/global/{setting}/": {"value": "False"}}), False,
             f"{what} X-0014 is Complete, and this server locks a completed order: its setting "
             f"{setting} is off. If the order is to be corrected, an administrator turns that "
             "on first"),
            (c, True, f"{what} X-0014 is Complete; the quantities of a closed order are fixed, "
                      "and it takes no new part line")]:
        with pytest.raises(CliError) as e:
            common.check_correctable(given, noun, order, quantities)
        assert str(e.value) == message


def test_a_shipped_order_is_corrected_without_the_setting():
    from inventree_cli import common
    shipped = {"pk": 405, "reference": "SO-0015", "status": 20}
    assert common.check_correctable(FakeClient(), "so", shipped) == " (Shipped)"


def test_the_flags_of_a_concession_and_what_they_release(capsys):
    import argparse
    from inventree_cli import common
    p = argparse.ArgumentParser()
    common.concession_args(p)
    a = p.parse_args(["--accept-status", "returned", "--concession", " MRB-7 "])
    accepted = common.accepted_status(a)
    assert accepted == 85
    common.say_concession(a, accepted, [{"status": 85}], "allocated")
    common.say_concession(a, accepted, [{"status": 10}], "allocated")
    assert capsys.readouterr().out == (
        "concession: MRB-7; returned stock is allocated as if OK\n"
        "concession: MRB-7 is not needed: none of this stock is returned\n")
    none = p.parse_args([])
    assert common.accepted_status(none) is None
    common.say_concession(none, None, [{"status": 85}], "allocated")
    assert capsys.readouterr().out == ""


SENT = [{"pk": 91, "item": 605, "quantity": 10.0, "order": 72,
         "order_detail": {"reference": "SO-0012"}, "shipment_detail": {"reference": "1"}},
        {"pk": 92, "item": 606, "quantity": 5.0, "order": 73,
         "order_detail": {"reference": "SO-0013"}, "shipment_detail": {"reference": "2"}}]


def test_the_allocations_a_return_deletes_are_read_for_the_log(capsys):
    from inventree_cli import common
    item = {"pk": 605, "quantity": 10.0}
    c = FakeClient(**{"order/so-allocation/": SENT})
    # a server that ignored the filter would name the shipments of other items
    assert common.returned_allocations(c, item, 10) == {"snapshot": {"allocations": SENT[:1]}}
    assert c.lists == [("order/so-allocation/", {"item": 605, "order_detail": "true"})]
    assert capsys.readouterr().out == (
        "warning: the server removes this item from the record of the sales order shipment it "
        "went out on (SO-0012 shipment 1; 1 allocation(s)); the write log keeps them\n")
    # part of the item is split off first, and the new item has none
    assert common.returned_allocations(FakeClient(**{"order/so-allocation/": SENT}), item, 4) == {}
    assert common.returned_allocations(FakeClient(), item, 10) == {}
    assert capsys.readouterr().out == ""


def test_a_list_with_a_default_of_its_own_obeys_the_limit_given():
    from inventree_cli import common
    assert common.list_limit(args(limit=200, limit_given=False), 500) == 500
    assert common.list_limit(args(limit=5, limit_given=True), 500) == 5
    # a caller that built its arguments itself has said what it wants
    assert common.list_limit(args(limit=5), 500) == 5


def test_a_note_whose_record_is_not_named_was_still_sent(capsys):
    from inventree_cli import common
    with pytest.raises(ApiError) as e:
        common.add_note(FakeClient(), "build.build", {}, "x", "build", "build set-notes")
    assert (str(e.value), e.value.exit_code) == (
        "the build was created, but the server did not say which it is; its notes are not "
        "stored. Add them with `build set-notes`", 3)


def test_the_parts_above_a_variant_are_found_at_any_depth():
    from inventree_cli import common
    c = FakeClient(**{"part/425/": {"pk": 425, "variant_of": 424},
                      "part/424/": {"pk": 424, "variant_of": 401},
                      "part/401/": {"pk": 401, "variant_of": None}})
    assert common.variant_of(c, 425) == {424, 401}
    assert common.variant_of(c, 401) == set()
    items = [{"part": 425}, {"part": 424}, {"part": 401}]
    assert common.line_variants(c, {"part": 424}, items) == {425}


def test_the_total_of_an_order_is_in_its_companys_currency_where_it_names_none():
    from inventree_cli import common
    globex = {"pk": 531, "name": "Globex", "currency": "GBP"}
    c = FakeClient(**{"company/531/": globex})
    for order in ({"supplier": 531}, {"customer": 531}):
        assert common.credited(c, order, -5) == globex
        assert common.credited(c, order, 5) is None
        assert common.credited(c, order, None) is None
        assert common.credited(c, {**order, "order_currency": "EUR"}, -5) is None
