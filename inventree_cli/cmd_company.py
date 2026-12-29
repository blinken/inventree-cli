"""Companies: suppliers, customers and manufacturers, with their contacts,
addresses, supplier parts and price breaks."""

import argparse

from . import CliError, SentError, common, resolve, validate
from .output import changes, emit_json, kv, no_change, printable, table
from .output import quantity as qty


def register(sub, flags):
    p = sub.add_parser("company", help="suppliers, customers and manufacturers")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("show", parents=[flags], help="one company by pk or name")
    x.add_argument("ref")
    x = s.add_parser("list", parents=[flags], help="list companies")
    x.add_argument("--supplier", action="store_true")
    x.add_argument("--customer", action="store_true")
    x = s.add_parser("parts", parents=[flags], help="parts supplied by a company")
    x.add_argument("ref")
    x = s.add_parser("part-add", parents=[flags],
                     help="record that a supplier supplies a part (write)")
    x.add_argument("ref", help="supplier")
    x.add_argument("--part", required=True, help="pk, IPN or name")
    x.add_argument("--sku", help="supplier's part number; default: the part name. Needed for "
                                 "a further number for a part it supplies already")
    x.add_argument("--pack", help="what one order unit holds, in the part's units "
                                  "or convertible to them, e.g. '1 m' for wire "
                                  "stocked in mm or '2 m^2' for foil; default 1")
    x.add_argument("--maker", action="store_true",
                   help="the supplier also makes the part: record the "
                        "manufacturer part too, with the same number")
    x = s.add_parser("attach", parents=[flags],
                     help="upload a file to a company record (write)")
    x.add_argument("ref")
    common.attach_parser(x)
    common.attachments_parser(s, flags)
    x = s.add_parser("address-add", parents=[flags],
                     help="add a postal address to a company record (write)")
    x.add_argument("ref")
    x.add_argument("--title", required=True, help="e.g. 'Head Office'")
    x.add_argument("--line1", required=True)
    x.add_argument("--line2", default="")
    x.add_argument("--postcode")
    x.add_argument("--city")
    x.add_argument("--province", default="")
    x.add_argument("--country", help="default: the configured country")
    x.add_argument("--primary", action="store_true",
                   help="the address the purchase order prints, in place of the one "
                        "that is primary now. A company's first address is primary "
                        "whether asked or not")
    x = s.add_parser("create", parents=[flags],
                     help="create a company record, a supplier unless said "
                          "otherwise (write)")
    x.add_argument("--name", required=True)
    for role in ROLES:
        x.add_argument(f"--{role}", action="store_true")
    x.add_argument("--description", help="500 characters at most")
    x.add_argument("--website", default="")
    x.add_argument("--email", default="")
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    x = s.add_parser("set", parents=[flags],
                     help="change a company's fields or roles (write)")
    x.add_argument("ref")
    for field in ("name", "description", "website", "email", "currency"):
        x.add_argument(f"--{field}")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--active", dest="active", action="store_true", default=None)
    g.add_argument("--inactive", dest="active", action="store_false", default=None)
    for role in ROLES:
        x.add_argument(f"--{role}", action=argparse.BooleanOptionalAction, default=None)
    common.clear_arg(x, "company.set")
    x = s.add_parser("contacts", parents=[flags], help="a company's contacts")
    x.add_argument("ref")
    x = s.add_parser("contact-add", parents=[flags], help="add a contact (write)")
    x.add_argument("ref")
    x.add_argument("--name", required=True)
    for field in ("phone", "email", "role"):
        x.add_argument(f"--{field}", default="")
    x = s.add_parser("maker-parts", parents=[flags],
                     help="parts a company manufactures")
    x.add_argument("ref")
    x = s.add_parser("price-breaks", parents=[flags],
                     help="a supplier part's price breaks")
    x.add_argument("ref", help="supplier")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    x = s.add_parser("price-break-add", parents=[flags],
                     help="add a price break to a supplier part (write)")
    x.add_argument("ref", help="supplier")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    x.add_argument("--quantity", required=True, type=validate.finite_number,
                   help="the quantity the price holds from, 1 or more")
    x.add_argument("--price", required=True, type=validate.finite_number)
    x.add_argument("--currency", help="default: the supplier's currency, else the "
                                      "configured one, else the server's")
    x = s.add_parser("supplier-part-set", parents=[flags],
                     help="change a supplier part (write)")
    x.add_argument("ref", help="supplier")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    for field in ("description", "link", "note", "pack"):
        x.add_argument(f"--{field}")
    x.add_argument("--allow-open-lines", action="store_true",
                   help="change --pack although order lines wait to be received by it")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--active", dest="active", action="store_true", default=None)
    g.add_argument("--inactive", dest="active", action="store_false", default=None)
    common.clear_arg(x, "company.supplier-part-set")
    x = s.add_parser("address-set", parents=[flags], help="change an address (write)")
    x.add_argument("ref")
    x.add_argument("--address", required=True, type=int, help="address pk")
    for field in ("title", "line1", "line2", "postcode", "city", "province",
                  "country"):
        x.add_argument(f"--{field}")
    x.add_argument("--primary", action="store_true", default=None,
                   help="the address orders print, in place of the one that is primary now")
    common.clear_arg(x, "company.address-set")
    return s


ROLES = ("supplier", "customer", "manufacturer")


COLS = [("pk", "pk", 6), ("name", "name", 28), ("supplier", "is_supplier"),
        ("customer", "is_customer"), ("active", "active"),
        ("description", "description", 90)]

SHOW = [("pk", "pk"), ("name", "name"), ("supplier", "is_supplier"),
        ("manufacturer", "is_manufacturer"), ("customer", "is_customer"),
        ("active", "active"), ("currency", "currency"),
        ("description", "description"), ("website", "website"),
        ("email", "email"), ("parts supplied", "parts_supplied")]


def show(c, a, keys=SHOW):
    obj = resolve.company(c, a.ref)
    if a.json:
        return emit_json(obj)
    kv(obj, keys)
    atts = c.list("attachment/", limit=a.limit, model_type="company",
                  model_id=obj["pk"])
    common.attachment_lines(atts)
    addrs = c.list("company/address/", limit=a.limit, company=obj["pk"])
    print(f"addresses ({len(addrs)}):")
    for ad in addrs:
        parts = [ad.get(k) for k in ("line1", "line2", "postal_code",
                                     "postal_city", "province", "country")]
        print(printable(f"  {ad.get('pk')}  {ad.get('title') or ''}"
                        f"{' [primary]' if ad.get('primary') else ''}: "
                        + ", ".join(p for p in parts if p)))


def list_(c, a, cols=COLS):
    params = {}
    if a.supplier:
        params["is_supplier"] = "true"
    if a.customer:
        params["is_customer"] = "true"
    rows = c.list("company/", limit=a.limit, ordering="name", **params)
    emit_json(rows) if a.json else table(rows, cols, a.wide)


def run(c, a):
    VERBS[a.verb](c, a)


def parts(c, a):
    co = resolve.company(c, a.ref)
    rows = c.list("company/part/", limit=a.limit, supplier=co["pk"],
                  part_detail="true")
    if a.json:
        return emit_json(rows)
    print(printable(f"company {co['pk']} {co['name']}"))
    table(rows, [("pk", "pk", 6), ("SKU", "SKU", 24), ("MPN", "MPN", 24),
                 ("part", "part"), ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
                 ("name", lambda r: (r.get("part_detail") or {}).get("name"), 30),
                 ("active", "active"), ("pack", "pack_quantity")], a.wide)


def part_add(c, a):
    co = resolve.company(c, a.ref, whole=True)
    part = resolve.part(c, a.part)
    for flag, given in (("--sku", a.sku), ("--pack", a.pack)):
        validate.check_given(flag, given)
    pack = validate.check_pack_quantity(a.pack) if a.pack is not None else None
    # A supplier may have more parts than a check should read, so the
    # server is asked the two questions the check decides: does the
    # supplier supply this part, and does it use this number. Its SKU
    # filter takes one case only (1.7.7 source, 2026-12-25), so its
    # search finds the numbers and the check compares them.
    number = validate.supplier_part_number(part, a.sku)
    existing = c.list_all("company/part/", supplier=co["pk"], part=part["pk"])
    if number:
        existing = [*existing,
                    *c.list_all("company/part/", supplier=co["pk"], search=number)]
    # Two records where the supplier also makes the part: the company as
    # manufacturer, then as supplier of that part.
    made = [m for m in c.list_all("company/part/manufacturer/", part=part["pk"],
                                  manufacturer=co["pk"])
            if m.get("MPN") == number] if a.maker else []
    payload = {"part": part["pk"], "supplier": co["pk"], "SKU": number,
               **({"pack_quantity": pack} if pack else {}),
               **({"manufacturer_part": made[0]["pk"]} if made else {})}
    held = validate.as_asked(existing, payload) if made or not a.maker else None
    if held:
        return no_change(f"supplier part {number!r} of {co['name']} is already there as asked "
                         f"(pk {held['pk']})")
    sku = validate.check_supplier_part_add(co, part, a.sku, existing, a.maker)
    label = (f"{co['name']} supplies {part['name']} as {sku!r}"
             + validate.also_supplied(part, existing))
    context = {"company": co, "part": part}
    if a.maker and not made:
        resp = c.write("POST", "company/part/manufacturer/",
                       {"part": part["pk"], "manufacturer": co["pk"], "MPN": sku},
                       target=f"{label}: manufacturer part", context=context, aside=True)
        if resp is None:
            print("then the supplier part, linked to the manufacturer part created above:")
        elif resp.get("pk") is None:
            raise SentError(f"the manufacturer part {sku!r} was created, but the server did not "
                            "say which it is, so the supplier part was not sent. Run the "
                            "command again: it finds the one and adds the other")
        else:
            payload["manufacturer_part"] = resp["pk"]
    resp = c.write("POST", "company/part/", payload, target=f"{label}: supplier part",
                   context=context)
    if pack:
        _say_pack(resp)


def _say_pack(supplier_part: dict | None):
    """What the server made of a pack quantity, once it has stored one."""
    text = validate.pack_text(supplier_part)
    if text:
        print(printable(text))


def attach(c, a):
    co = resolve.company(c, a.ref, whole=True)
    common.attach(c, a, "company", co["pk"], f"company {co['pk']} {co['name']}",
                  co["name"], context={"company": co})


def attachments(c, a):
    co = resolve.company(c, a.ref)
    common.attachments(c, a, "company", co["pk"], f"company {co['pk']} {co['name']}")


def address_add(c, a):
    co = resolve.company(c, a.ref, whole=True)
    for flag, given in (("--postcode", a.postcode), ("--city", a.city),
                        ("--country", a.country)):
        validate.check_given(flag, given)
    postcode, city = (a.postcode or "").strip(), (a.city or "").strip()
    existing = c.list_all("company/address/", company=co["pk"])
    primary = validate.address_primary(existing, a.primary)
    title = " ".join(a.title.split())
    payload = {"company": co["pk"], "title": title, "primary": primary,
               "line1": a.line1.strip(), "line2": a.line2.strip(),
               "postal_code": postcode, "postal_city": city,
               "province": a.province.strip(),
               "country": (a.country or c.config.country or "").strip()}
    held = validate.as_asked(existing, validate.given_values(
        payload, ("title", "line1", "line2", "postal_code", "postal_city")))
    if held:
        return no_change(f"address {title!r} of {co['name']} is already there as asked "
                         f"(pk {held['pk']})")
    validate.check_address_add(co, existing, a.title, a.line1, postcode, city, a.primary,
                               a.line2)
    demoted = [ad for ad in existing if ad.get("primary")] if a.primary else []
    first = " (first address, so primary)" if primary and not a.primary else ""
    c.write("POST", "company/address/", payload,
            target=f"company {co['pk']} {co['name']}: address {title!r}{first}"
                   + validate.address_gaps(postcode, city)
                   + validate.demotion_note(co, demoted),
            record_url=[_address_url(ad) for ad in demoted] or None,
            context={"company": co})


def _address_url(address: dict) -> str:
    return f"company/address/{address['pk']}/"


def create(c, a):
    validate.check_given("--description", a.description)
    validate.check_company_description(a.description)
    validate.check_given("--currency", a.currency)
    wanted = a.name.strip()
    # an empty search would list every company
    existing = c.list_all("company/", search=wanted) if wanted else []
    roles = [r for r in ROLES if getattr(a, r)] or ["supplier"]
    payload = {"name": " ".join(a.name.split()), **{f"is_{r}": r in roles for r in ROLES},
               "currency": a.currency or c.config.currency,
               "website": a.website, "email": a.email}
    if not payload["currency"]:
        del payload["currency"]
    if a.description is not None:
        payload["description"] = a.description.strip()
    name = validate.check_company_create(a.name, existing, payload)
    c.write("POST", "company/", payload, target=f"new {' and '.join(roles)} {name!r}")


def set_(c, a):
    clear = common.cleared(a)
    co = resolve.company(c, a.ref, whole=True)
    pk = co["pk"]
    validate.check_company_description(a.description)
    payload = validate.check_field_changes(co, {
        "name": a.name, "description": a.description, "website": a.website, "email": a.email,
        "currency": a.currency, "active": a.active,
        **{f"is_{r}": getattr(a, r) for r in ROLES}}, clear)
    if payload is None:
        no_change(f"{co['name']} already reads as given")
        return
    facts = {}
    if "name" in payload:
        facts["same_name"] = [
            r for r in c.list_all("company/", search=payload["name"])
            if r["pk"] != pk and r.get("name", "").lower() == payload["name"].lower()]
    if payload.get("is_supplier") is False:
        facts["supplier_parts"] = c.exists("company/part/", supplier=pk)
        facts["open_pos"] = c.exists("order/po/", supplier=pk, outstanding="true")
    if payload.get("is_customer") is False:
        facts["open_sos"] = c.exists("order/so/", customer=pk, outstanding="true")
        facts["customer_stock"] = c.exists("stock/", customer=pk)
    if payload.get("is_manufacturer") is False:
        facts["maker_parts"] = c.exists("company/part/manufacturer/", manufacturer=pk)
    validate.check_company_set(co, payload, **facts)
    changes(co, payload)
    c.write("PATCH", f"company/{pk}/", payload,
            target=f"company {pk} {co['name']}: {validate.fields_text(payload, clear)}",
            record_url=f"company/{pk}/", context={"company": co})


def contacts(c, a):
    co = resolve.company(c, a.ref)
    rows = c.list("company/contact/", limit=a.limit, company=co["pk"])
    if a.json:
        return emit_json(rows)
    print(printable(f"company {co['pk']} {co['name']}"))
    table(rows, [("pk", "pk", 6), ("name", "name", 30), ("role", "role", 24),
                 ("phone", "phone", 20), ("email", "email", 40)], a.wide)


def contact_add(c, a):
    co = resolve.company(c, a.ref, whole=True)
    existing = c.list_all("company/contact/", company=co["pk"])
    name = " ".join(a.name.split())
    payload = {"company": co["pk"], "name": name, "phone": a.phone.strip(),
               "email": a.email.strip(), "role": a.role.strip()}
    held = validate.as_asked(existing, validate.given_values(payload, ("name",)))
    if held:
        return no_change(f"contact {name!r} of {co['name']} is already there as asked "
                         f"(pk {held['pk']})")
    validate.check_contact_add(co, existing, a.name)
    c.write("POST", "company/contact/", payload,
            target=f"company {co['pk']} {co['name']}: contact {name!r}",
            context={"company": co})


def maker_parts(c, a):
    co = resolve.company(c, a.ref)
    rows = c.list("company/part/manufacturer/", limit=a.limit, manufacturer=co["pk"],
                  part_detail="true")
    if a.json:
        return emit_json(rows)
    print(printable(f"company {co['pk']} {co['name']}"))
    table(rows, [("pk", "pk", 6), ("MPN", "MPN", 24), ("part", "part"),
                 ("name", lambda r: (r.get("part_detail") or {}).get("name"), 30),
                 ("link", "link", 50)], a.wide)


def _supplier_part(c, a, whole: bool = False):
    co = resolve.company(c, a.ref, whole=whole)
    sp = resolve.supplier_part(c, a.supplier_part, supplier_pk=co["pk"])
    validate.check_supplier_part_owner(co, sp)
    return co, sp


def price_breaks(c, a):
    co, sp = _supplier_part(c, a)
    rows = c.list("company/price-break/", limit=a.limit, part=sp["pk"])
    if a.json:
        return emit_json(rows)
    print(printable(f"{co['name']} {sp.get('SKU')}"))
    table(rows, [("pk", "pk", 6), ("qty", "quantity"), ("price", "price"),
                 ("currency", "price_currency")], a.wide)


def price_break_add(c, a):
    co, sp = _supplier_part(c, a, whole=True)
    existing = c.list_all("company/price-break/", part=sp["pk"])
    payload = {"part": sp["pk"], "quantity": a.quantity,
               **common.price_fields(c, a, "price", company=co)}
    held = validate.as_asked(existing, payload)
    if held:
        return no_change(f"price break of {sp.get('SKU')!r} at {qty(a.quantity)} is already "
                         f"there as asked (pk {held['pk']})")
    validate.check_supplier_price_break(sp, a.quantity, a.price, existing)
    price = validate.price_text(a.price, payload.get("price_currency"))
    c.write("POST", "company/price-break/", payload,
            target=f"{co['name']} {sp.get('SKU')}: price {price} from {qty(a.quantity)}",
            context={"company": co, "supplier_part": sp})


def supplier_part_set(c, a):
    clear = common.cleared(a)
    co, sp = _supplier_part(c, a, whole=True)
    validate.check_given("--pack", a.pack)
    pack = validate.check_pack_quantity(a.pack) if a.pack is not None else None
    payload = validate.check_field_changes(sp, {
        "description": a.description, "link": a.link, "note": a.note,
        "pack_quantity": pack, "active": a.active}, clear)
    if payload is None:
        no_change(f"supplier part {sp.get('SKU')!r} already reads as given")
        return
    # `received=false` is a line short of its quantity on an open order;
    # `pending` is every line of an open order, received or not (1.7.7
    # source, 2026-12-25).
    waiting = (c.list_all("order/po-line/", part=sp["pk"], received="false",
                          order_detail="true") if "pack_quantity" in payload else [])
    by_new_pack = validate.check_supplier_part_set(co, sp, payload, waiting,
                                                   a.allow_open_lines)
    changes(sp, payload)
    resp = c.write("PATCH", f"company/part/{sp['pk']}/", payload,
                   target=f"{co['name']} {sp.get('SKU')}: "
                          f"{validate.fields_text(payload, clear)}{by_new_pack}",
                   record_url=f"company/part/{sp['pk']}/",
                   context={"company": co, "supplier_part": sp})
    if "pack_quantity" in payload:
        _say_pack(resp)


def address_set(c, a):
    clear = common.cleared(a)
    co = resolve.company(c, a.ref, whole=True)
    existing = c.list_all("company/address/", company=co["pk"])
    hits = [ad for ad in existing if ad.get("pk") == a.address]
    if not hits:
        raise CliError(f"address {a.address} is not an address of {co['name']}")
    address = hits[0]
    payload = validate.check_field_changes(address, {
        "title": a.title, "line1": a.line1, "line2": a.line2,
        "postal_code": a.postcode, "postal_city": a.city, "province": a.province,
        "country": a.country, "primary": a.primary}, clear)
    if payload is None:
        no_change(f"address {a.address} already reads as given")
        return
    others = [ad for ad in existing if ad.get("pk") != a.address]
    validate.check_address_set(co, address, payload, others)
    demoted = [ad for ad in others if ad.get("primary")] if payload.get("primary") else []
    changes(address, payload)
    url = _address_url(address)
    c.write("PATCH", url, payload,
            target=f"company {co['pk']} {co['name']}: address {a.address}: "
                   + validate.fields_text(payload, clear) + validate.demotion_note(co, demoted),
            record_url=[url, *map(_address_url, demoted)] if demoted else url,
            context={"company": co, "address": address})


VERBS = {
    "show": show,
    "list": list_,
    "parts": parts,
    "part-add": part_add,
    "attach": attach,
    "attachments": attachments,
    "address-add": address_add,
    "create": create,
    "set": set_,
    "contacts": contacts,
    "contact-add": contact_add,
    "maker-parts": maker_parts,
    "price-breaks": price_breaks,
    "price-break-add": price_break_add,
    "supplier-part-set": supplier_part_set,
    "address-set": address_set,
}
