# inventree-cli

A command-line tool for [InvenTree](https://inventree.org), used by
scripts, AI agents and people: parts, stock, purchase orders and goods
receipt, builds and test results, sales orders and shipments, returns and
transfers.

It is meant to be a safe and flexible way for automated tools to work with
InvenTree. The API does whatever it is asked, and much of that cannot be
undone. The tool should not get in the way of people, and it should keep a
script or agent that is out of control from doing much damage:

- a write is a dry run until you add `--apply`;
- it is checked against the server's current state first, and a refusal
  says what is wrong and what can be done about it;
- there is no delete and no cancel;
- each write is logged, before it is sent and after, with the record as it
  stood each time;
- a command whose outcome is not known is not sent twice, and there is a
  ceiling on the writes of a day;
- the exit code says whether anything was sent.

```
$ inventree-cli po receive 7 --line 12 --quantity 2 --location Stores/Shelf --lot LOT-0001
target:  PO PO-0007 (Contoso, Placed): line 12 BOX-80, 2 of 5 (2 pieces of BOX-80), batch 'LOT-0001', status ok, to Stores/Shelf
request: POST order/po/31/receive/
payload: {
  "location": 3,
  "items": [
    {
      "line_item": 12,
      "quantity": 2.0,
      "location": 3,
      "batch_code": "LOT-0001",
      "status": 10
    }
  ]
}
dry run; re-run with --apply to send
```

It uses the official [inventree](https://github.com/inventree/inventree-python)
Python library, and is not a complete client: see
[What it does not do](#what-it-does-not-do).

## Install and configure

    pip install inventree-cli

    export INVENTREE_API_HOST=https://inventree.example
    export INVENTREE_API_TOKEN=inv-...

    inventree-cli po list --open

| Variable | Meaning | Default |
|---|---|---|
| `INVENTREE_API_HOST` | the server's address. One that redirects is refused, since a redirected write arrives as a read | required |
| `INVENTREE_API_TOKEN` | an API token. The tool can do what the token's user may do | required |
| `INVENTREE_API_TIMEOUT` | seconds to wait for an answer, above 0 | 100, and 10 to connect |
| `INVENTREE_CLI_LOG` | the [write log](#the-write-log), as a full path; `~` is allowed | `$XDG_STATE_HOME/inventree-cli/writes.jsonl`; where `XDG_STATE_HOME` is not set, under `~/.local/state` |
| `INVENTREE_CLI_WAIT` | seconds to wait for work the server does in the background; 0 not to wait | 60 |
| `INVENTREE_CLI_MAX_WRITES` | the [ceiling](#the-ceiling-on-writes): applied writes in any 24 hours; 0 for dry runs only, `none` for no ceiling | 2000 |
| `INVENTREE_CLI_CURRENCY` | currency of a price where nothing nearer names one (see [Prices](#values)), and of a new company | the server's |
| `INVENTREE_CLI_COUNTRY` | country for `company address-add` without `--country` | none |
| `INVENTREE_CLI_RESPONSIBLE` | owner of a new order or build without `--responsible`: a group's name, `group:NAME` or `user:NAME` | the token's user |

The first three are the names the `inventree` library reads as well. A
number or a path that makes no sense is refused with exit 2.

It needs Python 3.11 or later and is written for InvenTree 1.7.7 (API 570)
with `inventree` 0.25.1. It has been checked against that version's source
and published API schema, not against a running server. A server with
another API version gets a warning on stderr and the command carries on.
Check the result of any write there: InvenTree ignores fields and filters
it does not know. `to allocate` and `to complete` are refused below API
570, and the notes and history that this tool reads may be missing there.

## Use

    inventree-cli <noun> <verb> [arguments] [flags]

`--help` after a noun or a verb lists what it takes. Flags are spelt out in
full: `--appl` is a usage error. These go before the noun or after the verb
of any command:

| Flag | Meaning |
|---|---|
| `--apply` | send the write, or save the file. Without it the command says what it would do, and stops |
| `--json` | one JSON value on stdout: see [JSON](#json) |
| `--wide` | tables with nothing cut short |
| `--limit N` | the most rows of a list, 1 or more. Default 200; 500 for locations, categories, project codes and the rows of a build. A list that is cut says so on stderr |
| `--resend` | send a command that is held back: see [Repeating a command](#repeating-a-command) |

### How a write goes

1. The verb finds each record you name and reads what it needs. A list
   that a check decides on is read whole or the command is refused: the
   most it reads is 5000 records, but for the allocations of a build.
2. It checks the request against that state, and refuses it with the
   reason.
3. The [site policy](#site-policy), if there is one, may refuse it.
4. It prints the plan: the target in words, a warning where the step has no
   way back, the HTTP request and the exact payload. A verb that changes
   fields prints each as `old -> new` first.
5. Without `--apply` it stops here.
6. With `--apply` the write is logged, sent, and logged again with what
   became of it. Then it prints `applied: pk N`, with the pks of the
   records made or changed, and with some verbs what came of that, such as
   the file saved.

Where nothing would change it prints `no change: …`, sends nothing and ends
with 0. So does adding what is there already with the same values, such as
a contact or a BOM line. The one exception is `stock count`, which is always
sent: the count is the record. Creating a part, company, location, category
or project code that exists is refused, with its pk.

Some work InvenTree finishes in the background after it has answered:
completing, scrapping and consuming on a build, finishing it,
auto-allocation, sending a shipment, validating a BOM, a stocktake, labels
and PDFs. The tool waits for it, 60 seconds unless `INVENTREE_CLI_WAIT`
says otherwise. If there is no result by then it prints `queued` and ends
with 3: do not send it again. A build finish or a stocktake that failed on
the server looks the same as one still waiting. After a location or
category is renamed or moved, the paths below it are worked out in the
background too, and the tool does not wait for that.

The server's answer is compared with what was sent. A field that a change
sent and the answer lacks is an error, exit 3, since InvenTree ignores a
field it does not know and still reports success. A value stored
differently is a warning.

To put a wrong write right, read `before` in the log and set the old value
again, or empty the field with `--clear` where it was empty.

### Exit codes

| Code | Meaning | What a script should do |
|---|---|---|
| 0 | done, a dry run, or nothing to change | go on |
| 1 | refused, or a record not found. Nothing was sent | read the message and change the command, or the record. The same command will be refused again, unless the message says to run it again |
| 2 | wrong usage or configuration, no connection, a refusal by the server, or a site policy that failed. Nothing was applied | put the cause right; then the command may be repeated |
| 3 | a request was applied, or may have been, and the command did not end well | do not repeat it. Read the record that the message or `look_at` in the log names, then do only what is missing |
| 4 | a fault of the tool. Nothing was sent | report it |
| 130, 143, 129 | ended by Ctrl-C, SIGTERM or SIGHUP | treat it as 3, unless the `outcome` of `--json` is `refused` |
| 141 | the reader of stdout has gone, as in `… \| head`. Nothing was sent | read the output to its end, or use `--limit` |

### JSON

A verb that reads prints the server's own records: a list as an array, a
`show` as one object that holds the lines of an order under `lines` and
`extra_lines`. A read that fails prints nothing on stdout.

With `--json` and no `--limit` a list is whole, up to 5000 records, or the
command is refused, since part of a list would read as all of it. `get`
gives one page of 200 with or without `--json`.

A verb that writes prints one object, however it ends, and all its text
goes to stderr. Only a usage error prints no object.

```json
{
  "event": "po.hold",
  "outcome": "applied",
  "pks": [31],
  "requests": [
    {
      "method": "POST",
      "url": "order/po/31/hold/",
      "target": "PO PO-0007 (Contoso, Placed) -> On Hold",
      "payload": {},
      "outcome": "applied",
      "pks": [31],
      "created": [],
      "response": {}
    }
  ],
  "files": [],
  "error": null
}
```

`pks` are those of the records the command is about. A request made on the
side, such as the note of a new item, the upload of a PDF or the
manufacturer part of `part-add --maker`, has its own under `requests`.
`created` holds records that the answer does not name, `files` the files
saved here, and `error` the message.

| `outcome` | Meaning | Exit |
|---|---|---|
| `dry-run` | not sent: no `--apply` | 0 |
| `no-change` | nothing to send | 0 |
| `applied` | done | 0 |
| `refused` | none of its requests was applied | 1, 2, 4 or a signal |
| `incomplete` | a request was applied and the command then ended with an error. Add what is missing; do not repeat the command | 3 or a signal |
| `queued` | the server has it, with no result yet | 3 |
| `failed` | the server took it, and its background task failed | 3 |
| `not-stored` | applied, but the answer lacks a field that was sent | 3 |
| `unknown` | it may have been applied | 3 or a signal |

A command with several requests has the least certain of their outcomes.

### The write log

One JSON object to a line, UTF-8, readable by its owner alone; a log that
its group may write stays shared. A write that cannot be logged is not sent
(exit 2). A dry run is not logged.

Each request leaves a line before it is sent (`outcome` is `unknown`,
`task` is `sending`) and one with what became of it. One that is waited for
has a third between them (`queued`, `waiting`). Of the lines with the same
`run` and `step`, the last one counts.

| Field | Holds |
|---|---|
| `time`, `user`, `server`, `api` | when; the local account; the server's address and API version |
| `run`, `step` | the command, and the number of the request within it |
| `argv`, `event` | the command line, and `<noun>.<verb>` |
| `method`, `url`, `payload`, `files` | the request, with the names of its files |
| `look_at` | the paths to read to see what became of it |
| `add_with` | optional: the verb that makes this request by itself, such as `stock set-notes` |
| `outcome` | `applied`, `refused`, `queued`, `failed`, `not-stored` or `unknown` |
| `task` | optional: `sending`, `waiting`, `queued` or `failed` |
| `before`, `after` | the record, or a list of them, read just before the request and after it |
| `response`, `result_pks`, `created` | the answer, its pks, and new records that it does not name |
| `error`, `not_echoed`, `stored_as` | the whole of a refusal; fields the answer lacks; values it holds differently |
| `snapshot` | what the write destroys, such as the history of a deleted item |

The log holds whole records, so keep it as private as they are.

### Repeating a command

Before a write, the tool looks in the log for the same command in the last
20 hours: the same command line, or the same first POST worded another way.

- If it is not known whether its POST was applied, the command is held back
  (exit 1). Read the record that the message names. If it was not applied,
  or if you mean a new one, add `--resend`.
- If it got part of the way, it is held back too. The message says what was
  applied and which verb adds the rest. `--resend` would send all of it
  again: add it only if the rest is there and you mean a new one.
- If it was applied, a note says when, and the command is sent. The note
  also says where the last of its requests was refused.

A dry run says what `--apply` would meet. A change made by PATCH, a label
and a PDF do no harm a second time and are not held back; only the upload
of a PDF's copy is. `company part-add --maker` run again adds only what is
missing. `--resend` is refused where nothing is held back, so it cannot be
left in a script, and it does not lift the ceiling.

This check and the ceiling hold for commands started at the same moment
too, since the log is locked while a request is entered in it. Of two that
are the same, the second is refused; if both are meant, run it again when
the first has ended. If the first had ended before the second looked in the
log, the second is a repeat like any other, and is sent with the note. Where
files cannot be locked, as on Windows and on some network shares, start them
one after the other.

### The ceiling on writes

At most `INVENTREE_CLI_MAX_WRITES` requests are applied in any 24 hours,
2000 unless that or a site's own command sets another number. They are
counted in the log for each server and local account, those that may have
been applied included. Commands with `--allow-delete` or `--accept-short`,
which nothing brings back, share a tenth of that number. At the ceiling a
write is refused with exit 1; a command that has begun is not stopped
between its requests.

### What is said on stderr

Stdout holds the listing, or the plan and its result. Stderr has the rest:
`error:` and why the command ended, `warning:` for a list that is cut,
another API version, a value stored differently or a log that cannot be
read or stays locked, `note:` for something to know, `waiting for the
server to finish`, and `interrupted:` where a request had gone. Control
characters in a record's text are shown as escapes.

### Values

These hold for every verb below.

- **Dates** are `YYYY-MM-DD`. A target date that is past is taken, and the
  plan says so.
- **Quantities** are above zero with at most five decimal places, the most
  the server holds. Trackable parts are counted in whole numbers. `stock
  count` takes 0, and a price break starts at 1.
- **Prices.** The currency is `--currency`, else that of the line's present
  price, else the order's, else its supplier's or customer's, else
  `INVENTREE_CLI_CURRENCY`, else the server's default. Only an extra line
  may have a price below zero: a credit.
- **An empty value** is refused, so that an unset shell variable empties
  nothing. `--clear FIELD` empties a field, named as its flag is. It takes
  only the fields listed for the verb, and may be given more than once.
- **Text** goes on one line. InvenTree removes line breaks, tabs and
  control characters and still reports success, so they are refused. The
  note of a record and a barcode are exempt.
- **`--notes`** on a step that moves, counts or uses stock goes into its
  history, 512 characters at most. On `stock create` and `build create` it
  is the note of the new record, sent as a second request. That note is
  changed with [`set-notes`](#notes-files-tags-and-barcodes).
- **Owners** (`--responsible`, `--owner`) are a group by its whole name, or
  `user:NAME`. A bare name is never taken for a user.
- **Stock statuses** are `ok`, `attention`, `damaged`, `destroyed`,
  `rejected`, `lost`, `quarantined`, `returned`, and any the server has
  defined.
- **`--accept-status S --concession REF`** uses stock that is `attention`,
  `damaged` or `returned` where only OK stock is taken. `REF` names the
  record that says why, and goes in the write log. What makes it valid is
  for a site policy to say.
- **`--accept-short`** closes an order or build although part of it is
  missing. Without it, anything short is refused; with it the plan lists
  each short line. It is refused where nothing at all was received,
  shipped, allocated or completed, since that would be a cancel.
- **Inactive** suppliers, customers, supplier parts and parts are refused
  on a new order, order line, build, BOM line or supplier part, and the
  refusal names the command that makes them active. Stock of an inactive
  part can still be booked in, received, moved and counted.

An order, build or shipment that is already where a command would take it
is refused, exit 1: `… is already Placed, …; there is nothing to do`. Only
`hold` and `so shipment-check` call it "no change".

## References

A value alone is matched on what people know the record by. `pk:12` is the
database pk 12 and nothing else, for every record in this table.

| Record | A value alone is | Prefixes beside `pk:` |
|---|---|---|
| part | the whole IPN, in either case, or the exact name | `ipn:` `name:` |
| stock item | the serial | `serial:` |
| supplier part | the exact SKU, at the supplier where the command names one | `sku:` |
| company, in a write | the whole name, in either case | `name:` |
| company, in a read or a list filter | the same; else part of a name, where it fits one company and is not a number | `name:` |
| location, part category | the exact name or path (`Stores/Shelf`) | `name:` |
| project code | the exact code | none |
| test template, among the part's own | the exact key or test name; else the start of a test name, in either case | `key:` `name:` |
| purchase, sales, return, transfer or build order | the reference, or its number: see below | `ref:` |
| line of a purchase order | the line's pk, or its SKU | `sku:` |
| line of a sales or transfer order, a build or a BOM | the line's pk, if it is a number; else its part, by IPN or name | `ipn:` `name:` |
| extra line, line of a return order | the line's pk | none |
| output of a build, in `--outputs` | the serial, never a pk | none |

For the kinds above the orders in this table, a number that names nothing
is then tried as a pk. A number with a zero in front, such as `0012`, never
is.

The tool does not guess. A value that names two records, or names one and
is the pk of another, is refused with the pks of both, because order codes
and part numbers are often all digits. An empty reference is refused, and
so is a prefix that does not fit the record. Only the words above, in lower
case and before the first colon, are prefixes: `bay:1` is a name, and a
location called `ref:A1` is `name:ref:A1`. Where more than 5000 records
match, the command is refused and asks for a pk.

Another part may carry the same serial. So one in `--serials` of `so
allocate` and `to allocate` is looked for on the line's part and its
variants first, and an output among those of the build. `pk:<n>` is taken
among the serials. A batch is many items: use `stock list --batch`.

**Orders and builds.** People know an order by its number, so a number is
never read as a pk there. For `po`, `7` is looked for as

- `7`, the number as typed;
- `PO-7`, after the usual prefix (`SO-`, `RMA-`, `TO-` and `BO-` for the
  others);
- `PO-0007`, as the server's own pattern writes it
  (`PURCHASEORDER_REFERENCE_PATTERN` and its like).

One order found is the one meant; more than one is refused. Anything but a
number is the whole reference, in either case: `PO-7` is not `PO-0007`. The
third spelling needs a pattern that is fixed text around one number in
digits, as `PO-{ref:04d}` is. Under any other, such as one with a date, only
the first two are tried, and the refusal quotes the pattern. If the pattern
cannot be read, a number is refused; the whole reference and `pk:` do not
need it.

Label and report templates are given by pk or whole name, in either case,
and a location type by its whole name.

## Read verbs

None of these needs `--apply`.

| Command | Shows |
|---|---|
| `part list [--search T] [--category C] [--active \| --inactive] [--since D]` | parts; with `--since` those created from that day on, newest first |
| `part show <ref>` | one part |
| `part params <ref>`, `part templates <ref>` | its parameters; its test templates, for a testable part |
| `part bom <ref>`, `part used-in <ref>` | the BOM lines of an assembly; the assemblies that use a part |
| `part requirements <ref>`, `part pricing <ref>` | what builds and sales orders need of it; its price range |
| `category list [--search T]`, `category show <ref>` | part categories |
| `stock list [--part P] [--batch B] [--location L] [--status S] [--search T] [--supplier C] [--customer C] [--serial-prefix S] [--serial-from S] [--serial-to S] [--allocated] [--expired] [--expiry-before D] [--all]` | items in stock. That leaves out what is quarantined, rejected, lost or destroyed; where the list is for a part, a place or the like, stderr says how many. `--status` lists one status, `--all` everything, sold and consumed too |
| `stock show <ref>` | one item with its note and attachments |
| `stock history <ref>` | its history, from the server's audit log; empty where that is turned off |
| `stock tests <ref>` | its test results, with the dates entered and finished |
| `stock serials <part>` | the latest and next serial number of a part |
| `company list [--supplier] [--customer]`, `company show <ref>` | companies; one with its addresses and attachments |
| `company parts <ref>`, `company maker-parts <ref>`, `company contacts <ref>` | the parts it supplies, and makes; its contacts |
| `company price-breaks <ref> --supplier-part SP` | the price breaks of a supplier part |
| `po list [--open] [--late] [--no-target-date] [--supplier C] [--since D]`, `po show <ref>` | purchase orders; one with its lines, extra lines and attachments |
| `so list [--open] [--late] [--customer C]`, `so show <ref>` | sales orders; one with its lines and the state of each shipment |
| `ro list [--open] [--customer C]`, `ro show <ref>` | return orders; one with its lines |
| `to list [--open]`, `to show <ref>` | transfer orders; one with its lines and allocations |
| `build list [--open] [--late] [--part P] [--since D]`, `build show <ref>` | build orders; one with its outputs |
| `build lines <ref>`, `build allocations <ref>` | BOM lines with what is required, allocated and consumed; the allocated stock |
| `location list [--search T]`, `location show <ref>` | stock locations |
| `project list [--search T]` | project codes |
| `tag list [--kind K] [--search T]`, `tag show <kind> <ref>` | tags in use; the tags on a record |
| `<noun> attachments <ref>` | the files and links on a `part`, `stock` item, `company`, `po`, `so`, `ro`, `to` or `build` |
| `barcode scan <code>` | the record a barcode names. A server set to keep scan results records the scan |
| `get <path> [--param NAME=VALUE]…` | any other record, as JSON |

`--late` is for what was finished after its target date, or is open and
past it. `get` reads paths under `part/`, `stock/`, `order/`, `build/`,
`company/`, `bom/`, `parameter/`, `pricing/`, `note/`, `project-code/`,
`generic/status/`, `units/`, `attachment/`, `tag/`, `audit/`,
`data-output/`, `label/template/` and `report/template/`: records, and
never users, settings or plugins. `audit/` needs the type of record, as in
`--param model_type=stock.stockitem`.

## Write verbs

Each is a dry run without `--apply`. The second column says what is checked
or refused, beside what holds for [every verb](#values).

### Parts

| Command | Checks and effects |
|---|---|
| `part create --name N (--like P \| --category C \| --variant-of T \| --revision-of P --revision R) [--description "…"] [--ipn I] [--testable]` | the name is unused, unless the part gets an IPN that sets it apart. An IPN is one part's, or shared by its revisions. `--like` copies category, flags and units, also from an inactive part, and refuses a template. `--variant-of` copies them from an active template, `--revision-of` from the original part; its revision code is unused. `--category` has the server's default flags |
| `part set <ref> [--name N] [--revision R] [--keywords "…"] [--units U] [--link URL] [--minimum-stock N] [--category C] [--default-location L] [--active \| --inactive] [--locked \| --unlocked] [--[no-]trackable] [--[no-]assembly] [--[no-]component] [--[no-]purchaseable] [--[no-]salable] [--[no-]consumable] [--[no-]testable] [--clear keywords\|link\|default-location]` | sends only what differs. Refused: a name or revision code that is taken; units of a part with stock, supplier parts or BOM lines; `--trackable` where the server would make other assemblies trackable; dropping a flag that serialised stock, a BOM, test templates or results depend on |
| `part set-description <ref> --description "…"` | 250 characters at most |
| `part set-ipn <ref> --ipn I [--replace]` | the IPN is unused, but by revisions of the part. One the part has is changed only with `--replace`, where the server's `PART_ALLOW_EDIT_IPN` is on |
| `part set-testable <ref>` | part active and not virtual. On a template part it holds for every variant |
| `part param-set <ref> --name N --value V` | the parameter template exists, is enabled and is for parts; the part is not locked; the value is one of the choices. A checkbox takes `1`, `y`, `yes`, `t`, `true`, `ok`, `on` or `0`, `n`, `no`, `f`, `false`, `off`: the server would save any other text as `False` |
| `part param-template-add --name N [--units U] [--description "…"] [--choices a,b] [--checkbox]` | name unused; a checkbox has no units or choices |
| `part template-add <ref> --name N --description "…" [--required \| --not-required] [--requires-value \| --no-value] [--requires-attachment \| --no-attachment] [--enabled \| --disabled] [--choices a,b]` | part testable; no template of that name or key on it or above it. A test is required and enabled, with no value or attachment, unless told otherwise |
| `part template-set <ref> <template> [--description "…"] [--required \| --not-required] [--requires-value \| --no-value] [--requires-attachment \| --no-attachment] [--enabled \| --disabled] [--choices a,b] [--clear choices]` | the template is the part's own, not one from above. No renaming, since results cite the key. The plan counts the variants it holds for, and the outputs in production that no longer need to pass it |
| `part bom-add <ref> --part P --quantity N [--note "…"] [--again]` | assembly not locked; component active and flagged as one; a trackable component needs a trackable assembly. A component that is there with other values needs `--again` for a second line. The quantity is per piece, where the web UI has given a line several pieces |
| `part bom-set <ref> --line L [--quantity N] [--note "…"] [--reference R] [--optional \| --not-optional] [--clear note\|reference]` | the line is the assembly's own, not inherited; neither it nor a variant that inherits the line is locked |
| `part substitute-add <ref> --line L --substitute P` | as `bom-set`; the substitute is active, a component, and trackable or not as the line's part is |
| `part bom-copy <ref> --from P` | adds the lines of P's own BOM; nothing is removed. Not locked; no component in common; trackable components as for `bom-add`. Inactive components are named |
| `part bom-validate <ref>` | the part has a BOM. Records it as checked by the token's user, also on a locked part |
| `part related-add <ref> --other P [--note "…"]` | the two are not related with another note |
| `part price-break-add <ref> --kind sale\|internal --quantity N --price X [--currency C]` | quantity 1 or more; no other price there; a sale price needs a salable part |
| `part stocktake <ref>` | part active; `STOCKTAKE_ENABLE` on; one entry a day. The active variants are counted too, and the plan says how many |

A locked part keeps its BOM and parameters unless the server's
`PART_ENABLE_LOCKING` is off. `part set <ref> --unlocked` lifts the lock.

### Categories, locations and project codes

| Command | Checks and effects |
|---|---|
| `category create --name N (--like C \| --parent C \| --top-level) [--description "…"]` | name unused beside its neighbours, without `/`. `--like` puts it beside that one and copies its settings, not its description |
| `category set <ref> [--name N] [--description "…"] [--parent C \| --top-level] [--default-location L] [--keywords "…"] [--clear description\|default-location\|keywords]` | no name clash; not into itself. The plan says how much moves with it |
| `location create --name N (--like L \| --parent L \| --top-level) [--description "…"] [--type T] [--[no-]structural] [--[no-]external]` | as `category create`; what is given goes before what `--like` copies |
| `location set <ref> [--name N] [--description "…"] [--parent L \| --top-level] [--type T] [--clear description\|type]` | as `category set` |
| `project create --code C [--description "…"]` | code unused, 50 characters at most |

No stock or part is put into a structural location or category.

### Companies

| Command | Checks and effects |
|---|---|
| `company create --name N [--supplier] [--customer] [--manufacturer] [--description "…"] [--website URL] [--email E] [--currency C]` | name unused. A supplier unless a role is given |
| `company set <ref> [--name N] [--description "…"] [--website URL] [--email E] [--currency C] [--active \| --inactive] [--[no-]supplier] [--[no-]customer] [--[no-]manufacturer] [--clear description\|website\|email]` | name unused; a role stays while supplier parts, open orders, held stock or manufacturer parts depend on it |
| `company part-add <supplier> --part P [--sku S] [--pack Q] [--maker]` | part purchaseable; SKU unused there, by default the part's name. A part may have several SKUs, and a further one needs `--sku`. `--pack` is what one order unit holds, such as `100` or `'1 m'`. `--maker` records the manufacturer part first |
| `company supplier-part-set <supplier> --supplier-part SP [--description "…"] [--link URL] [--note "…"] [--pack Q] [--allow-open-lines] [--active \| --inactive] [--clear description\|link\|note]` | the part is that supplier's. A new pack quantity also holds for order lines still to be received, so it needs `--allow-open-lines` while there are any |
| `company price-break-add <supplier> --supplier-part SP --quantity N --price X [--currency C]` | quantity 1 or more; no other price there |
| `company contact-add <ref> --name N [--phone P] [--email E] [--role R]` | no other contact of that name |
| `company address-add <ref> --title T --line1 L [--line2 L] [--postcode P] [--city C] [--province P] [--country C] [--primary]` | no address of that title, or with the same lines. A company's first address is its primary one. `--primary` moves the mark, and the plan names the address that loses it |
| `company address-set <ref> --address PK [--title T] [--line1 L] [--line2 L] [--postcode P] [--city C] [--province P] [--country C] [--primary] [--clear line2\|postcode\|city\|province\|country]` | the address is the company's; title unused; `--primary` as above |

### Stock and test results

"Held" is stock that is not with a customer, on a sales order, installed,
consumed or in production, whatever its status. "Free" is what is not
allocated.

| Command | Checks and effects |
|---|---|
| `stock create --part P --location L (--serials S,S \| --quantity N) [--batch B \| --lot L] [--supplier-part SP] [--status S] [--notes "…"]` | part not a template or virtual, and trackable for serials; serials unused and listed one by one, no ranges; the supplier part is for the part. The quantity is in the part's units, never in packs. For goods on an order use `po receive` |
| `stock add <ref> --quantity N [--notes "…"]` | held, without a serial |
| `stock remove <ref> --quantity N [--notes "…"] [--allow-delete]` | as `add`; no more than is free. The plan says where no reason is given |
| `stock count <ref> --quantity N [--location L] [--notes "…"] [--allow-delete]` | held; any figure from 0. Always sent, also where it confirms the record. One below what is allocated is taken, and the plan says by how much. An item with a serial counts as 1 |
| `stock serialise <ref> --serials S,S --location L [--notes "…"] [--allow-delete]` | part trackable; serials unused; no more than is free |
| `stock split <ref> --quantity N [--location L] [--notes "…"]` | held, without a serial; less than all of it and no more than is free. The new item stays where the old one is unless `--location` is given |
| `stock move <ref>… --location L [--notes "…"]` | whole items, held or in production |
| `stock status <ref> --status S [--notes "…"]` | a note is kept only with a change of status |
| `stock set <ref> [--expiry D] [--packaging "…"] [--link URL] [--owner O] [--[no-]keep-when-empty] [--clear expiry\|packaging\|link\|owner]` | sends only what differs. `--no-keep-when-empty` is refused for an item with a serial, which the server always keeps |
| `stock set-batch <ref> --batch B [--replace]` | a code the item has is changed only with `--replace` |
| `stock set-supplier-part <ref> --supplier-part SP [--supplier C] [--replace]` | for the item's part; `--replace` as above. Fixed for stock received on a purchase order |
| `stock install <ref> --item S [--quantity N] [--notes "…"] [--accept-status S --concession REF]` | both held; the item is OK and free, and on the BOM as a line, an allowed variant or a substitute. Another part goes in only where the server's `STOCK_ENFORCE_BOM_INSTALLATION` is off |
| `stock uninstall <ref> --location L [--notes "…"]` | the item is installed in another |
| `stock convert <ref> --part P` | P is a variant the item can become; no supplier part, nothing allocated |
| `stock return <ref> --location L [--quantity N] [--status S] [--notes "…"]` | the item is with a customer, on a sales order or consumed by a build. The server drops an item returned whole from the record of its shipment: the plan names the shipment and the log keeps the record. Against a return order use `ro receive` |
| `test add <ref> <template> (--pass \| --fail) [--value V] [--notes "…"] [--attach FILE] [--date D] [--again]` | part testable; the template is the part's or one from above, and enabled; value and file given where it asks for them, the value among its choices. `--date` is the day the test finished, not in the future. A second result needs `--again`, and the plan names the one it follows |

`--batch` is for your own code and `--lot` for the maker's marking. Both go
in InvenTree's one batch field. They are separate flags so that a site
policy can hold each to its own format.

**Stock that would be deleted.** InvenTree deletes an item whose quantity
reaches zero when its `delete_on_deplete` is set, unless it is allocated,
on a sales order or has items installed in it. Its note, test results and
attachments go with it. So `stock remove`, `count` and `serialise` refuse a
change that would do that. Run `stock set <ref> --keep-when-empty` first
and the item stays at zero with its history, or give `--allow-delete`. The
write log then gets the history, notes, test results and attachment list as
they stood, though that cannot put the item back.

### Notes, files, tags and barcodes

A `<kind>` is `part`, `stock`, `location`, `company`, `po`, `so`, `ro`,
`to` or `build`.

| Command | For | Checks and effects |
|---|---|---|
| `<noun> set-notes <ref> (--notes "…" \| --append "…")` | `part` `stock` `po` `so` `ro` `to` `build` | `--notes` replaces the whole note with plain text, a paragraph to a line, and says where formatting is lost; refused where the note holds an image. `--append` adds after it and keeps what is there |
| `<noun> attach <ref> <file> [--as NAME] [--comment "…"]` | `part` `stock` `company` `po` `so` `ro` `to` `build` | the file is readable, not empty and within the server's limit. The same name and size is "no change"; the same name with another size is refused, and `--as` gives it another name |
| `attachment get <pk> [-o FILE]` | | saves one of those files here. Never replaces one |
| `<noun> label <ref>… [--template T] [--printer Q] [-o FILE]` | `part` `stock` `location` `build` | without `--template` it lists the label templates. The PDF is saved; `--printer` also sends it to that print queue, with the CUPS commands of this machine |
| `<noun> pdf <ref> [--template T] [-o FILE] [--attach]` | `po` `so` `ro` `to` `build` | InvenTree's standard template unless another is named. The template decides whether the server keeps a copy on the record; `--attach` adds one where it does not |
| `so pdf <ref> --shipment N` | | the same for one shipment, such as a packing list |
| `tag add <kind> <ref> <tag>…` | | the tags there are kept |
| `barcode link <kind> <ref> <code>` | not `company` | the record has no custom barcode, and the code names no other record |

`-o` and `--output` are the same flag. A label or PDF may replace a file of
the default name, and never one named with `-o`. The server renders both
and may keep a copy, so they are writes and need `--apply`.

### Purchase orders

An order is open while Pending, Placed (In Progress for `so` and `ro`,
Issued for `to`) or On Hold. The header, extra lines and line details can
also be corrected on a Complete `po`, `so` or `ro` where the server's
setting for it is on (`PURCHASEORDER_EDIT_COMPLETED_ORDERS` and its like),
and on a Shipped `so`. New part lines and quantities need an open order. A
Complete order is not opened again. A `create` is refused where the server
has that kind of order turned off, and takes the next reference unless given
an unused one.

| Command | Checks and effects |
|---|---|
| `po create --supplier C [--target D] [--reference R] [--description "…"] [--supplier-reference R] [--currency C] [--project-code P] [--responsible O]` | the company is a supplier. An inactive project code is taken and named |
| `po add-line <ref> --supplier-part SP --quantity N [--price X] [--currency C] [--notes "…"]` | the supplier part is the supplier's. Always a new line; the plan names those the order has for the part. Without a price it says so |
| `po add-extra <ref> --reference "…" --quantity N [--price X] [--currency C]` | for what is not stock: carriage, a fee, or a discount as a price below zero |
| `po set <ref> [--description "…"] [--supplier-reference R] [--currency C] [--responsible O] [--address PK] [--target D] [--clear description\|supplier-reference\|address\|target]` | the address is the supplier's; the target date not before the order's start date |
| `po set-line <ref> --line L [--quantity N] [--price X] [--currency C] [--notes "…"] [--target D] [--clear notes\|target]` | quantity not below what was received. The price stays unless `--price` is given |
| `po set-extra <ref> --line PK [--reference "…"] [--quantity N] [--price X] [--currency C] [--notes "…"] [--clear notes]` | the line is on the order |
| `po issue <ref>`, `po hold <ref>` | issue: Pending or On Hold, with a line of either kind; the plan counts lines with no price, and says where an issue date is replaced. Hold: Pending or Placed. `issue` takes an order off hold |
| `po receive <ref> --line L --quantity N --location L [--batch B \| --lot L] [--serials S,S] [--status S] [--allow-over]` | order Placed. The quantity is in the line's units, that is packs where the supplier part has a pack quantity. More than was ordered needs `--allow-over`. `--serials`, one to a piece, is for a trackable part; without it the goods are one item. The plan says what the line had received before, and where the server then completes the order |
| `po complete <ref> [--accept-short]` | order Placed, every line received in full |

### Sales orders and shipments

| Command | Checks and effects |
|---|---|
| `so create --customer C [--target D] [--reference R] [--description "…"] [--customer-reference R] [--project-code P] [--responsible O]` | the company is a customer. An open order with the same customer reference is named |
| `so add-line <ref> --part P --quantity N [--price X] [--currency C]` | part salable. The plan names lines the order has for the part |
| `so add-extra <ref> --reference "…" --quantity N [--price X] [--currency C]` | as `po add-extra` |
| `so set <ref> [--description "…"] [--target D] [--customer-reference R] [--clear description\|target\|customer-reference]` | as `po set` |
| `so set-line <ref> --line L [--quantity N] [--price X] [--currency C] [--notes "…"] [--target D] [--clear notes\|target]` | quantity not below what is allocated or shipped |
| `so set-extra <ref> --line PK [--quantity N] [--price X] [--currency C] [--notes "…"] [--target D] [--clear notes\|target]` | the line is on the order |
| `so issue <ref>`, `so hold <ref>` | as for `po` |
| `so shipment-add <ref> [--shipment N] [--tracking T]` | order open; reference unused, by default the next number |
| `so allocate <ref> --line L (--serials S,S \| --stock S --quantity N) [--shipment N] [--accept-status S --concession REF]` | order open; shipment not checked or sent, by default the only unsent one. Each item is the line's part or a variant of it, salable, in stock, OK, free, and not expired where the server sells none that is; no more than the line needs |
| `so shipment-check <ref> --shipment N [--uncheck]` | order open; stock allocated; does not take over another user's check. The plan lists what the shipment holds |
| `so shipment-set <ref> --shipment N [--tracking T] [--delivery-date D] [--invoice I] [--link URL] [--address PK] [--replace] [--clear tracking\|delivery-date\|invoice\|link\|address]` | any order but a cancelled one; the address is the customer's; a delivery date only once it has been sent, and not before that date. Once sent, a recorded tracking number or delivery date, and the address, change only with `--replace` |
| `so shipment-notes <ref> --shipment N (--notes "…" \| --append "…")` | as `set-notes`, in any state of the order |
| `so shipment-ship <ref> --shipment N [--date D] [--tracking T \| --no-tracking] [--delivery-date D] [--unchecked] [--accept-status S --concession REF]` | order In Progress; shipment checked, or `--unchecked` where the server's `SALESORDER_SHIPMENT_REQUIRES_CHECK` is off; every item in stock, finished, OK, not expired as for `allocate`, and still holding what is allocated of it; a tracking number, or `--no-tracking`. The date is today unless given, and never in the future. The stock goes to the customer and the tool cannot undo it |
| `so complete <ref> [--accept-short]` | every shipment sent, every line shipped in full, no stock allocated outside a shipment. The first run takes the order to Shipped and a second to Complete; a short order needs the flag both times. Where the server's `SALESORDER_SHIP_COMPLETE` is on, one run does it |

### Return orders

| Command | Checks and effects |
|---|---|
| `ro create --customer C [--target D] [--reference R] [--description "…"] [--customer-reference R] [--responsible O]` | return orders are turned on, which they are not by default; the company is a customer |
| `ro add-line <ref> --item S [--quantity N] [--notes "…"]` | the stock is with the order's customer and not on the order yet. All of it unless a quantity is given |
| `ro add-extra <ref> --reference "…" --quantity N [--price X] [--currency C]` | as `po add-extra` |
| `ro set <ref> [--description "…"] [--target D] [--customer-reference R] [--clear description\|target\|customer-reference]` | as `po set` |
| `ro issue <ref>`, `ro hold <ref>` | as for `po` |
| `ro receive <ref> --line PK --location L [--status S] [--notes "…"]` | order In Progress; the stock is still with the customer, and enough of it. It arrives quarantined unless `--status` says otherwise. The record of its shipment is treated as by `stock return` |
| `ro complete <ref> [--accept-short]` | order In Progress, every line received |

### Transfer orders

A planned move of stock between locations or, with `--consume`, its
removal. The server checks little of this itself.

| Command | Checks and effects |
|---|---|
| `to create [--from L] (--to L \| --consume) [--target D] [--description "…"] [--responsible O] [--reference R]` | transfer orders are turned on, which they are not by default; the destination is not the source |
| `to add-line <ref> --part P --quantity N [--notes "…"]` | part active, not virtual. The plan names lines the order has for the part |
| `to issue <ref>`, `to hold <ref>` | as for `po`; hold needs Pending or Issued |
| `to allocate <ref> --line L (--serials S,S \| --stock S --quantity N)` | the item is the line's part or a variant, held in any status, under the source and not yet at the destination; no more than is free or the line needs. The plan names a status that is not OK. Nothing with a serial on a consume order |
| `to complete <ref> [--accept-status S]… [--accept-short]` | order Issued, every line allocated in full, each item still held. A move takes stock in any status. A consume order writes off quarantined, rejected, lost or destroyed stock only where `--accept-status` names that status, and keeps an emptied item at 0 |

### Build orders

| Command | Checks and effects |
|---|---|
| `build create --part P --quantity N [--notes "…"] [--title T] [--target D] [--project-code P] [--responsible O] [--reference R]` | part an active assembly, not a template or virtual; a whole number |
| `build set <ref> [--title T] [--target D] [--priority N] [--destination L] [--responsible O] [--clear title\|target\|destination]` | build not closed; on a Complete one only the title |
| `build issue <ref>`, `build hold <ref>` | issue: Pending or On Hold. Hold: Pending or Production. `issue` takes a build off hold |
| `build add-outputs <ref> (--serials S,S \| --quantity N) [--batch B]` | in Production; no more than the build has room for. `--serials` makes an output for each, unused, of a trackable part. `--quantity` makes one output of N pieces, where the BOM holds no trackable part |
| `build allocate <ref> --line L --stock S [--quantity N] [--output O] [--accept-status S --concession REF]` | build not closed. The item is the line's part, a variant the line allows or a listed substitute; in stock, OK, and not expired where the server builds with none that is; no more than is free or needed. A trackable line needs `--output`, which takes what the BOM asks for its pieces |
| `build auto-allocate <ref> [--location L \| --any-location] [--exclude-location L] [--optional] [--interchangeable] [--substitutes]` | Pending or Production. The server fills the untracked lines still short, from the build's source location unless told otherwise. Refused while any stock it could draw on is not OK or has expired. `--optional` takes in optional lines, `--interchangeable` several items for one line, `--substitutes` listed substitutes |
| `build unallocate <ref> --line L [--output O]` | build not closed. Removes the line's allocations for that output, or those with no output; the plan counts them. A trackable line needs `--output` |
| `build set-allocation <ref> --allocation PK --quantity N [--accept-status S --concession REF]` | as `allocate`; not a trackable line. Stock that is not OK matters only to raise a quantity |
| `build consume <ref> --line L [--notes "…"]` | in Production; line untracked, and not allocated beyond its need |
| `build complete-outputs <ref> --outputs O,O --location L` | in Production; the latest result of every required, enabled test is a pass. Where the part has no such test the plan says so |
| `build scrap-outputs <ref> --outputs O,O --location L --notes "…"` | in Production. The outputs become Rejected and their allocated stock is consumed; this cannot be undone |
| `build finish <ref> [--accept-short]` | in Production; no output still in production; the whole quantity completed; every untracked line has stock for what was completed, and none has more than it needs. Optional lines may be short, and are named |

`consume`, `complete-outputs` and `finish` use stock up for good. They
refuse where an allocated item has since been quarantined, rejected or
lost, has expired where the server minds, or holds less than was allocated.
Take it off with `build unallocate`, or lower it with `build
set-allocation`.

## Site policy

A site has rules that InvenTree does not know: a format for serials,
suppliers that must be approved, a field that must be filled in. Put them
in a subclass of `Policy`, in a module of your own such as `acme_rules.py`:

```python
import re

from inventree_cli import CliError
from inventree_cli.policy import Policy


class Site(Policy):
    global_serials = True          # a serial is used once, across all parts

    def is_serial(self, value):    # this shape is never a database pk
        return bool(re.fullmatch(r"SN\d{6}", value))

    def check(self, event, *, args, payload, **context):
        if event == "po.create" and "APPROVED" not in context["supplier"]["description"]:
            raise CliError(f"{context['supplier']['name']} is not an approved supplier")
        # that approval is kept in the description, so nobody writes one here
        if event in ("company.create", "company.set") and "description" in payload:
            raise CliError("the description holds the supplier approval; change it in the web UI")
        if event == "stock.remove" and not args.notes:
            raise CliError("say with --notes why the stock is removed")
        for s in context.get("serials") or []:
            if not self.is_serial(s):
                raise CliError(f"serial {s!r} is not SN followed by six digits")
```

Declare it in the `pyproject.toml` of the package that holds the module:

    [project.entry-points."inventree_cli.policy"]
    acme = "acme_rules:Site"

Once that package is installed beside this one, `inventree-cli` holds every
write to it, and its refusals name the package. If two packages declare a
policy, or the one cannot be loaded, every command stops with exit 2. A
site can also start the tool from an entry point of its own, and the policy
given there is the one used:

    import sys
    from inventree_cli.__main__ import main
    from acme_rules import Site

    sys.exit(main(policy=Site()))

A policy guards this tool. It does not stop anyone who calls the API
directly.

To test one without a server, `inventree_cli.testing` has a `FakeClient`
with canned answers and the real write path. With `Site` imported from your
module:

```python
from inventree_cli.testing import FakeClient, refused

CONTOSO = {"pk": 1, "name": "Contoso", "is_supplier": True, "active": True, "description": ""}


def test_unapproved_supplier():
    client = FakeClient(Site(), **{"company/": [CONTOSO]})
    assert refused(client, "po", "create", "--supplier", "Contoso") == \
        "Contoso is not an approved supplier"
```

### What a policy is told

`check` is called for every write, dry run or not, before the target,
request and payload are printed. Raise `CliError` to refuse. Any other
error stops the write as well, with exit 2, as a failure of the policy.

It is given `event`, which is `<noun>.<verb>`, and by keyword `client`,
`args` (the parsed command line), `method`, `url`, `payload`, `lifted` and
the records that the verb has read.

`lifted` lists the flags given with which the tool goes ahead where it
would refuse: `accept-short`, `accept-status`, `again`, `allow-delete`,
`allow-open-lines`, `allow-over`, `replace`, `resend` and `unchecked`. A
later version may have more. A site that refuses all but the ones it knows
is not caught out by them:

    for flag in set(lifted) - {"again", "resend"}:
        raise CliError(f"--{flag} is not used here")

The records:

| Event | Context |
|---|---|
| `po.create` | `supplier`, and `project_code` with `--project-code` |
| `po.add-line` | `po`, `supplier_part` |
| `po.add-extra`, `po.issue`, `po.hold`, `po.complete`, `po.attach`, `po.pdf`, `po.set-notes` | `po` |
| `po.set` | `po`, and `address` with `--address` |
| `po.set-line`, `po.set-extra` | `po`, `line` |
| `po.receive` | `po`, `line`, `part`, `serials`, `supplier_part`, `location` |
| `stock.create` | `part`, `location`, `serials` |
| `stock.set`, `stock.set-batch`, `stock.set-notes`, `stock.status`, `stock.attach` | `item` |
| `stock.set-supplier-part` | `item`, `supplier_part` |
| `stock.add`, `stock.remove`, `stock.uninstall` | `item` |
| `stock.count` | `item`, and `location` with `--location` |
| `stock.split`, `stock.return` | `item`, `location` |
| `stock.serialise` | `item`, `part`, `serials` |
| `stock.move`, `stock.label` | `items` |
| `stock.install` | `item`, `child` |
| `stock.convert` | `item`, `part` |
| `test.add` | `item`, `template`, `results` (those of this test on the item) |
| `location.create` | `location` with `--parent`, `like` with `--like` |
| `location.set` | `location` |
| `category.create` | `category` with `--parent`, `like` with `--like` |
| `category.set` | `category` |
| `build.create` | `part`, and `project_code` with `--project-code` |
| `build.issue`, `build.hold`, `build.set`, `build.finish`, `build.attach`, `build.pdf`, `build.set-notes` | `build` |
| `build.label` | `builds` |
| `build.add-outputs` | `build`, `serials` |
| `build.complete-outputs` | `build`, `outputs`, `location`, and `untested`: those of the outputs that no required test has released |
| `build.scrap-outputs` | `build`, `outputs`, `location` |
| `build.allocate` | `build`, `line`, `item`, `outputs` |
| `build.set-allocation` | `build`, `line`, `item` |
| `build.unallocate` | `build`, `line`, `outputs`, `allocations` |
| `build.auto-allocate` | `build`, `location` (`None` for anywhere) |
| `build.consume` | `build`, `line` |
| `so.create` | `customer`, and `project_code` with `--project-code` |
| `so.add-line` | `so`, `part` |
| `so.set`, `so.issue`, `so.hold`, `so.complete`, `so.add-extra`, `so.shipment-add`, `so.attach`, `so.set-notes` | `so` |
| `so.set-line`, `so.set-extra` | `so`, `line` |
| `so.allocate` | `so`, `line`, `shipment`, `items` |
| `so.shipment-set` | `so`, `shipment`, and `address` with `--address` |
| `so.shipment-notes` | `so`, `shipment` |
| `so.shipment-check`, `so.shipment-ship` | `so`, `shipment`, `allocations` |
| `so.pdf` | `so`, and `shipment` with `--shipment` |
| `ro.create` | `customer` |
| `ro.add-line` | `ro`, `item` |
| `ro.add-extra`, `ro.set`, `ro.issue`, `ro.hold`, `ro.complete`, `ro.attach`, `ro.pdf`, `ro.set-notes` | `ro` |
| `ro.receive` | `ro`, `line`, `item`, `location` |
| `to.create` | `source`, `destination` (either may be `None`) |
| `to.add-line` | `to`, `part` |
| `to.issue`, `to.hold`, `to.attach`, `to.pdf`, `to.set-notes` | `to` |
| `to.allocate` | `to`, `line`, `items` |
| `to.complete` | `to`, `items` |
| `part.create` | `category`, or `like`: the part that another flag names |
| `part.set`, `part.set-description`, `part.set-ipn`, `part.set-testable`, `part.param-set`, `part.template-add`, `part.bom-validate`, `part.price-break-add`, `part.stocktake`, `part.attach`, `part.set-notes` | `part` |
| `part.template-set` | `part`, `template` |
| `part.label` | `items` |
| `part.bom-add` | `part`, `child` |
| `part.bom-set` | `part`, `line` |
| `part.substitute-add` | `part`, `line`, `substitute` |
| `part.related-add` | `part`, `other` |
| `part.bom-copy` | `part`, `source` |
| `company.set`, `company.contact-add`, `company.address-add`, `company.attach` | `company` |
| `company.part-add` | `company`, `part` |
| `company.price-break-add`, `company.supplier-part-set` | `company`, `supplier_part` |
| `company.address-set` | `company`, `address` |
| `tag.add`, `barcode.link` | `record`; `args.kind` says what it is |
| `company.create`, `project.create`, `part.param-template-add`, `location.label` | none |

- `outputs` is a list, empty without `--output`; `serials` is `None` or
  empty where none are given.
- `company.part-add --maker` and a `pdf` with `--attach` send two requests,
  and `check` is called for each.
- The note that `stock create` and `build create` send after the record is
  not asked about again: its text is in `args.notes` of the create.
- The payload of `set-notes` holds the whole new note as HTML in `content`,
  with `--append` too.
- A field emptied with `--clear` is in the payload as `""` or `None`, and
  `args.clear` lists the names given.

### A policy written for 0.3.1

It needs `**context` in the signature of `check`, since more events pass
records now. It should also look at what the tool no longer refuses by
itself. `lifted`, above, covers the flags among these at once:

- `args.accept_short` on `po`, `so`, `ro` and `to complete` and on `build
  finish`: an order or build closed short;
- `args.unchecked` on `so.shipment-ship`: a shipment nobody has checked;
- `args.allow_over` on `po.receive`, and a trackable part received with
  `serials` `None`;
- `args.replace` on `stock.set-batch`, `stock.set-supplier-part`,
  `part.set-ipn` and `so.shipment-set`;
- `args.clear` on the set verbs: a rule that a field must be filled in
  should refuse `""` and `None` in the payload;
- `args.accept_status` and `args.concession`, which now also reach
  `build.allocate`, `build.set-allocation` and `stock.install`, and take
  `returned` stock;
- the `description` in the payload of `company.create` and `company.set`;
- `context["project_code"]["active"]`, and a target date that is past
  (`validate.check_not_past` holds the old rule);
- stock in any status on `to.allocate` and `to.complete`, where
  `args.accept_status` lists the ones named;
- outputs of a part with no required test, which `untested` holds on
  `build.complete-outputs`;
- the format of a tracking number, which may be any text;
- a price below zero on an extra line.

These arguments may now be `None`, where a value used to be certain:
`args.notes` on `stock.remove`, `stock.return`, every `set-notes` and
`so.shipment-notes`; `args.price` on `po.add-line` and `po.add-extra`;
`args.date` on `so.shipment-ship`; `args.shipment` on `so.allocate`;
`args.serials` on `build.add-outputs`; `args.like` on `location.create`;
`args.description` on `part.create` and `project.create`; `args.postcode`
and `args.city` on `company.address-add`; `args.keep_when_empty` on
`stock.set`.

In its tests, give `FakeClient` the records, as above. A stand-in for
`resolve.company` or `resolve.stock` has to take further arguments now.

### Nouns of your own

`main()` also takes `config`, a `Config` or a function that returns one,
and `modules`, the table of nouns (`inventree_cli.__main__.MODULES`), to
which a site can add its own or wrap one of these. `Config.stock_status`
names stock statuses beyond the server's.

With a `Config` of your own, `INVENTREE_API_TIMEOUT` and
`INVENTREE_CLI_WAIT` still count where it leaves `timeout` and `wait` open.
`INVENTREE_CLI_MAX_WRITES` always counts: of it and `max_writes` the lower
holds, so whoever runs your command can set it to 0 for an agent that is
only to propose. The other variables are read by
`Config.from_environment()` alone, the log's among them.

A noun is a module with `register(sub, common)`, which returns its verbs,
and `run(client, args)`. End the help of a verb that writes with `(write)`.
Send through `client.write()`, with `record_url` for the record that
changes and `context` for the policy. Mark a request on the side, such as a
note, with `aside=True`, and name the verb that makes it by itself with
`add_with="<noun> <verb>"`; `common.add_note` does both. Read a list that a
check decides on with `client.list_all()`, and one to show with
`client.list()`. `common.read_again(read, what)` is for a closing read that
decides nothing.

## Handing it to an agent

- Give it an InvenTree user of its own, with only the roles it needs: the
  token is the limit that no flag lifts.
- Set `INVENTREE_CLI_MAX_WRITES` to what its work takes, or to 0 where it
  is only to propose. This stops a loop, not an agent that may change its
  own environment.
- Put what it must not do in a [site policy](#site-policy).
- Tell it to read the dry run before it adds `--apply`, to use `--json`,
  and never to repeat a command that ended with 3.

## What it does not do

- It does not delete, cancel, merge or un-send anything, and refuses the
  server's endpoints for that even to a noun of your own.
- It does not close an order or build on which nothing was done, which
  would be a cancel, and it opens none again.
- It does not take off a shipment, an attachment, a tag or a barcode.
- It does not empty a field unless `--clear` offers it. A note, a part's
  description and a parameter are replaced or added to.
- It does not allocate sales orders by itself, because the server's
  auto-allocation also picks stock that is not OK.
- It does not change a price break, a contact, the start date of an order
  or the name of a test once it is there.
- It does not take ranges of serials.

These are decisions for a person, or rare enough to leave to the web UI.

## Development

    inventree_cli/api.py       the client: reads, the one write function, the log
    inventree_cli/recent.py    what the log holds of the last hours: repeats and the ceiling
    inventree_cli/resolve.py   reference to record
    inventree_cli/validate/    the checks, as pure functions with no network
    inventree_cli/cmd_*.py     one module per noun; cmd_stock/ is a package
    inventree_cli/policy.py    the site policy base class
    tests/                     offline; run pytest
    tests/live/                against a throwaway server; see the file's header

To add a verb, put its check in `validate/` as a pure function with a test,
resolve references through `resolve.py`, and send the write through
`Client.write()` and nothing else.

## Licence

MIT.
