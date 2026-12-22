"""Companies, supplier parts, locations and project codes."""

import re

from .. import CliError



def check_company_create(name: str, existing: list[dict]) -> str:
    """A new supplier record. Returns the stripped name."""
    n = " ".join(name.split())
    if not n:
        raise CliError("company name is required")
    for co in existing:
        if (co.get("name") or "").strip().lower() == n.lower():
            raise CliError(f"company {co.get('name')!r} already exists "
                           f"(pk {co.get('pk')})")
    return n


def check_address_add(co: dict, existing: list[dict], title: str, line1: str,
                      postcode: str, city: str, primary: bool) -> str:
    """A postal address on a company record, the one the purchase order
    prints. Returns the stripped title.

    An address already on the record is never changed or demoted here, so
    a new primary address is refused while another one holds the flag.
    """
    t = " ".join(title.split())
    for label, value in (("title", t), ("line 1", line1.strip()),
                         ("postcode", postcode.strip()), ("town or city", city.strip())):
        if not value:
            raise CliError(f"address {label} is required")
    for ad in existing:
        if (ad.get("title") or "").strip().lower() == t.lower():
            raise CliError(f"{co.get('name')!r} already has an address titled "
                           f"{ad.get('title')!r} (pk {ad.get('pk')})")
        if ((ad.get("line1") or "").strip().lower() == line1.strip().lower()
                and (ad.get("postal_code") or "").replace(" ", "").lower()
                == postcode.replace(" ", "").lower()):
            raise CliError(f"{co.get('name')!r} already has this address "
                           f"(pk {ad.get('pk')})")
    if primary:
        held = [ad for ad in existing if ad.get("primary")]
        if held:
            raise CliError(f"{co.get('name')!r} already has a primary address "
                           f"(pk {held[0].get('pk')}); change it in the web UI")
    return t


def check_company_is_supplier(company: dict):
    if not company.get("is_supplier"):
        raise CliError(f"company {company.get('name')!r} is not flagged as a "
                       "supplier")


def check_supplier_part_add(company: dict, part: dict, sku: str | None,
                            existing: list[dict], maker: bool = False) -> str:
    """Supplier part number for a new supplier-part record. `existing`
    are the company's supplier parts. Returns the SKU."""
    name = company.get("name")
    if not company.get("is_supplier"):
        raise CliError(f"{name} is not flagged as a supplier")
    if not company.get("active", True):
        raise CliError(f"{name} is inactive")
    if maker and not company.get("is_manufacturer"):
        raise CliError(f"{name} is not flagged as a manufacturer")
    if not part.get("active"):
        raise CliError(f"part {part.get('name')} is inactive")
    if not part.get("purchaseable"):
        raise CliError(f"part {part.get('name')} is not purchaseable")
    s = " ".join((sku or part.get("name") or "").split())
    if not s:
        raise CliError("supplier part number is empty")
    for e in existing:
        if e.get("part") == part.get("pk"):
            raise CliError(f"{name} already supplies {part.get('name')} "
                           f"(supplier part {e.get('pk')}, {e.get('SKU')!r})")
        if (e.get("SKU") or "").lower() == s.lower():
            raise CliError(f"{name} already has a supplier part {s!r} "
                           f"(pk {e.get('pk')}, part {e.get('part')})")
    return s

LOCATION_COPIED = ("parent", "structural", "external", "location_type")


def check_location_create(name: str, description: str | None, like: dict,
                          siblings: list[dict]) -> dict:
    """Payload for a new stock location beside an existing one: same
    parent, type and flags. `siblings` are the locations under that
    parent."""
    n = " ".join((name or "").split())
    if not n:
        raise CliError("location name is empty")
    if len(n) > 100:
        raise CliError("location name is longer than 100 characters")
    if "/" in n:
        raise CliError("location name must not contain '/'; it separates the path")
    for s in siblings:
        if (s.get("name") or "").lower() == n.lower():
            raise CliError(f"location {s.get('pathstring') or n} already exists "
                           f"(pk {s.get('pk')})")
    d = like.get("description") if description is None else description
    return {"name": n, "description": " ".join((d or "").split()),
            **{k: like.get(k) for k in LOCATION_COPIED}}

PACK_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:\s*([A-Za-zµ]+))?$")


def check_pack_quantity(pack: str) -> str:
    """Pack quantity of a supplier part: a positive number, optionally
    followed by a unit the server converts to the part's own (e.g. '1 m'
    for a part stocked in mm). The server rejects a unit it cannot
    convert."""
    s = " ".join((pack or "").split())
    m = PACK_RE.match(s)
    if not m or float(m[1]) <= 0:
        raise CliError(f"pack quantity {pack!r} is not a positive number with an "
                       "optional unit, e.g. '100' or '1 m'")
    return f"{m[1]} {m[2]}" if m[2] else m[1]


def check_project_create(code: str, description: str, existing: list[dict]) -> dict:
    """Payload for a new project code."""
    c = (code or "").strip()
    if not c:
        raise CliError("project code is empty")
    if len(c) > 50:
        raise CliError(f"project code is {len(c)} characters; InvenTree allows 50")
    for p in existing:
        if (p.get("code") or "").lower() == c.lower():
            raise CliError(f"project code {p.get('code')} already exists (pk {p.get('pk')})")
    d = " ".join((description or "").split())
    if not d:
        raise CliError("description is empty")
    if len(d) > 200:
        raise CliError(f"description is {len(d)} characters; InvenTree allows 200")
    return {"code": c, "description": d}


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


def check_category_create(name: str, description: str | None, parent: int | None,
                          like: dict, siblings: list[dict]) -> dict:
    """Payload for a new part category under `parent`. `like` is the
    category whose settings are copied, or empty."""
    n = " ".join((name or "").split())
    if not n:
        raise CliError("category name is empty")
    if len(n) > 100:
        raise CliError("category name is longer than 100 characters")
    if "/" in n:
        raise CliError("category name must not contain '/'; it separates the path")
    for s in siblings:
        if (s.get("name") or "").lower() == n.lower():
            raise CliError(f"category {s.get('pathstring') or n} already exists "
                           f"(pk {s.get('pk')})")
    d = like.get("description") if description is None else description
    payload = {"name": n, "description": " ".join((d or "").split()), "parent": parent}
    for key in ("structural", "default_location", "default_keywords"):
        if like.get(key):
            payload[key] = like[key]
    return payload


def check_company_set(company: dict, payload: dict, *, same_name=(), supplier_parts=(),
                      open_pos=(), open_sos=(), customer_stock=(), maker_parts=()):
    """Refuse a change that would leave other records wrong. Each list
    holds what was read for that question."""
    name = company.get("name")
    if same_name:
        raise CliError(f"company {same_name[0].get('name')!r} already exists "
                       f"(pk {same_name[0].get('pk')})")
    if payload.get("is_supplier") is False and (supplier_parts or open_pos):
        raise CliError(f"{name} has supplier parts or open purchase orders; it stays "
                       "a supplier")
    if payload.get("is_customer") is False and (open_sos or customer_stock):
        raise CliError(f"{name} has open sales orders or holds stock; it stays a "
                       "customer")
    if payload.get("is_manufacturer") is False and maker_parts:
        raise CliError(f"{name} has manufacturer parts; it stays a manufacturer")


def check_contact_add(company: dict, existing: list[dict], name: str) -> str:
    n = " ".join((name or "").split())
    if not n:
        raise CliError("contact name is empty")
    for contact in existing:
        if (contact.get("name") or "").strip().lower() == n.lower():
            raise CliError(f"{company.get('name')!r} already has a contact "
                           f"{contact.get('name')!r} (pk {contact.get('pk')})")
    return n


def check_address_set(company: dict, address: dict, payload: dict,
                      others: list[dict]):
    """`others` are the company's other addresses."""
    if "title" in payload:
        for other in others:
            if (other.get("title") or "").strip().lower() == payload["title"].lower():
                raise CliError(f"{company.get('name')!r} already has an address titled "
                               f"{other.get('title')!r} (pk {other.get('pk')})")
    if payload.get("primary"):
        held = [ad for ad in others if ad.get("primary")]
        if held:
            raise CliError(f"{company.get('name')!r} already has a primary address "
                           f"(pk {held[0].get('pk')}); change it in the web UI")


def check_supplier_part_set(company: dict, supplier_part: dict, payload: dict,
                            pending_lines: list[dict]):
    if "pack_quantity" in payload and pending_lines:
        # a receipt is converted by the pack quantity in force at the time
        raise CliError(f"supplier part {supplier_part.get('SKU')!r} has purchase order "
                       "lines not yet received; its pack quantity would change what "
                       "they deliver")


def check_supplier_price_break(supplier_part: dict, quantity: float, price: float,
                               existing: list[dict]):
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if price < 0:
        raise CliError("price must not be negative")
    if any(float(b.get("quantity") or 0) == quantity for b in existing):
        raise CliError(f"supplier part {supplier_part.get('SKU')!r} already has a price "
                       f"break at {quantity:g}")
