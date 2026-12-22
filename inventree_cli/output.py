"""Table and JSON output."""

import json
import sys


def emit_json(obj):
    json.dump(obj, sys.stdout, indent=2, ensure_ascii=False, default=str)
    sys.stdout.write("\n")


def _cell(v, width):
    if v is None:
        s = ""
    elif isinstance(v, bool):
        s = "yes" if v else "no"
    elif isinstance(v, float):
        s = f"{v:g}"
    else:
        s = str(v).replace("\n", " ")
    if width and len(s) > width:
        s = s[: width - 1] + "…"
    return s


def table(rows: list[dict], columns: list[tuple], wide: bool = False):
    """columns: (header, key-or-callable[, max width])."""
    if not rows:
        print("(none)")
        return
    cells = []
    for r in rows:
        line = []
        for col in columns:
            key = col[1]
            width = 0 if wide else (col[2] if len(col) > 2 else 40)
            v = key(r) if callable(key) else r.get(key)
            line.append(_cell(v, width))
        cells.append(line)
    widths = [max(len(c[0]), *(len(line[i]) for line in cells))
              for i, c in enumerate(columns)]
    print("  ".join(c[0].ljust(widths[i]) for i, c in enumerate(columns)))
    for line in cells:
        print("  ".join(v.ljust(widths[i]) for i, v in enumerate(line)).rstrip())


def kv(obj: dict, keys: list[tuple]):
    """Vertical key/value listing for `show` verbs."""
    width = max(len(k[0]) for k in keys)
    for col in keys:
        key = col[1]
        v = key(obj) if callable(key) else obj.get(key)
        print(f"{col[0].ljust(width)}  {_cell(v, 0)}")
