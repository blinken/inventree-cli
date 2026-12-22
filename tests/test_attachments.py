"""Attachments: listing by noun, uploading to a part, and saving one locally."""

from pathlib import Path
from unittest import mock

import pytest
from support import refusal, sent

from inventree_cli import api
from inventree_cli.testing import FakeClient, run

from test_client_write import client

PART = {"pk": 5, "name": "WIDGET-A"}


@pytest.mark.parametrize("noun, url, record, model, header", [
    ("part", "part/5/", PART, "part", "part 5 WIDGET-A"),
    ("stock", "stock/5/", {"pk": 5, "serial": "S1", "part_detail": {"name": "WIDGET-A"}},
     "stockitem", None),
    ("company", "company/5/", {"pk": 5, "name": "Acme"}, "company", "company 5 Acme"),
    ("po", "order/po/5/", {"pk": 5, "reference": "PO-0005", "supplier_name": "Acme",
                           "status_text": "Placed"}, "purchaseorder",
     "PO PO-0005 (Acme, Placed)"),
    ("so", "order/so/5/", {"pk": 5, "reference": "SO-0005"}, "salesorder", "SO SO-0005"),
    ("ro", "order/ro/5/", {"pk": 5, "reference": "RMA-0005"}, "returnorder", "RO RMA-0005"),
    ("build", "build/5/", {"pk": 5, "reference": "BO-0005"}, "build", "build BO-0005"),
])
def test_each_noun_lists_its_own_attachments(noun, url, record, model, header, capsys):
    c = FakeClient(**{url: record})
    run(c, noun, "attachments", "pk:5")
    assert c.lists == [("attachment/", {"model_type": model, "model_id": 5})]
    if header:
        assert capsys.readouterr().out.splitlines()[0] == header


def test_the_listing_shows_files_and_links(capsys):
    c = FakeClient(**{"part/5/": PART, "attachment/": [
        {"pk": 1, "filename": "drawing.pdf", "file_size": 2048, "upload_date": "2026-12-01",
         "comment": "rev B"},
        {"pk": 2, "filename": None, "link": "https://inventree.example/doc",
         "upload_date": "2026-12-02", "comment": ""}]})
    run(c, "part", "attachments", "pk:5")
    assert [line.split() for line in capsys.readouterr().out.splitlines()[-2:]] == [
        ["1", "drawing.pdf", "2048", "2026-12-01", "rev", "B"],
        ["2", "https://inventree.example/doc", "2026-12-02"]]


def test_a_file_is_attached_to_a_part(tmp_path):
    f = tmp_path / "drawing.pdf"
    f.write_bytes(b"%PDF")
    assert sent("part", "attach", "pk:5", str(f), "--comment", "rev B",
                data={"part/5/": PART}) == (
        "part.attach", "POST", "attachment/",
        {"model_type": "part", "model_id": 5, "comment": "rev B"})


def attachment(**over):
    return {"pk": 9, "model_type": "part", "model_id": 5, "filename": "drawing.pdf",
            "attachment": "/media/attachments/part/5/drawing.pdf", **over}


def test_saving_an_attachment_writes_nothing_without_apply(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    run(FakeClient(**{"attachment/9/": attachment()}), "attachment", "get", "9")
    assert capsys.readouterr().out == (
        "attachment 9 on part 5: drawing.pdf -> drawing.pdf\n"
        "dry run; re-run with --apply to write the file\n")
    assert list(tmp_path.iterdir()) == []


def test_apply_downloads_the_file(tmp_path, capsys):
    class Saving(FakeClient):
        def download(self, url, destination):
            self.saved = (url, destination)

    out = tmp_path / "copy.pdf"
    c = Saving(**{"attachment/9/": attachment()})
    c.apply = True
    run(c, "attachment", "get", "9", "-o", str(out), "--apply")
    assert c.saved == ("/media/attachments/part/5/drawing.pdf", out)


@pytest.mark.parametrize("record, message", [
    (None, "attachment pk 9 not found"),
    (attachment(attachment=None, link="https://inventree.example/doc"),
     "attachment 9 is a link, not a file: https://inventree.example/doc"),
])
def test_what_cannot_be_saved(record, message):
    assert refusal("attachment", "get", "9", data={"attachment/9/": record}) == message


def test_an_existing_file_is_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("drawing.pdf").write_text("mine")
    assert refusal("attachment", "get", "9", data={"attachment/9/": attachment()}) == \
        "drawing.pdf exists; name another file with -o"


@pytest.mark.parametrize("name, saved_as", [
    ("../../.bashrc", "bashrc"), (".envrc", "envrc"), ("", "attachment-9"), ("..", "attachment-9"),
])
def test_the_server_cannot_choose_where_a_file_lands(name, saved_as, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    run(FakeClient(**{"attachment/9/": attachment(filename=name)}), "attachment", "get", "9")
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
