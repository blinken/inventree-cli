"""Configuration from the environment, and when main() asks for it."""

from pathlib import Path
from unittest import mock

import pytest

from inventree_cli import ApiError, api
from inventree_cli import __main__ as entry
from inventree_cli.__main__ import main
from inventree_cli.config import Config

ENV = {"INVENTREE_API_HOST": "https://inventree.example",
       "INVENTREE_API_TOKEN": "inv-abc"}


def test_from_environment():
    config = Config.from_environment({**ENV, "XDG_STATE_HOME": "/var/state"})
    assert (config.server, config.token) == ("https://inventree.example", "inv-abc")
    assert config.log == Path("/var/state/inventree-cli/writes.jsonl")
    assert (config.currency, config.country, config.responsible) == (None, None, None)
    assert config.stock_status == {}


def test_the_log_defaults_to_the_users_state_folder():
    assert Config.from_environment(ENV).log == \
        Path.home() / ".local" / "state" / "inventree-cli" / "writes.jsonl"


def test_site_defaults_from_the_environment():
    config = Config.from_environment({
        **ENV, "INVENTREE_CLI_LOG": "/srv/writes.log", "INVENTREE_CLI_CURRENCY": "EUR",
        "INVENTREE_CLI_COUNTRY": "Ireland", "INVENTREE_CLI_RESPONSIBLE": "Purchasing"})
    assert config.log == Path("/srv/writes.log")
    assert (config.currency, config.country, config.responsible) == \
        ("EUR", "Ireland", "Purchasing")


def test_host_and_token_are_required():
    with pytest.raises(ApiError) as e:
        Config.from_environment({})
    assert str(e.value) == "INVENTREE_API_HOST and INVENTREE_API_TOKEN not set"
    with pytest.raises(ApiError) as e:
        Config.from_environment({"INVENTREE_API_HOST": "https://inventree.example"})
    assert str(e.value) == "INVENTREE_API_TOKEN not set"


def test_help_needs_no_configuration(capsys):
    def never():
        raise AssertionError("configuration read before the arguments parsed")
    with pytest.raises(SystemExit) as e:
        main(["--help"], config=never)
    assert e.value.code == 0
    assert "there are no delete verbs" in capsys.readouterr().out


def test_a_command_without_configuration_fails_cleanly(monkeypatch, capsys):
    monkeypatch.delenv("INVENTREE_API_HOST", raising=False)
    monkeypatch.delenv("INVENTREE_API_TOKEN", raising=False)
    assert main(["part", "list"]) == 2
    assert capsys.readouterr().err == \
        "error: INVENTREE_API_HOST and INVENTREE_API_TOKEN not set\n"


def test_stray_space_around_the_host_and_token_is_dropped():
    """A value from a file with Windows line endings ends in a carriage return."""
    config = Config.from_environment({"INVENTREE_API_HOST": " https://inventree.example\r\n",
                                      "INVENTREE_API_TOKEN": "inv-abc\r"})
    assert (config.server, config.token) == ("https://inventree.example", "inv-abc")
    with pytest.raises(ApiError) as e:
        Config.from_environment({**ENV, "INVENTREE_API_TOKEN": " \r\n"})
    assert str(e.value) == "INVENTREE_API_TOKEN not set"


def test_the_token_is_not_in_the_text_of_a_config():
    config = Config(server="https://inventree.example", token="inv-secret", log=Path("w.log"))
    assert repr(config) == (
        "Config(server='https://inventree.example', log=PosixPath('w.log'), currency=None, "
        "country=None, responsible=None, stock_status={}, timeout=None, wait=60.0, "
        "max_writes=2000)")
    assert Config("https://inventree.example", "inv-secret", Path("w.log")).token == "inv-secret"


@pytest.mark.parametrize("given, seconds", [("30", 30.0), (" 2.5 ", 2.5), ("", None)])
def test_the_timeout_is_a_number_of_seconds(given, seconds):
    assert Config.from_environment({**ENV, "XDG_STATE_HOME": "/var/state",
                                    "INVENTREE_API_TIMEOUT": given}).timeout == seconds
    assert Config.from_environment({**ENV, "XDG_STATE_HOME": "/var/state"}).timeout is None


@pytest.mark.parametrize("given", ["soon", "0", "-5", "nan", "inf", "10s"])
def test_a_timeout_that_is_not_a_time_is_refused_by_name(given):
    with pytest.raises(ApiError) as e:
        Config.from_environment({**ENV, "INVENTREE_API_TIMEOUT": given})
    assert str(e.value) == (
        f"INVENTREE_API_TIMEOUT must be a number of seconds above 0, not {given!r}")


@pytest.mark.parametrize("given, seconds", [("300", 300.0), (" 2.5 ", 2.5), ("0", 0.0),
                                            ("", 60.0)])
def test_the_wait_for_background_work_is_a_number_of_seconds(given, seconds):
    assert Config.from_environment({**ENV, "INVENTREE_CLI_WAIT": given}).wait == seconds
    assert Config.from_environment(ENV).wait == 60.0


@pytest.mark.parametrize("given", ["long", "-1", "nan", "inf", "60s"])
def test_a_wait_that_is_not_a_time_is_refused_by_name(given):
    with pytest.raises(ApiError) as e:
        Config.from_environment({**ENV, "INVENTREE_CLI_WAIT": given})
    assert str(e.value) == (
        f"INVENTREE_CLI_WAIT must be a number of seconds, 0 or more, not {given!r}")


def test_a_client_waits_as_long_as_its_configuration_says(monkeypatch):
    monkeypatch.setattr(api, "connect", lambda config: mock.Mock(api_version=570))
    config = Config("https://inventree.example", "t", None, wait=5.0)
    assert api.Client(config).wait_seconds == 5.0


@pytest.mark.parametrize("given, most", [("50", 50), (" 0 ", 0), ("none", None), ("None", None),
                                         ("", 2000)])
def test_the_ceiling_on_writes_is_a_number_or_none(given, most):
    assert Config.from_environment({**ENV, "INVENTREE_CLI_MAX_WRITES": given}).max_writes == most
    assert Config.from_environment(ENV).max_writes == 2000


@pytest.mark.parametrize("given", ["many", "-1", "2.5", "1e3", "\u0662", "unlimited"])
def test_a_ceiling_that_is_not_a_number_is_refused_by_name(given):
    with pytest.raises(ApiError) as e:
        Config.from_environment({**ENV, "INVENTREE_CLI_MAX_WRITES": given})
    assert str(e.value) == ("INVENTREE_CLI_MAX_WRITES must be a whole number, 0 or more, or "
                            f"none, not {given!r}")


@pytest.mark.parametrize("server, origin", [
    ("https://inventree.example", "https://inventree.example"),
    ("https://alice:secret@Inventree.example:8443/stores/api/",
     "https://inventree.example:8443"),
    ("http://[::1]:8000", "http://[::1]:8000"),
])
def test_the_log_names_the_server_by_scheme_and_host_alone(server, origin):
    assert Config(server, "t", None).origin == origin


def test_a_log_path_may_start_at_the_home_folder():
    config = Config.from_environment({**ENV, "INVENTREE_CLI_LOG": "~/audit/writes.jsonl"})
    assert config.log == Path.home() / "audit" / "writes.jsonl"


@pytest.mark.parametrize("given", ["writes.jsonl", "./log/writes.jsonl", " /srv/writes.log"])
def test_a_log_that_moves_with_the_folder_is_refused(monkeypatch, capsys, given):
    """A repeat from another folder would find an empty log."""
    message = (f"INVENTREE_CLI_LOG must be a full path, not {given!r}: a relative one is another "
               "log in each folder, and the check for a repeated command and the ceiling on "
               "writes read one log")
    with pytest.raises(ApiError) as e:
        Config.from_environment({**ENV, "INVENTREE_CLI_LOG": given})
    assert str(e.value) == message
    for name, value in {**ENV, "INVENTREE_CLI_LOG": given}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(entry, "Client", None)
    assert main(["part", "list"]) == 2
    assert capsys.readouterr() == ("", f"error: {message}\n")


def homeless(monkeypatch):
    def home():
        raise RuntimeError("Could not determine home directory.")
    monkeypatch.setattr(Path, "home", home)
    monkeypatch.setattr(Path, "expanduser", lambda self: home() if str(self).startswith("~")
                        else self)


def test_a_named_log_needs_no_home_folder(monkeypatch):
    homeless(monkeypatch)
    config = Config.from_environment({**ENV, "INVENTREE_CLI_LOG": "/srv/writes.log"})
    assert config.log == Path("/srv/writes.log")


@pytest.mark.parametrize("extra", [{}, {"INVENTREE_CLI_LOG": "~/writes.jsonl"}])
def test_no_home_folder_is_an_error_not_a_traceback(monkeypatch, extra):
    homeless(monkeypatch)
    with pytest.raises(ApiError) as e:
        Config.from_environment({**ENV, **extra})
    assert str(e.value) == ("no home directory to keep the write log in; set "
                            "INVENTREE_CLI_LOG to a full path")
