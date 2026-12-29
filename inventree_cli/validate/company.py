"""Companies, with their contacts, addresses, supplier parts and price
breaks; stock locations and project codes."""

import re
from collections.abc import Collection

from .. import CliError
from ..output import plain
from ..output import quantity as qty
from .common import (already_exists, check_price, check_stored_quantity, flag_first, inactive,
                     inactive_part)

# The longest description the server stores on a company.
_COMPANY_DESCRIPTION_LIMIT = 500


def check_company_description(description: str | None):
    size = len((description or "").strip())
    if size > _COMPANY_DESCRIPTION_LIMIT:
        raise CliError(f"description is {size} characters; InvenTree allows "
                       f"{_COMPANY_DESCRIPTION_LIMIT}")


def given_values(asked: dict, always: Collection[str] = ()) -> dict:
    """The part of a request that says something: a value left empty was
    not given, and is not compared with what is there already (as_asked),
    except those named in `always`."""
    return {k: v for k, v in asked.items()
            if k in always or not (v is None or v is False or v == "")}


def check_company_create(name: str, existing: list[dict], asked: dict | None = None) -> str:
    """A new company record. Returns the name, with runs of spaces made
    one. With `asked`, the request, the refusal of a name that is there
    says whether all of it is there."""
    n = " ".join(name.split())
    if not n:
        raise CliError("company name is required")
    for co in existing:
        if (co.get("name") or "").strip().lower() == n.lower():
            what = f"company {co.get('name')!r}"
            raise CliError(f"{what} already exists (pk {co.get('pk')})" if asked is None
                           else already_exists(what, co, asked))
    return n


def _address_lines(line1, line2, postcode, city) -> tuple:
    line1, line2, postcode, city = (
        " ".join((v or "").lower().split()) for v in (line1, line2, postcode, city))
    return line1, line2, postcode.replace(" ", ""), city


def check_address_add(co: dict, existing: list[dict], title: str, line1: str,
                      postcode: str | None, city: str | None, primary: bool,
                      line2: str = "") -> str:
    """A postal address on a company record, the one the purchase order
    prints. Returns the stripped title. Not every country has postcodes,
    so only the title and line 1 are required; address_gaps says what is
    missing. `primary` is not looked at: see demotion_note."""
    t = " ".join(title.split())
    for label, value in (("title", t), ("line 1", line1.strip())):
        if not value:
            raise CliError(f"address {label} is required")
    lines = _address_lines(line1, line2, postcode, city)
    for ad in existing:
        if (ad.get("title") or "").strip().lower() == t.lower():
            raise CliError(f"{co.get('name')!r} already has an address titled "
                           f"{ad.get('title')!r} (pk {ad.get('pk')}); change it with `company "
                           "address-set`, or give this one another title")
        if _address_lines(*(ad.get(k) for k in ("line1", "line2", "postal_code",
                                                "postal_city"))) == lines:
            raise CliError(f"{co.get('name')!r} already has this address "
                           f"(pk {ad.get('pk')})")
    return t


def address_gaps(postcode: str | None, city: str | None) -> str:
    """For the target of a new address: what it is printed without."""
    return "".join(f", no {what}" for what, value in (("postcode", postcode), ("city", city))
                   if not (value or "").strip())


def demotion_note(co: dict, demoted: list[dict]) -> str:
    """For the target of an address that is made the primary one: that the
    primary address there is, `demoted`, no longer is. The server takes
    the mark off it without a word, and what has no address of its own
    goes by the primary one (1.7.7 source, 2026-12-26)."""
    if not demoted:
        return ""
    named = ", ".join(f"address {ad.get('pk')} {ad.get('title')!r}" for ad in demoted)
    return (f"; {named} is then no longer primary; open orders and unsent shipments of "
            f"{co.get('name')} with no address of their own then use this one")


def address_primary(existing: list[dict], primary: bool) -> bool:
    """Whether a new address is to be the company's primary one: when that
    is asked, and when it is the first. The server makes the only address
    of a company primary whatever it is sent (1.7.7 source, 2026-12-25),
    so the first is sent as what it will be."""
    return bool(primary) or not existing


def check_company_role(company: dict, role: str, write: bool = True):
    """Whether a company is flagged as the supplier, customer or
    manufacturer that a record needs it to be. For a `write` the refusal
    says how the flag is set."""
    if not company.get(f"is_{role}"):
        raise CliError(f"company {company.get('name')} is not flagged as a {role}"
                       + (flag_first(company, "be one", role, "company") if write else ""))


def check_company_is_supplier(company: dict, write: bool = False):
    check_company_role(company, "supplier", write)


def check_company_active(company: dict, role: str):
    """Before something new is recorded for a company in one of its roles."""
    if not company.get("active", True):
        raise CliError(inactive(f"{role} {company.get('name')}",
                                f"company set pk:{company.get('pk')} --active"))


def supplier_part_number(part: dict, sku: str | None) -> str:
    """The number a new supplier part is recorded under: the SKU given,
    else the part's name, with runs of spaces made one. Empty where
    neither holds anything."""
    return " ".join((sku or part.get("name") or "").split())


def check_supplier_part_add(company: dict, part: dict, sku: str | None,
                            existing: list[dict], maker: bool = False) -> str:
    """Supplier part number for a new supplier-part record. `existing`
    are the company's supplier parts, or those of them that are for the
    part or hold the number. A part may have several numbers at one
    supplier, as for cut tape and a reel, but a further one is given and
    never taken from the part's name. Returns the SKU."""
    name = company.get("name")
    check_company_role(company, "supplier")
    check_company_active(company, "supplier")
    if maker:
        check_company_role(company, "manufacturer")
    if not part.get("active"):
        raise CliError(inactive_part(part))
    if not part.get("purchaseable"):
        raise CliError(f"part {part.get('name')} is not purchaseable"
                       + flag_first(part, "be bought", "purchaseable"))
    s = supplier_part_number(part, sku)
    if not s:
        raise CliError("supplier part number is empty")
    for e in existing:
        if (e.get("SKU") or "").lower() == s.lower():
            raise CliError(f"{name} already has a supplier part {s!r} "
                           f"(pk {e.get('pk')}, part {e.get('part')})")
        if sku is None and e.get("part") == part.get("pk"):
            raise CliError(f"{name} already supplies {part.get('name')} "
                           f"(supplier part {e.get('pk')}, {e.get('SKU')!r}); give --sku to "
                           "record another number")
    return s


def also_supplied(part: dict, existing: list[dict]) -> str:
    """For the target of a further supplier part: the numbers the supplier
    has for the part already."""
    held = {e.get("pk"): e.get("SKU") for e in existing if e.get("part") == part.get("pk")}
    return (f" (also supplied as {'; '.join(f'{sku!r}, pk {pk}' for pk, sku in held.items())})"
            if held else "")


def place_name(name: str, what: str) -> str:
    """The name of a new location or category (`what`), with runs of spaces
    made one."""
    n = " ".join((name or "").split())
    if not n:
        raise CliError(f"{what} name is empty")
    if len(n) > 100:
        raise CliError(f"{what} name is longer than 100 characters")
    if "/" in n:
        raise CliError(f"{what} name must not contain '/'; it separates the path")
    return n


LOCATION_COPIED = ("parent", "structural", "external", "location_type")


def check_location_create(name: str, description: str | None, like: dict | None,
                          siblings: list[dict], *, parent: int | None = None,
                          settings: dict | None = None) -> dict:
    """Payload for a new stock location: beside `like`, with its parent,
    type and flags, or else under `parent` (None for the top level) with
    the server's defaults. `settings` are the type and flags given, which
    go before those copied; None there was not given. The description is
    never copied, since it says what the neighbour holds. `siblings` are
    the locations under the same parent."""
    n = place_name(name, "location")
    payload = {"name": n, "description": " ".join((description or "").split()),
               **({k: like.get(k) for k in LOCATION_COPIED} if like else {"parent": parent}),
               **{k: v for k, v in (settings or {}).items() if v is not None}}
    for s in siblings:
        if (s.get("name") or "").lower() == n.lower():
            raise CliError(already_exists(f"location {s.get('pathstring') or n}", s, payload))
    return payload


# A number, and at most one unit: letters (µ in both its codes, ° too), which
# may end in a power, or one of % ' and ". 1e3 is a number and no unit.
PACK_RE = re.compile(r"""^(\d+(?:\.\d+)?)(?:\s*(?![eE]\d)
                         ([A-Za-z\u00b5\u03bc\u00b0]+(?:\u00b2|\u00b3|\^?[23])?|[%'"]))?$""",
                     re.VERBOSE)
# The longest pack quantity the server stores.
_PACK_LIMIT = 25


def check_pack_quantity(pack: str) -> str:
    """Pack quantity of a supplier part: a positive number, optionally
    followed by a unit the server converts to the part's own (e.g. '1 m'
    for a part stocked in mm, or '2 m^2'). The server rejects a unit it
    cannot convert. It reads the text as a sum, in which '2 500' and '10/5'
    have a value, and 1m2 as 1.2 m (1.7.7 source, 2026-12-26), so more than
    one number is refused here and the unit is sent after a space."""
    s = " ".join((pack or "").split())
    m = PACK_RE.match(s)
    if not m or float(m[1]) <= 0:
        raise CliError(f"pack quantity {pack!r} is not a positive number with an "
                       "optional unit, e.g. '100' or '1 m'")
    s = f"{m[1]} {m[2]}" if m[2] else m[1]
    if len(s) > _PACK_LIMIT:
        raise CliError(f"pack quantity is {len(s)} characters; InvenTree allows {_PACK_LIMIT}")
    return s


def pack_text(supplier_part: dict | None) -> str | None:
    """How many pieces the server made of a pack quantity it has stored,
    None where its answer does not say."""
    native = (supplier_part or {}).get("pack_quantity_native")
    if native is None:
        return None
    return (f"one pack of {supplier_part.get('SKU')!r} holds {plain(native)} of the part's own "
            "units")


def check_project_create(code: str, description: str | None, existing: list[dict]) -> dict:
    """Payload for a new project code. The description may be left out
    (None), as on the server; one that is given holds something."""
    c = (code or "").strip()
    if not c:
        raise CliError("project code is empty")
    if len(c) > 50:
        raise CliError(f"project code is {len(c)} characters; InvenTree allows 50")
    payload = {"code": c}
    if description is not None:
        payload["description"] = " ".join(description.split())
    for p in existing:
        if (p.get("code") or "").lower() == c.lower():
            raise CliError(already_exists(f"project code {p.get('code')}", p, payload))
    if description is not None and not payload["description"]:
        raise CliError("description is empty")
    if len(payload.get("description", "")) > 200:
        raise CliError(f"description is {len(payload['description'])} characters; InvenTree "
                       "allows 200")
    return payload


def project_code_text(code: dict) -> str:
    """For the target of a new order or build: the project code it goes
    on. One that is not active is named as such and not refused, as the
    web UI is where it would be made active again."""
    return (f", project code {code.get('code')}"
            + (" (inactive)" if code.get("active") is False else ""))


def check_location_set(location: dict, name: str | None, parent: dict | None,
                       siblings: list[dict], what: str = "location"):
    """A rename or a move in a location or category tree. `siblings` are
    the records under the parent it will be in."""
    if parent is not None:
        path = location.get("pathstring") or ""
        if (parent.get("pk") == location.get("pk")
                or (parent.get("pathstring") or "").startswith(path + "/")):
            raise CliError(f"{what} {path} cannot be moved into itself")
    if name is not None and "/" in name:
        raise CliError(f"{what} name must not contain '/'; it separates the path")
    final = (name or location.get("name") or "").strip().lower()
    for s in siblings:
        if s.get("pk") != location.get("pk") and (s.get("name") or "").lower() == final:
            raise CliError(f"{what} {s.get('pathstring') or s.get('name')} already "
                           f"exists (pk {s.get('pk')})")


_NOT_USED = "; to stop using it give --inactive, or drop the role in the web UI"


def check_company_set(company: dict, payload: dict, *, same_name=(), supplier_parts=(),
                      open_pos=(), open_sos=(), customer_stock=(), maker_parts=()):
    """Refuse a change that would leave other records wrong. Each name
    holds what was read for that question: the records, or whether there
    are any."""
    name = company.get("name")
    if same_name:
        raise CliError(f"company {same_name[0].get('name')!r} already exists "
                       f"(pk {same_name[0].get('pk')})")
    if payload.get("is_supplier") is False and (supplier_parts or open_pos):
        raise CliError(f"{name} has supplier parts or open purchase orders; it stays "
                       f"a supplier{_NOT_USED}")
    if payload.get("is_customer") is False and (open_sos or customer_stock):
        raise CliError(f"{name} has open sales orders or holds stock; it stays a "
                       f"customer{_NOT_USED}")
    if payload.get("is_manufacturer") is False and maker_parts:
        raise CliError(f"{name} has manufacturer parts; it stays a manufacturer{_NOT_USED}")


def check_contact_add(company: dict, existing: list[dict], name: str) -> str:
    n = " ".join((name or "").split())
    if not n:
        raise CliError("contact name is empty")
    for contact in existing:
        if (contact.get("name") or "").strip().lower() == n.lower():
            raise CliError(f"{company.get('name')!r} already has a contact "
                           f"{contact.get('name')!r} (pk {contact.get('pk')}); change it in "
                           "the web UI")
    return n


def check_address_set(company: dict, address: dict, payload: dict,
                      others: list[dict]):
    """`others` are the company's other addresses. `address`, the one
    being changed, is not looked at. One of them that is the primary
    address is no reason to refuse: see demotion_note."""
    if "title" in payload:
        for other in others:
            if (other.get("title") or "").strip().lower() == payload["title"].lower():
                raise CliError(f"{company.get('name')!r} already has an address titled "
                               f"{other.get('title')!r} (pk {other.get('pk')})")


def check_supplier_part_owner(company: dict, supplier_part: dict):
    """A supplier part named by its pk may be any company's."""
    if supplier_part.get("supplier") != company.get("pk"):
        raise CliError(f"supplier part {supplier_part.get('SKU')!r} is not "
                       f"{company.get('name')}'s")


def _open_lines(lines: list[dict] | bool) -> str:
    if not isinstance(lines, list):
        return "open line(s) for it"
    on = list(dict.fromkeys(
        (ln.get("order_detail") or {}).get("reference") or f"order pk {ln.get('order')}"
        for ln in lines))
    *most, last = on
    return f"{len(lines)} open line(s) for it, on {', '.join(most)}{' and ' if most else ''}{last}"


def check_supplier_part_set(company: dict, supplier_part: dict, payload: dict,
                            pending_lines: list[dict] | bool, allow_open_lines: bool = False
                            ) -> str:
    """`pending_lines` are the purchase order lines for the supplier part
    that are short of their quantity on an open order, or whether there
    are any. A receipt is converted by the pack quantity in force at the
    time, so a new one changes what they deliver: that is right where the
    old one was wrong, and not where the supplier has repacked since.
    Returns what the target adds with `allow_open_lines`, or "". `company`
    is not looked at."""
    if "pack_quantity" not in payload or not pending_lines:
        return ""
    lines = _open_lines(pending_lines)
    if not allow_open_lines:
        raise CliError(f"supplier part {supplier_part.get('SKU')!r}: {lines}, would be received "
                       "by the new pack quantity; if those too come in the new pack, give "
                       "--allow-open-lines")
    return f"; {lines}, will be received by the new pack quantity"


def check_supplier_price_break(supplier_part: dict, quantity: float, price: float,
                               existing: list[dict]):
    # the server's own minimum for a price break (1.7.7 source, 2026-12-25)
    if quantity < 1:
        raise CliError("a price break starts at a quantity of 1 or more, got "
                       f"{qty(quantity)}")
    check_stored_quantity(quantity)
    check_price(price)
    for b in existing:
        if float(b.get("quantity") or 0) == quantity:
            raise CliError(f"supplier part {supplier_part.get('SKU')!r} already has a price "
                           f"break at {qty(quantity)} (pk {b.get('pk')}); change it in the web "
                           "UI")
