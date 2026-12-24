"""Labels and report PDFs for records other than stock and purchase orders."""

from pathlib import Path

import pytest
from support import Recorder, applied, refusal, sent

from inventree_cli import CliError
from inventree_cli.testing import FakeClient, run

PART = {"pk": 405, "name": "WIDGET-A"}
SO = {"pk": 78, "reference": "SO-0016"}


def templates(*names):
    return [{"pk": i, "name": n, "enabled": True} for i, n in enumerate(names, 1)]


@pytest.mark.parametrize("noun, url, record, model, described", [
    ("part", "part/405/", PART, "part", "part 405 WIDGET-A"),
    ("location", "stock/location/405/", {"pk": 405, "pathstring": "Stores/Shelf"},
     "stocklocation", "Stores/Shelf"),
    ("build", "build/405/", {"pk": 405, "reference": "BO-0018"}, "build", "build BO-0018"),
])
def test_labels_use_the_templates_of_the_record_type(noun, url, record, model, described, capsys):
    c = FakeClient(**{url: record, "label/template/": templates("Small")})
    run(c, noun, "label", "pk:405", "--template", "small")
    assert c.lists[-1] == ("label/template/", {"model_type": model})
    out = capsys.readouterr().out
    assert f"target:  1 label(s), template 'Small': {described}; PDF only\n" in out


def test_a_part_label_request():
    assert sent("part", "label", "pk:405", "--template", "1",
                data={"part/405/": PART, "label/template/": templates("Small")}) == (
        "part.label", "POST", "label/print/",
        {"template": 1, "plugin": "inventreelabel", "items": [405]})


def test_one_label_each():
    assert refusal("part", "label", "pk:405", "pk:405", "--template", "1",
                   data={"part/405/": PART, "label/template/": templates("Small")}) == \
        "part pk 405 given more than once"


@pytest.mark.parametrize("argv, data, template, request_", [
    (("so", "pdf", "pk:78"), {"order/so/78/": SO}, "InvenTree Sales Order",
     ("so.pdf", "salesorder", 78)),
    (("so", "pdf", "pk:78", "--shipment", "1"),
     {"order/so/78/": SO, "order/so/shipment/": [{"pk": 92, "reference": "1"}]},
     "InvenTree Sales Order Shipment", ("so.pdf", "salesordershipment", 92)),
    (("ro", "pdf", "pk:78"), {"order/ro/78/": {"pk": 78, "reference": "RMA-0021"}},
     "InvenTree Return Order", ("ro.pdf", "returnorder", 78)),
    (("build", "pdf", "pk:78"), {"build/78/": {"pk": 78, "reference": "BO-0022"}},
     "InvenTree Build Order", ("build.pdf", "build", 78)),
])
def test_a_report_uses_the_default_template_for_the_record(argv, data, template, request_):
    event, model, pk = request_
    policy = Recorder()
    c = FakeClient(policy, **data, **{"report/template/": templates("Other", template)})
    run(c, *argv)
    assert c.lists[-1] == ("report/template/", {"model_type": model})
    seen_event, given = policy.seen[0]
    assert (seen_event, given["method"], given["url"], given["payload"]) == (
        event, "POST", "report/print/", {"template": 2, "items": [pk]})


def test_an_applied_report_is_saved_under_a_safe_name(tmp_path, monkeypatch):
    class Rendered(FakeClient):
        def write(self, method, url, payload, **kw):
            super().write(method, url, payload, **kw)
            return {"pk": 142, "complete": True, "output": "/media/data_output/a.pdf"}

        def download(self, url, destination):
            self.saved = (url, destination)

    monkeypatch.chdir(tmp_path)
    c = Rendered(**{"order/so/78/": {"pk": 78, "reference": "SO/0016"},
                    "report/template/": templates("InvenTree Sales Order")})
    run(c, "so", "pdf", "pk:78", "--apply")
    assert c.saved == ("/media/data_output/a.pdf", Path("SalesOrder-SO-0016.pdf"))


def test_an_unknown_report_template_is_refused():
    assert refusal("build", "pdf", "pk:78", data={
        "build/78/": {"pk": 78, "reference": "BO-0022"},
        "report/template/": templates("Traveller")}) == \
        "report template 'InvenTree Build Order' not found; enabled: 'Traveller'"


def test_the_copy_attached_to_an_order_is_told_which_order(tmp_path, monkeypatch):
    contexts = []

    class Rendered(FakeClient):
        def write(self, method, url, payload, **kw):
            contexts.append((url, kw.get("context")))
            super().write(method, url, payload, **kw)
            return {"pk": 142, "complete": True, "output": "/media/data_output/a.pdf"}

        def download(self, url, destination):
            destination.write_bytes(b"%PDF")

    monkeypatch.chdir(tmp_path)
    order = {"pk": 78, "reference": "PO-0010"}
    c = Rendered(**{"order/po/78/": order,
                    "report/template/": templates("InvenTree Purchase Order")})
    run(c, "po", "pdf", "pk:78", "--apply")
    assert contexts == [("report/print/", {"po": order}), ("attachment/", {"po": order})]


RENDERING = {"pk": 142, "complete": False, "output": None, "errors": None}
RENDERED = {**RENDERING, "complete": True, "output": "/media/data_output/a.pdf"}
REPORT = {"order/so/78/": SO, "report/template/": templates("InvenTree Sales Order")}


@pytest.mark.parametrize("argv, data, request_, saved", [
    (("so", "pdf", "pk:78"), REPORT,
     ("POST", "report/print/", {"template": 1, "items": [78]}, {}), "SalesOrder-SO-0016.pdf"),
    (("part", "label", "pk:405", "--template", "Small"),
     {"part/405/": PART, "label/template/": templates("Small")},
     ("POST", "label/print/", {"template": 1, "plugin": "inventreelabel", "items": [405]}, {}),
     "part-labels_405.pdf"),
])
def test_an_applied_render_is_saved_once_the_server_has_finished(argv, data, request_, saved,
                                                                 monkeypatch, capsys):
    c = applied(monkeypatch, *argv, data={**data, "data-output/142/": RENDERED},
                answer=RENDERING)
    assert c.sent == [request_]
    assert [entry.get("task") for entry in c.logged] == ["waiting", None]
    c.api.downloadFile.assert_called_once_with("/media/data_output/a.pdf", saved,
                                               overwrite=True)
    assert capsys.readouterr().out.splitlines()[-2:] == ["applied: pk 142", f"wrote {saved}"]


def test_a_render_the_server_has_not_finished_is_not_saved(monkeypatch):
    monkeypatch.setattr(FakeClient, "wait_seconds", 0)
    with pytest.raises(CliError) as e:
        applied(monkeypatch, "so", "pdf", "pk:78",
                data={**REPORT, "data-output/142/": RENDERING}, answer=RENDERING)
    assert str(e.value) == ("report output 142 has no file: the server has not finished it, "
                            "so check before printing again")
