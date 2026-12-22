"""Command-line tool for an InvenTree server.

Every write passes through one function (api.Client.write) that prints
the payload and refuses to send unless --apply is given. There is no
delete anywhere in the package.
"""


class CliError(Exception):
    """Validation or resolution failure; message is shown to the user."""

    exit_code = 1


class ApiError(CliError):
    exit_code = 2
