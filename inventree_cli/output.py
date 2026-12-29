"""Table and JSON output, and how a number or a server's text is shown."""

import contextlib
import json
import re
import sys
from decimal import Decimal, InvalidOperation

# C0 controls other than newline and tab, DEL, C1 controls and the two
# Unicode line separators. A terminal acts on these, or breaks the line.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")


def printable(text: str) -> str:
    """Text with its control characters shown as escapes such as \\x1b, so
    that a record's name cannot move the cursor, clear a line or start a
    new one that reads as the tool's own. Newline and tab are kept."""
    return _CONTROL.sub(lambda m: m.group().encode("unicode_escape").decode("ascii"), text)


def _number(x) -> Decimal:
    # repr() of a float is the shortest text that reads back as the same
    # float: for a value from the server, the digits the server sent.
    if isinstance(x, float):
        return Decimal(repr(x))
    if not isinstance(x, (int, str, Decimal)):
        raise TypeError(f"not a number: {x!r}")
    try:
        return Decimal(x)
    except InvalidOperation:
        raise ValueError(f"not a number: {x!r}") from None


def _digits(d: Decimal, places: int | None) -> str:
    if not d.is_finite():
        return "nan" if d.is_nan() else "-inf" if d < 0 else "inf"
    s = format(d, "f" if places is None else f".{places}f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def quantity(x) -> str:
    """A quantity as the server holds it: five decimal places at most, no
    exponent, no trailing zeros. For targets and messages, and for a sum
    or difference worked out here, whose float noise it rounds away."""
    return _digits(_number(x), 5)


def plain(x) -> str:
    """A number in full: not rounded, no exponent, no trailing zeros. For
    a table cell, and for a price, which has six decimal places where a
    quantity has five."""
    return _digits(_number(x), None)


class Held:
    """What stands in for stdout under --json, where stdout is to hold JSON
    and nothing else. It keeps what a command prints until it is known
    whether the command writes. main() gives the text of one that only
    reads back to stdout. One that writes has it sent to stderr, at once
    and as it is printed, so that the plan is out before the request is."""

    def __init__(self):
        self.encoding = getattr(sys.stdout, "encoding", None)
        self.kept: list[str] = []
        self.writes = False  # Client.write or no_change was called
        self.unchanged = False
        self.json = False  # emit_json was called

    def write(self, text: str) -> int:
        if not self.writes:
            self.kept.append(text)
        elif sys.stderr is not None:
            sys.stderr.write(text)
        return len(text)

    def flush(self):
        if self.writes and sys.stderr is not None:
            sys.stderr.flush()

    def isatty(self) -> bool:
        return False

    def taken(self) -> str:
        """What has been kept so far, and is so no longer."""
        text = "".join(self.kept)
        self.kept.clear()
        return text


def tell(text: str):
    """A line on stderr. Its reader may have gone, or its file be on a full
    disk, and that must not end a command that has sent a request before
    the log is complete, nor change what its exit code says."""
    if sys.stderr is not None:
        with contextlib.suppress(OSError):
            print(printable(text), file=sys.stderr)


def writing():
    """The command turns out to be one that writes."""
    if isinstance(sys.stdout, Held) and not sys.stdout.writes:
        sys.stdout.writes = True
        sys.stdout.write(sys.stdout.taken())


def no_change(text: str):
    """The one wording for a write that would change nothing."""
    writing()
    if isinstance(sys.stdout, Held):
        sys.stdout.unchanged = True
    print(f"no change: {printable(text)}")


def changes(record: dict, payload: dict):
    """What a write would change, a field to a line: what the record
    holds and what replaces it. Printed before the policy is asked."""
    for key, new in payload.items():
        print(printable(f"{key}: {record.get(key)!r} -> {new!r}"))


def emit_json(obj):
    """Text is left readable, unless stdout cannot take a character of it."""
    if isinstance(sys.stdout, Held):
        sys.stdout.json = True
    text = json.dumps(obj, indent=2, ensure_ascii=False, default=str)
    try:
        text.encode(getattr(sys.stdout, "encoding", None) or "utf-8")
    except UnicodeEncodeError:
        text = json.dumps(obj, indent=2, default=str)
    print(text)


def _cell(v, width):
    if v is None:
        s = ""
    elif isinstance(v, bool):
        s = "yes" if v else "no"
    elif isinstance(v, float):
        s = plain(v)
    else:
        s = printable(str(v).replace("\n", " "))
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
    print("  ".join(c[0].ljust(widths[i]) for i, c in enumerate(columns)).rstrip())
    for line in cells:
        print("  ".join(v.ljust(widths[i]) for i, v in enumerate(line)).rstrip())


def kv(obj: dict, keys: list[tuple]):
    """Vertical key/value listing for `show` verbs."""
    width = max(len(k[0]) for k in keys)
    for col in keys:
        key = col[1]
        v = key(obj) if callable(key) else obj.get(key)
        print(f"{col[0].ljust(width)}  {_cell(v, 0)}")
