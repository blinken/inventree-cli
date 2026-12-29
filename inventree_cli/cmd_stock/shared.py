"""What the stock verbs have in common."""

COLS = [("pk", "pk", 6), ("serial", "serial", 10), ("batch", "batch", 12),
        ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
        ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
        ("qty", "quantity"), ("status", "status_text", 16),
        ("location", lambda r: (r.get("location_detail") or {}).get("pathstring"), 30)]

# The filters that say an item is still held, whatever its status: what the
# server's in_stock filter asks for, less the status.
HELD = {"sent_to_customer": "false", "installed": "false", "consumed": "false",
        "is_building": "false", "depleted": "false"}


def place(location: dict) -> str:
    return location.get("pathstring") or location.get("name")


def label_of(item):
    pd = item.get("part_detail") or {}
    ident = item.get("serial") or f"pk {item['pk']}"
    part = " ".join(x for x in (pd.get("IPN"), pd.get("name")) if x)
    return f"stock {ident} ({part})" if part else f"stock {ident}"
