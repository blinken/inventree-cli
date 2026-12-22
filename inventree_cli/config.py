"""Where the server is, where writes are logged, and a site's defaults."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import ApiError


@dataclass
class Config:
    server: str
    token: str
    log: Path
    # Used when the matching flag is not given. Left as None, the currency
    # is the server's default and a new order belongs to the token's user.
    currency: str | None = None
    country: str | None = None
    responsible: str | None = None
    # Stock states an instance has defined beyond InvenTree's own, by name.
    stock_status: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_environment(cls, env=None) -> "Config":
        """INVENTREE_API_HOST and INVENTREE_API_TOKEN are the names the
        inventree library itself reads, so one environment serves both."""
        env = os.environ if env is None else env
        missing = [k for k in ("INVENTREE_API_HOST", "INVENTREE_API_TOKEN")
                   if not env.get(k)]
        if missing:
            raise ApiError(f"{' and '.join(missing)} not set")
        state = env.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
        return cls(
            server=env["INVENTREE_API_HOST"],
            token=env["INVENTREE_API_TOKEN"],
            log=Path(env.get("INVENTREE_CLI_LOG")
                     or Path(state) / "inventree-cli" / "writes.jsonl"),
            currency=env.get("INVENTREE_CLI_CURRENCY") or None,
            country=env.get("INVENTREE_CLI_COUNTRY") or None,
            responsible=env.get("INVENTREE_CLI_RESPONSIBLE") or None)
