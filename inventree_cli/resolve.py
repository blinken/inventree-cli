"""Resolve user references (pk, IPN, serial, reference, name) to objects.

The general rule: a bare value is matched on the record's natural key
first (name, IPN, SKU, serial). It is taken as a database pk only when it
names nothing, and a value that names one record and is the pk of another
is refused (validate.resolve_bare). Supplier order codes and part numbers
are often all digits, which is why a number is never assumed to be a pk.
A number with a zero in front (0012) is not written as a pk is, and is
never read as one (validate.as_pk).

Orders and builds are the exception: a number there is an order's number
and never a pk. It is looked for as the whole reference, after the usual
prefix (PO-12) and as the server's pattern writes it (PO-0012), and
`pk:` is the only way to give a pk (_order).

Explicit prefixes `pk:`, `serial:`, `ipn:`, `name:`, `sku:`, `ref:` and
`key:` force the interpretation, each for the kinds of record that have
such a key; on any other kind the prefix is refused, not dropped.
`batch:` is read only to be refused: a batch is many stock items.

Every list a reference is decided on is read whole, or the command is
refused (_every): a record past the end of a list that was cut short
would otherwise read as absent, and a number would fall through to the pk
of some other record.

A read may name a company by part of its name, where that picks out one,
and a write may not (company). A test template is the one record that a
write takes by the start of its name (template): it is looked for among
the few of one part, and the target prints the whole name.
"""

from . import ApiError, CliError, validate
from .api import Client

_PREFIXES = ("pk", "serial", "ipn", "name", "ref", "key", "batch", "sku")


class AmbiguousError(CliError):
    """A prefixed reference that more than one record answers to.
    `matches` holds them, for a verb that words the refusal in terms of
    its own line or build."""

    def __init__(self, message: str, matches: list[dict]):
        super().__init__(message)
        self.matches = matches


def _parse(ref: str, what: str) -> tuple[str | None, str]:
    ref = ref.strip()
    kind, value = None, ref
    if ":" in ref:
        prefix, _, rest = ref.partition(":")
        if prefix in _PREFIXES:
            kind, value = prefix, rest.strip()
    # An empty filter or search matches every record, and so would resolve
    # to the only one there is.
    if not value:
        raise CliError(f"{what} reference {ref!r} is empty")
    return kind, value


def _a(what: str) -> str:
    return f"{'an' if what[0] in 'aeiou' else 'a'} {what}"


def _only(kind: str | None, ref: str, what: str, *accepts: str):
    """Refuse a prefix that means nothing for this kind of record. Read as
    a bare value it would fall back to a pk, which the prefix never asked
    for."""
    takes = ("pk", *accepts)
    if kind is not None and kind not in takes:
        *most, last = (f"{p}:" for p in takes)
        listed = f"{', '.join(most)} or {last}" if most else last
        raise CliError(f"{what} {ref.strip()!r}: the prefix {kind}: does not apply to "
                       f"{_a(what)}. Use {listed}, or no prefix")


def _split(ref: str, what: str, *accepts: str) -> tuple[str | None, str]:
    """The prefix and the value of a reference to a `what`, which takes
    pk: and the prefixes in `accepts`."""
    kind, value = _parse(ref, what)
    _only(kind, ref, what, *accepts)
    return kind, value


def _name(r: dict):
    return r.get("name")


def _path(r: dict):
    return r.get("pathstring")


def _reference(r: dict):
    return r.get("reference")


def _code(r: dict):
    return r.get("code")


def _part_label(r: dict) -> str:
    return f"{r.get('IPN')} {r.get('name')} rev {r.get('revision')}"


def _stock_label(r: dict) -> str:
    return f"serial {r.get('serial') or '-'}, {(r.get('part_detail') or {}).get('name')}"


def _supplier_part_label(r: dict) -> str:
    return f"SKU {r.get('SKU')} (supplier {r.get('supplier')})"


def _template_label(t: dict) -> str:
    return f"{t.get('key')} {t.get('test_name')}"


def _one(items: list[dict], what: str, ref: str, label=_name) -> dict:
    if not items:
        raise CliError(f"{what} {ref!r} not found")
    if len(items) > 1:
        opts = "; ".join(f"pk {r['pk']}: {label(r)}" for r in items[:10])
        raise AmbiguousError(f"{what} {ref!r} is ambiguous ({len(items)} matches): "
                             f"{opts}. Use pk:<n>", items)
    return items[0]


def _numeric(pk: str, what: str) -> int:
    # isdecimal, not isdigit: int() does not take a superscript digit
    if not pk.isdecimal():
        raise CliError(f"{what} pk must be numeric, got {pk!r}")
    return int(pk)


def _detail(c: Client, url: str, pk: str, what: str) -> dict:
    obj = c.get_or_none(f"{url}{_numeric(pk, what)}/")
    if obj is None:
        raise CliError(f"{what} pk {pk} not found")
    return obj


def _pk_or_none(c: Client, url: str, v: str, natural: list[dict]) -> dict | None:
    """The record whose pk is v, for the fallback; None if v is not
    written as a pk is or no such record exists. Nothing is read where
    several records already match the natural key: that is refused
    whatever the pk holds."""
    pk = validate.as_pk(v)
    if pk is None or len(natural) > 1:
        return None
    return c.get_or_none(f"{url}{pk}/")


def _every(c: Client, url: str, *ways: str, **params) -> list[dict]:
    """Client.list_all, for a list that a reference is looked for in. Where
    the server holds too many the refusal says how to name the record
    without the list."""
    try:
        return c.list_all(url, **params)
    except ApiError:
        raise
    except CliError as e:
        raise CliError(f"{e}. Name it by {' or '.join(('pk:<n>', *ways))}") from e


def part(c: Client, ref: str) -> dict:
    kind, v = _split(ref, "part", "ipn", "name")
    if kind == "pk":
        return _detail(c, "part/", v, "part")
    by_ipn = []
    if kind != "name":
        # the server's IPN filter matches the whole IPN, in either case
        # (iexact, 1.7.7 source, 2026-12-25)
        by_ipn = _every(c, "part/", IPN=v)
        if kind == "ipn":
            return _one(by_ipn, "part with IPN", ref, _part_label)
    # The server has no filter for a part's whole name (API 570 schema,
    # read 2026-12-25), so what its search finds is compared here. The
    # name is looked for even where an IPN matched: a value that is the
    # IPN of one part and the name of another names two.
    by_name = [r for r in _every(c, "part/", "ipn:<IPN>", search=v) if r.get("name") == v]
    if kind == "name":
        return _one(by_name, "part named", ref, _part_label)
    natural = list({r["pk"]: r for r in [*by_ipn, *by_name]}.values())
    return validate.resolve_bare(natural, _pk_or_none(c, "part/", v, natural), "part", ref,
                                 "IPN or name", _part_label, ("ipn:<IPN>", "name:<name>"))


def stock(c: Client, ref: str, *, part: int | None = None,
          build: int | None = None) -> dict:
    """A bare value is a serial first, then a pk.

    `part` or `build` says where a serial belongs: on the part of an order
    line, with the variants the server's filter takes in, or among the
    outputs of a build. The server keeps serials apart per part unless set
    otherwise, so another part may carry the same one, and the serial is
    looked for there first. Only where nothing there carries it is it
    looked for on every part, so that the caller's own check can say which
    part or build the item belongs to. A pk names one item wherever it
    is."""
    kind, v = _parse(ref, "stock item")
    if kind == "batch":
        raise CliError("batch resolves to many items; use `stock list --batch`")
    _only(kind, ref, "stock item", "serial")
    if kind == "pk":
        return _detail(c, "stock/", v, "stock item")
    scope = {k: pk for k, pk in (("part", part), ("build", build)) if pk is not None}
    natural = _every(c, "stock/", serial=v, part_detail="true", **scope) if scope else []
    if not natural:
        natural = _every(c, "stock/", serial=v, part_detail="true")
    if kind == "serial":
        return _one(natural, "stock item with serial", ref, _stock_label)
    # what the site says can only be a serial is not read at a pk
    pk_hit = None if c.policy.is_serial(v) else _pk_or_none(c, "stock/", v, natural)
    return validate.resolve_bare(natural, pk_hit, "stock item", ref, "serial",
                                 _stock_label, ("serial:<serial>",))


def serial_holders(c: Client, serials: list[str], part_pk: int) -> dict[str, list[dict]]:
    """The stock items already carrying each serial: on the one part, or
    on every part where the site policy wants serials unique overall."""
    scope = {} if c.policy.global_serials else {"part": part_pk}
    return {s: c.list_all("stock/", serial=s, part_detail="true", **scope)
            for s in serials}


def _place(c: Client, url: str, ref: str, what: str) -> dict:
    """A location or a part category, by its name or its path."""
    kind, v = _split(ref, what, "name")
    if kind == "pk":
        return _detail(c, url, v, what)
    # The server has no filter for a path, but one for a name, which is
    # exact (1.7.7 source, 2026-12-26). A place whose path is A/B/C is
    # called C, or B/C or A/B/C, since the server lets a name hold a "/";
    # with all three asked for, a path that two places have is still found
    # to be ambiguous. The search would do for a path as well, and answers
    # with everything beneath it.
    parts = v.split("/")
    tails = ["/".join(parts[i:]) for i in range(len(parts) - 1, -1, -1)]
    # an empty name would be no filter at all
    found = {r["pk"]: r for tail in tails if tail for r in _every(c, url, name=tail)}
    natural = [r for r in found.values() if r.get("pathstring") == v or r.get("name") == v]
    if kind == "name":
        return _one(natural, what, ref, _path)
    return validate.resolve_bare(natural, _pk_or_none(c, url, v, natural), what, ref,
                                 "name or path", _path, ("name:<name or path>",))


def location(c: Client, ref: str) -> dict:
    return _place(c, "stock/location/", ref, "location")


def category(c: Client, ref: str) -> dict:
    return _place(c, "part/category/", ref, "category")


def company(c: Client, ref: str, *, whole: bool = False) -> dict:
    """A company by its name in either case, or by part of it where that
    picks out one. `whole` is for a write, which takes no part of a name:
    an order for a customer who is not on record yet would otherwise go to
    the one whose name holds theirs, without a word."""
    kind, v = _split(ref, "company", "name")
    if kind == "pk":
        return _detail(c, "company/", v, "company")
    # The search also reads description, website and tax number, and takes
    # the words of a phrase one by one (1.7.7 source, 2026-12-24), so a hit
    # is a name match only where the name itself holds the text.
    want = v.lower()
    names = [(r, (r.get("name") or "").lower()) for r in _every(c, "company/", search=v)]
    natural = [r for r, name in names if name == want]
    if not natural and not v.isdigit():
        partial = [r for r, name in names if want in name]
        if whole and partial:
            listed = [f"pk {r['pk']}: {r.get('name')}" for r in partial[:10]]
            if len(partial) > 10:
                listed.append(f"and {len(partial) - 10} more")
            raise CliError(f"company {v!r} is not the whole name of a company; it is part of: "
                           f"{'; '.join(listed)}. Give the whole name or pk:<n>")
        # a partial name still resolves when it picks out one company
        natural = partial
    if kind == "name":
        return _one(natural, "company", ref)
    return validate.resolve_bare(natural, _pk_or_none(c, "company/", v, natural),
                                 "company", ref, "name", _name, ("name:<name>",))


def supplier_part(c: Client, ref: str, supplier_pk: int | None = None) -> dict:
    kind, v = _split(ref, "supplier part", "sku")
    if kind == "pk":
        return _detail(c, "company/part/", v, "supplier part")
    params = {"SKU": v}
    if supplier_pk:
        params["supplier"] = supplier_pk
    natural = [r for r in _every(c, "company/part/", **params) if r.get("SKU") == v]
    if kind == "sku":
        return _one(natural, "supplier part with SKU", ref, _supplier_part_label)
    pk_hit = _pk_or_none(c, "company/part/", v, natural)
    if pk_hit is not None and supplier_pk and pk_hit.get("supplier") != supplier_pk:
        pk_hit = None
    return validate.resolve_bare(natural, pk_hit, "supplier part", ref, "SKU",
                                 _supplier_part_label, ("sku:<SKU>",))


def project_code(c: Client, ref: str) -> dict:
    """A project code by its code, whole and in the case it is written in,
    then by pk under the general rule. The server has no filter for the
    code (API 570 schema, read 2026-12-25), so every code is read."""
    kind, v = _split(ref, "project code")
    if kind == "pk":
        return _detail(c, "project-code/", v, "project code")
    every = _every(c, "project-code/")
    pk = validate.as_pk(v)
    by_pk = [r for r in every if pk is not None and r.get("pk") == pk]
    return validate.resolve_bare([r for r in every if r.get("code") == v],
                                 by_pk[0] if by_pk else None, "project code", ref, "code",
                                 _code)


def _listed(references) -> str:
    *rest, last = (repr(r) for r in references)
    return f"{', '.join(rest)} and {last}" if rest else last


def _pattern(c: Client, key: str, what: str, ref: str) -> str:
    """The server's pattern for the reference of a `what`, or "". Any user
    may read the setting, and the server makes one that is missing from
    its default (1.7.7 source, 2026-12-25). It is kept on the client once
    read, since a command may take several references of a kind."""
    held = vars(c).setdefault("reference_patterns", {})
    if key not in held:
        try:
            setting = c.get_or_none(f"settings/global/{key}/") or {}
        except ApiError as e:
            raise ApiError(f"{what} {ref!r}: cannot read the server's pattern for a {what} "
                           f"({e}). Give the whole reference, or pk:<n>: neither needs "
                           "the pattern") from e
        held[key] = (setting.get("value") or "").strip()
    return held[key]


def _order(c: Client, url: str, ref: str, what: str, prefix: str, pattern_key: str) -> dict:
    """An order or build, by its reference. A number is an order's number
    and never a pk: people know an order by its number, and the pk of one
    order is the number of another. Only pk: gives a pk."""
    kind, v = _split(ref, what, "ref")
    if kind == "pk":
        return _detail(c, url, v, what)
    wants, unfilled = [v], None
    if v.isdecimal():
        # The number may be the whole reference, the number after the usual
        # prefix (12 is PO-12), or the number as the server's own pattern
        # writes it (PO-0012 under the default, PO-{ref:04d}).
        pattern = _pattern(c, pattern_key, what, ref)
        wants.append(prefix + v)
        try:
            wants.append(validate.numbered_reference(pattern, int(v), what, ref))
        except CliError:
            # no refusal yet: the number may be a whole reference, as
            # 20260012 is under {date:%Y}{ref:04d}
            unfilled = pattern
    asked = {}
    for want in wants:
        if want is not None:
            asked.setdefault(want.casefold(), want)
    # The server's filter ignores case (1.7.7 source, 2026-12-24), so two
    # references that differ only in case are two matches. Its answer is
    # compared again here: a server that did not know the filter would
    # answer with every order.
    found = [r for folded, want in asked.items()
             for r in c.list_all(url, reference=want)
             if (r.get("reference") or "").casefold() == folded]
    if found:
        return _one(found, what, ref, _reference)
    missing = f"{what} {ref!r} not found (tried as reference {_listed(asked.values())})"
    if unfilled:
        missing += (f"; {validate.pattern_not_filled(what, unfilled)}. A number is never "
                    "read as a pk: give the whole reference, or pk:<n>")
    elif v.isdecimal():
        missing += f". A number is never read as the pk of a {what}: for a pk, use pk:<n>"
    raise CliError(missing)


def po(c: Client, ref: str) -> dict:
    return _order(c, "order/po/", ref, "purchase order", "PO-",
                  "PURCHASEORDER_REFERENCE_PATTERN")


def so(c: Client, ref: str) -> dict:
    return _order(c, "order/so/", ref, "sales order", "SO-",
                  "SALESORDER_REFERENCE_PATTERN")


def ro(c: Client, ref: str) -> dict:
    return _order(c, "order/ro/", ref, "return order", "RMA-",
                  "RETURNORDER_REFERENCE_PATTERN")


def to(c: Client, ref: str) -> dict:
    return _order(c, "order/transfer-order/", ref, "transfer order", "TO-",
                  "TRANSFERORDER_REFERENCE_PATTERN")


def build(c: Client, ref: str) -> dict:
    return _order(c, "build/", ref, "build order", "BO-",
                  "BUILDORDER_REFERENCE_PATTERN")


def _a_line(hits: list[dict], what: str, on: str, having: str, hint: str = "") -> dict:
    if not hits:
        raise CliError(f"{on} has no {what} {having}{hint}")
    if len(hits) > 1:
        pks = ", ".join(str(h.get("pk")) for h in hits)
        raise CliError(f"{on} has {len(hits)} {what}s {having} (pk {pks}): give the one "
                       "meant as pk:<n>")
    return hits[0]


def line(c: Client, lines: list[dict], ref: str | int, what: str, on: str, *,
         part_field: str | None = None, sku_field: str | None = None) -> dict:
    """One of `lines`: the lines of one order, build or BOM, which the
    caller has read whole (Client.list_all). `what` names the kind of line
    ("build line") and `on` the record they belong to ("BO-0012"), for the
    refusals.

    `pk:<n>` is the pk of a line and nothing else, and so is a bare
    number: a line is known by the pk that `show` prints. Any other value
    is the line's natural key, where it has one. `part_field` names the
    field of a line that holds a part's pk ("part"; "sub_part" on a BOM):
    the value is then a part by IPN or name, and is refused unless one
    line is for it. `sku_field` names the field that holds a SKU: it is
    compared here, and a bare number is then the pk of a line or a SKU,
    refused where it is the one on one line and the other on another.
    With neither, a line is given by its pk alone.

    No part is looked for under a bare number, whichever part has that
    IPN or pk: `ipn:` names the part. A number with a zero in front is not
    a pk, and is read as the natural key."""
    ref = str(ref)  # a flag declared type=int hands over a number
    kind, v = _parse(ref, what)
    _only(kind, ref, what, *(("ipn", "name") if part_field else ("sku",) if sku_field else ()))
    if kind == "pk":
        pk = _numeric(v, what)
        return _a_line([ln for ln in lines if ln.get("pk") == pk], what, on, f"with pk {pk}")
    pk = validate.as_pk(v) if kind is None else None
    if pk is not None and sku_field:
        return _a_line([ln for ln in lines if ln.get("pk") == pk or ln.get(sku_field) == v],
                       what, on, f"with pk or SKU {v!r}")
    if pk is not None:
        hint = (". A bare number is a line's pk: to name the line by its part, use "
                "ipn:<IPN> or name:<name>") if part_field else ""
        return _a_line([ln for ln in lines if ln.get("pk") == pk], what, on,
                       f"with pk {pk}", hint)
    if part_field:
        of = part(c, ref)
        return _a_line([ln for ln in lines if ln.get(part_field) == of["pk"]], what, on,
                       f"for part {of['pk']} {of.get('name')}")
    if sku_field:
        return _a_line([ln for ln in lines if ln.get(sku_field) == v], what, on,
                       f"with SKU {v!r}")
    raise CliError(f"{what} {ref.strip()!r}: {_a(what)} is named by its pk alone, as <n> or "
                   "pk:<n>")


def template(c: Client, part_pk: int, ref: str) -> dict:
    """Test template by pk, key or test name, within one part. A name may
    be given by its start, in either case, where no name or key is the
    value itself."""
    kind, v = _split(ref, "test template", "key", "name")
    # refused before the part's templates are read, as for every other kind
    pk = _numeric(v, "test template") if kind == "pk" else validate.as_pk(v)
    items = c.list_all("part/test-template/", part=part_pk)
    by_pk = [t for t in items if pk is not None and t.get("pk") == pk]
    if kind == "pk":
        return _one(by_pk, "test template", ref, _template_label)
    keyed = [t for t in items if t.get("key") == v]
    if kind == "key":
        return _one(keyed, "test template", ref, _template_label)
    named = [t for t in items if t.get("test_name") == v]
    starts = [t for t in items
              if t.get("test_name", "").lower().startswith(v.lower())]
    if kind == "name":
        return _one(named or starts, "test template", ref, _template_label)
    natural = [t for t in items if t.get("key") == v or t.get("test_name") == v] or starts
    return validate.resolve_bare(natural, by_pk[0] if by_pk else None, "test template",
                                 ref, "key or name", _template_label,
                                 ("key:<key>", "name:<name>"))


def group_owner(c: Client, name: str) -> dict:
    """An owner, as the server knows one: a group by its name, or by
    group:<name>, or a user by user:<name> (validate.pick_owner)."""
    return validate.pick_owner(c.list_all("user/owner/"), name)


def responsible(c: Client, name: str | None) -> dict:
    """The owner of a new order: the one named, else the site's default,
    which is written the same way, else the user the token belongs to."""
    validate.check_given("--responsible", name)
    name = name or c.config.responsible
    return group_owner(c, name) if name else my_owner(c)


def my_owner(c: Client) -> dict:
    """The owner record of the user the token belongs to. The server can be
    set to require a responsible owner on new purchase and build orders."""
    me = c.get("user/me/")
    owners = [o for o in c.list_all("user/owner/")
              if o.get("owner_model") == "user" and o.get("owner_id") == me.get("pk")]
    if len(owners) != 1:
        raise CliError(f"{len(owners)} owner records for user {me.get('username')}")
    return owners[0]
