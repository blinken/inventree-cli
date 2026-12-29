"""Labels and report PDFs for records other than stock and purchase orders."""

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest
from support import Recorder, applied, lost, refusal, sent

from inventree_cli import ApiError, CliError, common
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
    assert c.lists[-1] == ("label/template/", {"model_type": model, "items": "405"})
    out = capsys.readouterr().out
    assert (f"target:  1 label(s), template 'Small': {described}; PDF only; "
            f"saved as {noun}-labels_405.pdf\n") in out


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
    assert c.lists[-2:] == [("report/template/", {"model_type": model, "items": str(pk)}),
                            ("attachment/", {"model_type": model, "model_id": pk})]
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
    run(c, "po", "pdf", "pk:78", "--attach", "--apply")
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
                                                                 monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    c = applied(monkeypatch, *argv, data={**data, "data-output/142/": RENDERED},
                answer=RENDERING)
    assert c.sent == [request_]
    assert [entry.get("task") for entry in c.logged] == ["waiting", None]
    c.api.downloadFile.assert_called_once_with("/media/data_output/a.pdf", f"{saved}.part",
                                               overwrite=True)
    assert [p.name for p in tmp_path.iterdir()] == [saved]
    assert capsys.readouterr().out.splitlines()[-2:] == ["applied: pk 142", f"wrote {saved}"]


def test_a_render_the_server_has_not_finished_is_not_saved(monkeypatch):
    monkeypatch.setattr(FakeClient, "wait_seconds", 0)
    with pytest.raises(CliError) as e:
        applied(monkeypatch, "so", "pdf", "pk:78",
                data={**REPORT, "data-output/142/": RENDERING}, answer=RENDERING)
    assert str(e.value) == ("report output 142 has no file: the server has not finished it; "
                            "look at `get data-output/142` before printing again")
    assert e.value.exit_code == 3


LABEL = {"part/405/": PART, "label/template/": templates("Small")}
PRINT = ("part", "label", "pk:405", "--template", "Small", "--printer", "LABEL-1")


def cups(monkeypatch, lpstat=None, lp=None):
    """Stand-ins for the two commands of CUPS, the Unix printing system.
    Each is what the command does: an exception, or (exit status, stdout,
    stderr). The calls made are returned."""
    calls = []

    def run_(argv, **kw):
        calls.append(argv)
        does = {"lpstat": lpstat, "lp": lp}[argv[0]]
        if isinstance(does, Exception):
            raise does
        status, out, err = does
        if status and kw.get("check"):
            raise subprocess.CalledProcessError(status, argv)
        return subprocess.CompletedProcess(argv, status, out, err)

    monkeypatch.setattr(common.subprocess, "run", run_)
    return calls


def test_a_printer_is_refused_where_the_print_system_is_missing(monkeypatch):
    cups(monkeypatch, lpstat=FileNotFoundError(2, "No such file or directory", "lpstat"))
    assert refusal(*PRINT, data=LABEL) == (
        "--printer needs the CUPS commands lpstat and lp on this machine, and lpstat cannot "
        "be run (No such file or directory)")


def test_a_print_system_that_cannot_list_its_queues_says_so(monkeypatch):
    cups(monkeypatch, lpstat=(1, "", "lpstat: Scheduler is not running\n"))
    assert refusal(*PRINT, data=LABEL) == (
        "cannot tell whether 'LABEL-1' is a print queue: lpstat failed (lpstat: Scheduler is "
        "not running)")


def test_a_printer_that_is_no_queue_is_refused(monkeypatch):
    cups(monkeypatch, lpstat=(0, "OFFICE-1\nLABEL-2\n", ""))
    assert refusal(*PRINT, data=LABEL) == (
        "printer 'LABEL-1' is not a CUPS queue; available: OFFICE-1, LABEL-2")


def test_a_label_is_printed_from_the_saved_file(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    calls = cups(monkeypatch, lpstat=(0, "LABEL-1\n", ""),
                 lp=(0, "request id is LABEL-1-42 (1 file(s))\n", ""))
    applied(monkeypatch, *PRINT, data=LABEL, answer=RENDERED)
    assert calls == [["lpstat", "-e"], ["lp", "-d", "LABEL-1", "--", "part-labels_405.pdf"]]
    out, err = capsys.readouterr()
    assert out.splitlines()[0] == (
        "target:  1 label(s), template 'Small': part 405 WIDGET-A; print on LABEL-1; "
        "saved as part-labels_405.pdf")
    assert out.splitlines()[-1] == "wrote part-labels_405.pdf"
    assert err == "request id is LABEL-1-42 (1 file(s))\n"


@pytest.mark.parametrize("lp, reason", [
    ((1, "", ""), "exit status 1"),
    (FileNotFoundError(2, "No such file or directory", "lp"), "No such file or directory"),
])
def test_a_label_that_did_not_print_is_said_to_be_saved(lp, reason, monkeypatch, tmp_path,
                                                        capsys):
    monkeypatch.chdir(tmp_path)
    cups(monkeypatch, lpstat=(0, "LABEL-1\n", ""), lp=lp)
    with pytest.raises(ApiError) as e:
        applied(monkeypatch, *PRINT, data=LABEL, answer=RENDERED)
    assert str(e.value) == (
        f"the label is saved as part-labels_405.pdf but was not printed: lp failed ({reason}). "
        "Print that file by hand; do not render it again")
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "applied: pk 142", "wrote part-labels_405.pdf"]


def listing(capsys, *flags, data=LABEL):
    run(FakeClient(**data), "part", "label", "pk:405", *flags)
    return capsys.readouterr().out


def test_the_template_listing_honours_json_and_wide(capsys):
    long = "A label for the small parts drawer, second version"
    data = {"part/405/": PART, "label/template/": [
        {"pk": 1, "name": long, "enabled": True, "width": 50, "height": 20}]}
    assert listing(capsys, data=data).splitlines() == [
        "pk  name                                      enabled  width  height",
        "1   A label for the small parts drawer, sec…  yes      50     20"]
    assert listing(capsys, "--wide", data=data).splitlines()[1] == f"1   {long}  yes      50     20"
    assert json.loads(listing(capsys, "--json", data=data)) == data["label/template/"]


def test_the_template_listing_is_of_those_that_fit_the_records():
    c = FakeClient(**{"part/405/": PART, "part/406/": {"pk": 406, "name": "WIDGET-B"}})
    run(c, "part", "label", "pk:405", "pk:406")
    assert c.lists[-1] == ("label/template/", {"model_type": "part", "items": "405,406"})


@pytest.mark.parametrize("flags, named", [
    (("--printer", "LABEL-1"), "--printer"), (("-o", "x.pdf"), "--output"),
    (("--printer", "LABEL-1", "-o", "x.pdf"), "--printer and --output"),
])
def test_a_listing_is_not_taken_for_a_print(flags, named, monkeypatch):
    cups(monkeypatch)
    assert refusal("part", "label", "pk:405", *flags, "--apply", data=LABEL) == (
        f"{named} given without --template, which names the label to render; without it "
        "the templates are only listed")


def test_an_output_path_is_checked_before_the_server_renders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("kept.pdf").write_text("mine")
    Path("folder").mkdir()
    for argv, data in [(("so", "pdf", "pk:78"), REPORT),
                       (("part", "label", "pk:405", "--template", "Small"), LABEL)]:
        assert refusal(*argv, "-o", "kept.pdf", data=data) == \
            "kept.pdf exists; name another file with -o"
        assert refusal(*argv, "-o", "folder", data=data) == \
            "folder is a directory; name the file to write with -o"
        assert refusal(*argv, "-o", "missing/x.pdf", data=data) == \
            "missing/x.pdf cannot be written: missing is not a directory"
        assert refusal(*argv, "-o", "x" * 247 + ".pdf", data=data) == (
            "the file name given with -o is 251 bytes long; the most that can be saved "
            "is 250")
    assert Path("kept.pdf").read_text() == "mine"


@pytest.mark.parametrize("argv, data, target", [
    (("so", "pdf", "pk:78"), REPORT,
     "SO SO-0016: PDF on template 'InvenTree Sales Order'; not attached to the order; {} "
     "SalesOrder-SO-0016.pdf"),
    (("part", "label", "pk:405", "--template", "Small"), LABEL,
     "1 label(s), template 'Small': part 405 WIDGET-A; PDF only; {} part-labels_405.pdf"),
])
def test_the_plan_names_the_file_and_says_when_it_replaces_one(argv, data, target, tmp_path,
                                                              monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    run(FakeClient(**data), *argv)
    assert capsys.readouterr().out.splitlines()[0] == "target:  " + target.format("saved as")
    Path(target.rsplit(" ", 1)[1]).write_text("an earlier print")
    run(FakeClient(**data), *argv)
    assert capsys.readouterr().out.splitlines()[0] == "target:  " + target.format("replaces")


def test_a_long_list_of_labels_gets_a_name_a_file_system_takes(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    parts = {f"part/{pk}/": {"pk": pk, "name": f"WIDGET-{pk}"} for pk in range(10000, 10046)}
    refs = [f"pk:{pk}" for pk in range(10000, 10046)]
    c = FakeClient(**parts, **{"label/template/": templates("Small")})
    run(c, "part", "label", *refs[:39], "--template", "Small")
    assert capsys.readouterr().out.splitlines()[0].endswith(
        "; saved as part-labels_" + "-".join(str(pk) for pk in range(10000, 10039)) + ".pdf")
    run(c, "part", "label", *refs, "--template", "Small")
    assert capsys.readouterr().out.splitlines()[0].endswith(
        "; saved as part-labels_10000-and-45-more.pdf")


def test_a_report_says_where_it_was_saved_and_logs_what_the_server_attached(monkeypatch,
                                                                           tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    copy = {"pk": 163, "filename": "SalesOrder-SO-0016.pdf"}
    c = applied(monkeypatch, "so", "pdf", "pk:78", data={**REPORT, "attachment/": [{"pk": 159}]},
                answer=RENDERED, after={"attachment/": [{"pk": 159}, copy]})
    assert c.logged[-1]["created"] == [copy]
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "applied: pk 142; new pk 163", "wrote SalesOrder-SO-0016.pdf"]


def test_a_report_step_hands_back_the_saved_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = []
    held = common.pdf
    monkeypatch.setattr(common, "pdf", lambda *args, **kw: seen.append(held(*args, **kw)))
    run(FakeClient(**REPORT), "so", "pdf", "pk:78")
    applied(monkeypatch, "so", "pdf", "pk:78", data=REPORT, answer=RENDERED)
    assert seen == [None, Path("SalesOrder-SO-0016.pdf")]


def test_a_label_and_an_upload_pass_on_what_the_policy_is_to_be_told(tmp_path):
    policy = Recorder()
    c = FakeClient(policy, **LABEL)
    c.args = argparse.Namespace(noun="part", verb="label", template="Small", printer=None,
                                output=None, file=str(tmp_path / "a.pdf"), upload_name=None,
                                comment="", json=False, wide=False)
    (tmp_path / "a.pdf").write_bytes(b"%PDF")
    common.label(c, c.args, "part", [PART], lambda p: p["name"], "part", context={"part": PART})
    common.attach(c, c.args, "part", 405, "part WIDGET-A", context={"part": PART})
    assert [(given["url"], given["part"]) for _, given in policy.seen] == [
        ("label/print/", PART), ("attachment/", PART)]


# -- the copy of a report on the record --------------------------------------------

BUILD = {"pk": 78, "reference": "BO-0022"}
SHIPPED = {"order/so/78/": SO, "order/so/shipment/": [{"pk": 92, "reference": "1"}]}


def report(name, attaches=False):
    return {"report/template/": [{"pk": 1, "name": name, "enabled": True,
                                  "attach_to_model": attaches}]}


def answers(payload):
    return RENDERED if "template" in payload else {"pk": 164}


def plan(capsys):
    return [line for line in capsys.readouterr().out.splitlines()
            if line.startswith(("target:", "file:", "applied:", "wrote", "attached"))]


@pytest.mark.parametrize("argv, data, model, pk, label, stem, record", [
    (("so", "pdf", "pk:78"), {"order/so/78/": SO, **report("InvenTree Sales Order")},
     "salesorder", 78, "SO SO-0016", "SalesOrder-SO-0016", "order"),
    (("so", "pdf", "pk:78", "--shipment", "1"),
     {**SHIPPED, **report("InvenTree Sales Order Shipment")},
     "salesordershipment", 92, "SO SO-0016 shipment 1", "Shipment-SO-0016-1", "shipment"),
    (("build", "pdf", "pk:78"), {"build/78/": BUILD, **report("InvenTree Build Order")},
     "build", 78, "build BO-0022", "Build-BO-0022", "build"),
])
def test_a_copy_is_put_on_the_record_only_when_asked(argv, data, model, pk, label, stem, record,
                                                     monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    today = dt.date.today().isoformat()
    monkeypatch.setattr(FakeClient, "download",
                        lambda self, url, destination: destination.write_bytes(b"%PDF"))
    template = data["report/template/"][0]["name"]
    run(FakeClient(**data), *argv)
    assert plan(capsys) == [
        f"target:  {label}: PDF on template {template!r}; not attached to the {record}; saved "
        f"as {stem}.pdf"]
    c = applied(monkeypatch, *argv, data=data, answer=answers)
    assert [request[1] for request in c.sent] == ["report/print/"]
    named = label.split(" ", 1)[1]  # the reference alone
    assert capsys.readouterr().err == (
        f"note: no copy is attached to {named}; --attach adds one\n")

    upload = {"model_type": model, "model_id": pk,
              "comment": f"{record.capitalize()} as rendered {today}"}
    policy = Recorder()
    Path(f"{stem}.pdf").unlink()
    run(FakeClient(policy, **data), *argv, "--attach")
    assert [(event, given["url"]) for event, given in policy.seen] == [
        (f"{argv[0]}.pdf", "report/print/"), (f"{argv[0]}.pdf", "attachment/")]
    assert plan(capsys) == [
        f"target:  {label}: PDF on template {template!r}; saved as {stem}.pdf",
        f"target:  {label}: attach the PDF as {stem}_{today}.pdf, unless the server has "
        "attached a copy itself",
        f"file:    attachment = {stem}_{today}.pdf"]
    c = applied(monkeypatch, *argv, "--attach", data=data, answer=answers)
    assert c.sent[1:] == [("POST", "attachment/", upload,
                           {"attachment": (f"{stem}_{today}.pdf", b"%PDF")})]
    assert capsys.readouterr().err == ""


def test_a_look_for_the_copy_that_fails_matters_only_where_one_is_asked_for(monkeypatch,
                                                                            tmp_path, capsys):
    """With --attach it decides whether the file is uploaded."""
    monkeypatch.chdir(tmp_path)
    data = {"order/so/78/": SO, **report("InvenTree Sales Order")}
    given = {"data": data, "answer": RENDERED, "after": {"attachment/": lost("attachment/")}}
    applied(monkeypatch, "so", "pdf", "pk:78", **given)
    out, err = capsys.readouterr()
    assert (out.splitlines()[-1], err) == (
        "wrote SalesOrder-SO-0016.pdf", "note: the attachments of SO-0016 could not be read again "
        "(GET attachment/: HTTP 502: Bad Gateway); what was sent stands\n")
    with pytest.raises(CliError) as e:
        applied(monkeypatch, "so", "pdf", "pk:78", "--attach", "-o", "again.pdf", **given)
    assert str(e.value) == "GET attachment/: HTTP 502: Bad Gateway"


@pytest.mark.parametrize("flags, last", [
    ((), "wrote SalesOrder-SO-0016.pdf"),
    (("--attach",), "attached to SO-0016 by the server: attachment 163")])
def test_a_copy_the_server_attached_is_not_attached_again(flags, last, monkeypatch, tmp_path,
                                                          capsys):
    monkeypatch.chdir(tmp_path)
    data = {"order/so/78/": SO, **report("InvenTree Sales Order", attaches=True),
            "attachment/": [{"pk": 159}]}
    c = applied(monkeypatch, "so", "pdf", "pk:78", *flags, data=data, answer=RENDERED,
                after={"attachment/": [{"pk": 159}, {"pk": 163}]})
    assert [request[1] for request in c.sent] == ["report/print/"]
    out, err = capsys.readouterr()
    assert (out.splitlines()[0], out.splitlines()[-1], err) == (
        "target:  SO SO-0016: PDF on template 'InvenTree Sales Order'; saved as "
        "SalesOrder-SO-0016.pdf", last, "")


def test_a_caller_that_picks_the_template_sees_to_the_copy_itself(capsys):
    c = FakeClient(**REPORT)
    c.args = argparse.Namespace(noun="so", verb="pdf", template=None, output=None, attach=True)
    tpl = common.report_template(c, c.args, "salesorder", 78, "InvenTree Sales Order")
    common.pdf(c, c.args, "salesorder", 78, "InvenTree Sales Order", "SO SO-0016", "so", {},
               tpl=tpl)
    assert plan(capsys) == [
        "target:  SO SO-0016: PDF on template 'InvenTree Sales Order'; saved as so.pdf"]


def test_the_note_names_the_record_as_the_caller_does(tmp_path, monkeypatch, capsys):
    class Rendered(FakeClient):
        def write(self, *args, **kw):
            return RENDERED

        def download(self, url, destination):
            pass

    monkeypatch.chdir(tmp_path)
    c = Rendered(**REPORT)
    c.args = argparse.Namespace(noun="so", verb="pdf", template=None, output=None, attach=False)
    common.pdf(c, c.args, "salesorder", 78, "InvenTree Sales Order", "SO SO-0016 (Acme)", "so",
               {}, name="SO-0016")
    assert capsys.readouterr().err == (
        "note: no copy is attached to SO-0016; --attach adds one\n")


def test_a_pdf_that_will_not_open_again_is_not_said_to_be_unsent(tmp_path):
    with pytest.raises(CliError) as e, common.opened(tmp_path / "x.pdf",
                                                     "the order is rendered, but not attached"):
        pass
    assert str(e.value) == (f"cannot read {tmp_path / 'x.pdf'}: No such file or directory; the "
                            "order is rendered, but not attached")
