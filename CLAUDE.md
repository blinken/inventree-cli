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

- **The test for every rule.** A safe, flexible way for automated tools to
  work with InvenTree. It does not get in the way of people, and it keeps
  an agent or script that is out of control from doing too much damage.
- **Dry run by default.** Nothing changes without `--apply`, including
  local side effects such as saving or printing a file.
- **One write path.** Every POST and PATCH goes through `Client.write()`.
  Never call `api.request`, `post` or `patch` from a command module. The
  one exception is `Client.scan()`, a barcode lookup the server takes by
  POST.
- **No delete.** No delete, cancel, un-send or other destructive verb.
  Those belong in the web UI.
- **Closing short is asked for.** An order or build that is short is
  refused by default. With `--accept-short` the plan lists every short
  line. Still refused where nothing at all was received, shipped or built,
  since that would be a cancel.
- **Check before sending.** Read the server's current state and refuse,
  with a message saying what is wrong, anything InvenTree would get wrong
  or could not undo.
- **A refusal names a way on that exists.** A way on that lifts a safeguard
  is worded as a condition ("if the rest will not come, give …") and
  carries no `--apply`.
- **Never guess.** An ambiguous reference is refused. A bare number is not
  assumed to be a database pk.
- **No silent changes.** A write that changes nothing reports "no change"
  and is not sent, but for a stock count: the count itself is the record.
- **Never cleared unless named with `--clear`.** Only a field named after
  the flag is emptied. The dry run shows old -> empty and the log keeps the
  old value.
- **Use the server's actions** (receive, transfer, change status and so
  on) rather than patching fields, so that history and linked totals stay
  correct.
- **Log applied writes.** Pass `record_url` to `write()` when changing an
  existing record, so the log holds it before and after.
- **Exit 3 means look first.** Once a request was applied, or may have been,
  whatever fails after it ends in 3 (`SentError`). Codes 1, 2 and 4 say
  that nothing was applied.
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
| `inventree_cli/__init__.py` | package docstring; `CliError` (exit 1), `ApiError` (exit 2) and `SentError` (exit 3) |
| `inventree_cli/__main__.py` | entry point: global flags, the noun table, `build_parser()`, an installed site policy, and `main()` with signals, exit codes and the `--json` object of a write |
| `inventree_cli/api.py` | `connect()` and `Client`: reads, pagination, downloads, `write()` and the write log |
| `inventree_cli/recent.py` | what the write log holds of the last hours: repeats (20 hours) and the ceiling (24 hours) |
| `inventree_cli/config.py` | `Config`: server, token, log path, waits, the ceiling and defaults, from the environment |
| `inventree_cli/policy.py` | `Policy`, the base class for site rules |
| `inventree_cli/resolve.py` | command-line reference to server record |
| `inventree_cli/validate/` | status codes and the checks, as pure functions with no network; one module per noun, `common.py` for what they share (`CLEARABLE`, `check_short`), all names importable from the package |
| `inventree_cli/output.py` | table, key/value and JSON output; numbers, control characters, "no change", and lines on stderr |
| `inventree_cli/testing.py` | `FakeClient`, `run`, `refused`; public, for testing a policy offline |
| `inventree_cli/common.py` | steps several nouns share: record kinds, attachments, notes, history, labels, report PDFs, holds, prices, `--clear`, `--accept-short`, concessions, server settings |
| `inventree_cli/cmd_part.py` | `part`: show, list, create, fields and flags, BOM, parameters, pricing, stocktake, test templates |
| `inventree_cli/cmd_category.py` | `category`: part categories |
| `inventree_cli/cmd_attachment.py` | `attachment`: save an attached file |
| `inventree_cli/cmd_barcode.py` | `barcode`: scan and link |
| `inventree_cli/cmd_tag.py` | `tag`: list, show, add |
| `inventree_cli/cmd_get.py` | `get`: read an endpoint that has no verb |
| `inventree_cli/cmd_stock/` | `stock`: `read`, `quantity`, `fields`, `structure`, `labels`; `shared` holds columns and the item's description |
| `inventree_cli/cmd_test.py` | `test`: add a test result |
| `inventree_cli/cmd_company.py` | `company`: show, list, create, set, contacts, supplier and manufacturer parts, price breaks, addresses, attachments |
| `inventree_cli/cmd_po.py` | `po`: purchase orders, goods receipt, PDF |
| `inventree_cli/cmd_build.py` | `build`: build orders, allocation, outputs |
| `inventree_cli/cmd_so.py` | `so`: sales orders, allocation, shipments |
| `inventree_cli/cmd_ro.py` | `ro`: return orders |
| `inventree_cli/cmd_to.py` | `to`: transfer orders |
| `inventree_cli/cmd_location.py` | `location`: list, show, create, set, label |
| `inventree_cli/cmd_project.py` | `project`: project codes |
| `tests/test_main.py` | the entry point: flags spelt in full, exit codes, `--json` on a write, signals, an installed policy, `FakeClient` |
| `tests/test_client_write.py` | the write path, the log, background tasks, reads and downloads, `connect()`, and that no module deletes |
| `tests/test_recent.py` | a command held back, `--resend`, two commands at once, and the ceiling on writes |
| `tests/test_config.py` | configuration from the environment |
| `tests/test_resolve.py` | references: each kind of record, order numbers, lines |
| `tests/test_output.py` | numbers, control characters, tables and listings |
| `tests/test_policy.py` | what a policy is told (`WRITES`); where policy or defaults change behaviour |
| `tests/test_readme.py` | runs the README's policy example and holds its context table to `WRITES` |
| `tests/test_clear.py` | `--clear` on every set verb |
| `tests/test_parts.py` | parts, BOMs, parameters, price breaks and categories |
| `tests/test_company.py` | companies, contacts, supplier parts and addresses |
| `tests/test_location.py` | locations and project codes |
| `tests/test_stock.py` | stock quantities and fields, installing, returns, test results |
| `tests/test_build.py` | build orders: checks, requests, log and policy |
| `tests/test_po.py` | purchase orders and goods receipt |
| `tests/test_orders.py` | holds, header and line edits across order kinds |
| `tests/test_cmd_so.py` | sales order verbs: wiring and requests, against a stub |
| `tests/test_shipments.py` | shipment life cycle, order completion, concessions |
| `tests/test_ro.py` | return orders |
| `tests/test_to.py` | transfer orders |
| `tests/test_attachments.py` | attachment verbs and downloads |
| `tests/test_records.py` | barcodes, tags and notes |
| `tests/test_render.py` | labels and report PDFs |
| `tests/test_get.py` | `get`, and stock states read from the server |
| `tests/test_validate.py` | the other checks in `validate/` |
| `tests/live/test_live.py` | opt-in round trips against a throwaway server |
| `tests/support.py` | runs a command against canned answers and gives what it sends |
| `tests/conftest.py` | holds every FakeClient request to the published API schema, and a command that writes to whole lists |
| `tests/api_570.json`, `tests/make_contract.py` | the schema's fields and filters, and the script that rebuilds them |
| `pyproject.toml` | packaging metadata, version and the `ruff` rules |
| `MANIFEST.in`, `.gitattributes` | keep this file out of the source distribution and source archives |
| `.github/workflows/test.yml` | pytest on Python 3.11 to 3.15, and `ruff check` |
| `.github/workflows/publish.yml` | checks the tag, tests, builds, and uploads to PyPI when a GitHub release is published |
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
