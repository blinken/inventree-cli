"""What the stock verbs have in common."""

COLS = [("pk", "pk", 6), ("serial", "serial", 10), ("batch", "batch", 12),
        ("part", lambda r: (r.get("part_detail") or {}).get("name"), 30),
        ("IPN", lambda r: (r.get("part_detail") or {}).get("IPN"), 14),
        ("qty", "quantity"), ("status", "status_text", 16),
        ("location", lambda r: (r.get("location_detail") or {}).get("pathstring"), 30)]


def label_of(item):
    pd = item.get("part_detail") or {}
    ident = item.get("serial") or f"pk {item['pk']}"
    part = " ".join(x for x in (pd.get("IPN"), pd.get("name")) if x)
    return f"stock {ident} ({part})"
