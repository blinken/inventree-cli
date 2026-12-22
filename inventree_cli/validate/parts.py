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
    return re.sub(r"[^a-z0-9]", "", name.lower())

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
               "testable", "assembly", "units")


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


def check_param_set(name: str, value: str, templates: list[dict],
                    existing: list[dict]) -> tuple[str, dict, dict | None]:
    """Returns (method, template, existing parameter or None) for setting
    one parameter on a part. The parameter template must already exist."""
    value = (value or "").strip()
    if not value:
        raise CliError("value is empty; a parameter is replaced, never cleared, "
                       "by this tool")
    tpl = [t for t in templates if t.get("name") == name]
    if len(tpl) != 1:
        raise CliError(f"parameter template {name!r} found {len(tpl)} times")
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
