"""Locations and project codes: where a new location goes, moves in the
tree, and lists on a site with more places than one read holds."""

import json

import pytest

from inventree_cli import common
from inventree_cli.testing import FakeClient, refused, run

from support import Recorder, applied, refusal, sent

STORES = {"pk": 201, "name": "Stores", "pathstring": "Stores", "parent": None,
          "description": "", "structural": True, "external": False, "location_type": None,
          "items": 12, "sublocations": 3}
SHELF = {"pk": 203, "name": "Shelf", "pathstring": "Stores/Shelf", "parent": 201,
         "description": "Resistors 10k", "structural": False, "external": False,
         "location_type": 21, "items": 4, "sublocations": 2}
YARD = {**STORES, "pk": 202, "name": "Yard", "pathstring": "Yard", "structural": False}
TYPES = [{"pk": 21, "name": "Shelf"}, {"pk": 22, "name": "Drawer"}]


def tree(*places):
    """The server's list: the places under one, at the top, or of a name."""
    def answer(parent=None, top_level=None, name=None):
        return [p for p in places if (name is None or p["name"] == name)
                and (top_level is None or p["parent"] is None)
                and (parent is None or p["parent"] == parent)]
    return {"stock/location/": answer, "stock/location-type/": TYPES,
            **{f"stock/location/{p['pk']}/": p for p in places}}


SITE = tree(STORES, SHELF, YARD)
CREATE = ("location", "create", "--name")


# -- create ------------------------------------------------------------------------

@pytest.mark.parametrize("flags, payload, target, context", [
    (["--parent", "Stores/Shelf"], {"parent": 203}, "under Stores/Shelf",
     {"location": SHELF}),
    (["--top-level"], {"parent": None}, "at the top level", {}),
    (["--like", "Stores/Shelf"],
     {"parent": 201, "structural": False, "external": False, "location_type": 21},
     "under Stores, as Shelf", {"like": SHELF}),
    # what is given goes before the server's default, and before what is copied
    (["--parent", "Stores", "--type", "drawer", "--structural"],
     {"parent": 201, "structural": True, "location_type": 22}, "under Stores",
     {"location": STORES}),
    (["--like", "Yard", "--type", "Drawer", "--external"],
     {"parent": None, "structural": False, "external": True, "location_type": 22},
     "at the top level, as Yard", {"like": YARD}),
    (["--like", "Stores", "--no-structural"],
     {"parent": None, "structural": False, "external": False, "location_type": None},
     "at the top level, as Stores", {"like": STORES}),
])
def test_a_location_is_created_beside_one_under_one_or_at_the_top(flags, payload, target,
                                                                  context, capsys):
    policy = Recorder()
    run(FakeClient(policy, **SITE), *CREATE, "Bin 1", *flags)
    (event, given), = policy.seen
    assert (event, given["method"], given["url"], given["payload"]) == (
        "location.create", "POST", "stock/location/",
        {"name": "Bin 1", "description": "", **payload})
    assert {k: v for k, v in given.items()
            if k not in ("client", "args", "method", "url", "payload", "lifted")} == context
    assert capsys.readouterr().out.splitlines()[0] == f"target:  new location 'Bin 1' {target}"


def test_only_the_places_beside_a_new_location_are_read():
    for flags, asked in [(["--parent", "pk:203"], {"parent": 203}),
                         (["--like", "pk:203"], {"parent": 201}),
                         (["--top-level"], {"top_level": "true"})]:
        c = FakeClient(**SITE)
        run(c, *CREATE, "Bin 1", *flags)
        assert c.lists == [("stock/location/", asked)]


@pytest.mark.parametrize("flags, message", [
    ([], "one of the arguments --like --parent --top-level is required"),
    (["--like", "Yard", "--parent", "Stores"],
     "argument --parent: not allowed with argument --like"),
    (["--parent", "Stores", "--top-level"],
     "argument --top-level: not allowed with argument --parent"),
])
def test_a_new_location_is_placed_in_one_way(flags, message, capsys):
    with pytest.raises(SystemExit):
        run(FakeClient(**SITE), *CREATE, "Bin 1", *flags)
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"inventree-cli location create: error: {message}")


@pytest.mark.parametrize("argv, message", [
    ((*CREATE, "stores", "--top-level"), "location Stores already exists (pk 201)"),
    ((*CREATE, "Shelf", "--parent", "Stores", "--description", "Resistors 10k"),
     "location Stores/Shelf is already there as asked (pk 203)"),
    ((*CREATE, "Shelf", "--parent", "Stores"),
     "location Stores/Shelf already exists (pk 203)"),
    ((*CREATE, "Bin 1", "--top-level", "--type", "Rack"),
     "location type 'Rack' matches 0 types"),
    ((*CREATE, "Bin 1", "--top-level", "--type", " "), "--type is empty"),
])
def test_a_location_that_is_not_created(argv, message):
    assert refusal(*argv, data=SITE) == message


# -- set ---------------------------------------------------------------------------

def test_a_location_is_moved_and_the_target_says_how_much_goes_with_it(capsys):
    assert sent("location", "set", "Stores/Shelf", "--parent", "Yard", data=SITE) == (
        "location.set", "PATCH", "stock/location/203/", {"parent": 202})
    assert capsys.readouterr().out.splitlines()[1] == (
        "target:  location Stores/Shelf: parent; it moves from under Stores to under Yard with "
        "2 sub-location(s) and 4 stock item(s)")


def test_a_location_is_moved_to_the_top_level(monkeypatch, capsys):
    after = {**SHELF, "parent": None, "pathstring": "Shelf"}
    c = applied(monkeypatch, "location", "set", "pk:203", "--top-level", data=SITE,
                answer=after)
    assert c.sent == [("PATCH", "stock/location/203/", {"parent": None}, {})]
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [
        "parent: 201 -> None",
        "target:  location Stores/Shelf: parent; it moves from under Stores to the top level "
        "with 2 sub-location(s) and 4 stock item(s)"]
    run(FakeClient(**SITE), "location", "set", "Yard", "--top-level")
    assert capsys.readouterr().out == "no change: location Yard already reads as given\n"
    # a name in use at the top, which the server would refuse
    clash = {**SHELF, "pk": 209, "name": "yard", "pathstring": "Stores/yard"}
    assert refusal("location", "set", "pk:209", "--top-level",
                   data=tree(STORES, YARD, clash)) == "location Yard already exists (pk 202)"


def test_a_change_that_moves_nothing_reads_no_other_place(capsys):
    c = FakeClient(**SITE)
    run(c, "location", "set", "pk:203", "--description", "Capacitors")
    assert c.lists == []
    assert capsys.readouterr().out.splitlines()[1] == (
        "target:  location Stores/Shelf: description")


@pytest.mark.parametrize("place, path", [
    ({"parent": None, "name": "Yard", "pathstring": "Yard"}, None),
    ({"parent": 201, "name": "Shelf", "pathstring": "Stores/Shelf"}, "Stores"),
    ({"parent": 201, "name": "B/C", "pathstring": "A/B/C"}, "A"),
    ({"parent": 201, "pathstring": "A/B/C"}, "A/B"),
    ({"parent": 201, "name": "Shelf"}, "pk 201"),
])
def test_the_path_of_the_place_above(place, path):
    assert common.above(place) == path


# -- list --------------------------------------------------------------------------

MANY = [{**SHELF, "pk": 1000 + n, "name": f"Bin {n}", "pathstring": f"Stores/Bin {n}"}
        for n in range(620)]


class Server(FakeClient):
    """Sends no more rows than a list asks for, as a server does, and
    counts them all."""

    def _rows(self, url, limit, params, whole=False):
        rows = self._answer(url, params, [])
        self.lists.append((url, params))
        return rows[:limit], len(rows)

    def list(self, url, /, limit=200, **params):
        return super(FakeClient, self).list(url, limit=limit, **params)


@pytest.mark.parametrize("noun, url, order, rows", [
    ("location", "stock/location/", {"ordering": "pathstring"}, MANY),
    ("project", "project-code/", {}, [{"pk": n, "code": f"Bin {n}"} for n in range(620)]),
])
def test_a_list_shows_500_or_what_limit_says(noun, url, order, rows, capsys):
    def shown(*flags):
        c = Server(**{url: rows})
        run(c, noun, "list", *flags)
        out, err = capsys.readouterr()
        return c.lists, out, err
    lists, out, err = shown()
    assert (lists, len(out.splitlines()), err) == (
        [(url, order)], 501, "warning: 620 results, showing 500 (raise --limit)\n")
    _, out, err = shown("--limit", "5")
    assert (len(out.splitlines()), err) == (
        6, "warning: 620 results, showing 5 (raise --limit)\n")
    # the server's search finds more than the text looked for; every hit is read
    lists, out, err = shown("--search", "BIN", "--limit", "3")
    assert (lists, len(out.splitlines()), err) == (
        [(url, {"search": "BIN", **order})], 4,
        "warning: 620 results, showing 3 (raise --limit)\n")
    _, out, err = shown("--search", "bin 61")
    assert (len(out.splitlines()), err) == (12, "")
    # with --json and no limit nothing is left out
    _, out, err = shown("--search", "bin", "--json")
    assert (len(json.loads(out)), err) == (620, "")


# -- project codes -----------------------------------------------------------------

def test_a_project_code_needs_no_description(capsys):
    assert sent("project", "create", "--code", "P-1") == (
        "project.create", "POST", "project-code/", {"code": "P-1"})
    assert capsys.readouterr().out.splitlines()[0] == (
        "target:  new project code P-1, no description")
    assert sent("project", "create", "--code", "P-1", "--description", "Shed")[3] == {
        "code": "P-1", "description": "Shed"}
    assert capsys.readouterr().out.splitlines()[0] == "target:  new project code P-1"
    assert refused(FakeClient(), "project", "create", "--code", "P-1", "--description",
                   "") == "description is empty"
