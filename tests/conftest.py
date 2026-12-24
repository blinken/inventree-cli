"""Every request a test makes through FakeClient, read or write, is held to
InvenTree's published schema (api_570.json). The server ignores a query
filter or a field it does not know, so a misspelt one would otherwise pass."""

import json
import re
from pathlib import Path

import pytest

from inventree_cli.testing import FakeClient

CONTRACT = json.loads(Path(__file__).with_name("api_570.json").read_text())
PATHS = {key.split(" ")[1] for key in CONTRACT}


def published(url: str) -> str:
    """The path as the schema writes it. A record is named by its pk, and
    a setting by its key, which the schema does not list."""
    path = re.sub(r"(?<=/)[0-9]+(?=/)", "{}", url.split("?")[0])
    return re.sub(r"^(settings/global/)\w+(?=/$)", r"\1{}", path)


def operation(method: str, url: str):
    key = f"{method} {published(url)}"
    assert key in CONTRACT, f"the server has no {key}"
    return key, CONTRACT[key]


def check_path(url: str):
    """OPTIONS is not in the schema, so only the path can be held to it."""
    assert published(url) in PATHS, f"the server has no {published(url)}"


def check_query(url: str, params: dict):
    key, known = operation("GET", url)
    query = url.partition("?")[2]
    names = set(params) | {p.split("=")[0] for p in query.split("&") if p}
    # pagination and detail switches are accepted beyond what is published
    # tags=true is published only for parts, but every serializer with a
    # tags field honours it (read from 1.7.7 source 2026-12-22)
    unknown = {n for n in names - set(known) - {"limit", "offset", "ordering", "search", "tags"}
               if not n.endswith("_detail")}
    assert not unknown, f"{key} has no filter {sorted(unknown)}"


def check_body(method: str, url: str, payload: dict, fields: dict | None = None):
    if fields is None:
        key, fields = operation(method, url)
    else:
        key = url
    unknown = set(payload) - set(fields)
    assert not unknown, f"{key} takes no {sorted(unknown)}"
    for name, value in payload.items():
        if fields[name] and isinstance(value, list):
            for entry in value:
                check_body(method, f"{key} {name}[]", entry, fields[name])


def check_write(method: str, url: str, payload: dict, record_url=None):
    """A test client that answers a write itself calls this, so that what
    it is sent is held to the schema all the same."""
    check_body(method, url, payload)
    for u in record_url if isinstance(record_url, list) else [record_url] if record_url else []:
        check_query(u, {})


@pytest.fixture(autouse=True)
def hold_to_the_schema(monkeypatch):
    real_list, real_get, real_write = FakeClient.list, FakeClient.get, FakeClient.write
    real_scan, real_get_or_none = FakeClient.scan, FakeClient.get_or_none
    real_options = FakeClient.options

    def scan(self, barcode):
        check_body("POST", "barcode/", {"barcode": barcode})
        return real_scan(self, barcode)

    def list_(self, url, limit=200, **params):
        check_query(url, params)
        return real_list(self, url, limit=limit, **params)

    def get(self, url, **params):
        check_query(url, params)
        return real_get(self, url, **params)

    def get_or_none(self, url):
        check_query(url, {})
        return real_get_or_none(self, url)

    def options(self, url):
        check_path(url)
        return real_options(self, url)

    def write(self, method, url, payload, **kw):
        check_write(method, url, payload, kw.get("record_url"))
        # these only run with --apply; run them here so that they cannot rot
        for hook in ("created", "done"):
            if kw.get(hook):
                kw[hook]()
        return real_write(self, method, url, payload, **kw)

    monkeypatch.setattr(FakeClient, "list", list_)
    monkeypatch.setattr(FakeClient, "get", get)
    monkeypatch.setattr(FakeClient, "write", write)
    monkeypatch.setattr(FakeClient, "scan", scan)
    monkeypatch.setattr(FakeClient, "get_or_none", get_or_none)
    monkeypatch.setattr(FakeClient, "options", options)
