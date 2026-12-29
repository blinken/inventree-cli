"""Command-line tool for an InvenTree server.

Every write passes through one function (api.Client.write) that prints
the payload and refuses to send unless --apply is given. There is no
delete anywhere in the package.
"""


class CliError(Exception):
    """Validation or resolution failure; message is shown to the user."""

    exit_code = 1


class ApiError(CliError):
    """Usage, configuration, connection, or a refusal by the server. This
    command applied nothing."""

    exit_code = 2


class SentError(ApiError):
    """A request of this command was applied, or may have been: the record
    has to be read before the command is repeated. main() ends any later
    failure of such a command with the same code, whatever its own."""

    exit_code = 3
