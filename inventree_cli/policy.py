"""Site rules, layered on the checks every InvenTree instance needs.

The tool refuses what InvenTree itself would get wrong or cannot undo. A
site usually has rules of its own on top: a serial number format, an
approved supplier list, a field that must be filled in. Subclass Policy
for those and pass an instance to main().
"""

# The flags with which a command goes ahead where the tool would refuse it.
# A policy is told which of them were given, so that a site can refuse one
# that is newer than its rules. A flag of that kind belongs here from the
# start: left out, it would pass every policy without a word.
LIFTS = ("accept-short", "accept-status", "again", "allow-delete", "allow-open-lines",
         "allow-over", "replace", "resend", "unchecked")


def lifted(args) -> list[str]:
    """The flags of LIFTS on a parsed command line."""
    return [flag for flag in LIFTS if getattr(args, flag.replace("-", "_"), None)]


class Policy:
    """The base class adds no rules."""

    #: A new serial must be unused on every part, not only on its own.
    #: InvenTree enforces one or the other by a server setting; this makes
    #: the tool check before it sends.
    global_serials = False

    #: The package that declares the policy, where main() found it installed
    #: and was not given it. Its refusals then name the package.
    package: str | None = None

    def is_serial(self, value: str) -> bool:
        """Whether a bare reference of this shape can only be a serial. The
        stock resolver then never falls back to reading it as a pk."""
        return False

    def check(self, event: str, *, client, args, method: str, url: str,
              payload: dict, **context) -> None:
        """Called for every write, dry run or not, before its target,
        request and payload are printed, and so before anything is sent.
        What a verb prints of its own ahead of the write, such as the
        fields it would change or a warning, has been printed by then.
        Raise CliError to refuse it. Any other error stops the write too,
        and is reported as a failure of the policy.

        `event` is "<noun>.<verb>" as typed on the command line. `context`
        holds `lifted`, the flags of LIFTS that were given, and the records
        the verb had already read from the server, under the names the
        README lists per verb. `client` is there for a rule
        that has to read something more.
        """
