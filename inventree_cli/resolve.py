"""Resolve user references (pk, IPN, serial, reference, name) to objects.

One rule for every resolver: a bare value is matched on the record's
natural key first (name, IPN, SKU, serial, order reference). It is taken
as a database pk only when it names nothing, and a value that names one
record and is the pk of another is refused (validate.resolve_bare).
Supplier order codes and part numbers are often all digits, which is why
a number is never assumed to be a pk. Explicit prefixes `pk:`, `serial:`,
`ipn:`, `name:`, `sku:` and `ref:` force the interpretation.
"""

from . import CliError, validate
from .api import Client


def _split(ref: str):
    ref = ref.strip()
    kind, value = None, ref
    if ":" in ref:
        prefix, _, rest = ref.partition(":")
        if prefix in ("pk", "serial", "ipn", "name", "ref", "key", "batch", "sku"):
            kind, value = prefix, rest.strip()
    # An empty filter or search matches every record, and so would resolve
    # to the only one there is.
    if not value:
        raise CliError(f"reference {ref!r} is empty")
    return kind, value


def _one(items: list[dict], what: str, ref: str, label=lambda r: r.get("name")):
    if not items:
        raise CliError(f"{what} {ref!r} not found")
    if len(items) > 1:
        opts = "; ".join(f"pk {r['pk']}: {label(r)}" for r in items[:10])
        raise CliError(f"{what} {ref!r} is ambiguous ({len(items)} matches): "
                       f"{opts}. Use pk:<n>")
    return items[0]


def _detail(c: Client, url: str, pk: str, what: str) -> dict:
    if not pk.isdigit():
        raise CliError(f"{what} pk must be numeric, got {pk!r}")
    obj = c.get_or_none(f"{url}{int(pk)}/")
    if obj is None:
        raise CliError(f"{what} pk {pk} not found")
    return obj


def _pk_or_none(c: Client, url: str, v: str) -> dict | None:
    """The record whose pk is v, for the fallback; None if v is not all
    digits or no such record exists."""
    return c.get_or_none(f"{url}{int(v)}/") if v.isdigit() else None


def part(c: Client, ref: str) -> dict:
    kind, v = _split(ref)
    if kind == "pk":
        return _detail(c, "part/", v, "part")
    lab = lambda r: f"{r.get('IPN')} {r.get('name')} rev {r.get('revision')}"
    natural = []
    if kind in (None, "ipn"):
        natural = c.list("part/", limit=50, IPN=v)  # IPN filter is exact
        if kind == "ipn":
            return _one(natural, "part with IPN", ref, lab)
    if not natural:
        # the server's `name` filter is not exact, so match client-side
        items = c.list("part/", limit=100, search=v)
        natural = [r for r in items if r.get("name") == v]
        if kind == "name":
            return _one(natural, "part named", ref, lab)
    return validate.resolve_bare(natural, _pk_or_none(c, "part/", v), "part",
                                 ref, "IPN or name", lab)


def stock(c: Client, ref: str) -> dict:
    """A bare value is a serial first, then a pk."""
    kind, v = _split(ref)
    lab = lambda r: (f"serial {r.get('serial') or '-'}, "
                     f"{(r.get('part_detail') or {}).get('name')}")
    if kind == "batch":
        raise CliError("batch resolves to many items; use `stock list --batch`")
    if kind == "pk":
        return _detail(c, "stock/", v, "stock item")
    natural = c.list("stock/", limit=50, serial=v, part_detail="true")
    if kind == "serial":
        return _one(natural, "stock item with serial", ref, lab)
    pk_hit = _pk_or_none(c, "stock/", v)
    if pk_hit is not None and c.policy.is_serial(v):
        pk_hit = None
    return validate.resolve_bare(natural, pk_hit, "stock item", ref, "serial", lab)


def serial_holders(c: Client, serials: list[str], part_pk: int) -> dict[str, list[dict]]:
    """The stock items already carrying each serial: on the one part, or
    on every part where the site policy wants serials unique overall."""
    scope = {} if c.policy.global_serials else {"part": part_pk}
    return {s: c.list("stock/", limit=20, serial=s, part_detail="true", **scope)
            for s in serials}


def location(c: Client, ref: str) -> dict:
    kind, v = _split(ref)
    if kind == "pk":
        return _detail(c, "stock/location/", v, "location")
    items = c.list("stock/location/", limit=500)
    natural = [r for r in items if r.get("pathstring") == v or r.get("name") == v]
    if kind == "name":
        return _one(natural, "location", ref, lambda r: r.get("pathstring"))
    return validate.resolve_bare(natural, _pk_or_none(c, "stock/location/", v),
                                 "location", ref, "name or path",
                                 lambda r: r.get("pathstring"))


def category(c: Client, ref: str) -> dict:
    kind, v = _split(ref)
    if kind == "pk":
        return _detail(c, "part/category/", v, "category")
    items = c.list("part/category/", limit=1000)
    natural = [r for r in items if r.get("pathstring") == v or r.get("name") == v]
    if kind == "name":
        return _one(natural, "category", ref, lambda r: r.get("pathstring"))
    return validate.resolve_bare(natural, _pk_or_none(c, "part/category/", v),
                                 "category", ref, "name or path",
                                 lambda r: r.get("pathstring"))


def company(c: Client, ref: str) -> dict:
    kind, v = _split(ref)
    if kind == "pk":
        return _detail(c, "company/", v, "company")
    # The search also reads description, website and tax number, and takes
    # the words of a phrase one by one (1.7.7 source, 2026-12-24), so a hit
    # is a name match only where the name itself holds the text.
    want = v.lower()
    names = [(r, (r.get("name") or "").lower())
             for r in c.list("company/", limit=100, search=v)]
    natural = [r for r, name in names if name == want]
    if not natural and not v.isdigit():
        # a partial name still resolves when it picks out one company
        natural = [r for r, name in names if want in name]
    if kind == "name":
        return _one(natural, "company", ref)
    return validate.resolve_bare(natural, _pk_or_none(c, "company/", v),
                                 "company", ref, "name")


def supplier_part(c: Client, ref: str, supplier_pk: int | None = None) -> dict:
    kind, v = _split(ref)
    if kind == "pk":
        return _detail(c, "company/part/", v, "supplier part")
    params = {"SKU": v}
    if supplier_pk:
        params["supplier"] = supplier_pk
    lab = lambda r: f"SKU {r.get('SKU')} (supplier {r.get('supplier')})"
    natural = [r for r in c.list("company/part/", limit=50, **params)
               if r.get("SKU") == v]
    if kind == "sku":
        return _one(natural, "supplier part with SKU", ref, lab)
    pk_hit = _pk_or_none(c, "company/part/", v)
    if pk_hit is not None and supplier_pk and pk_hit.get("supplier") != supplier_pk:
        pk_hit = None
    return validate.resolve_bare(natural, pk_hit, "supplier part", ref, "SKU", lab)


def _order(c: Client, url: str, ref: str, what: str, prefix: str) -> dict:
    kind, v = _split(ref)
    if kind == "pk":
        return _detail(c, url, v, what)
    lab = lambda r: r.get("reference")
    # A bare number is read as the order number: 42 is PO-42.
    want = v.upper() if v.upper().startswith(prefix) else (
        prefix + v if v.isdigit() else v)
    items = c.list(url, limit=20, reference=want)
    natural = [r for r in items if r.get("reference") == want]
    if kind == "ref":
        return _one(natural, what, ref, lab)
    return validate.resolve_bare(natural, _pk_or_none(c, url, v), what, ref,
                                 "reference", lab)


def po(c: Client, ref: str) -> dict:
    return _order(c, "order/po/", ref, "purchase order", "PO-")


def so(c: Client, ref: str) -> dict:
    return _order(c, "order/so/", ref, "sales order", "SO-")


def ro(c: Client, ref: str) -> dict:
    return _order(c, "order/ro/", ref, "return order", "RMA-")


def to(c: Client, ref: str) -> dict:
    return _order(c, "order/transfer-order/", ref, "transfer order", "TO-")


def build(c: Client, ref: str) -> dict:
    return _order(c, "build/", ref, "build order", "BO-")


def template(c: Client, part_pk: int, ref: str) -> dict:
    """Test template by pk, key or test name, within one part."""
    kind, v = _split(ref)
    items = c.list("part/test-template/", limit=200, part=part_pk)
    lab = lambda t: f"{t.get('key')} {t.get('test_name')}"
    by_pk = [t for t in items if v.isdigit() and t.get("pk") == int(v)]
    if kind == "pk":
        return _one(by_pk, "test template", ref, lab)
    natural = [t for t in items if t.get("key") == v or t.get("test_name") == v]
    if not natural:
        natural = [t for t in items
                   if t.get("test_name", "").lower().startswith(v.lower())]
    if kind in ("key", "name"):
        return _one(natural, "test template", ref, lab)
    return validate.resolve_bare(natural, by_pk[0] if by_pk else None,
                                 "test template", ref, "key or name", lab)


def group_owner(c: Client, name: str) -> dict:
    return validate.pick_group_owner(c.list("user/owner/", limit=200), name)


def responsible(c: Client, name: str | None) -> dict:
    """The owner of a new order: the group named, else the site's default
    group, else the user the token belongs to."""
    name = name or c.config.responsible
    return group_owner(c, name) if name else my_owner(c)


def my_owner(c: Client) -> dict:
    """The owner record of the user the token belongs to. The server can be
    set to require a responsible owner on new purchase and build orders."""
    me = c.get("user/me/")
    owners = [o for o in c.list("user/owner/", limit=200)
              if o.get("owner_model") == "user" and o.get("owner_id") == me.get("pk")]
    if len(owners) != 1:
        raise CliError(f"{len(owners)} owner records for user {me.get('username')}")
    return owners[0]
