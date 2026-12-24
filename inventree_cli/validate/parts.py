"""Parts, BOMs, parameters and tests."""

import re

from .. import CliError



def check_test_add(template: dict, item: dict, value: str | None,
                   attachment: str | None, existing: list[dict], again: bool):
    name = template.get("test_name")
    if template.get("part") != item.get("part"):
        raise CliError(f"template {name!r} belongs to part {template.get('part')}, "
                       f"stock item is part {item.get('part')}")
    if not template.get("enabled", True):
        raise CliError(f"template {name!r} is disabled")
    if template.get("requires_value") and not value:
        raise CliError(f"template {name!r} requires --value")
    if template.get("requires_attachment") and not attachment:
        raise CliError(f"template {name!r} requires --attach")
    choices = [c.strip() for c in (template.get("choices") or "").split(",")
               if c.strip()]
    if choices and value and value not in choices:
        raise CliError(f"value {value!r} is not one of {', '.join(choices)}")
    prior = [r for r in existing if r.get("template") == template.get("pk")]
    if prior and not again:
        raise CliError(f"template {name!r} already has {len(prior)} result(s) "
                       f"on this item (pk {', '.join(str(r['pk']) for r in prior)}); "
                       "use --again to add another")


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
    if len(text) > TEMPLATE_DESCRIPTION_MAX:
        raise CliError(f"description is {len(text)} characters; the server limit "
                       f"is {TEMPLATE_DESCRIPTION_MAX}")
    if "<" in text and ">" in text:
        raise CliError("description must not contain <…>; the server rejects it "
                       "as an HTML tag")
    return text


def check_template_add(part: dict, name: str, description: str, flags: dict,
                       choices: str | None, existing: list[dict]) -> dict:
    name = name.strip()
    if not name:
        raise CliError("test name is required")
    if not part.get("testable"):
        raise CliError(f"part {part.get('name')} is not flagged testable")
    key = template_key(name)
    for t in existing:
        if t.get("test_name", "").strip().lower() == name.lower() or t.get("key") == key:
            raise CliError(f"part already has template {t.get('test_name')!r} "
                           f"(pk {t.get('pk')}, key {t.get('key')})")
    payload = {"part": part["pk"], "test_name": name,
               "description": _template_description(description), "enabled": True,
               "required": True, "requires_value": False,
               "requires_attachment": False}
    payload.update(flags)
    ch = _choices(choices)
    if ch:
        payload["choices"] = ch
    return payload


def check_template_set(template: dict, description: str | None, flags: dict,
                       choices: str | None) -> dict:
    """Return only the fields that actually change. Renaming is not
    offered: the key derives from the name and records cite the key."""
    if description is None and not flags and choices is None:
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
    if ch is not None and ch != (template.get("choices") or ""):
        changes["choices"] = ch
    return changes


PART_COPIED = ("category", "component", "purchaseable", "salable", "trackable",
               "testable", "assembly", "consumable", "units")


def check_part_create(name: str, description: str, like: dict,
                      same_name: list[dict], testable: bool = False) -> dict:
    """Payload for a new part that takes its category and flags from an
    existing part of the same kind, so a product family is recorded
    consistently. `same_name` are existing parts with this name.
    `testable` turns that one flag on where the pattern lacks it, for a
    tested part in a category whose other parts are not."""
    n = " ".join((name or "").split())
    d = " ".join((description or "").split())
    if not n:
        raise CliError("part name is empty")
    if len(n) > 100:
        raise CliError("part name is longer than 100 characters")
    if not d:
        raise CliError("part description is empty")
    if len(d) > 250:
        raise CliError(f"description is {len(d)} characters; InvenTree allows 250")
    if same_name:
        raise CliError(f"part {n!r} already exists (pk {same_name[0].get('pk')})")
    if not like.get("active"):
        raise CliError(f"pattern part {like.get('name')} is inactive")
    if like.get("is_template") or like.get("virtual"):
        raise CliError(f"pattern part {like.get('name')} is a template or virtual part")
    if like.get("category") is None:
        raise CliError(f"pattern part {like.get('name')} has no category")
    payload = {"name": n, "description": d, **{k: like.get(k) for k in PART_COPIED}}
    if testable:
        payload["testable"] = True
    return payload


def check_trackable_spread(assembly: dict, components: list[str]):
    """A trackable component makes the server mark its assembly trackable,
    and every assembly using that one. That is left to be asked for."""
    if components:
        raise CliError(f"{', '.join(str(n) for n in components)}: trackable, so the server "
                       f"would make {assembly.get('name')} trackable too, and every "
                       f"assembly using it. Run `part set pk:{assembly.get('pk')} "
                       "--trackable --apply` first")


def check_stocktake_enabled(value):
    """The setting is off by default, and the server still answers success."""
    if str(value).lower() == "false":
        raise CliError("stocktake is turned off on this server (STOCKTAKE_ENABLE); it "
                       "would accept the request and record nothing")


def check_bom_add(assembly: dict, sub: dict, quantity: float, note: str,
                  existing: list[dict]) -> dict:
    """Payload for one new BOM line. `existing` are the assembly's BOM
    lines. Quantity is per assembly in the component's own units. A
    locked assembly is a released design, so its BOM is not changed here."""
    name = assembly.get("name")
    if not assembly.get("active"):
        raise CliError(f"part {name} is inactive")
    if not assembly.get("assembly"):
        raise CliError(f"part {name} is not an assembly")
    if assembly.get("locked"):
        raise CliError(f"part {name} is locked; its BOM cannot be changed")
    if not sub.get("active"):
        raise CliError(f"part {sub.get('name')} is inactive")
    if not sub.get("component"):
        raise CliError(f"part {sub.get('name')} is not flagged as a component")
    if sub.get("pk") == assembly.get("pk"):
        raise CliError("an assembly cannot be on its own BOM")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if sub.get("trackable") and not assembly.get("trackable"):
        check_trackable_spread(assembly, [sub.get("name")])
    for e in existing:
        if e.get("sub_part") == sub.get("pk"):
            raise CliError(f"{sub.get('name')} is already on the BOM of {name} "
                           f"(line {e.get('pk')}, quantity {e.get('quantity')})")
    payload = {"part": assembly.get("pk"), "sub_part": sub.get("pk"),
               "quantity": quantity}
    n = " ".join((note or "").split())
    if n:
        payload["note"] = n
    return payload


def check_set_testable(part: dict) -> bool:
    """True when the flag needs setting. Test templates can only be added
    to a testable part."""
    name = part.get("full_name") or part.get("name")
    if not part.get("active", True):
        raise CliError(f"part {name} is inactive")
    if part.get("is_template") or part.get("virtual"):
        raise CliError(f"part {name} is a template or virtual part")
    return not part.get("testable")


def check_part_ipn(part: dict, ipn: str, holders: list[dict]) -> str | None:
    """Set once, never overwritten; unique across parts."""
    ipn = (ipn or "").strip()
    if not ipn:
        raise CliError("IPN is empty")
    current = (part.get("IPN") or "").strip()
    if current == ipn:
        return None
    if current:
        raise CliError(f"part {part.get('name')} already has IPN {current!r}; "
                       "an IPN is not overwritten by this tool")
    others = [h for h in holders if h.get("pk") != part.get("pk")
              and (h.get("IPN") or "").strip().lower() == ipn.lower()]
    if others:
        raise CliError(f"IPN {ipn!r} is already used by part {others[0].get('pk')} "
                       f"{others[0].get('name')}")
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


def check_param_set(name: str, value: str, templates: list[dict],
                    existing: list[dict]) -> tuple[str, dict, dict | None]:
    """Returns (method, template, existing parameter or None) for setting
    one parameter on a part. The parameter template must already exist.
    `param_value` gives the value to send."""
    value = (value or "").strip()
    if not value:
        raise CliError("value is empty; a parameter is replaced, never cleared, "
                       "by this tool")
    tpl = [t for t in templates if t.get("name") == name]
    if len(tpl) != 1:
        raise CliError(f"parameter template {name!r} found {len(tpl)} times")
    value = param_value(tpl[0], value)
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
        raise CliError("description is empty; it is replaced, never cleared, by this tool")
    if len(text) > 250:
        raise CliError(f"description is {len(text)} characters; InvenTree allows 250")
    if text == (part.get("description") or "").strip():
        return None
    return text


def _part_text(name: str, description: str) -> tuple[str, str]:
    n = " ".join((name or "").split())
    d = " ".join((description or "").split())
    if not n:
        raise CliError("part name is empty")
    if len(n) > 100:
        raise CliError("part name is longer than 100 characters")
    if not d:
        raise CliError("part description is empty")
    if len(d) > 250:
        raise CliError(f"description is {len(d)} characters; InvenTree allows 250")
    return n, d


def _name_unused(name: str, same_name: list[dict]):
    if same_name:
        raise CliError(f"part {name!r} already exists (pk {same_name[0].get('pk')})")


def check_part_in_category(name: str, description: str, category: dict,
                           same_name: list[dict]) -> dict:
    """A new part with the server's default flags."""
    n, d = _part_text(name, description)
    _name_unused(n, same_name)
    if category.get("structural"):
        raise CliError(f"category {category.get('pathstring')} is structural; parts "
                       "cannot be placed in it")
    return {"name": n, "description": d, "category": category.get("pk")}


def check_part_variant(name: str, description: str, template: dict,
                       same_name: list[dict]) -> dict:
    """A variant of a template part, with the template's category and flags."""
    n, d = _part_text(name, description)
    _name_unused(n, same_name)
    if not template.get("is_template"):
        raise CliError(f"part {template.get('name')} is not a template")
    if not template.get("active"):
        raise CliError(f"part {template.get('name')} is inactive")
    return {"name": n, "description": d, "variant_of": template.get("pk"),
            **{k: template.get(k) for k in PART_COPIED}}


def check_part_revision(name: str, description: str, revision: str | None,
                        original: dict, same_name: list[dict]) -> dict:
    """A new revision of a part. It may share the original's name, told
    apart by the revision code."""
    n, d = _part_text(name, description)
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
    for other in same_name:
        if other.get("pk") != family and other.get("revision_of") != family:
            raise CliError(f"part {n!r} already exists (pk {other.get('pk')})")
        if (other.get("revision") or "").lower() == code.lower():
            raise CliError(f"revision {code} of {n!r} already exists "
                           f"(pk {other.get('pk')})")
    payload = {"name": n, "description": d, "revision": code, "revision_of": family,
               **{k: original.get(k) for k in PART_COPIED}}
    if original.get("variant_of"):
        payload["variant_of"] = original["variant_of"]
    return payload


def check_part_set(part: dict, payload: dict, *, same_name=(), stock=(),
                   supplier_parts=(), bom=(), used_in=(), serialised=()):
    """Refuse a change of fields or flags that would leave other records
    wrong. Each list holds what was read for that question."""
    name = part.get("name")
    if same_name:
        raise CliError(f"part {payload['name']!r} already exists "
                       f"(pk {same_name[0].get('pk')})")
    if "units" in payload and (stock or supplier_parts or used_in or bom):
        # existing quantities are not converted
        raise CliError(f"part {name} has stock, supplier parts or BOM lines; "
                       "changing its units would change what they mean")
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
                           f"{', '.join(others)}. Set them first")
    if payload.get("trackable") is False and serialised:
        raise CliError(f"part {name} has serialised stock; it stays trackable")
    if payload.get("assembly") is False and bom:
        raise CliError(f"part {name} has a BOM; it stays an assembly")
    if payload.get("component") is False and used_in:
        raise CliError(f"part {name} is on a BOM; it stays a component")


def check_bom_open(assembly: dict):
    name = assembly.get("name")
    if not assembly.get("active"):
        raise CliError(f"part {name} is inactive")
    if not assembly.get("assembly"):
        raise CliError(f"part {name} is not an assembly")
    if assembly.get("locked"):
        raise CliError(f"part {name} is locked; its BOM cannot be changed")


def check_bom_line(assembly: dict, line: dict):
    check_bom_open(assembly)
    if line.get("part") != assembly.get("pk"):
        raise CliError(f"BOM line {line.get('pk')} is inherited from part "
                       f"{line.get('part')}; change it there")


def check_substitute_add(assembly: dict, line: dict, substitute: dict,
                         existing: list[dict]) -> dict:
    check_bom_line(assembly, line)
    name = substitute.get("name")
    if not substitute.get("active"):
        raise CliError(f"part {name} is inactive")
    if not substitute.get("component"):
        raise CliError(f"part {name} is not flagged as a component")
    if substitute.get("pk") in (line.get("sub_part"), assembly.get("pk")):
        raise CliError(f"part {name} cannot substitute on this line")
    if any(s.get("part") == substitute.get("pk") for s in existing):
        raise CliError(f"part {name} is already a substitute on line {line.get('pk')}")
    return {"bom_item": line.get("pk"), "part": substitute.get("pk")}


def check_related_add(part: dict, other: dict, existing: list[dict]) -> dict:
    """`existing` are the relationships of `part`, either way round."""
    if part.get("pk") == other.get("pk"):
        raise CliError("a part is not related to itself")
    pair = {part.get("pk"), other.get("pk")}
    if any({r.get("part_1"), r.get("part_2")} == pair for r in existing):
        raise CliError(f"parts {part.get('name')} and {other.get('name')} are "
                       "already related")
    return {"part_1": part.get("pk"), "part_2": other.get("pk")}


def check_bom_copy(target: dict, source: dict, target_bom: list[dict],
                   source_bom: list[dict]) -> dict:
    """Add one assembly's BOM to another's. Nothing on the target is
    removed, though the server would by default."""
    check_bom_open(target)
    if target.get("pk") == source.get("pk"):
        raise CliError("a BOM is not copied onto itself")
    if not source_bom:
        raise CliError(f"part {source.get('name')} has no BOM lines of its own to copy")
    if not target.get("trackable"):
        details = [line.get("sub_part_detail") or {} for line in source_bom]
        check_trackable_spread(target, [d.get("name") for d in details
                                        if d.get("trackable")])
    have = {line.get("sub_part") for line in target_bom}
    clash = sorted(str(line.get("sub_part")) for line in source_bom
                   if line.get("sub_part") in have)
    if clash:
        raise CliError(f"already on the BOM of {target.get('name')}: part(s) "
                       f"{', '.join(clash)}")
    if any(line.get("sub_part") == target.get("pk") for line in source_bom):
        raise CliError(f"the BOM of {source.get('name')} includes {target.get('name')}")
    return {"part": source.get("pk"), "remove_existing": False,
            "include_inherited": False, "skip_invalid": False,
            "copy_substitutes": True}


def check_price_break(part: dict, kind: str, quantity: float, price: float,
                      existing: list[dict]):
    if kind == "sale" and not part.get("salable"):
        raise CliError(f"part {part.get('name')} is not salable")
    if quantity <= 0:
        raise CliError("quantity must be positive")
    if price < 0:
        raise CliError("price must not be negative")
    if any(float(b.get("quantity") or 0) == quantity for b in existing):
        raise CliError(f"part {part.get('name')} already has a {kind} price break at "
                       f"{quantity:g}")


def check_param_template_add(name: str, units: str, description: str,
                             choices: str | None, checkbox: bool,
                             existing: list[dict]) -> dict:
    n = " ".join((name or "").split())
    if not n:
        raise CliError("parameter template name is empty")
    for t in existing:
        if (t.get("name") or "").lower() == n.lower():
            raise CliError(f"parameter template {t.get('name')!r} already exists "
                           f"(pk {t.get('pk')})")
    if checkbox and (choices or units):
        raise CliError("a checkbox parameter takes no choices or units")
    payload = {"name": n, "model_type": "part.part"}
    for key, value in (("units", units.strip()), ("description", description.strip()),
                       ("choices", _choices(choices))):
        if value:
            payload[key] = value
    if checkbox:
        payload["checkbox"] = True
    return payload
