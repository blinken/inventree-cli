"""Attachments: listing by noun, uploading to a part, and saving one locally."""

import json
from pathlib import Path
from unittest import mock

import pytest
from support import Recorder, applied, refusal, sent

from inventree_cli import api
from inventree_cli.testing import FakeClient, run

from test_client_write import client

PART = {"pk": 405, "name": "WIDGET-A"}


@pytest.mark.parametrize("noun, url, record, model, header", [
    ("part", "part/405/", PART, "part", "part 405 WIDGET-A"),
    ("stock", "stock/405/", {"pk": 405, "serial": "Q395", "part_detail": {"name": "WIDGET-A"}},
     "stockitem", None),
    ("company", "company/405/", {"pk": 405, "name": "Acme"}, "company", "company 405 Acme"),
    ("po", "order/po/405/", {"pk": 405, "reference": "PO-0008", "supplier_name": "Acme",
                           "status_text": "Placed"}, "purchaseorder",
     "PO PO-0008 (Acme, Placed)"),
    ("so", "order/so/405/", {"pk": 405, "reference": "SO-0015"}, "salesorder", "SO SO-0015"),
    ("ro", "order/ro/405/", {"pk": 405, "reference": "RMA-0015"}, "returnorder", "RO RMA-0015"),
    ("build", "build/405/", {"pk": 405, "reference": "BO-0018"}, "build", "build BO-0018"),
])
def test_each_noun_lists_its_own_attachments(noun, url, record, model, header, capsys):
    c = FakeClient(**{url: record})
    run(c, noun, "attachments", "pk:405")
    assert c.lists == [("attachment/", {"model_type": model, "model_id": 405})]
    if header:
        assert capsys.readouterr().out.splitlines()[0] == header


def test_the_listing_shows_files_and_links(capsys):
    c = FakeClient(**{"part/405/": PART, "attachment/": [
        {"pk": 151, "filename": "drawing.pdf", "file_size": 2048, "upload_date": "2003-07-02",
         "comment": "rev B"},
        {"pk": 152, "filename": None, "link": "https://inventree.example/doc",
         "upload_date": "2003-07-05", "comment": ""}]})
    run(c, "part", "attachments", "pk:405")
    assert [line.split() for line in capsys.readouterr().out.splitlines()[-2:]] == [
        ["151", "drawing.pdf", "2048", "2003-07-02", "rev", "B"],
        ["152", "https://inventree.example/doc", "2003-07-05"]]


def test_a_file_is_attached_to_a_part(tmp_path):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    assert sent("part", "attach", "pk:405", str(f), "--comment", "rev B",
                data={"part/405/": PART}) == (
        "part.attach", "POST", "attachment/",
        {"model_type": "part", "model_id": 405, "comment": "rev B"})


def test_an_applied_upload_sends_the_file_under_the_name_given(tmp_path, monkeypatch, capsys):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    upload = {"model_type": "part", "model_id": 405, "comment": "rev B"}
    stored = {"pk": 159, "filename": "plan.pdf", **upload}
    c = applied(monkeypatch, "part", "attach", "pk:405", str(f), "--comment", "rev B",
                "--as", "plan.pdf", data={"part/405/": PART}, answer=stored)
    assert c.sent == [("POST", "attachment/", upload, {"attachment": ("plan.pdf", b"%PDF")})]
    assert c.logged == [{
        "event": "part.attach", "method": "POST", "url": "attachment/", "payload": upload,
        "files": ["plan.pdf"], "before": None, "after": None, "response": stored,
        "result_pks": [159]}]
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "file:    attachment = plan.pdf", "applied: pk 159"]


def test_a_file_already_attached_under_that_name_is_not_sent(tmp_path, capsys):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    c = FakeClient(policy := Recorder(), **{
        "part/405/": PART, "attachment/": [{"pk": 159, "filename": "drawing.pdf"}]})
    run(c, "part", "attach", "pk:405", str(f))
    assert capsys.readouterr().out == "skip: drawing.pdf already attached to WIDGET-A\n"
    assert policy.seen == []
    assert c.lists == [("attachment/", {"model_type": "part", "model_id": 405})]


ITEM = {"pk": 605, "serial": "Q395", "part": 401, "part_detail": {"name": "WIDGET", "IPN": "W-1"}}
TESTED = {"stock/605/": ITEM, "part/test-template/": [
    {"pk": 57, "part": 401, "key": "leaktest", "test_name": "Leak test", "enabled": True}]}
RESULT = {"stock_item": 605, "template": 57, "result": True, "value": "", "notes": ""}


def trace(tmp_path):
    f = tmp_path / "trace.pdf"
    f.write_bytes(b"%PDF")
    return ("test", "add", "pk:605", "pk:57", "--pass", "--attach", str(f))


def test_a_result_names_its_file_without_opening_it(tmp_path, monkeypatch, capsys):
    held, given = FakeClient.write, []

    def write(self, method, url, payload, **kw):
        given.append(kw["files"])
        return held(self, method, url, payload, **kw)

    monkeypatch.setattr(FakeClient, "write", write)
    assert sent(*trace(tmp_path), data=TESTED) == ("test.add", "POST", "stock/test/", RESULT)
    assert given == [{"attachment": ("trace.pdf", None)}]
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "file:    attachment = trace.pdf", "dry run; re-run with --apply to send"]
    assert refusal("test", "add", "pk:605", "pk:57", "--pass", "--attach",
                   str(tmp_path / "missing.pdf"), data=TESTED) == "attachment file does not exist"


def test_an_applied_result_sends_its_file(tmp_path, monkeypatch, capsys):
    stored = {"pk": 134, **RESULT, "attachment": "/media/stock/605/trace.pdf"}
    c = applied(monkeypatch, *trace(tmp_path), "--json", data=TESTED, answer=stored)
    assert c.sent == [("POST", "stock/test/", RESULT, {"attachment": ("trace.pdf", b"%PDF")})]
    assert c.logged == [{
        "event": "test.add", "method": "POST", "url": "stock/test/", "payload": RESULT,
        "files": ["trace.pdf"], "before": None, "after": None, "response": stored,
        "result_pks": [134]}]
    out = capsys.readouterr().out
    assert out.partition("applied: pk 134\n")[2] == json.dumps(stored, indent=2) + "\n"


def attachment(**over):
    return {"pk": 159, "model_type": "part", "model_id": 405, "filename": "drawing.pdf",
            "attachment": "/media/attachments/part/405/drawing.pdf", **over}


def test_saving_an_attachment_writes_nothing_without_apply(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    run(FakeClient(**{"attachment/159/": attachment()}), "attachment", "get", "159")
    assert capsys.readouterr().out == (
        "attachment 159 on part 405: drawing.pdf -> drawing.pdf\n"
        "dry run; re-run with --apply to write the file\n")
    assert list(tmp_path.iterdir()) == []


def test_apply_downloads_the_file(tmp_path, capsys):
    class Saving(FakeClient):
        def download(self, url, destination):
            self.saved = (url, destination)

    out = tmp_path / "copy.pdf"
    c = Saving(**{"attachment/159/": attachment()})
    c.apply = True
    run(c, "attachment", "get", "159", "-o", str(out), "--apply")
    assert c.saved == ("/media/attachments/part/405/drawing.pdf", out)


@pytest.mark.parametrize("record, message", [
    (None, "attachment pk 159 not found"),
    (attachment(attachment=None, link="https://inventree.example/doc"),
     "attachment 159 is a link, not a file: https://inventree.example/doc"),
])
def test_what_cannot_be_saved(record, message):
    assert refusal("attachment", "get", "159", data={"attachment/159/": record}) == message


def test_an_existing_file_is_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("drawing.pdf").write_text("mine")
    assert refusal("attachment", "get", "159", data={"attachment/159/": attachment()}) == \
        "drawing.pdf exists; name another file with -o"


@pytest.mark.parametrize("name, saved_as", [
    ("../../.bashrc", "bashrc"), (".envrc", "envrc"), ("", "attachment-159"),
    ("..", "attachment-159"),
])
def test_the_server_cannot_choose_where_a_file_lands(name, saved_as, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    run(FakeClient(**{"attachment/159/": attachment(filename=name)}), "attachment", "get", "159")
    assert capsys.readouterr().out.splitlines()[0].endswith(f"-> {saved_as}")


def test_a_file_on_another_host_is_fetched_without_the_token(monkeypatch, tmp_path):
    response = mock.MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.iter_content.return_value = [b"%PDF"]
    get = mock.Mock(return_value=response)
    monkeypatch.setattr(api.requests, "get", get)
    c = client(True)
    out = tmp_path / "f.pdf"
    c.download("https://files.example/a.pdf?sig=secret", out)
    assert out.read_bytes() == b"%PDF"
    get.assert_called_once_with("https://files.example/a.pdf?sig=secret", stream=True, timeout=60)
    assert c.api.mock_calls == []


@pytest.mark.parametrize("url", ["/media/a.pdf", "https://inventree.example/media/a.pdf"])
def test_a_file_on_the_server_goes_through_the_library(url, tmp_path):
    c = client(True)
    c.download(url, tmp_path / "a.pdf")
    c.api.downloadFile.assert_called_once_with(url, str(tmp_path / "a.pdf"), overwrite=True)


def test_a_failed_download_does_not_log_the_signature(monkeypatch, tmp_path):
    response = mock.MagicMock(status_code=403)
    response.__enter__.return_value = response
    monkeypatch.setattr(api.requests, "get", mock.Mock(return_value=response))
    with pytest.raises(api.ApiError) as e:
        client(True).download("https://files.example/a.pdf?sig=secret", tmp_path / "a.pdf")
    assert str(e.value) == "download https://files.example/a.pdf: HTTP 403"
