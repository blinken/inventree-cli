from pathlib import Path

from . import resolve, validate
from .output import emit_json, kv, table


def register(sub, common):
    p = sub.add_parser("company", help="suppliers and customers")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("show", parents=[common], help="one company by pk or name")
    x.add_argument("ref")
    x = s.add_parser("list", parents=[common], help="list companies")
    x.add_argument("--supplier", action="store_true")
    x.add_argument("--customer", action="store_true")
    x = s.add_parser("parts", parents=[common], help="parts supplied by a company")
    x.add_argument("ref")
    x = s.add_parser("part-add", parents=[common],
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
    x = s.add_parser("attach", parents=[common],
                     help="upload a file to a company record (write)")
    x.add_argument("ref")
    x.add_argument("file")
    x.add_argument("--comment", default="")
    x.add_argument("--as", dest="upload_name", help="filename to store under")
    x = s.add_parser("address-add", parents=[common],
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
    x = s.add_parser("create", parents=[common],
                     help="create a supplier record (write)")
    x.add_argument("--name", required=True)
    x.add_argument("--website", default="")
    x.add_argument("--email", default="")
    x.add_argument("--currency", help="default: the configured currency, "
                                      "else the server's")
    return s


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
    if a.verb == "show":
        show(c, a)
    elif a.verb == "list":
        list_(c, a)
    elif a.verb == "parts":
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
    elif a.verb == "part-add":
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
    elif a.verb == "attach":
        co = resolve.company(c, a.ref)
        path = Path(a.file)
        name = a.upload_name or path.name
        existing = c.list("attachment/", limit=200, model_type="company",
                          model_id=co["pk"])
        size = path.stat().st_size if path.exists() else 0
        if not validate.check_attachment(path.exists(), size, name,
                                         [e.get("filename") for e in existing]):
            print(f"skip: {name} already attached to {co['name']}")
            return
        payload = {"model_type": "company", "model_id": co["pk"],
                   "comment": a.comment}
        target = f"company {co['pk']} {co['name']}"
        if not c.apply:
            c.write("POST", "attachment/", payload, target=target,
                    files={"attachment": (name, None)})
            return
        with path.open("rb") as fo:
            c.write("POST", "attachment/", payload, target=target,
                    files={"attachment": (name, fo)})
    elif a.verb == "address-add":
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
    elif a.verb == "create":
        existing = c.list("company/", limit=100, search=a.name.strip())
        name = validate.check_company_create(a.name, existing)
        payload = {"name": name, "is_supplier": True, "is_customer": False,
                   "is_manufacturer": False,
                   "currency": a.currency or c.config.currency,
                   "website": a.website, "email": a.email}
        if not payload["currency"]:
            del payload["currency"]
        c.write("POST", "company/", payload, target=f"new supplier {name!r}")
