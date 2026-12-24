# CLAUDE.md

Guidance for Claude Code working in this repository. `README.md` is the
user documentation (verbs, checks, configuration, policy seam); this file
covers intent, rules and layout, and does not repeat it.

## Intent

A command-line tool for InvenTree, built for scripts and AI agents. The
API will do whatever it is asked and much of it cannot be undone, so the
tool is deliberately narrower and more cautious than the API. When a
change would trade caution for convenience, keep the caution.

It is a generic tool, not a complete client. Add what a real workflow
needs.

## Design rules

These are guarantees to users. Do not weaken one without being asked to.

- **Dry run by default.** Nothing changes without `--apply`, including
  local side effects such as saving or printing a file.
- **One write path.** Every POST and PATCH goes through `Client.write()`.
  Never call `api.request`, `post` or `patch` from a command module. The
  one exception is `Client.scan()`, a barcode lookup the server takes by
  POST.
- **No delete.** No delete, cancel, un-send or other destructive verb, and
  no completing something short. Those belong in the web UI.
- **Check before sending.** Read the server's current state and refuse,
  with a message saying what is wrong, anything InvenTree would get wrong
  or could not undo.
- **Never guess.** An ambiguous reference is refused. A bare number is not
  assumed to be a database pk.
- **No silent changes.** A write that changes nothing reports "no change"
  and is not sent. A field is replaced, never cleared.
- **Use the server's actions** (receive, transfer, change status and so
  on) rather than patching fields, so that history and linked totals stay
  correct.
- **Log applied writes.** Pass `record_url` to `write()` when changing an
  existing record, so the log holds it before and after.
- **No site rules.** Anything that is one organisation's convention
  (number formats, approvals, mandatory fields) belongs in a `Policy`
  subclass outside this package. The package provides the seam.

## Public repository

Everything here is published, including history. Nothing may identify a
real organisation, person, product, order, serial number, server or local
filesystem path, and no credentials. This applies to code, tests,
comments, help text, commit messages and this file.

- Fixtures are invented: Acme, Globex, Contoso, `WIDGET-…`, `PO-00xx`,
  `https://inventree.example`, user `alice`.
- Do not copy records, responses or log lines from a live server.
- Scan the diff for the above before any push.

## Style

- British English in prose, help text and identifiers. Names fixed by
  InvenTree or a library stay as they are.
- Comments only where a design decision or a server quirk needs
  explaining: short, plain narrative. Date an observed server behaviour.
- Refusal messages name the record and the reason.

## Index

| File | Purpose |
|---|---|
| `inventree_cli/__init__.py` | package docstring; `CliError` (exit 1) and `ApiError` (exit 2) |
| `inventree_cli/__main__.py` | entry point: global flags, the noun table, `build_parser()` and `main()` |
| `inventree_cli/api.py` | `connect()` and `Client`: reads, pagination, downloads, `write()` and the write log |
| `inventree_cli/config.py` | `Config`: server, token, log path and defaults, from the environment |
| `inventree_cli/policy.py` | `Policy`, the base class for site rules |
| `inventree_cli/resolve.py` | command-line reference to server record |
| `inventree_cli/validate/` | status codes and the checks, as pure functions with no network; one module per noun, all names importable from the package |
| `inventree_cli/output.py` | table, key/value and JSON output |
| `inventree_cli/testing.py` | `FakeClient`, `run`, `refused`; public, for testing a policy offline |
| `inventree_cli/cmd_part.py` | `part`: show, list, create, fields and flags, BOM, parameters, pricing, test templates |
| `inventree_cli/cmd_category.py` | `category`: part categories |
| `inventree_cli/common.py` | steps several nouns share: record kinds, attachments, notes, history, labels, report PDFs, holds |
| `inventree_cli/cmd_attachment.py` | `attachment`: save an attached file |
| `inventree_cli/cmd_barcode.py` | `barcode`: scan and link |
| `inventree_cli/cmd_tag.py` | `tag`: list, show, add |
| `inventree_cli/cmd_get.py` | `get`: read an endpoint that has no verb |
| `inventree_cli/cmd_stock/` | `stock`: `read`, `quantity`, `fields`, `structure`, `labels`; `shared` holds columns and the item's description |
| `inventree_cli/cmd_test.py` | `test`: add a test result |
| `inventree_cli/cmd_company.py` | `company`: show, list, create, supplier parts, addresses, attachments |
| `inventree_cli/cmd_po.py` | `po`: purchase orders, goods receipt, PDF |
| `inventree_cli/cmd_build.py` | `build`: build orders, allocation, outputs |
| `inventree_cli/cmd_so.py` | `so`: sales orders, allocation, shipments |
| `inventree_cli/cmd_ro.py` | `ro`: return orders |
| `inventree_cli/cmd_to.py` | `to`: transfer orders |
| `inventree_cli/cmd_location.py` | `location`: list, create |
| `inventree_cli/cmd_project.py` | `project`: project codes |
| `tests/test_client_write.py` | the write path, the log, background tasks, `connect()`, and that no module deletes |
| `tests/test_attachments.py` | attachment verbs and downloads |
| `tests/test_get.py` | `get`, and stock states read from the server |
| `tests/test_cmd_so.py` | sales order verbs: wiring and requests, against a stub |
| `tests/test_config.py` | configuration from the environment |
| `tests/test_records.py` | barcodes, tags and notes |
| `tests/test_render.py` | labels and report PDFs |
| `tests/test_resolve.py` | references: each kind of record by pk, natural key and bare number, and the refusals |
| `tests/test_policy.py` | what a policy is told; where policy or defaults change behaviour |
| `tests/test_shipments.py` | shipment life cycle, order completion, concessions |
| `tests/test_to.py` | transfer orders |
| `tests/test_validate.py` | the other checks in `validate.py` |
| `tests/live/test_live.py` | opt-in round trips against a throwaway server |
| `tests/conftest.py` | holds every FakeClient request to the published API schema |
| `tests/api_570.json`, `tests/make_contract.py` | the schema's fields and filters, and the script that rebuilds them |
| `pyproject.toml` | packaging metadata and version |
| `MANIFEST.in`, `.gitattributes` | keep this file out of the source distribution and source archives |
| `.github/workflows/test.yml` | pytest on Python 3.11 to 3.13 |
| `.github/workflows/publish.yml` | PyPI upload when a GitHub release is published |
| `README.md`, `LICENSE` | user documentation; MIT licence |

Update this table when a file or noun is added, moved or removed.

## Working on it

    python -m venv .venv && .venv/bin/pip install -e '.[test]'
    .venv/bin/pytest -q

Tests are offline; `tests/live/` skips unless a server is named. Do not point development work at a live server unless
asked, and never use `--apply` against one without explicit approval.

Adding a verb:

1. Check in `validate/` as a pure function.
2. References through `resolve.py`.
3. Parser and handler in the noun's `cmd_*.py`; send through
   `Client.write()` with a `target` that says in words what will happen,
   and the resolved records as `context`.
4. Tests assert exact values and whole messages, not types or ranges.
5. Update the README: verb table, policy context table if `context`
   changed, and "What it does not do".

The `<noun>.<verb>` event and its context names are an interface that
site policies depend on. Renaming one is a breaking change.

The `inventree` library's own connection test is anonymous and throttled
by the server; keep connecting through `api.connect()`.

## Releases

Bump `version` in `pyproject.toml`, tag `vX.Y.Z`, push, and publish a
GitHub release; the workflow uploads to PyPI after approval of the `pypi`
environment. Each of these needs the maintainer's go-ahead.
