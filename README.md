# inventree-cli

A command-line tool for [InvenTree](https://inventree.org), for work
that is scripted or handed to an AI agent: purchase orders, goods
receipt, stock, builds, test results, sales orders, shipments and returns.

It is built around one caution. InvenTree's API will do whatever a
script asks, and much of it cannot be undone. So every write here is a
dry run until you add `--apply`, every write is checked against the
server's current state first, there is no delete, and each applied write
is logged with the record as it stood before and after.

    $ inventree-cli po receive 7 --line 12 --quantity 2 --location Stores/Shelf --lot "LOT-0001"
    target:  PO PO-0007 (Contoso, Placed): line 12 BOX-80, 2 of 5 (2 pieces of BOX-80), batch 'LOT-0001', status ok, to Stores/Shelf
    request: POST order/po/7/receive/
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

It wraps the official [inventree](https://github.com/inventree/inventree-python)
Python library. It covers the order-to-shipment path one small
manufacturer uses, and it is not a complete client: see
[What it does not do](#what-it-does-not-do).

## Install and configure

    pip install inventree-cli

    export INVENTREE_API_HOST=https://inventree.example.com
    export INVENTREE_API_TOKEN=inv-...

Those are the names the `inventree` library reads, so one environment
serves both. Optional:

| Variable | Use |
|---|---|
| `INVENTREE_CLI_LOG` | the write log. Default `$XDG_STATE_HOME/inventree-cli/writes.jsonl` |
| `INVENTREE_CLI_CURRENCY` | currency for a price given without `--currency`. Default: the server's |
| `INVENTREE_CLI_COUNTRY` | country for `company address-add` without `--country` |
| `INVENTREE_CLI_RESPONSIBLE` | owner group for a new purchase or sales order. Default: the token's user |

Requires Python 3.11 or later; it is developed on 3.13. Written for
InvenTree 1.7.7 (API 570) with `inventree` 0.25.1, and checked against that
version's source and published API schema rather than a running server.
Status codes are InvenTree's defaults. An instance's own stock states are
read from the server when `--status` names one; `Config.stock_status` can
add further names (see [Site policy](#site-policy)).

### Server versions

A server with another API version gets a warning on stderr and the command
carries on. Check the result of any write there: InvenTree ignores fields
and filters it does not know. A server older than 570 has no note or
history endpoints for this tool to use, and `to allocate` and `to complete`
are refused on it.

## Use

    inventree-cli <noun> <verb> [args] [--json] [--wide] [--limit N] [--apply]

`--json` prints the raw API objects in place of a table. `--limit` caps a
list (default 200) and warns when it truncates. Exit codes: 0 ok, 1
refused or not found, 2 API error.

### How a write goes

1. The verb resolves every reference and reads what it needs.
2. It checks the request against that state and refuses with a message
   that says what is wrong.
3. The site policy, if there is one, may refuse it.
4. It prints the target in words, the HTTP request and the exact payload.
5. Without `--apply` it stops there. With `--apply` it sends the request
   and appends one JSON line to the write log: the command line, the
   payload, and for a change to an existing record the record read from
   the server immediately before and after.

Some actions InvenTree finishes in a background worker after it has
answered: completing and scrapping build outputs, finishing a build,
consuming and auto-allocating, sending a shipment, validating a BOM,
taking stock, and rendering labels and reports. The tool waits up to 60
seconds. If there is still no result it prints `queued` in place of
`applied`; if the server says the work failed, that is an error (exit 2).
A build finish or stocktake that fails on the server cannot be told from
one still waiting, and shows as `queued`. Such a write is logged twice:
once before the wait, marked `"task": "waiting"`, and again with the
outcome.

A change to a record is also an error where the server's answer leaves out
a field that was sent: InvenTree ignores a field it does not know and still
reports success. The log entry names the field.

All of this happens in one function, `Client.write()`, which accepts
POST and PATCH and nothing else. The one POST outside it is `barcode
scan`, a lookup that changes no record and needs no `--apply`; a server
set to keep scan results will record it. A write that changes nothing is
reported as "no change" and not sent. A field is replaced, never
cleared. To reverse a wrong write, read `before` in the log and put it
back by hand.

### References

A bare value is matched on the record's natural key first: a part's
exact IPN or name, a stock item's serial, a supplier part's SKU, an
order's reference (`42` reads as `PO-42` for `po`), a company's
name or a part of it, a location's name or path, a part category's name or path, a test
template's key or name. Only a value that names nothing is tried as a
database pk. A value that names one record and is the pk of another is
refused as ambiguous, because supplier order codes and part numbers are
often all digits. The prefixes `pk:`, `serial:`, `ipn:`, `name:`,
`sku:`, `ref:` and `key:` force a reading. The tool never guesses
between two matches, and an empty reference is refused.

## Read verbs

| Command | Shows |
|---|---|
| `part show <ref>` | one part |
| `part list [--search] [--category] [--active\|--inactive] [--since D]` | parts |
| `part params <ref>` | the part's parameters |
| `part templates <ref>` | its test templates |
| `part bom <ref>` | bill of materials of an assembly |
| `part used-in <ref>` | assemblies that use a part |
| `part requirements <ref>`, `part pricing <ref>` | what orders need of it; its price range |
| `category list [--search]`, `category show <ref>` | part categories |
| `stock show <ref>` | one item with its attachments |
| `stock list [--part] [--batch] [--location] [--serial-prefix] [--serial-from] [--serial-to] [--status] [--search] [--supplier] [--customer] [--allocated] [--expired] [--expiry-before] [--all]` | items in stock; `--all` includes consumed and sold |
| `stock history <ref>` | an item's history, from the server's audit log; empty where that is turned off |
| `stock serials <part>` | a part's latest and next serial number |
| `stock tests <ref>` | test results on an item |
| `stock label <ref>…` | with no `--template`, the stock label templates |
| `company show <ref>` | one company with its addresses and attachments |
| `company list [--supplier] [--customer]`, `company parts <ref>` | companies; a supplier's parts |
| `company contacts <ref>`, `company maker-parts <ref>` | a company's contacts; parts it manufactures |
| `company price-breaks <ref> --supplier-part SP` | a supplier part's price breaks |
| `po list [--open] [--no-target-date] [--late] [--supplier] [--since]`, `po show <ref>` | purchase orders; one order with lines and attachments |
| `build list [--since] [--part] [--open] [--late]`, `build show <ref>` | build orders; one build with its outputs |
| `to list [--open]`, `to show <ref>` | transfer orders; one order with lines and allocations |
| `build lines <ref>`, `build allocations <ref>` | BOM lines with required, allocated and consumed; allocated stock by line |
| `so list [--open] [--customer] [--late]`, `so show <ref>` | sales orders; one order with lines and each shipment's state |
| `location list [--search]`, `location show <ref>`, `project list [--search]` | stock locations; project codes |
| `<noun> attachments <ref>` | files and links on a `part`, `stock` item, `company`, `po`, `so`, `ro`, `to` or `build` |
| `attachment get <pk> [-o FILE]` | saves one of those files. Needs `--apply`; never overwrites |
| `barcode scan <code>` | the record a barcode identifies |
| `tag list [--kind K] [--search]`, `tag show <kind> <ref>` | tags in use; the tags on a record |
| `get <path> [--param NAME=VALUE]…` | any other record endpoint, as JSON. Only under `part/`, `stock/`, `order/`, `build/`, `company/`, `bom/`, `parameter/`, `pricing/`, `note/`, `project-code/`, `generic/status/` and `units/` |

## Write verbs

Each is a dry run unless `--apply` is given.

### Parts, locations, companies

| Command | Checked before sending |
|---|---|
| `part create --name N --description "…" --like <part> [--testable]` | name unused; the pattern part is active, not a template or virtual, and has a category. The new part copies its category, flags and units |
| `part create … --category C` | name unused; category not structural. Flags are the server's defaults |
| `part create … --variant-of T` | T is an active template; its category and flags are copied |
| `part create … --revision-of P --revision R` | P is not itself a revision or a template; the revision code is unused |
| `part set <ref> [--name] [--revision] [--keywords] [--units] [--link] [--minimum-stock] [--category] [--default-location] [--active\|--inactive] [--locked\|--unlocked] [--[no-]trackable] [--[no-]assembly] [--[no-]component] [--[no-]purchaseable] [--[no-]salable] [--[no-]consumable]` | sends only what differs. Refused: units on a part in use; `--trackable` where it would spread to other assemblies, variants that inherit a BOM line among them; dropping a flag that serialised stock or a BOM depends on |
| `category create --name N (--like C \| --parent C)` | name unused under the same parent |
| `category set <ref> [--name] [--description] [--parent] [--default-location] [--keywords]` | no name clash; not into its own subtree |
| `part bom-add <assembly> --part P --quantity N [--note]` | assembly active and not locked; component active, flagged component, not already on the BOM, not the assembly itself; a trackable component needs a trackable assembly. The quantity is per piece, where the web UI has given a line several pieces |
| `part bom-set <assembly> --line L [--quantity] [--note] [--reference] [--optional\|--not-optional]` | assembly not locked; the line is its own, not inherited |
| `part substitute-add <assembly> --line L --substitute P` | as above; substitute active, a component, not already listed |
| `part bom-copy <assembly> --from <assembly>` | target not locked; no component in common; a trackable component needs a trackable target. Copies the source's own lines, not inherited ones. Nothing on the target is removed |
| `part bom-validate <assembly>` | not locked, has a BOM; records it as checked by the token's user |
| `part related-add <ref> --other P` | not already related |
| `part price-break-add <ref> --kind sale\|internal --quantity N --price X` | no break at that quantity; a sale price needs a salable part |
| `part param-template-add --name N [--units] [--choices a,b] [--checkbox]` | name unused |
| `part stocktake <ref>` | part active; one entry a day; stocktake turned on in the server settings |
| `part set-description <ref> --description "…"` | not empty, 250 characters at most |
| `part set-ipn <ref> --ipn X` | the part has no IPN yet; no other part uses it |
| `part param-set <ref> --name N --value V` | the parameter template exists; creates or replaces. A checkbox parameter takes only `1`, `y`, `yes`, `t`, `true`, `ok`, `on` or `0`, `n`, `no`, `f`, `false`, `off`, in upper or lower case, and is sent as `True` or `False`: the server would save any other text as `False` |
| `part set-testable <ref>` | part active, not a template or virtual |
| `part attach <ref> <file>` | as `company attach` |
| `part template-add <part> --name "…" [flags] [--choices a,b]` | part is testable; no template of that name or key |
| `part template-set <part> <template> [flags]` | sends only the fields that differ; never renames, since results cite the key |
| `location create --name N --like <location>` | name unused under the same parent. Copies the parent, type and flags |
| `location set <ref> [--name] [--description] [--parent] [--type]` | no name clash under the parent; not into its own subtree |
| `company create --name N [--supplier] [--customer] [--manufacturer] [--website] [--email] [--currency]` | name unused. A supplier unless a role is given |
| `company set <ref> [--name] [--website] [--email] [--currency] [--active\|--inactive] [--[no-]supplier] [--[no-]customer] [--[no-]manufacturer]` | name unused; a role is not dropped while supplier parts, open orders, held stock or manufacturer parts depend on it. The description is not settable here |
| `company contact-add <ref> --name N [--phone] [--email] [--role]` | no contact of that name |
| `company supplier-part-set <supplier> --supplier-part SP [--description] [--link] [--note] [--pack] [--active\|--inactive]` | the part is that supplier's; pack quantity not changed while order lines await receipt |
| `company price-break-add <supplier> --supplier-part SP --quantity N --price X` | no break at that quantity |
| `company address-set <ref> --address PK [--title] [--line1] […] [--primary]` | the address is the company's; title unused; never demotes another primary address |
| `company part-add <supplier> --part P [--sku S] [--pack Q] [--maker]` | supplier active; part purchaseable; the supplier does not already supply the part or use the SKU. `--maker` records the manufacturer part first |
| `company address-add <ref> --title T --line1 L --postcode P --city C [--primary]` | no address of that title or at that line and postcode; never demotes an existing primary address |
| `company attach <ref> <file>` | file exists, not empty, under 50 MB; skipped if that filename is already attached |
| `project create --code C --description "…"` | code unused, 50 characters at most |

### Stock and test results

| Command | Checked before sending |
|---|---|
| `stock create --part P --location L (--serials S,S \| --quantity N) [--batch B \| --lot L] [--status S]` | part active, trackable if serialised; location not structural; serials an explicit list with no ranges or duplicates, none already in use |
| `stock add <ref> --quantity N [--notes]` | item held, not serialised; whole numbers for a trackable part |
| `stock remove <ref> --quantity N --notes "…"` | as `add`; never more than is unallocated. See [Deletion](#deletion) |
| `stock count <ref> --quantity N [--location L] [--notes]` | item held; not below what is allocated; a serialised item counts as 1. An unchanged count of a bulk item where it already is, is not sent: the server records no stocktake date for it. See [Deletion](#deletion) |
| `stock serialise <ref> --serials S,S --location L` | part trackable; serials unused; no more than is unallocated. See [Deletion](#deletion) |
| `stock set <ref> [--expiry D] [--packaging] [--link] [--owner G] [--keep-when-empty]` | sends only the fields that differ; never clears one |
| `stock status <ref> --status S [--notes]` | status known. Uses the change-status action, so the note lands in the tracking history |
| `stock set-notes <ref> --notes "…"` | not empty |
| `stock set-batch <ref> --batch B` | the item has no batch code yet |
| `stock set-supplier-part <ref> --supplier-part SP` | the item has none; it was not received on a purchase order |
| `stock split <ref> --quantity N [--location L]` | item in stock, not serialised; less than the whole quantity and no more than is unallocated |
| `stock move <ref>… --location L` | items in stock; location not structural |
| `stock install <ref> --item S [--quantity N]` | item held and OK, its part on the BOM, no more than is unallocated |
| `stock uninstall <ref> --location L` | item is installed in another |
| `stock convert <ref> --part P` | P is a variant the item can become; no supplier part |
| `stock return <ref> --location L [--quantity N] --notes "…"` | item with a customer or consumed by a build; never merged back. Against a return order use `ro receive` |
| `stock attach <ref> <file>` | as `company attach` |
| `stock label <ref>… --template T [--printer Q] [-o FILE]` | template enabled and matched exactly; printer an existing CUPS queue. The server renders the PDF; `--apply` saves it and prints it if a printer is named |
| `test add <ref> <template> --pass\|--fail [--value] [--attach F] [--date D] [--again]` | template belongs to the item's part; value and attachment present where the template requires them; refused if a result exists unless `--again` |

`--batch` is for your own code and `--lot` for the maker's marking. Both
go in InvenTree's one batch field. They are separate flags so that a site
policy can hold each to its own format.

### Notes, tags and barcodes

A `<kind>` is `part`, `stock`, `location`, `company`, `po`, `so`, `ro`,
`to` or `build`.

| Command | Checked before sending |
|---|---|
| `part set-notes <ref> --notes "…"`, and the same for `stock`, `build`, `po`, `so`, `ro`, `to` | not empty; replaces the record's note. Refused if the note holds an image, or for text the server would alter |
| `tag add <kind> <ref> <tag>…` | the record's current tags are kept; one already there is not repeated |
| `barcode link <kind> <ref> <code>` | the record has no custom barcode; the code identifies no other record. Not for companies |

A note is given as plain text and stored as a paragraph per line, so
replacing one written in the web UI drops its formatting; the write log
keeps the old version. `stock create --notes` and `build create --notes`
send the note as a second request, after the record exists. Separately, the
`--notes` that an action records in history are limited to 512 characters.

### Labels and report PDFs

The server renders these from its own templates, and may keep a copy on
the record, so they are writes. `--apply` saves the PDF.

| Command | Checked before sending |
|---|---|
| `part label <ref>…`, `location label <ref>…`, `build label <ref>…` `[--template T] [--printer Q] [-o FILE]` | as `stock label`: without `--template`, lists the templates |
| `so pdf <ref> [--shipment N] [--template T] [-o FILE]` | template enabled. `--shipment` renders that shipment, such as a packing list |
| `ro pdf <ref>`, `build pdf <ref>` `[--template T] [-o FILE]` | template enabled |

### Purchase orders

| Command | Checked before sending |
|---|---|
| `po create --supplier C [--target D] [--reference] [--responsible G]` | company is a supplier and active; target date not in the past; reference unused |
| `po add-line <ref> --supplier-part SP --quantity N --price X` | order open; the supplier part is the order supplier's and active. Always a new line, never merged into one already there, at the price given |
| `po add-extra <ref> --reference "…" --quantity N --price X` | order open |
| `po set <ref> [--description] [--supplier-reference] [--currency] [--responsible] [--address PK] [--target]` | order open, or Complete where only the description changes; the address is the supplier's |
| `po set-line <ref> --line L [--price] [--notes] [--quantity] [--target]` | order open; the line is on it; quantity not below what has been received. The price stays unless `--price` is given |
| `po set-extra <ref> --line PK [--reference] [--quantity] [--price] [--notes]` | order open; the line is on it |
| `po hold <ref>` | order Pending or Placed. `po issue` takes it off hold |
| `po issue <ref>` | order Pending or On Hold, with at least one line |
| `po receive <ref> --line L --quantity N --location L [--batch \| --lot] [--serials] [--status]` | order Placed; never more than the line still awaits; a trackable part needs one serial per unit. Uses the server's receive action, so the line's received quantity rises as it does in the web UI |
| `po attach <ref> <file>` | as `company attach` |
| `po pdf <ref> [--template T] [-o FILE]` | template enabled. `--apply` saves the PDF and makes sure a copy is attached to the order |
| `po complete <ref>` | order Placed, every line fully received |

### Return orders

| Command | Checked before sending |
|---|---|
| `ro create --customer C [--target D]` | return orders enabled on the server; company is a customer and active; reference unused |
| `ro add-line <ref> --item S [--quantity N]` | order open; the stock is with its customer and not already on the order |
| `ro add-extra <ref> --reference "…" --quantity N`, `ro set <ref> […]` | order open |
| `ro issue <ref>`, `ro hold <ref>` | state allows it; issue needs a line |
| `ro receive <ref> --line PK --location L [--status S]` | order In Progress; line not yet received; the stock still with the customer and enough of it. The stock arrives Quarantined unless `--status` says otherwise. With no order use `stock return` |
| `ro complete <ref>` | every line received |
| `ro attach <ref> <file>` | as `company attach` |

`ro list [--open] [--customer]` and `ro show <ref>` read them.

### Transfer orders

A planned move of stock between locations or, with `--consume`, its
removal. The server checks little of this itself, so the tool does.

| Command | Checked before sending |
|---|---|
| `to create [--from L] (--to L \| --consume) [--target D]` | transfer orders enabled on the server; destination not structural and not the source; reference unused |
| `to add-line <ref> --part P --quantity N` | order open; part active, not virtual, not already listed; whole numbers for a trackable part |
| `to issue <ref>`, `to hold <ref>` | state allows it; issue needs a line. `to issue` takes it off hold |
| `to allocate <ref> --line L (--serials S,S \| --stock S --quantity N)` | the item is the line's part or a variant, in stock, under the source; never more than is free, counting other transfer orders, or than the line needs. Nothing serialised on a consume order |
| `to complete <ref>` | order Issued, every line fully allocated, each item still in stock and not allocated beyond its quantity. A consume order leaves an emptied item in the records at 0 |
| `to attach <ref> <file>`, `to pdf <ref>` | as for other orders |

### Build orders

| Command | Checked before sending |
|---|---|
| `build create --part P --quantity N [--notes] [--target D]` | part is an active assembly; quantity whole for a trackable part |
| `build set-notes <ref> --notes "…"` | not empty |
| `build issue <ref>` | build Pending or On Hold |
| `build add-outputs <ref> --serials S,S` | build in Production; serials not in use; no more outputs than the build has room for |
| `build allocate <ref> --line L --stock S [--quantity N] [--output O]` | item is the line's part, or a variant where the line allows one, in stock and OK; never more than the item has free or the line still needs (consumed stock counts); a trackable line needs `--output`, and takes the BOM quantity times its pieces for that output |
| `build auto-allocate <ref>`, `build unallocate <ref> --line L [--output O]` | build open. `unallocate` removes the line's allocations for the output given, or those with no output when none is given, says how many and how much, and reports "no change" where there are none. Without `--output`, a trackable line is refused unless it holds allocations with no output. `auto-allocate` is refused while any stock it could draw on is not OK, as the server would also take Attention, Damaged and Returned stock |
| `build set <ref> [--title] [--target] [--priority] [--destination]` | build not closed |
| `build set-allocation <ref> --allocation PK --quantity N` | within what the item has free and the line needs; not a trackable line |
| `build consume <ref> --line L` | build in Production; line untracked and allocated |
| `build scrap-outputs <ref> --outputs S,S --location L --notes "…"` | outputs still in production. They become Rejected and allocated stock is consumed; this cannot be undone |
| `build hold <ref>` | build Pending or Production. `build issue` takes it off hold |
| `build attach <ref> <file>` | as `company attach` |
| `build complete-outputs <ref> --outputs S,S --location L` | every enabled, required test template has a passing latest result on each output |
| `build finish <ref>` | no output still in production; every tracked line allocated or consumed in full |

### Sales orders and shipments

| Command | Checked before sending |
|---|---|
| `so create --customer C [--target D]`, `so add-line`, `so add-extra`, `so issue`, `so set` | company is a customer; order open; a field is replaced, never cleared |
| `so set-line`, `so set-extra <ref> --line L […]` | order open; quantity not below what is allocated or shipped |
| `so hold <ref>` | order Pending or In Progress. `so issue` takes it off hold |
| `so shipment-add <ref> [--shipment N] [--tracking T]` | order open; reference unused |
| `so attach <ref> <file>` | as `company attach` |
| `so allocate <ref> --line L (--serials S,S \| --stock S --quantity N) [--shipment N]` | shipment not yet checked or sent; each item is the line's part, in stock, OK and not over-allocated |
| `so shipment-notes <ref> --shipment N --notes "…"` | order not closed |
| `so shipment-set <ref> --shipment N [--tracking T] [--delivery-date D] [--invoice] [--link] [--address PK]` | tracking added but never changed after despatch; delivery date after the shipment date; the address is the customer's and fixed after despatch |
| `so shipment-check <ref> --shipment N [--uncheck]` | stock allocated; does not overwrite another user's check |
| `so shipment-ship <ref> --shipment N --date D [--tracking T \| --no-tracking]` | shipment checked; every item in stock, finished and OK; a tracking number on record or `--no-tracking`. The stock goes to the customer and the tool cannot undo it |
| `so complete <ref>` | every shipment sent, every line shipped in full |

A shipment moves one way: pending, checked, shipped, delivered.
`--uncheck` is the one step back, and only before despatch.

`so allocate` and `so shipment-ship` take `--accept-status attention|damaged
--concession REF` to release stock that is not OK. The reference is
required and goes in the write log. What makes it valid is for a site
policy to say.

## Deletion

There is no delete verb, but InvenTree itself deletes a stock item whose
quantity reaches zero when the item has `delete_on_deplete` set (unless
it is on a sales order or has items installed). Its notes, test results
and attachments go with it, and its history can no longer be read from
the item.

So `stock remove`, `count` and `serialise` refuse a change that would do
that. Either pass `--allow-delete`, or first run `stock set <ref>
--keep-when-empty` and the item stays at zero with its history. With
`--allow-delete --apply`, the write log also gets the item's history,
notes, test results and attachment list as they stood, though that cannot
put the item back.

## What it does not do

There is no delete, cancel or un-send, no completing an order or build
short, and no removing a shipment, tag or barcode. Those are decisions, and they stay in
the web UI. There is no sales-order auto-allocation, because the server's
also picks stock that is not OK.

It has no stock merge (it deletes the merged items and their history).

## Site policy

Most sites have rules InvenTree does not know: a serial number format,
suppliers that must be approved before an order is raised, a field that
must be filled in. Subclass `Policy` and start the tool from your own
entry point:

```python
import re, sys
from inventree_cli import CliError
from inventree_cli.__main__ import main
from inventree_cli.policy import Policy

class Site(Policy):
    global_serials = True          # a serial is used once, across all parts

    def is_serial(self, value):    # this shape is never a database pk
        return bool(re.fullmatch(r"SN\d{6}", value))

    def check(self, event, *, args, payload, **context):
        if event == "po.create" and "APPROVED" not in context["supplier"]["description"]:
            raise CliError(f"{context['supplier']['name']} is not an approved supplier")
        for s in context.get("serials") or []:
            if not self.is_serial(s):
                raise CliError(f"serial {s!r} is not SN followed by six digits")

sys.exit(main(policy=Site()))
```

`check` is called for every write, dry run or not, before anything is
printed. The one exception is the note that `stock create` and `build
create` send after the record: the policy has seen the create, with the
text in `args.notes`. A `set-notes` payload holds the note as HTML in
`content`. `event` is `<noun>.<verb>`. It also receives `client`, `args`
(the parsed command line), `method`, `url` and `payload`, and these
records where the verb has resolved them:

| Event | Context |
|---|---|
| `po.create` | `supplier` |
| `po.issue`, `po.hold`, `po.set`, `po.set-extra` | `po` |
| `po.set-line` | `po`, `line` |
| `po.receive` | `po`, `line`, `part`, `serials` |
| `stock.create` | `part`, `location`, `serials` |
| `stock.set-batch`, `stock.set` | `item` |
| `stock.add`, `stock.remove` | `item` |
| `stock.count` | `item`, and `location` with `--location` |
| `stock.serialise` | `item`, `part`, `serials` |
| `stock.move` | `items` |
| `stock.install` | `item`, `child` |
| `stock.uninstall` | `item` |
| `stock.return` | `item`, `location` |
| `stock.convert` | `item`, `part` |
| `location.set` | `location` |
| `build.create` | `part` |
| `build.issue`, `build.hold`, `build.set` | `build` |
| `build.set-allocation` | `build`, `line`, `item` |
| `build.consume` | `build`, `line` |
| `build.scrap-outputs` | `build`, `outputs`, `location` |
| `build.add-outputs` | `build`, `serials` |
| `so.create` | `customer` |
| `so.hold`, `so.add-extra`, `so.shipment-add` | `so` |
| `so.set-line`, `so.set-extra` | `so`, `line` |
| `so.allocate` | `so`, `line`, `shipment`, `items` |
| `so.shipment-ship` | `so`, `shipment`, `allocations` |
| `part.create` | `like` or `category` |
| `part.param-set`, `part.set`, `part.bom-validate`, `part.price-break-add`, `part.stocktake` | `part` |
| `part.bom-set` | `part`, `line` |
| `part.substitute-add` | `part`, `line`, `substitute` |
| `part.related-add` | `part`, `other` |
| `part.bom-copy` | `part`, `source` |
| `category.set` | `category` |
| `po.pdf` | `po` |
| `so.pdf` | `so`, and `shipment` with `--shipment` |
| `ro.pdf` | `ro` |
| `build.pdf` | `build` |
| `part.set-notes`, `po.set-notes`, `so.set-notes`, `ro.set-notes`, `build.set-notes` | `part`, `po`, `so`, `ro`, `build` |
| `stock.set-notes` | `item` |
| `tag.add`, `barcode.link` | `record`; `args.kind` says what it is |
| `to.create` | `source`, `destination` (either may be `None`) |
| `to.add-line` | `to`, `part` |
| `to.issue`, `to.hold`, `to.pdf`, `to.set-notes` | `to` |
| `to.allocate` | `to`, `line`, `items` |
| `to.complete` | `to`, `items` |
| `company.set`, `company.contact-add` | `company` |
| `company.price-break-add`, `company.supplier-part-set` | `company`, `supplier_part` |
| `company.address-set` | `company`, `address` |
| `ro.create` | `customer` |
| `ro.add-line` | `ro`, `item` |
| `ro.add-extra`, `ro.set`, `ro.issue`, `ro.hold`, `ro.complete` | `ro` |
| `ro.receive` | `ro`, `line`, `item`, `location` |

`main()` also takes `config`, a `Config` or a function returning one,
and `modules`, the noun table, to which a site can add nouns of its own
or wrap one of these. A noun module has `register(sub, common)`, which
returns its verbs so a wrapper can add to them, and `run(client, args)`.

To test a policy without a server, `inventree_cli.testing` has a
`FakeClient` with canned answers and the real write path:

```python
from inventree_cli.testing import FakeClient, refused

def test_unapproved_supplier(monkeypatch):
    monkeypatch.setattr("inventree_cli.resolve.company",
                        lambda c, ref: {"pk": 1, "name": "Contoso", "is_supplier": True,
                                        "active": True, "description": ""})
    assert refused(FakeClient(Site()), "po", "create", "--supplier", "Contoso") == \
        "Contoso is not an approved supplier"
```

## Development

    inventree_cli/api.py       the client: pagination, the one write function, the log
    inventree_cli/resolve.py   reference to record
    inventree_cli/validate/    the checks, as pure functions with no network
    inventree_cli/cmd_*.py     one module per noun
    inventree_cli/policy.py    the site policy base class
    tests/                     offline; run pytest
    tests/live/                against a throwaway server; see the file's header

To add a verb, put its check in `validate/` as a pure function with a
test, resolve references through `resolve.py`, and send the write
through `Client.write()` and nothing else.

## Licence

MIT.
