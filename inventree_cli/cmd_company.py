import argparse

from . import CliError, common, resolve, validate
from .output import emit_json, kv, table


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
    x.add_argument("--sku", help="supplier's part number; default: the part name")
    x.add_argument("--pack", help="what one order unit holds, in the part's units "
                                  "or convertible to them, e.g. '1 m' for wire "
                                  "stocked in mm; default 1")
    x.add_argument("--maker", action="store_true",
                   help="the supplier also makes the part: record the "
                        "manufacturer part too, with the same number")
    x = s.add_parser("attach", parents=[flags],
                     help="upload a file to a company record (write)")
    x.add_argument("ref")
    x.add_argument("file")
    x.add_argument("--comment", default="")
    x.add_argument("--as", dest="upload_name", help="filename to store under")
    common.attachments_parser(s, flags)
    x = s.add_parser("address-add", parents=[flags],
                     help="add a postal address to a company record (write)")
    x.add_argument("ref")
    x.add_argument("--title", required=True, help="e.g. 'Head Office'")
    x.add_argument("--line1", required=True)
    x.add_argument("--line2", default="")
    x.add_argument("--postcode", required=True)
    x.add_argument("--city", required=True)
    x.add_argument("--province", default="")
    x.add_argument("--country", help="default: the configured country")
    x.add_argument("--primary", action="store_true",
                   help="the address the purchase order prints; refused if "
                        "the company already has a primary address")
    x = s.add_parser("create", parents=[flags],
                     help="create a company record, a supplier unless said "
                          "otherwise (write)")
    x.add_argument("--name", required=True)
    for role in ROLES:
        x.add_argument(f"--{role}", action="store_true")
    x.add_argument("--website", default="")
    x.add_argument("--email", default="")
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    x = s.add_parser("set", parents=[flags],
                     help="change a company's fields or roles (write)")
    x.add_argument("ref")
    for field in ("name", "website", "email", "currency"):
        x.add_argument(f"--{field}")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--active", dest="active", action="store_true", default=None)
    g.add_argument("--inactive", dest="active", action="store_false", default=None)
    for role in ROLES:
        x.add_argument(f"--{role}", action=argparse.BooleanOptionalAction, default=None)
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
    x.add_argument("--quantity", required=True, type=float)
    x.add_argument("--price", required=True, type=float)
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    x = s.add_parser("supplier-part-set", parents=[flags],
                     help="change a supplier part (write)")
    x.add_argument("ref", help="supplier")
    x.add_argument("--supplier-part", required=True, help="pk or SKU")
    for field in ("description", "link", "note", "pack"):
        x.add_argument(f"--{field}")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--active", dest="active", action="store_true", default=None)
    g.add_argument("--inactive", dest="active", action="store_false", default=None)
    x = s.add_parser("address-set", parents=[flags], help="change an address (write)")
    x.add_argument("ref")
    x.add_argument("--address", required=True, type=int, help="address pk")
    for field in ("title", "line1", "line2", "postcode", "city", "province",
                  "country"):
        x.add_argument(f"--{field}")
    x.add_argument("--primary", action="store_true", default=None)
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
    atts = c.list("attachment/", limit=100, model_type="company",
                  model_id=obj["pk"])
    print(f"attachments ({len(atts)}):")
    for at in atts:
        print(f"  {at.get('pk')}  {at.get('filename')}  {at.get('comment') or ''}")
    addrs = c.list("company/address/", limit=50, company=obj["pk"])
    print(f"addresses ({len(addrs)}):")
    for ad in addrs:
        parts = [ad.get(k) for k in ("line1", "line2", "postal_code",
                                     "postal_city", "province", "country")]
        print(f"  {ad.get('pk')}  {ad.get('title') or ''}"
              f"{' [primary]' if ad.get('primary') else ''}: "
              + ", ".join(p for p in parts if p))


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
    print(f"company {co['pk']} {co['name']}")
    table(rows, [("pk", "pk", 6), ("SKU", "SKU", 24), ("MPN", "MPN", 24),
                 ("part", "part"), ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
                 ("name", lambda r: (r.get("part_detail") or {}).get("name"), 30),
                 ("active", "active"), ("pack", "pack_quantity")], a.wide)


def part_add(c, a):
    co = resolve.company(c, a.ref)
    part = resolve.part(c, a.part)
    existing = c.list("company/part/", limit=200, supplier=co["pk"])
    sku = validate.check_supplier_part_add(co, part, a.sku, existing, a.maker)
    label = f"{co['name']} supplies {part['name']} as {sku!r}"
    payload = {"part": part["pk"], "supplier": co["pk"], "SKU": sku}
    if a.pack:
        payload["pack_quantity"] = validate.check_pack_quantity(a.pack)
    if a.maker:
        # Two records where the supplier also makes the part: the
        # company as manufacturer, then as supplier of that part.
        made = [m for m in c.list("company/part/manufacturer/", limit=50,
                                  part=part["pk"], manufacturer=co["pk"])
                if m.get("MPN") == sku]
        if made:
            payload["manufacturer_part"] = made[0]["pk"]
        else:
            resp = c.write("POST", "company/part/manufacturer/",
                           {"part": part["pk"], "manufacturer": co["pk"], "MPN": sku},
                           target=f"{label}: manufacturer part")
            if resp is None:
                print("then the supplier part, linked to the manufacturer part created above:")
            else:
                payload["manufacturer_part"] = resp["pk"]
    c.write("POST", "company/part/", payload, target=f"{label}: supplier part")


def attach(c, a):
    co = resolve.company(c, a.ref)
    common.attach(c, a, "company", co["pk"], f"company {co['pk']} {co['name']}",
                  co["name"])


def attachments(c, a):
    co = resolve.company(c, a.ref)
    common.attachments(c, a, "company", co["pk"], f"company {co['pk']} {co['name']}")


def address_add(c, a):
    co = resolve.company(c, a.ref)
    existing = c.list("company/address/", limit=50, company=co["pk"])
    title = validate.check_address_add(co, existing, a.title, a.line1,
                                       a.postcode, a.city, a.primary)
    c.write("POST", "company/address/",
            {"company": co["pk"], "title": title, "primary": a.primary,
             "line1": a.line1.strip(), "line2": a.line2.strip(),
             "postal_code": a.postcode.strip(), "postal_city": a.city.strip(),
             "province": a.province.strip(),
             "country": (a.country or c.config.country or "").strip()},
            target=f"company {co['pk']} {co['name']}: address {title!r}")


def create(c, a):
    existing = c.list("company/", limit=100, search=a.name.strip())
    name = validate.check_company_create(a.name, existing)
    roles = [r for r in ROLES if getattr(a, r)] or ["supplier"]
    payload = {"name": name, **{f"is_{r}": r in roles for r in ROLES},
               "currency": a.currency or c.config.currency,
               "website": a.website, "email": a.email}
    if not payload["currency"]:
        del payload["currency"]
    c.write("POST", "company/", payload, target=f"new {' and '.join(roles)} {name!r}")


def set_(c, a):
    co = resolve.company(c, a.ref)
    pk = co["pk"]
    payload = validate.check_field_changes(co, {
        "name": a.name, "website": a.website, "email": a.email,
        "currency": a.currency, "active": a.active,
        **{f"is_{r}": getattr(a, r) for r in ROLES}})
    if payload is None:
        print(f"no change: {co['name']} already reads as given")
        return
    facts = {}
    if "name" in payload:
        facts["same_name"] = [
            r for r in c.list("company/", limit=100, search=payload["name"])
            if r["pk"] != pk and r.get("name", "").lower() == payload["name"].lower()]
    if payload.get("is_supplier") is False:
        facts["supplier_parts"] = c.list("company/part/", limit=1, supplier=pk)
        facts["open_pos"] = c.list("order/po/", limit=1, supplier=pk,
                                   outstanding="true")
    if payload.get("is_customer") is False:
        facts["open_sos"] = c.list("order/so/", limit=1, customer=pk,
                                   outstanding="true")
        facts["customer_stock"] = c.list("stock/", limit=1, customer=pk)
    if payload.get("is_manufacturer") is False:
        facts["maker_parts"] = c.list("company/part/manufacturer/", limit=1,
                                      manufacturer=pk)
    validate.check_company_set(co, payload, **facts)
    for k, v in payload.items():
        print(f"{k}: {co.get(k)!r} -> {v!r}")
    c.write("PATCH", f"company/{pk}/", payload,
            target=f"company {pk} {co['name']}: " + ", ".join(payload),
            record_url=f"company/{pk}/", context={"company": co})


def contacts(c, a):
    co = resolve.company(c, a.ref)
    rows = c.list("company/contact/", limit=a.limit, company=co["pk"])
    if a.json:
        return emit_json(rows)
    print(f"company {co['pk']} {co['name']}")
    table(rows, [("pk", "pk", 6), ("name", "name", 30), ("role", "role", 24),
                 ("phone", "phone", 20), ("email", "email", 40)], a.wide)


def contact_add(c, a):
    co = resolve.company(c, a.ref)
    existing = c.list("company/contact/", limit=200, company=co["pk"])
    name = validate.check_contact_add(co, existing, a.name)
    c.write("POST", "company/contact/",
            {"company": co["pk"], "name": name, "phone": a.phone.strip(),
             "email": a.email.strip(), "role": a.role.strip()},
            target=f"company {co['pk']} {co['name']}: contact {name!r}",
            context={"company": co})


def maker_parts(c, a):
    co = resolve.company(c, a.ref)
    rows = c.list("company/part/manufacturer/", limit=a.limit, manufacturer=co["pk"],
                  part_detail="true")
    if a.json:
        return emit_json(rows)
    print(f"company {co['pk']} {co['name']}")
    table(rows, [("pk", "pk", 6), ("MPN", "MPN", 24), ("part", "part"),
                 ("name", lambda r: (r.get("part_detail") or {}).get("name"), 30),
                 ("link", "link", 50)], a.wide)


def _supplier_part(c, a):
    co = resolve.company(c, a.ref)
    sp = resolve.supplier_part(c, a.supplier_part, supplier_pk=co["pk"])
    if sp.get("supplier") != co["pk"]:
        raise CliError(f"supplier part {sp.get('SKU')!r} is not {co['name']}'s")
    return co, sp


def price_breaks(c, a):
    co, sp = _supplier_part(c, a)
    rows = c.list("company/price-break/", limit=a.limit, part=sp["pk"])
    if a.json:
        return emit_json(rows)
    print(f"{co['name']} {sp.get('SKU')}")
    table(rows, [("pk", "pk", 6), ("qty", "quantity"), ("price", "price"),
                 ("currency", "price_currency")], a.wide)


def price_break_add(c, a):
    co, sp = _supplier_part(c, a)
    existing = c.list("company/price-break/", limit=200, part=sp["pk"])
    validate.check_supplier_price_break(sp, a.quantity, a.price, existing)
    payload = {"part": sp["pk"], "quantity": a.quantity, "price": a.price}
    currency = a.currency or c.config.currency
    if currency:
        payload["price_currency"] = currency
    c.write("POST", "company/price-break/", payload,
            target=f"{co['name']} {sp.get('SKU')}: price {a.price:g} "
                   f"{currency or ''} from {a.quantity:g}".rstrip(),
            context={"company": co, "supplier_part": sp})


def supplier_part_set(c, a):
    co, sp = _supplier_part(c, a)
    pack = validate.check_pack_quantity(a.pack) if a.pack is not None else None
    payload = validate.check_field_changes(sp, {
        "description": a.description, "link": a.link, "note": a.note,
        "pack_quantity": pack, "active": a.active})
    if payload is None:
        print(f"no change: supplier part {sp.get('SKU')!r} already reads as given")
        return
    pending = (c.list("order/po-line/", limit=1, part=sp["pk"], pending="true")
               if "pack_quantity" in payload else [])
    validate.check_supplier_part_set(co, sp, payload, pending)
    for k, v in payload.items():
        print(f"{k}: {sp.get(k)!r} -> {v!r}")
    c.write("PATCH", f"company/part/{sp['pk']}/", payload,
            target=f"{co['name']} {sp.get('SKU')}: " + ", ".join(payload),
            record_url=f"company/part/{sp['pk']}/",
            context={"company": co, "supplier_part": sp})


def address_set(c, a):
    co = resolve.company(c, a.ref)
    existing = c.list("company/address/", limit=50, company=co["pk"])
    hits = [ad for ad in existing if ad.get("pk") == a.address]
    if not hits:
        raise CliError(f"address {a.address} is not an address of {co['name']}")
    address = hits[0]
    payload = validate.check_field_changes(address, {
        "title": a.title, "line1": a.line1, "line2": a.line2,
        "postal_code": a.postcode, "postal_city": a.city, "province": a.province,
        "country": a.country, "primary": a.primary})
    if payload is None:
        print(f"no change: address {a.address} already reads as given")
        return
    validate.check_address_set(co, address, payload,
                               [ad for ad in existing if ad.get("pk") != a.address])
    for k, v in payload.items():
        print(f"{k}: {address.get(k)!r} -> {v!r}")
    c.write("PATCH", f"company/address/{a.address}/", payload,
            target=f"company {co['pk']} {co['name']}: address {a.address}",
            record_url=f"company/address/{a.address}/",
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
