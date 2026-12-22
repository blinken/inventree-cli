"""Labels and report PDFs for records other than stock and purchase orders."""

from pathlib import Path

import pytest
from support import Recorder, refusal, sent

from inventree_cli.testing import FakeClient, run

PART = {"pk": 5, "name": "WIDGET-A"}
SO = {"pk": 7, "reference": "SO-0007"}


def templates(*names):
    return [{"pk": i, "name": n, "enabled": True} for i, n in enumerate(names, 1)]


@pytest.mark.parametrize("noun, url, record, model, described", [
    ("part", "part/5/", PART, "part", "part 5 WIDGET-A"),
    ("location", "stock/location/5/", {"pk": 5, "pathstring": "Stores/Shelf"},
     "stocklocation", "Stores/Shelf"),
    ("build", "build/5/", {"pk": 5, "reference": "BO-0005"}, "build", "build BO-0005"),
])
def test_labels_use_the_templates_of_the_record_type(noun, url, record, model, described, capsys):
    c = FakeClient(**{url: record, "label/template/": templates("Small")})
    run(c, noun, "label", "pk:5", "--template", "small")
    assert c.lists[-1] == ("label/template/", {"model_type": model})
    out = capsys.readouterr().out
    assert f"target:  1 label(s), template 'Small': {described}; PDF only\n" in out


def test_a_part_label_request():
    assert sent("part", "label", "pk:5", "--template", "1",
                data={"part/5/": PART, "label/template/": templates("Small")}) == (
        "part.label", "POST", "label/print/",
        {"template": 1, "plugin": "inventreelabel", "items": [5]})


def test_one_label_each():
    assert refusal("part", "label", "pk:5", "pk:5", "--template", "1",
                   data={"part/5/": PART, "label/template/": templates("Small")}) == \
        "part pk 5 given more than once"


@pytest.mark.parametrize("argv, data, template, request_", [
    (("so", "pdf", "pk:7"), {"order/so/7/": SO}, "InvenTree Sales Order",
     ("so.pdf", "salesorder", 7)),
    (("so", "pdf", "pk:7", "--shipment", "1"),
     {"order/so/7/": SO, "order/so/shipment/": [{"pk": 9, "reference": "1"}]},
     "InvenTree Sales Order Shipment", ("so.pdf", "salesordershipment", 9)),
    (("ro", "pdf", "pk:7"), {"order/ro/7/": {"pk": 7, "reference": "RMA-0007"}},
     "InvenTree Return Order", ("ro.pdf", "returnorder", 7)),
    (("build", "pdf", "pk:7"), {"build/7/": {"pk": 7, "reference": "BO-0007"}},
     "InvenTree Build Order", ("build.pdf", "build", 7)),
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
            return {"pk": 3, "complete": True, "output": "/media/data_output/a.pdf"}

        def download(self, url, destination):
            self.saved = (url, destination)

    monkeypatch.chdir(tmp_path)
    c = Rendered(**{"order/so/7/": {"pk": 7, "reference": "SO/0007"},
                    "report/template/": templates("InvenTree Sales Order")})
    run(c, "so", "pdf", "pk:7", "--apply")
    assert c.saved == ("/media/data_output/a.pdf", Path("SalesOrder-SO-0007.pdf"))


def test_an_unknown_report_template_is_refused():
    assert refusal("build", "pdf", "pk:7", data={
        "build/7/": {"pk": 7, "reference": "BO-0007"},
        "report/template/": templates("Traveller")}) == \
        "report template 'InvenTree Build Order' not found; enabled: 'Traveller'"
