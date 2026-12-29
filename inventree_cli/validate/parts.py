"""Parts, part categories, BOMs, parameters and tests."""

import math
from collections.abc import Collection

from .. import CliError
from ..output import plain as _plain, quantity as _quantity
from .common import (Clearable, already_exists, check_line_quantity, check_price,
                     check_stored_quantity, emptied, flag_first, inactive_part, not_emptied,
                     same_values)
from .company import check_location_set, place_name
from .stock import check_test_again

# The server's limits on a part's text (1.7.7 source, read 2026-12-25).
PART_NAME_MAX = 100
PART_DESCRIPTION_MAX = 250
# The value and the notes of a test result (1.7.7 source, read 2026-12-26).
TEST_TEXT_MAX = 500


def as_asked(records: list[dict], asked: dict) -> dict | None:
    """The first of `records` that holds every value of a request, which
    has been made already then: a command run again after a lost answer, or
    from the top of an import, is no change and no refusal."""
    return next((r for r in records if same_values(r, asked)), None)


def check_test_add(template: dict, item: dict, value: str | None,
                   attachment: str | None, existing: list[dict], again: bool,
                   inherited: bool = False, notes: str | None = None) -> str:
    """A test result for a stock item. `inherited` says that the template
    belongs to a part above the item's, a template part whose tests apply
    to its variants; the server takes a result against any template at
    all (1.7.7 source, 2026-12-25), so one of an unrelated part is refused
    here. `notes` are the notes of the result, where the caller has them.
    Returns what the target adds, or "" for a first result: see
    check_test_again."""
    name = template.get("test_name")
    if template.get("part") != item.get("part") and not inherited:
        raise CliError(f"template {name!r} belongs to part {template.get('part')}, "
                       f"stock item is part {item.get('part')}")
    for what, text in (("value is", value), ("notes are", notes)):
        if len((text or "").strip()) > TEST_TEXT_MAX:
            raise CliError(f"{what} {len(text.strip())} characters; InvenTree allows "
                           f"{TEST_TEXT_MAX}")
    if not template.get("enabled", True):
        raise CliError(f"template {name!r} is disabled; if the test is in use again, enable it "
                       f"first (`part template-set pk:{template.get('part')} "
                       f"pk:{template.get('pk')} --enabled`)")
    if template.get("requires_value") and not value:
        raise CliError(f"template {name!r} requires --value")
    if template.get("requires_attachment") and not attachment:
        raise CliError(f"template {name!r} requires --attach")
    choices = [c.strip() for c in (template.get("choices") or "").split(",")
               if c.strip()]
    # The server holds the value to the choices even where the template
    # does not require one (1.7.7 source, 2026-12-25).
    if choices and not value:
        raise CliError(f"template {name!r} needs --value: one of {', '.join(choices)}")
    if choices and value not in choices:
        raise CliError(f"value {value!r} is not one of {', '.join(choices)}")
    return check_test_again(template, existing, again)


def _choices(spec: str | None) -> str | None:
    if spec is None:
        return None
    if spec.strip() == "":
        return ""
    items = [s.strip() for s in spec.split(",")]
    if any(not s for s in items):
        raise CliError("choices must be a comma-separated list without empty entries")
    if len(set(items)) != len(items):
        raise CliError("choices contains duplicates")
    return ",".join(items)


def template_key(name: str) -> str:
    """InvenTree derives the template key from the name this way."""
    key = "".join(ch for ch in name.strip().lower().replace(" ", "")
                  if ch.isprintable() and (ch.isidentifier() or ch.isalnum()))
    return f"_{key}" if key and not key[0].isidentifier() else key

TEMPLATE_DESCRIPTION_MAX = 100  # server limit, seen 2026-11-07


def _template_description(text: str) -> str:
    text = text.strip()
    if not text:
        raise CliError("description is empty; the server refuses a test template "
                       "without one")
    if len(text) > TEMPLATE_DESCRIPTION_MAX:
        raise CliError(f"description is {len(text)} characters; the server limit "
                       f"is {TEMPLATE_DESCRIPTION_MAX}")
    if "<" in text and ">" in text:
        raise CliError("description must not contain <…>; the server rejects it "
                       "as an HTML tag")
    return text


def check_testable(part: dict):
    """Test templates belong to a testable part. The server answers a list
    of them for any other part with an error (1.7.7 source, 2026-12-25),
    so this comes before the templates are read. A record that does not
    carry the flag is left for the server to answer."""
    if part.get("testable") is False:
        raise CliError(f"part {part.get('name')} is not flagged testable"
                       + flag_first(part, "be tested", "testable"))


def check_template_own(part: dict, template: dict):
    """The server lists a part's templates together with those of the
    parts above it. One of those is changed on the part that owns it,
    since the change reaches that part and every variant under it. The
    server names the owner in every template it lists (1.7.7 source,
    2026-12-25); a record without one was asked for by this part."""
    owner = template.get("part")
    if owner is not None and owner != part.get("pk"):
        raise CliError(f"template {template.get('pk')} {template.get('test_name')!r} is "
                       f"inherited from part {owner}; change it there")


def check_template_add(part: dict, name: str, description: str, flags: dict,
                       choices: str | None, existing: list[dict]) -> dict:
    name = name.strip()
    if not name:
        raise CliError("test name is required")
    if not part.get("testable"):
        raise CliError(f"part {part.get('name')} is not flagged testable"
                       + flag_first(part, "be tested", "testable"))
    key = template_key(name)
    for t in existing:
        if t.get("test_name", "").strip().lower() == name.lower() or t.get("key") == key:
            raise CliError(f"part already has template {t.get('test_name')!r} "
                           f"(pk {t.get('pk')}, key {t.get('key')})")
    ch = _choices(choices)
    if ch == "":
        raise CliError("choices is empty; leave --choices out for a template that has none")
    payload = {"part": part["pk"], "test_name": name,
               "description": _template_description(description), "enabled": True,
               "required": True, "requires_value": False,
               "requires_attachment": False}
    payload.update(flags)
    if ch:
        payload["choices"] = ch
    return payload


def check_template_set(template: dict, description: str | None, flags: dict,
                       choices: str | None, clear: Collection[Clearable] = ()) -> dict:
    """Return only the fields that actually change, `clear` as for
    check_field_changes. Renaming is not offered: the key derives from the
    name and records cite the key."""
    if description is None and not flags and choices is None and not clear:
        raise CliError("nothing to change; give --description, a flag or --choices")
    changes = {}
    if description is not None:
        description = _template_description(description)
        if description != (template.get("description") or ""):
            changes["description"] = description
    for k, v in flags.items():
        if bool(template.get(k)) != v:
            changes[k] = v
    ch = _choices(choices)
    if ch == "":
        raise CliError("choices is empty")
    if ch is not None and ch != (template.get("choices") or ""):
        changes["choices"] = ch
    return {**changes, **emptied(template, clear)}


def lifts_test(template: dict, changes: dict) -> bool:
    """Whether a change of a test template takes away a test that outputs
    had to pass: one is asked for while it is both required and enabled."""
    def in_force(t):
        return bool(t.get("required") and t.get("enabled", True))
    return in_force(template) and not in_force({**template, **changes})


PART_COPIED = ("category", "component", "purchaseable", "salable", "trackable",
               "testable", "assembly", "consumable", "units")


def part_name(name: str | None) -> str:
    """A part's name as it is stored: runs of white space as one space."""
    return " ".join((name or "").split())


def _kind(original: dict | None = None) -> dict:
    """Whether a new part is a template or virtual. Left out, the server
    takes each from a setting of its own (PART_TEMPLATE, PART_VIRTUAL;
    1.7.7 source, 2026-12-25). A part made from another is never a
    template, and is virtual as that one is."""
    return {"is_template": False, "virtual": bool((original or {}).get("virtual"))}


def check_part_create(name: str, description: str | None, like: dict,
                      same_name: list[dict], testable: bool = False,
                      ipn: str | None = None, holders: Collection[dict] = ()) -> dict:
    """Payload for a new part that takes its category and flags from an
    existing part of the same kind, so a product family is recorded
    consistently. The pattern may be inactive, since the part that is being
    replaced is the natural one for its replacement; the new part is
    active. `same_name` are existing parts with this name. `testable` turns
    that one flag on where the pattern lacks it, for a tested part in a
    category whose other parts are not. `ipn` is the new part's own, and
    `holders` the parts that have it: see _new_part."""
    if like.get("is_template"):
        raise CliError(f"pattern part {like.get('name')} is a template; use --variant-of to "
                       "make a variant of it")
    return _new_part(name, description,
                     {**{k: like.get(k) for k in PART_COPIED}, **_kind(like)}, same_name,
                     testable, ipn, holders)


def check_trackable_spread(assembly: dict, components: list[str]):
    """A trackable component makes the server mark its assembly trackable,
    and every assembly using that one. That is left to be asked for."""
    if components:
        raise CliError(f"{', '.join(str(n) for n in components)}: trackable, so the server "
                       f"would make {assembly.get('name')} trackable too, and every "
                       "assembly using it. If that is meant, set that flag first "
                       f"(`part set pk:{assembly.get('pk')} --trackable`)")


def check_stocktake_enabled(value):
    """The setting is off by default, and the server still answers success."""
    if str(value).lower() == "false":
        raise CliError("stocktake is turned off on this server (STOCKTAKE_ENABLE); it "
                       "would accept the request and record nothing")


def check_stocktake_part(part: dict):
    if not part.get("active"):
        raise CliError(f"{inactive_part(part)}. The server skips an inactive part")


def check_bom_quantity(quantity: float, sub: dict):
    """A quantity for a BOM line whose component is `sub`, of which the
    server refuses a fraction where it is trackable (1.7.7 source,
    2026-12-25)."""
    check_line_quantity(quantity)
    if sub.get("trackable") and quantity != int(quantity):
        raise CliError(f"{sub.get('name')} is trackable; the server takes only a whole "
                       f"number of it on a BOM, not {_plain(quantity)}")


def _check_component(part: dict):
    """A part to be put on a BOM, as a component or a substitute."""
    if not part.get("active"):
        raise CliError(inactive_part(part))
    if not part.get("component"):
        raise CliError(f"part {part.get('name')} is not flagged as a component"
                       + flag_first(part, "go into other parts", "component"))


def _lines_of(existing: list[dict], sub: dict) -> list[dict]:
    return [line for line in existing if line.get("sub_part") == sub.get("pk")]


def check_bom_add(assembly: dict, sub: dict, quantity: float, note: str,
                  existing: list[dict], again: bool = False, locking=None) -> dict:
    """Payload for one new BOM line. `existing` are the assembly's BOM
    lines. Quantity is per assembly in the component's own units. A
    component that is there already is refused, since a second line for it
    is most likely the same command run again, and every build would then
    use twice as many; `again` says that another line is meant. A line
    that holds the same values is let through, for the caller to find with
    as_asked: nothing is to be sent for it. For `locking` see check_lock."""
    name = assembly.get("name")
    check_bom_open(assembly, locking)
    _check_component(sub)
    if sub.get("pk") == assembly.get("pk"):
        raise CliError("an assembly cannot be on its own BOM")
    check_bom_quantity(quantity, sub)
    if sub.get("trackable") and not assembly.get("trackable"):
        check_trackable_spread(assembly, [sub.get("name")])
    payload = {"part": assembly.get("pk"), "sub_part": sub.get("pk"),
               "quantity": quantity}
    n = " ".join((note or "").split())
    if n:
        payload["note"] = n
    mine = _lines_of(existing, sub)
    if mine and not again and not as_asked(mine, payload):
        raise CliError(f"{sub.get('name')} is already on the BOM of {name} "
                       f"({'; '.join(_with_quantity(mine))}); if a second line is meant, give "
                       "--again")
    return payload


def _with_quantity(lines: list[dict]) -> list[str]:
    return [f"line {ln.get('pk')}, quantity {_quantity(ln.get('quantity') or 0)}"
            for ln in lines]


def bom_lines_note(existing: list[dict], sub: dict) -> str:
    """For the target of a second line for a component: the lines there
    are."""
    lines = ", and ".join(_with_quantity(_lines_of(existing, sub)))
    return f"; already on {lines}" if lines else ""


def _check_can_test(part: dict):
    if not part.get("active", True):
        raise CliError(inactive_part(part))
    if part.get("virtual"):
        raise CliError(f"part {part.get('full_name') or part.get('name')} is virtual; it has no "
                       "stock to test")


def check_set_testable(part: dict) -> bool:
    """True when the flag needs setting. Test templates can only be added
    to a testable part. On a template part they hold for every variant."""
    _check_can_test(part)
    return not part.get("testable")


def _ipn(part: dict) -> str:
    return (part.get("IPN") or "").strip()


def _new_ipn(ipn: str | None) -> str:
    ipn = (ipn or "").strip()
    if not ipn:
        raise CliError("IPN is empty")
    return ipn


def _outside(parts: Collection[dict], family: int | None) -> list[dict]:
    """The parts that are not the original with this pk, nor a revision of
    it. None is no family: every part is outside it."""
    return [p for p in parts
            if family is None or family not in (p.get("pk"), p.get("revision_of"))]


def _others_with(ipn: str, holders: Collection[dict], pk: int | None = None) -> list[dict]:
    return [h for h in holders if (pk is None or h.get("pk") != pk)
            and _ipn(h).lower() == ipn.lower()]


def _with_revision(part: dict) -> str:
    return (f"part {part.get('pk')} {part.get('name')}"
            + (f" rev {part['revision']}" if part.get("revision") else ""))


def _check_ipn_unused(ipn: str, others: list[dict], family: int | None, duplicates=None):
    """An IPN is one part's, or that of the revisions of one part, which
    the revision code tells apart. The server lets those share it only
    where its setting PART_ALLOW_DUPLICATE_IPN is on, as it comes (1.7.7
    source, 2026-12-27). `duplicates` is its value; where that cannot be
    read, the answer is left to the server."""
    taken = _outside(others, family)
    if taken:
        raise CliError(f"IPN {ipn!r} is already used by part {taken[0].get('pk')} "
                       f"{taken[0].get('name')}")
    if others and str(duplicates).lower() == "false":
        raise CliError(f"IPN {ipn!r} is that of {_with_revision(others[0])}, and this server "
                       "gives no IPN to two parts, revisions of one part included: its setting "
                       "PART_ALLOW_DUPLICATE_IPN is off. If they are to share it, an "
                       "administrator turns that on first")


def shared_ipn_note(ipn: str, holders: Collection[dict], pk: int | None = None) -> str:
    """For the target of an IPN that other revisions of the part have too:
    which. `pk` is the part it goes on, where there is one."""
    names = [_with_revision(h) for h in _others_with(ipn, holders, pk)]
    return f", as {' and '.join(names)}" if names else ""


def check_part_ipn(part: dict, ipn: str, holders: list[dict], replace: bool = False,
                   editable=None, duplicates=None) -> str | None:
    """The IPN to send for a part, None where it has that one. One that it
    has is replaced only with `replace`, so that a script which fills in
    the missing ones does not overwrite a good one, and only where the
    server's setting PART_ALLOW_EDIT_IPN is on: the server has it and
    enforces it nowhere (1.7.7 source, 2026-12-27). `editable` is its
    value, None where it cannot be read, and `duplicates` is as for
    _check_ipn_unused."""
    ipn = _new_ipn(ipn)
    current = _ipn(part)
    if current == ipn:
        return None
    if current:
        held = f"part {part.get('name')} already has IPN {current!r}"
        if not replace:
            raise CliError(f"{held}; --replace puts the new one in its place")
        if editable is None:
            raise CliError(f"{held}, and this server may not let an IPN be changed: its setting "
                           "PART_ALLOW_EDIT_IPN cannot be read. Correct the IPN in the web UI")
        if str(editable).lower() != "true":
            raise CliError(f"{held}, and this server does not let an IPN be changed: its "
                           "setting PART_ALLOW_EDIT_IPN is off. If the IPN is to be corrected, "
                           "an administrator turns that on first")
    _check_ipn_unused(ipn, _others_with(ipn, holders, part.get("pk")), part_family(part),
                      duplicates)
    return ipn


CHECKBOX_TRUE = ("1", "y", "yes", "t", "true", "ok", "on")
CHECKBOX_FALSE = ("0", "n", "no", "f", "false", "off")


def param_value(template: dict, value: str) -> str:
    """The value as the server will hold it. A checkbox parameter is saved
    as 'True' for the true words and as 'False' for any other text at all,
    without error (1.7.7 source, 2026-12-24), so only a word that says one
    or the other is taken."""
    value = (value or "").strip()
    if not template.get("checkbox"):
        return value
    if value.lower() in CHECKBOX_TRUE:
        return "True"
    if value.lower() in CHECKBOX_FALSE:
        return "False"
    raise CliError(f"parameter {template.get('name')!r} is a checkbox; {value!r} is "
                   f"neither true ({', '.join(CHECKBOX_TRUE)}) nor false "
                   f"({', '.join(CHECKBOX_FALSE)})")


# A parameter template's model type as the server writes it for a part.
PART_MODEL = "part.part"


def check_param_set(name: str, value: str, templates: list[dict],
                    existing: list[dict], part: dict | None = None,
                    locking=None) -> tuple[str, dict, dict | None]:
    """Returns (method, template, existing parameter or None) for setting
    one parameter on a part. The parameter template must already exist.
    `param_value` gives the value to send. `part` is the part, where the
    caller has it: the server refuses to save a parameter of a locked one,
    for which see check_lock, `locking` among it. It checks neither that
    the template is enabled nor that it is meant for parts, and refuses a
    value that is not among the template's choices, compared as written
    (1.7.7 source, 2026-12-25). Choices kept in a selection list are not
    read here, and are left to the server."""
    if part is not None:
        check_lock(part, "its parameters", locking)
    value = (value or "").strip()
    if not value:
        raise CliError("value is empty; a parameter is replaced, never cleared, "
                       "by this tool")
    tpl = [t for t in templates if t.get("name") == name]
    if len(tpl) != 1:
        raise CliError(f"parameter template {name!r} found {len(tpl)} times")
    if not tpl[0].get("enabled", True):
        raise CliError(f"parameter template {name!r} is disabled; if it is in use again, enable "
                       "it in the web UI first")
    if tpl[0].get("model_type") not in (None, "", PART_MODEL):
        raise CliError(f"parameter template {name!r} is for {tpl[0]['model_type']}, not "
                       "for a part")
    value = param_value(tpl[0], value)
    choices = [c.strip() for c in (tpl[0].get("choices") or "").split(",") if c.strip()]
    if choices and not tpl[0].get("selectionlist") and value not in choices:
        raise CliError(f"parameter {name!r} takes one of {', '.join(choices)}; {value!r} "
                       "is not one of them")
    mine = [p for p in existing if p.get("template") == tpl[0].get("pk")]
    if not mine:
        return "POST", tpl[0], None
    if (mine[0].get("data") or "").strip() == value:
        return "", tpl[0], mine[0]
    return "PATCH", tpl[0], mine[0]


def check_part_description(part: dict, text: str) -> str | None:
    """Returns the new text, or None when unchanged."""
    text = (text or "").strip()
    if not text:
        raise CliError(not_emptied("description"))
    if len(text) > PART_DESCRIPTION_MAX:
        raise CliError(f"description is {len(text)} characters; InvenTree allows "
                       f"{PART_DESCRIPTION_MAX}")
    if text == (part.get("description") or "").strip():
        return None
    return text


def _part_text(name: str, description: str | None) -> tuple[str, str]:
    """The description may be left out, and one that is given holds
    something."""
    n = part_name(name)
    d = " ".join((description or "").split())
    if not n:
        raise CliError("part name is empty")
    if len(n) > PART_NAME_MAX:
        raise CliError(f"part name is longer than {PART_NAME_MAX} characters")
    if description is not None and not d:
        raise CliError("part description is empty")
    if len(d) > PART_DESCRIPTION_MAX:
        raise CliError(f"description is {len(d)} characters; InvenTree allows "
                       f"{PART_DESCRIPTION_MAX}")
    return n, d


def _name_clash(same_name: Collection[dict], ipn: str, family: int | None = None) -> list[dict]:
    """The parts that stand in the way of a name. The server tells parts
    apart by name, IPN and revision together (1.7.7 source, 2026-12-27), so
    a part with an `ipn` of its own shares a name with any that have
    another, or none. Without one it would be told from them by nothing."""
    return [p for p in _outside(same_name, family)
            if not ipn or _ipn(p).lower() == ipn.lower()]


def _named(name: str, ipn: str) -> str:
    return f"part {name!r}" + (f" with IPN {ipn!r}" if ipn else "")


NAME_SHARED = "; a part that shares a name needs an IPN of its own: "


def shared_name_note(same_name: Collection[dict], family: int | None = None) -> str:
    """For the target of a part that will share a name: with which. The
    other revisions of a part are not named."""
    pks = ", ".join(str(p.get("pk")) for p in _outside(same_name, family))
    return f"; part(s) {pks} have the same name" if pks else ""


def _new_part(name: str, description: str | None, fields: dict, same_name: Collection[dict],
              testable: bool, ipn: str | None, holders: Collection[dict],
              family: int | None = None, duplicates=None) -> dict:
    """The payload of a new part with `fields`, once its name and IPN are
    known to be free: `same_name` are the parts with that name and
    `holders` those with that IPN. Within a revision `family` both may be
    shared, the IPN where `duplicates` lets it (_check_ipn_unused)."""
    n, d = _part_text(name, description)
    payload = {"name": n, **({"description": d} if d else {}), **fields,
               **({"testable": True} if testable else {})}
    code = ""
    if ipn is not None:
        payload["IPN"] = code = _new_ipn(ipn)
    clash = _name_clash(same_name, code, family)
    if clash:
        held = as_asked(clash, payload)
        raise CliError(already_exists(_named(n, code), held or clash[0], payload)
                       + ("" if held or code else f"{NAME_SHARED}give --ipn"))
    if code:
        _check_ipn_unused(code, _others_with(code, holders), family, duplicates)
    return payload


def check_part_in_category(name: str, description: str | None, category: dict,
                           same_name: list[dict], testable: bool = False,
                           ipn: str | None = None, holders: Collection[dict] = ()) -> dict:
    """A new part with the server's default flags."""
    payload = _new_part(name, description, {"category": category.get("pk")}, same_name, testable,
                        ipn, holders)
    check_part_category(category)
    return payload


def check_part_category(category: dict):
    if category.get("structural"):
        raise CliError(f"category {category.get('pathstring')} is structural; parts "
                       "cannot be placed in it")


def check_part_variant(name: str, description: str | None, template: dict,
                       same_name: list[dict], testable: bool = False,
                       ipn: str | None = None, holders: Collection[dict] = ()) -> dict:
    """A variant of a template part, with the template's category and flags."""
    if not template.get("is_template"):
        raise CliError(f"part {template.get('name')} is not a template; if it is to have "
                       "variants, make it one in the web UI")
    if not template.get("active"):
        raise CliError(inactive_part(template))
    return _new_part(name, description,
                     {"variant_of": template.get("pk"),
                      **{k: template.get(k) for k in PART_COPIED}, **_kind(template)},
                     same_name, testable, ipn, holders)


def check_part_revision(name: str, description: str | None, revision: str | None,
                        original: dict, same_name: list[dict], testable: bool = False,
                        ipn: str | None = None, holders: Collection[dict] = (),
                        duplicates=None) -> dict:
    """A new revision of a part. It may share the original's name and IPN,
    told apart by the revision code; for `duplicates` see
    _check_ipn_unused."""
    code = (revision or "").strip()
    if not code:
        raise CliError("--revision-of needs --revision")
    if original.get("is_template"):
        raise CliError(f"part {original.get('name')} is a template; it has no "
                       "revisions")
    if original.get("revision_of"):
        raise CliError(f"part {original.get('name')} is itself a revision; give the "
                       "original part")
    family = original.get("pk")
    fields = {"revision": code, "revision_of": family,
              **{k: original.get(k) for k in PART_COPIED}, **_kind(original)}
    if original.get("variant_of"):
        fields["variant_of"] = original["variant_of"]
    payload = _new_part(name, description, fields, same_name, testable, ipn, holders, family,
                        duplicates)
    for other in same_name:
        if (not _outside([other], family)
                and (other.get("revision") or "").lower() == code.lower()):
            raise CliError(already_exists(f"revision {code} of {payload['name']!r}", other,
                                          payload))
    return payload


def part_family(part: dict) -> int | None:
    """The pk of the part a part's revisions hang off: its original, or
    itself where it is one."""
    return part.get("revision_of") or part.get("pk")


def check_part_set(part: dict, payload: dict, *, same_name=(), stock=(),
                   supplier_parts=(), bom=(), used_in=(), serialised=(), family=(),
                   trackable_components=(), test_templates=(),
                   tested_variant: dict | None = None, test_results=()):
    """Refuse a change of fields or flags that would leave other records
    wrong. Each argument holds what was read for that question: the
    records, or whether there are any. `same_name` are the other parts
    with the new name and `family` the part's original and its other
    revisions; as for a new revision, a name may be shared within the
    family and a revision code may not. `trackable_components` are the
    lines of its BOM whose component is trackable. `test_templates` are
    those that hold for the part, its own and those it inherits,
    `tested_variant` a variant under it that has one, and `test_results`
    those of its stock: a part that is not testable passes as one with no
    required tests."""
    name = part.get("name")
    family_pk = part_family(part)
    ipn = _ipn(part)
    clash = _name_clash(same_name, ipn, family_pk)
    if clash:
        raise CliError(f"{_named(payload['name'], ipn)} already exists (pk {clash[0].get('pk')})"
                       + ("" if ipn else f"{NAME_SHARED}give this one an IPN first (`part "
                                         f"set-ipn pk:{part.get('pk')}`)"))
    if "revision" in payload:
        # The server looks for the code only among parts that are a
        # revision of the same one, so not on the original itself
        # (1.7.7 source, 2026-12-25).
        for other in family:
            if (other.get("revision") or "").lower() == payload["revision"].lower():
                raise CliError(f"revision {payload['revision']} is already used in the "
                               f"family of {name}: part {other.get('pk')} "
                               f"{other.get('name')}")
    if "units" in payload and (stock or supplier_parts or used_in or bom):
        # existing quantities are not converted
        raise CliError(f"part {name} has stock, supplier parts or BOM lines; "
                       "changing its units would change what they mean. Where the figures "
                       "are right as they stand, change the units in the web UI")
    if payload.get("minimum_stock", 0) < 0:
        raise CliError("minimum stock must not be negative")
    if payload.get("trackable") is True:
        # The server sets the flag on every assembly using the part
        # (1.7.7 source, 2026-12-22).
        others = sorted({(line.get("part_detail") or {}).get("name") or str(line.get("part"))
                         for line in used_in
                         if not (line.get("part_detail") or {}).get("trackable")})
        if others:
            raise CliError(f"making {name} trackable would also make these trackable: "
                           f"{', '.join(others)}. If that is meant, set them first")
    if payload.get("trackable") is False and serialised:
        raise CliError(f"part {name} has serialised stock; it stays trackable")
    if payload.get("trackable") is False and trackable_components:
        # The server accepts the change, and sets the flag again when such
        # a line or its component is next saved (1.7.7 source, 2026-12-25).
        names = dict.fromkeys(_component(line) for line in trackable_components)
        raise CliError(f"part {name} has trackable components ({', '.join(names)}); "
                       "it stays trackable")
    if payload.get("testable") is True:
        _check_can_test({**part, **payload})
    if payload.get("testable") is False:
        if test_templates:
            raise CliError(f"part {name} has test templates; it stays testable")
        if tested_variant:
            raise CliError(f"part {tested_variant.get('pk')} {tested_variant.get('name')}, a "
                           f"variant of part {name}, has test templates; {name} stays testable")
        if test_results:
            raise CliError(f"stock of part {name} has test results; it stays testable")
    if payload.get("assembly") is False and bom:
        raise CliError(f"part {name} has a BOM; it stays an assembly")
    if payload.get("component") is False and used_in:
        raise CliError(f"part {name} is on a BOM; it stays a component")


def _component(line: dict) -> str:
    """The component of a BOM line, by name where the line carries it."""
    name = (line.get("sub_part_detail") or {}).get("name")
    return name or f"part {line.get('sub_part')}"


def check_lock(part: dict, what: str, locking=None):
    """A locked part is a design that has been signed off, so `what` of it
    is not changed. The server holds to the flag only where its setting
    PART_ENABLE_LOCKING is on, as it is by default (1.7.7 source,
    2026-12-27). `locking` is the value of that setting; None, where it was
    not or could not be read, counts as on."""
    if part.get("locked") and str(locking).lower() != "false":
        raise CliError(f"part {part.get('name')} is locked, which marks a design that is not to "
                       f"change; {what} cannot be changed. If it is to change, `part set "
                       f"pk:{part.get('pk')} --unlocked` lifts the lock and --locked puts it "
                       "back")


def check_inherited_lock(variants: list[dict], locking=None):
    """A line that variants inherit is part of their BOM too. The server
    refuses a change to one, or a substitute on it, while any of the
    `variants` under the assembly is locked (1.7.7 source, 2026-12-27).
    `locking` as for check_lock."""
    for variant in variants:
        check_lock(variant, "a BOM line that it inherits", locking)


def _check_assembly(part: dict):
    if not part.get("assembly"):
        raise CliError(f"part {part.get('name')} is not an assembly"
                       + flag_first(part, "have a BOM", "assembly"))


def check_bom_open(assembly: dict, locking=None):
    """Whether the lines of a BOM may change. An inactive assembly's may:
    a design is often kept inactive until it is released, and its lock is
    what closes it (check_lock)."""
    _check_assembly(assembly)
    check_lock(assembly, "its BOM", locking)


def check_bom_line(assembly: dict, line: dict, locking=None):
    check_bom_open(assembly, locking)
    if line.get("part") != assembly.get("pk"):
        raise CliError(f"BOM line {line.get('pk')} is inherited from part "
                       f"{line.get('part')}; change it there")


def check_bom_validate(assembly: dict, lines: list[dict]):
    """A locked BOM can be validated: it changes nothing in the design,
    and the server passes its own lock by for it (1.7.7 source,
    2026-12-27)."""
    _check_assembly(assembly)
    if not lines:
        raise CliError(f"part {assembly.get('name')} has no BOM")


def check_substitute_add(assembly: dict, line: dict, substitute: dict,
                         existing: list[dict], locking=None) -> dict:
    """A substitute has no value of its own, so one that is among the
    `existing` of the line is there as asked: see as_asked."""
    check_bom_line(assembly, line, locking)
    name = substitute.get("name")
    _check_component(substitute)
    if substitute.get("pk") in (line.get("sub_part"), assembly.get("pk")):
        raise CliError(f"part {name} cannot substitute on this line")
    component = line.get("sub_part_detail") or {}
    tracked = bool(substitute.get("trackable"))
    if "trackable" in component and bool(component["trackable"]) != tracked:
        # The server stores the substitute and then leaves it out of every
        # allocation (1.7.7 source, 2026-12-25).
        raise CliError(f"part {name} is {'' if tracked else 'not '}trackable and "
                       f"{_component(line)} is{' not' if tracked else ''}; the server "
                       "allocates a substitute only where the two agree")
    return {"bom_item": line.get("pk"), "part": substitute.get("pk")}


def check_related_add(part: dict, other: dict, existing: list[dict], note: str = "") -> dict:
    """`existing` are the relationships of `part`, either way round. Where
    the two are related already, with the note asked for or none asked, the
    payload has them in the order of that record, so that as_asked finds
    it."""
    if part.get("pk") == other.get("pk"):
        raise CliError("a part is not related to itself")
    pair = (part.get("pk"), other.get("pk"))
    held = next((r for r in existing if {r.get("part_1"), r.get("part_2")} == {*pair}), None)
    if held:
        pair = (held["part_1"], held["part_2"])
    payload = {"part_1": pair[0], "part_2": pair[1], **({"note": note} if note else {})}
    if held and not same_values(held, payload):
        noted = f"the note {held['note']!r}" if held.get("note") else "no note"
        raise CliError(f"parts {part.get('name')} and {other.get('name')} are already related "
                       f"(pk {held.get('pk')}), with {noted}; change the note in the web UI")
    return payload


def _listed(lines: list[dict]) -> str:
    """The components of some BOM lines, in pk order, each by pk and name."""
    parts = {line.get("sub_part"): (line.get("sub_part_detail") or {}).get("name")
             for line in lines}
    return ", ".join(f"part {pk} {name}" if name else f"part {pk}"
                     for pk, name in sorted(parts.items()))


def check_bom_copy(target: dict, source: dict, target_bom: list[dict],
                   source_bom: list[dict], locking=None) -> dict:
    """Add one assembly's BOM to another's. Nothing on the target is
    removed, though the server would by default. Lines for a part that is
    no longer active are copied, and named: see inactive_on_bom."""
    check_bom_open(target, locking)
    if target.get("pk") == source.get("pk"):
        raise CliError("a BOM is not copied onto itself")
    if not source_bom:
        raise CliError(f"part {source.get('name')} has no BOM lines of its own to copy")
    if not target.get("trackable"):
        details = [line.get("sub_part_detail") or {} for line in source_bom]
        check_trackable_spread(target, [d.get("name") for d in details
                                        if d.get("trackable")])
    have = {line.get("sub_part") for line in target_bom}
    clash = [line for line in source_bom if line.get("sub_part") in have]
    if clash:
        raise CliError(f"already on the BOM of {target.get('name')}: {_listed(clash)}")
    if any(line.get("sub_part") == target.get("pk") for line in source_bom):
        raise CliError(f"the BOM of {source.get('name')} includes {target.get('name')}")
    return {"part": source.get("pk"), "remove_existing": False,
            "include_inherited": False, "skip_invalid": False,
            "copy_substitutes": True}


def inactive_on_bom(lines: list[dict]) -> str | None:
    """The note beside a BOM that is copied: which of its components are
    inactive, None where none is. An obsolete component is the usual reason
    to start a new revision, so it does not stop the copy."""
    gone = [line for line in lines
            if (line.get("sub_part_detail") or {}).get("active") is False]
    return f"note: inactive on this BOM: {_listed(gone)}" if gone else None


# The least quantity the server takes for a price break (1.7.7 source,
# read 2026-12-25).
PRICE_BREAK_MIN = 1


def check_price_break(part: dict, kind: str, quantity: float, price: float,
                      existing: list[dict], currency: str | None = None):
    """`currency` is that of the price, None where the server is left to
    choose. A break that is there with the same price is let through, for
    the caller to find with as_asked."""
    if kind == "sale" and not part.get("salable"):
        raise CliError(f"part {part.get('name')} is not salable"
                       + flag_first(part, "be sold", "salable"))
    # nan is neither above nor below any number, so no comparison refuses it
    if not math.isfinite(quantity):
        raise CliError(f"quantity must be a finite number, got {quantity}")
    if quantity < PRICE_BREAK_MIN:
        raise CliError(f"quantity must be at least {PRICE_BREAK_MIN}; the server refuses "
                       "a price break below it")
    check_stored_quantity(quantity)
    check_price(price)
    held = [b for b in existing if float(b.get("quantity") or 0) == quantity]
    if held and not as_asked(held, {"price": price,
                                    **({"price_currency": currency} if currency else {})}):
        raise CliError(f"{price_break_text(part, kind, quantity)} (pk {held[0].get('pk')}); "
                       "change its price in the web UI")


def price_break_text(part: dict, kind: str, quantity: float) -> str:
    return (f"part {part.get('name')} already has {'an' if kind == 'internal' else 'a'} {kind} "
            f"price break at {_quantity(quantity)}")


def check_param_template_add(name: str, units: str, description: str,
                             choices: str | None, checkbox: bool,
                             existing: list[dict]) -> dict:
    n = " ".join((name or "").split())
    if not n:
        raise CliError("parameter template name is empty")
    if checkbox and (choices or units):
        raise CliError("a checkbox parameter takes no choices or units")
    payload = {"name": n, "model_type": "part.part"}
    for key, value in (("units", units.strip()), ("description", description.strip()),
                       ("choices", _choices(choices))):
        if value:
            payload[key] = value
    if checkbox:
        payload["checkbox"] = True
    for t in existing:
        if (t.get("name") or "").lower() == n.lower():
            raise CliError(already_exists(f"parameter template {t.get('name')!r}", t, payload))
    return payload


CATEGORY_COPIED = ("structural", "default_location", "default_keywords")


def check_category_create(name: str, description: str | None, parent: int | None,
                          like: dict, siblings: list[dict]) -> dict:
    """Payload for a new part category under `parent`, None for the top
    level. `like` is the category whose settings are copied, or empty. Its
    description is not among them, since it says what that one holds.
    `siblings` are the categories under the same parent."""
    n = place_name(name, "category")
    payload = {"name": n, "description": " ".join((description or "").split()),
               "parent": parent, **{k: like[k] for k in CATEGORY_COPIED if like.get(k)}}
    for s in siblings:
        if (s.get("name") or "").lower() == n.lower():
            raise CliError(already_exists(f"category {s.get('pathstring') or n}", s, payload))
    return payload


def check_category_set(category: dict, name: str | None, parent: dict | None,
                       siblings: list[dict], top_level: bool = False):
    """A rename or a move of a part category, with `top_level` out from
    under its parent. `siblings` are the categories under the parent it
    will be in. With none of the three asked for, its place among them is
    as the server already holds it, so a sibling whose name differs only in
    case, which the server allows, is not in the way of another change. An
    empty name is no rename; the field check refuses it."""
    if not (name or "").strip() and parent is None and not top_level:
        return
    check_location_set(category, name, parent, siblings, "category")
