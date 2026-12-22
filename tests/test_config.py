"""Configuration from the environment, and when main() asks for it."""

from pathlib import Path

import pytest

from inventree_cli import ApiError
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
