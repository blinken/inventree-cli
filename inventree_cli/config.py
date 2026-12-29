"""Where the server is, where writes are logged, and a site's defaults."""

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import ApiError

# The most writes in any 24 hours, unless told otherwise: above a day of
# honest work, such as a stocktake or an import, and far below what a loop
# that runs all night would make.
MAX_WRITES = 2000


@dataclass
class Config:
    server: str
    token: str = field(repr=False)  # so that printing a Config does not show it
    log: Path
    # Used when the matching flag is not given. Left as None, the currency
    # is the server's default and a new order belongs to the token's user.
    currency: str | None = None
    country: str | None = None
    responsible: str | None = None
    # Stock states an instance has defined beyond InvenTree's own, by name.
    stock_status: dict[str, int] = field(default_factory=dict)
    # Seconds to wait for the server's answer. None is the tool's own wait.
    timeout: float | None = None
    # Seconds to wait for work the server does in the background.
    wait: float = 60.0
    # Applied writes in any 24 hours; None for any number, 0 for none.
    max_writes: int | None = MAX_WRITES

    @property
    def origin(self) -> str:
        """The server as the log names it: scheme and host, without the
        name and password that an address can hold."""
        url = urlsplit(self.server)
        return f"{url.scheme}://{url.netloc.rpartition('@')[2]}".lower()

    @classmethod
    def from_environment(cls, env=None) -> "Config":
        """INVENTREE_API_HOST, INVENTREE_API_TOKEN and INVENTREE_API_TIMEOUT
        are the names the inventree library itself reads, so one environment
        serves both."""
        env = os.environ if env is None else env
        # A value read from a file often ends in a line ending, and the
        # transport quotes a token it cannot send in its error.
        given = {k: (env.get(k) or "").strip()
                 for k in ("INVENTREE_API_HOST", "INVENTREE_API_TOKEN")}
        missing = [k for k, v in given.items() if not v]
        if missing:
            raise ApiError(f"{' and '.join(missing)} not set")
        return cls(
            server=given["INVENTREE_API_HOST"],
            token=given["INVENTREE_API_TOKEN"],
            log=_log_path(env),
            currency=env.get("INVENTREE_CLI_CURRENCY") or None,
            country=env.get("INVENTREE_CLI_COUNTRY") or None,
            responsible=env.get("INVENTREE_CLI_RESPONSIBLE") or None,
            timeout=_seconds(env),
            wait=_wait(env),
            max_writes=_max_writes(env))


def _log_path(env) -> Path:
    """The home directory is asked for only where the path needs it: an
    account without one can still name a log."""
    given = env.get("INVENTREE_CLI_LOG")
    try:
        if given:
            path = Path(given).expanduser()
            if not path.is_absolute():
                raise ApiError(f"INVENTREE_CLI_LOG must be a full path, not {given!r}: a relative "
                               "one is another log in each folder, and the check for a repeated "
                               "command and the ceiling on writes read one log")
            return path
        state = env.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    except RuntimeError as e:
        raise ApiError("no home directory to keep the write log in; set "
                       "INVENTREE_CLI_LOG to a full path") from e
    return Path(state) / "inventree-cli" / "writes.jsonl"


def _wait(env) -> float:
    """0 is taken: a site may prefer to look for itself."""
    text = (env.get("INVENTREE_CLI_WAIT") or "").strip()
    try:
        seconds = float(text) if text else Config.wait
    except ValueError:
        seconds = math.nan
    if not (0 <= seconds < math.inf):
        raise ApiError(f"INVENTREE_CLI_WAIT must be a number of seconds, 0 or more, not {text!r}")
    return seconds


def _max_writes(env) -> int | None:
    text = (env.get("INVENTREE_CLI_MAX_WRITES") or "").strip()
    if text.lower() == "none":
        return None
    if not text:
        return MAX_WRITES
    if not (text.isascii() and text.isdigit()):
        raise ApiError("INVENTREE_CLI_MAX_WRITES must be a whole number, 0 or more, or none, "
                       f"not {text!r}")
    return int(text)


def _seconds(env) -> float | None:
    """The library hands this variable to the transport as text, which the
    transport refuses, so it is read here."""
    text = (env.get("INVENTREE_API_TIMEOUT") or "").strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        seconds = math.nan
    if not (0 < seconds < math.inf):
        raise ApiError("INVENTREE_API_TIMEOUT must be a number of seconds above 0, "
                       f"not {text!r}")
    return seconds
