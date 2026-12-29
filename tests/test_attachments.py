"""Attachments: listing by noun, uploading to a part, and saving one locally."""

import os
from pathlib import Path
from unittest import mock

import pytest
from support import Recorder, applied, refusal, saves, sent

from inventree_cli import CliError, api, common
from inventree_cli import validate as v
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
        "part/405/": PART,
        "attachment/": [{"pk": 159, "filename": "drawing.pdf", "file_size": 4}]})
    run(c, "part", "attach", "pk:405", str(f))
    assert capsys.readouterr().out == (
        "no change: drawing.pdf is already attached to WIDGET-A (attachment 159, same name and "
        "size; the content was not compared)\n")
    assert policy.seen == []
    assert c.lists == [("attachment/", {"model_type": "part", "model_id": 405})]


@pytest.mark.parametrize("typed, stored", [
    ("Acme quote 12.pdf", "Acme_quote_12.pdf"),
    ("Drawing (rev B).pdf", "Drawing_rev_B.pdf"),
    ("R&D spec.pdf", "RD_spec.pdf"),
])
def test_a_file_the_server_stored_under_a_cleaned_name_is_not_sent_again(typed, stored, tmp_path,
                                                                         capsys):
    f = tmp_path / typed
    f.write_bytes(b"%PDF")
    c = FakeClient(policy := Recorder(), **{
        "part/405/": PART, "attachment/": [{"pk": 159, "filename": stored}]})
    run(c, "part", "attach", "pk:405", str(f))
    assert capsys.readouterr().out == (
        f"no change: {typed} is already attached to WIDGET-A as {stored} (attachment 159, same "
        "name; the size could not be compared)\n")
    assert policy.seen == []


def test_a_changed_file_under_a_name_already_used_is_refused(tmp_path):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF revision B")
    c = FakeClient(policy := Recorder(), **{
        "part/405/": PART,
        "attachment/": [{"pk": 159, "filename": "drawing.pdf", "file_size": 4}]})
    with pytest.raises(CliError) as e:
        run(c, "part", "attach", "pk:405", str(f))
    assert (str(e.value), e.value.exit_code) == (
        "drawing.pdf is already attached to WIDGET-A with other content (attachment 159 is 4 "
        "bytes, this file 15). Nothing is replaced: give this one another name with --as", 1)
    assert policy.seen == []
    run(c, "part", "attach", "pk:405", str(f), "--as", "drawing-B.pdf")
    assert [given["url"] for _, given in policy.seen] == ["attachment/"]


@pytest.mark.parametrize("name, stored", [
    ("test.txt", "test.txt"), ("r####at.mp4", "rat.mp4"), ("8&&&8.txt", "88.txt"),
    ("../../../win32.dll", "win32.dll"), ("c:\\Users\\alice\\plan.txt", "plan.txt"),
    ("  Test report (final).pdf ", "Test_report_final.pdf"), ("Fish &amp; chips.txt", "Fish__chips.txt"),
    ("Caf\u00e9 menu.pdf", "Caf\u00e9_menu.pdf"), ("a\tb.txt", "ab.txt"), ("###", ""),
])
def test_the_name_the_server_stores_an_upload_under(name, stored):
    assert v.stored_filename(name) == stored


def test_the_plan_names_the_file_and_what_the_server_will_call_it(tmp_path, capsys):
    f = tmp_path / "Acme quote 12.pdf"
    f.write_bytes(b"%PDF")
    run(FakeClient(**{"part/405/": PART}), "part", "attach", "pk:405", str(f))
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  part 405 WIDGET-A: attach Acme quote 12.pdf, stored as Acme_quote_12.pdf")
    run(FakeClient(**{"part/405/": PART}), "part", "attach", "pk:405", str(f), "--as", "q.pdf")
    assert capsys.readouterr().out.splitlines()[0] == "target:  part 405 WIDGET-A: attach q.pdf"


def test_a_name_the_server_cannot_store_is_refused(tmp_path):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    assert refusal("part", "attach", "pk:405", str(f), "--as", "(#)",
                   data={"part/405/": PART}) == (
        "the server keeps nothing of the name '(#)', and refuses a file without one; "
        "upload it under another name")


def test_an_upload_the_server_named_otherwise_is_said(tmp_path, monkeypatch, capsys):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    applied(monkeypatch, "part", "attach", "pk:405", str(f), data={"part/405/": PART},
            answer={"pk": 159, "filename": "drawing_k3J9xQa.pdf"})
    assert capsys.readouterr().err == (
        "warning: the server stored it as drawing_k3J9xQa.pdf, not drawing.pdf, so a "
        "re-run will not find it and will upload it again\n")


def test_the_skip_is_decided_on_every_attachment_or_not_at_all(tmp_path):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    held = [{"pk": n, "filename": f"{n}.pdf"} for n in range(5001)]
    assert refusal("part", "attach", "pk:405", str(f),
                   data={"part/405/": PART, "attachment/": held}) == (
        "GET attachment/: the server holds 5001 records and this command reads at most 5000 "
        "before it decides. Refused, because it would decide on part of them")


def test_what_is_not_a_file_is_refused_before_apply(tmp_path):
    part = {"part/405/": PART}
    assert refusal("part", "attach", "pk:405", str(tmp_path), data=part) == (
        f"attachment {tmp_path} is not a file")
    assert refusal("part", "attach", "pk:405", str(tmp_path / "missing.pdf"), data=part) == (
        f"attachment file {tmp_path / 'missing.pdf'} does not exist")
    (tmp_path / "empty.pdf").touch()
    assert refusal("part", "attach", "pk:405", str(tmp_path / "empty.pdf"), data=part) == (
        "attachment file is empty")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_file_that_cannot_be_read_is_refused_before_apply(tmp_path):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    f.chmod(0)
    assert refusal("part", "attach", "pk:405", str(f), data={"part/405/": PART}) == (
        f"attachment file {f} cannot be read")


def test_a_file_that_will_not_open_is_a_refusal_not_a_traceback(tmp_path, monkeypatch):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    monkeypatch.setattr(Path, "open", mock.Mock(side_effect=PermissionError(13, "Permission denied")))
    with pytest.raises(CliError) as e:
        applied(monkeypatch, "part", "attach", "pk:405", str(f), data={"part/405/": PART})
    assert str(e.value) == f"cannot read {f}: Permission denied; nothing was sent"


def limit(megabytes):
    return {"part/405/": PART, "settings/global/INVENTREE_UPLOAD_MAX_SIZE/": {
        "key": "INVENTREE_UPLOAD_MAX_SIZE", "value": megabytes}}


def test_the_size_limit_is_the_servers_own(tmp_path):
    f = tmp_path / "scan.pdf"
    with f.open("wb") as fo:
        fo.truncate(1024 * 1024 + 1)
    assert refusal("part", "attach", "pk:405", str(f), data=limit("1")) == (
        "attachment is 1048577 bytes; the server takes at most 1 MB (1048576 bytes, its "
        "setting INVENTREE_UPLOAD_MAX_SIZE)")
    with f.open("wb") as fo:
        fo.truncate(1024 * 1024)
    assert sent("part", "attach", "pk:405", str(f), data=limit("1"))[2] == "attachment/"


def test_the_tool_has_no_size_limit_of_its_own_and_says_how_large_a_file_is(tmp_path, capsys):
    f = tmp_path / "scan.pdf"
    with f.open("wb") as fo:
        fo.truncate(51 * 1024 * 1024)
    for data in (limit(100), {"part/405/": PART}):
        assert sent("part", "attach", "pk:405", str(f), data=data)[2] == "attachment/"
        assert capsys.readouterr().out.splitlines()[0] == (
            "target:  part 405 WIDGET-A: attach scan.pdf, file of 53.5 MB")
    # the file of a test result is held to no limit at all by the server
    c = FakeClient(**limit("1"))
    assert common.check_upload(c, f, "scan.pdf", limited=False) is True
    assert c.lists == []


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
                   str(tmp_path / "missing.pdf"), data=TESTED) == (
        f"attachment file {tmp_path / 'missing.pdf'} does not exist")


def test_an_applied_result_sends_its_file(tmp_path, monkeypatch, capsys):
    stored = {"pk": 134, **RESULT, "attachment": "/media/stock/605/trace.pdf"}
    c = applied(monkeypatch, *trace(tmp_path), "--json", data=TESTED, answer=stored)
    assert c.sent == [("POST", "stock/test/", RESULT, {"attachment": ("trace.pdf", b"%PDF")})]
    assert c.logged == [{
        "event": "test.add", "method": "POST", "url": "stock/test/", "payload": RESULT,
        "files": ["trace.pdf"], "before": None, "after": None, "response": stored,
        "result_pks": [134]}]
    assert capsys.readouterr().out.splitlines()[-1] == "applied: pk 134"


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


def test_a_folder_that_is_not_there_is_found_in_the_dry_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for flags in ((), ("--apply",)):
        assert refusal("attachment", "get", "159", "-o", "orders/PO-12/a.pdf", *flags,
                       data={"attachment/159/": attachment()}) == (
            "orders/PO-12/a.pdf cannot be written: orders/PO-12 is not a directory")


def test_an_attachment_saved_before_is_not_fetched_again(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("drawing.pdf").write_bytes(b"%PDF")
    data = {"attachment/159/": attachment(file_size=4)}
    run(FakeClient(**data), "attachment", "get", "159")
    assert capsys.readouterr().out == (
        "no change: drawing.pdf is attachment 159 already (same name and size; the content was "
        "not compared)\n")
    # any other file there stays, as does one under a name given with -o
    exists = "drawing.pdf exists; name another file with -o"
    assert refusal("attachment", "get", "159", "-o", "drawing.pdf", data=data) == exists
    Path("drawing.pdf").write_bytes(b"%PDF 2")
    assert refusal("attachment", "get", "159", data=data) == exists


def test_an_attachment_the_server_sends_as_a_page_is_said_to_be_one(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    c = FakeClient(**{"attachment/159/": attachment()})
    c.apply, c.api = True, mock.Mock()
    c.api.downloadFile.return_value = False
    with pytest.raises(api.ApiError) as e:
        run(c, "attachment", "get", "159", "--apply")
    assert str(e.value) == (
        "download /media/attachments/part/405/drawing.pdf: the server answered with an HTML "
        "page, which is not saved. It is a login page, or the file is itself HTML. Download it "
        "in the web UI")
    assert list(tmp_path.iterdir()) == []


def test_an_attachment_that_is_a_page_by_its_name_is_saved(tmp_path, monkeypatch, capsys):
    """`part attach report.html` takes one, so `attachment get` gives it back."""
    monkeypatch.chdir(tmp_path)
    response = mock.MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.iter_content.return_value = [b"<html>"]
    monkeypatch.setattr(api.requests, "get", mock.Mock(return_value=response))
    c = FakeClient(**{"attachment/159/": attachment(
        filename="results.html", attachment="/media/attachments/part/405/results.html")})
    c.apply = True
    run(c, "attachment", "get", "159", "--apply")
    assert capsys.readouterr().out.splitlines()[-1] == "wrote results.html"
    assert (tmp_path / "results.html").read_bytes() == b"<html>"


def test_the_name_of_an_attachment_cannot_drive_the_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    run(FakeClient(**{"attachment/159/": attachment(filename="a\x1b[2Jb.pdf")}),
        "attachment", "get", "159")
    assert capsys.readouterr().out.splitlines()[0] == (
        "attachment 159 on part 405: a\\x1b[2Jb.pdf -> a\\x1b[2Jb.pdf")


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
    c.api.downloadFile.side_effect = saves
    c.download(url, tmp_path / "a.pdf")
    c.api.downloadFile.assert_called_once_with(url, str(tmp_path / "a.pdf.part"),
                                               overwrite=True)
    assert [p.name for p in tmp_path.iterdir()] == ["a.pdf"]


def test_a_failed_download_does_not_log_the_signature(monkeypatch, tmp_path):
    response = mock.MagicMock(status_code=403)
    response.__enter__.return_value = response
    monkeypatch.setattr(api.requests, "get", mock.Mock(return_value=response))
    with pytest.raises(api.ApiError) as e:
        client(True).download("https://files.example/a.pdf?sig=secret", tmp_path / "a.pdf")
    assert str(e.value) == "download https://files.example/a.pdf: HTTP 403"


def test_a_link_on_a_record_is_listed_by_its_address(capsys):
    """A link has no file name, and `stock show` and `company show` gave
    None for it."""
    link = {"pk": 160, "filename": None, "link": "https://inventree.example/spec",
            "comment": "spec"}
    run(FakeClient(**{"stock/605/": ITEM, "attachment/": [link]}), "stock", "show", "pk:605")
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "attachments (1):", "  160  https://inventree.example/spec  spec"]
    run(FakeClient(**{"company/531/": {"pk": 531, "name": "Globex"}, "attachment/": [link]}),
        "company", "show", "pk:531")
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "attachments (1):", "  160  https://inventree.example/spec  spec", "addresses (0):"]
