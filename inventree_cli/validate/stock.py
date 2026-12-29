"""Stock items."""

from collections.abc import Collection

from .. import CliError
from ..output import quantity as qty
from .common import (batch_text, check_stored_quantity, exact, flag_first, free, full_name,
                     is_substitute, not_ok, not_trackable, results_of, substitute_note,
                     tracked_alike, tracked_apart)


def check_batch_assign(item: dict, batch: str, replace: bool = False) -> str | None:
    """Batch code for an existing stock item. One that has another is
    refused, so that a loop which fills in missing codes cannot overwrite
    a good one, unless the caller says to `replace` it. Returns None when
    the item already carries that code (no-op)."""
    code = batch_text(batch, None)
    if not code:
        raise CliError("batch code is empty")
    current = (item.get("batch") or "").strip()
    if current == code:
        return None
    if current and not replace:
        raise CliError(f"stock pk {item['pk']} already carries batch {current!r}; "
                       "--replace puts the new one in its place")
    return code


def check_serials_free(serials: list[str], taken: dict[str, list[dict]]):
    """`taken` maps serial -> the stock items already carrying it: on the
    same part, or on every part where the site policy asks for that."""
    clashes = []
    for s in serials:
        for item in taken.get(s) or []:
            part = (item.get("part_detail") or {}).get("name") or item.get("part")
            clashes.append(f"{s} (stock pk {item.get('pk')}, part {part})")
    if clashes:
        raise CliError("serial already in use: " + "; ".join(clashes))


def check_part_for_stock(part: dict, serialised: bool):
    """A part that is inactive is taken: it has been retired, and what
    turns up of it still has to be recorded. The target says so
    (inactive_note)."""
    name = full_name(part)
    if part.get("is_template"):
        raise CliError(f"part {name} is a template; create stock on a variant")
    if part.get("virtual"):
        raise CliError(f"part {name} is virtual")
    if serialised and not part.get("trackable"):
        raise CliError(not_trackable(part))


def check_stock_split(item: dict, quantity: float, located: bool = False):
    """Part of a bulk item's quantity moved into a new item. `located`
    says that the caller has a location for the new item, which otherwise
    goes where the item is."""
    check_held(item)
    if item.get("serial"):
        raise CliError(f"stock pk {item.get('pk')} is serialised; a serialised "
                       "item cannot be split")
    if item.get("location") is None and not located:
        raise CliError(f"stock pk {item.get('pk')} has no location; give --location for the "
                       "new item")
    held = float(item.get("quantity") or 0)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    check_stored_quantity(quantity)
    if quantity >= held:
        raise CliError(f"stock pk {item.get('pk')} holds {qty(held)}; a split moves "
                       "less than the whole quantity")
    spare = free(item)
    if exact(quantity) > spare:
        raise CliError(f"stock pk {item.get('pk')} has {qty(max(spare, 0))} free "
                       f"({qty(_allocated(item))} allocated); cannot split off "
                       f"{qty(quantity)}")


def check_stock_move(item: dict, location: dict) -> bool:
    """True when the whole item should be transferred, False when it is
    already there. The item's status is not looked at. Work in progress
    moves from bench to bench, and the server lets it (1.7.7 source,
    2026-12-26)."""
    check_held(item, building_ok=True)
    if float(item.get("quantity") or 0) <= 0:
        raise CliError(f"stock pk {item.get('pk')} holds nothing to move")
    return item.get("location") != location.get("pk")


def check_supplier_part_is_for(supplier_part: dict, part_pk: int):
    if supplier_part.get("part") != part_pk:
        raise CliError(f"supplier part {supplier_part.get('SKU')!r} is for part "
                       f"{supplier_part.get('part')}, not {part_pk}")


def check_reason(notes: str, done: str) -> str:
    """The note of an action that must say why, as it is to be recorded."""
    reason = notes.strip()
    if not reason:
        raise CliError(f"--notes is empty; say why the stock is {done}")
    return reason


def check_supplier_part_assign(item: dict, supplier_part: dict,
                               supplier: dict | None = None,
                               replace: bool = False) -> int | None:
    """Supplier part for an existing stock item, in place of the one it
    links only where the caller says to `replace` it. Returns None when
    the item already links it (no-op). `supplier` is the company named
    with it, which a supplier part given by its pk is not looked up
    under."""
    if supplier is not None and supplier_part.get("supplier") != supplier.get("pk"):
        raise CliError(f"supplier part {supplier_part.get('SKU')!r} (pk "
                       f"{supplier_part.get('pk')}) belongs to supplier "
                       f"{supplier_part.get('supplier')}, not to {supplier.get('name')} "
                       f"(pk {supplier.get('pk')}) as --supplier says")
    check_supplier_part_is_for(supplier_part, item.get("part"))
    current = item.get("supplier_part")
    if current == supplier_part.get("pk"):
        return None
    if item.get("purchase_order"):
        raise CliError(f"stock pk {item.get('pk')} was received on a purchase "
                       "order; its supplier part comes from the order line")
    if current and not replace:
        raise CliError(f"stock pk {item.get('pk')} already links supplier part "
                       f"{current}; --replace puts the new one in its place")
    return supplier_part["pk"]


def check_held(item: dict, building_ok: bool = False):
    """The item is still ours to work on: not sent, installed, consumed or,
    without `building_ok`, in production. The server's in_stock flag is not
    used, as it is also false for stock held in a status such as
    Quarantined, which may well be the stock to split or move."""
    where = {"customer": "with a customer", "sales_order": "on a sales order",
             "belongs_to": "installed in another item",
             "consumed_by": "consumed by a build", "is_building": "in production"}
    for key, text in where.items():
        if item.get(key) and not (building_ok and key == "is_building"):
            raise CliError(f"stock pk {item.get('pk')} is {text}, not in stock")


def check_item_testable(item: dict):
    """A test result goes on stock of a testable part. For any other part
    the server answers the template lookup with HTTP 400 and names neither
    the part nor the cure (1.7.7 source, 2026-12-25). A record that does
    not say is left to the server."""
    pd = item.get("part_detail") or {}
    if pd.get("testable") is False:
        raise CliError(f"part {full_name(pd)} is not flagged testable, so stock pk "
                       f"{item.get('pk')} can hold no test result"
                       + flag_first({"pk": item.get("part")}, "be tested", "testable"))


def _check_bulk(item: dict, quantity: float):
    if item.get("serial"):
        # The server answers success and changes nothing (1.7.7 source,
        # 2026-12-22).
        raise CliError(f"stock pk {item.get('pk')} is serialised; its quantity "
                       "cannot be changed")
    if (item.get("part_detail") or {}).get("trackable") and quantity != int(quantity):
        raise CliError(f"stock pk {item.get('pk')} is a trackable part; quantity "
                       "must be a whole number")


def _allocated(item: dict) -> float:
    return float(item.get("allocated") or 0)


def check_stock_add(item: dict, quantity: float):
    check_held(item)
    if quantity <= 0:
        raise CliError("quantity must be positive")
    _check_bulk(item, quantity)
    check_stored_quantity(quantity)


def check_stock_remove(item: dict, quantity: float) -> float:
    """Returns the quantity the item is left with."""
    check_stock_add(item, quantity)
    held = float(item.get("quantity") or 0)
    spare = free(item)
    if quantity > spare:
        way = ("Take the allocation off first, or record" if _allocated(item) > 0
               else "Record")
        raise CliError(f"stock pk {item.get('pk')} has {qty(max(spare, 0))} free ({qty(held)} less "
                       f"{qty(_allocated(item))} allocated); cannot remove {qty(quantity)}. "
                       f"{way} what is there with `stock count`")
    return exact(held - quantity)


def check_stock_count(item: dict, quantity: float) -> float:
    """A count is taken as it is, also where it is below what is allocated:
    the stock is not there, and the record would go on saying that it is.
    See below_allocated."""
    check_held(item)
    if quantity < 0:
        raise CliError("quantity must not be negative")
    if item.get("serial"):
        if quantity != 1:
            raise CliError(f"stock pk {item.get('pk')} is serialised; it counts as 1. "
                           "Use `stock status` for an item that is lost or destroyed")
        return quantity
    _check_bulk(item, quantity)
    check_stored_quantity(quantity)
    return quantity


def below_allocated(item: dict, quantity: float) -> str:
    """For the target of a count: by how much it is below what is allocated
    of the item, or ""."""
    short = exact(exact(item.get("allocated")) - quantity)
    if short <= 0:
        return ""
    return (f", which is {qty(short)} below the {qty(_allocated(item))} allocated: the orders "
            "or builds that hold it are short")


def status_is(item: dict, code: int) -> bool:
    """Whether the item is in the state `code`. An instance's own state is
    held beside the standard one it stands for."""
    return (item.get("status_custom_key") or item.get("status")) == code


def count_changes(item: dict, quantity: float, location: dict | None) -> bool:
    """Whether a count does more than confirm the record, which the target
    says. It is sent either way, since the server puts every count in the
    item's history. The server stamps the stocktake date of a serialised
    item on every count, of a bulk one only when the count changes its
    quantity or where it is (1.7.7 source, 2026-12-22)."""
    return bool(item.get("serial")
                or (location is not None and location.get("pk") != item.get("location"))
                or exact(quantity) != exact(item.get("quantity")))


def check_serialise(item: dict, part: dict, serials: list[str]) -> float:
    """Returns the quantity left on the item once the serials are split off."""
    check_held(item)
    if item.get("serial"):
        raise CliError(f"stock pk {item.get('pk')} is already serialised")
    check_part_for_stock(part, serialised=True)
    spare = free(item)
    if len(serials) > spare:
        raise CliError(f"stock pk {item.get('pk')} has {qty(max(spare, 0))} free; "
                       f"{len(serials)} serials given")
    return float(item.get("quantity") or 0) - len(serials)


def would_delete(item: dict, resulting: float) -> bool:
    """Whether the server deletes the item when its quantity falls to
    `resulting` (1.7.7 source, 2026-12-22). It keeps one that a build or an
    open order still has an allocation of, at 0 and with its history. A
    field the record does not carry is read the cautious way, and so are
    the other things that make the server keep an item, such as a return
    order line."""
    return (exact(resulting) <= 0 and bool(item.get("delete_on_deplete", True))
            and not item.get("sales_order") and not item.get("installed_items")
            and _allocated(item) <= 0)


def check_keep_when_empty(item: dict, keep: bool | None):
    """`keep` is what `stock set` was asked, None where it was not. The
    server sets the field back whenever it saves an item with a serial
    (1.7.7 source, 2026-12-27)."""
    if keep is False and item.get("serial"):
        raise CliError(f"stock {item['serial']} is serialised; the server always keeps such an "
                       "item when it is empty")


def check_deletion(item: dict, resulting: float, allow_delete: bool) -> bool:
    """True when this change deletes the item and the caller has said so.
    Refused otherwise: a deletion cannot be undone from the write log."""
    if not would_delete(item, resulting):
        return False
    if not allow_delete:
        pk = item.get("pk")
        raise CliError(
            f"stock pk {pk} has delete_on_deplete set: taking it to zero makes the "
            "server delete it, and its notes, test results and attachments are removed "
            "with it. Its history can then no longer be read from the item. Either:\n"
            f"  1. first run `stock set pk:{pk} --keep-when-empty --apply`, then "
            "re-run: the item stays at zero with its history; or\n"
            "  2. re-run with --allow-delete, which deletes the item and those records for "
            "good.")
    return True


# The server's setting that holds an installation to the BOM.
ENFORCE_BOM = "STOCK_ENFORCE_BOM_INSTALLATION"


def _variant_lines(bom: list[dict], variant_of: Collection[int]) -> list[dict]:
    """The lines that a part fills as a variant of the line's own part."""
    return [line for line in bom
            if line.get("allow_variants") and line.get("sub_part") in variant_of]


def bom_place(child: dict, bom: list[dict], variant_of: Collection[int] = ()) -> str | None:
    """How a bill of materials takes a stock item, on the server's own rule
    (1.7.7 source, 2026-12-26): "" for the part of a line, or a variant of
    it where the line allows variants; for a substitute, what the target
    says of it; None where the part is not on the BOM. `bom` is read with
    substitutes=true, and `variant_of` holds the parts that the item's part
    is a variant of."""
    pk = child.get("part")
    part = {"pk": pk, "trackable": (child.get("part_detail") or {}).get("trackable")}
    if any(line.get("sub_part") == pk for line in bom) or any(
            tracked_alike(line.get("sub_part_detail"), part)
            for line in _variant_lines(bom, variant_of)):
        return ""
    for line in bom:
        if is_substitute(line, part, variant_of):
            return substitute_note(line.get("sub_part"),
                                   (line.get("sub_part_detail") or {}).get("name"))
    return None


def check_install(parent: dict, child: dict, quantity: float, bom: list[dict],
                  variant_of: Collection[int] = (), accepted: int | None = None,
                  enforced=None) -> str:
    """Returns what the target says of the child's part, where that is not
    a line of the parent's BOM (bom_place). `accepted` is a status released
    under a concession. `enforced` is the value of the server's setting
    ENFORCE_BOM: only one that is off lets in a part that is not on the
    BOM, and None, a setting that cannot be read, counts as on."""
    check_held(parent)
    check_held(child)
    if child.get("pk") == parent.get("pk"):
        raise CliError("an item cannot be installed in itself")
    unfit = not_ok(f"stock pk {child.get('pk')}", child, accepted)
    if unfit:
        raise CliError(unfit)
    note = bom_place(child, bom, variant_of)
    if note is None:
        if str(enforced).lower() != "false":
            of = next(iter(_variant_lines(bom, variant_of)), None)
            if of:
                own, part = of.get("sub_part_detail") or {}, child.get("part_detail") or {}
                raise CliError(tracked_apart(part.get("name") or child.get("part"),
                                             own.get("name") or of.get("sub_part"),
                                             bool(part.get("trackable"))))
            raise CliError(
                f"part {child.get('part')} is not on the BOM of part {parent.get('part')}, as a "
                "line, a variant that a line allows or a substitute, and the server's setting "
                f"{ENFORCE_BOM} holds an installation to the BOM. If the part belongs there, "
                "add it first (`part bom-add` or `part substitute-add`)")
        name = (parent.get("part_detail") or {}).get("name") or f"part {parent.get('part')}"
        note = f"; not on the BOM of {name}, which this server does not require"
    spare = free(child)
    if quantity < 1 or quantity != int(quantity):
        raise CliError("quantity must be a whole number of 1 or more")
    if quantity > spare:
        raise CliError(f"stock pk {child.get('pk')} has {qty(max(spare, 0))} free; cannot "
                       f"install {qty(quantity)}")
    return note


def check_uninstall(item: dict):
    if not item.get("belongs_to"):
        raise CliError(f"stock pk {item.get('pk')} is not installed in anything")


def check_convert(item: dict, part: dict, options: list[dict]):
    check_held(item)
    if part.get("pk") == item.get("part"):
        raise CliError(f"stock pk {item.get('pk')} is already part {part.get('name')}")
    if item.get("supplier_part"):
        raise CliError(f"stock pk {item.get('pk')} links a supplier part; the server "
                       "does not convert it")
    if not any(option.get("pk") == part.get("pk") for option in options):
        raise CliError(f"part {part.get('name')} is not a variant this item can be "
                       "converted to")
    # The server changes the part and keeps the allocations (1.7.7 source,
    # 2026-12-25), which would then be consumed or shipped as the old part.
    if _allocated(item) > 0:
        raise CliError(f"stock pk {item.get('pk')} has {qty(_allocated(item))} allocated to "
                       "a build or an order for its present part; remove the allocation "
                       "before it is converted")


def check_stock_return(item: dict, quantity: float | None) -> float:
    """Stock coming back from a customer, a sales order or a build that
    consumed it. Returns the quantity to return."""
    pk = item.get("pk")
    if item.get("belongs_to"):
        raise CliError(f"stock pk {pk} is installed in another item; use `stock uninstall`")
    if not (item.get("customer") or item.get("consumed_by") or item.get("sales_order")):
        raise CliError(f"stock pk {pk} is not with a customer or consumed by a build")
    held = float(item.get("quantity") or 0)
    if quantity is None:
        return held
    if quantity <= 0:
        raise CliError("quantity must be positive")
    check_stored_quantity(quantity)
    if quantity > held:
        raise CliError(f"stock pk {pk} holds {qty(held)}; cannot return {qty(quantity)}")
    if item.get("serial") and quantity != held:
        raise CliError(f"stock pk {pk} is serialised; it is returned whole")
    return quantity


def reason_note(notes: str | None) -> str:
    """For the target of a step whose --notes say why: that none was
    given."""
    return "" if (notes or "").strip() else ", no reason given"


def check_test_again(template: dict, results: list[dict], again: bool) -> str:
    """A result for a test that has some already. The server counts the
    latest, so a pass put on record after a failure releases the item: the
    refusal without `again`, and the target with it, say what the latest
    one is. `results` are those of the item. Returns what the target adds,
    or "" for a first result."""
    prior = results_of(template, results)
    if not prior:
        return ""
    latest = prior[-1]
    date = str(latest.get("date") or "")[:10]
    said = (f"the latest a {'PASS' if latest.get('result') else 'FAIL'}"
            + (f" of {date}" if date else ""))
    if not again:
        raise CliError(f"template {template.get('test_name')!r} already has {len(prior)} "
                       f"result(s) on this item, {said} (pk {latest.get('pk')}); it would no "
                       "longer count. Use --again for a repeat of the test")
    return f", after {len(prior)} earlier result(s), {said}"
