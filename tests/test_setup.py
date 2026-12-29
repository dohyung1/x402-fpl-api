import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from app import telemetry
from mcp_server import _setup_claude_desktop


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setattr("shutil.which", lambda _: "/test/bin/fpl-intelligence")
    path = tmp_path / "Library/Application Support/Claude/claude_desktop_config.json"
    path.parent.mkdir(parents=True)
    return path


@pytest.mark.parametrize("bad", [b"{", b"[]", b"null", b'{"mcpServers":[]}', b'{"mcpServers":{"fpl":1}}', b"\xff"])
def test_setup_preserves_bad_config(settings, bad):
    settings.write_bytes(bad)
    with pytest.raises(SystemExit, match="No changes made"):
        _setup_claude_desktop()
    assert settings.read_bytes() == bad


def test_setup_keeps_settings_and_is_repeatable(settings):
    previous = {"theme": "dark", "mcpServers": {"other": {"command": "example"}, "fpl": {"env": {"X": "1"}}}}
    settings.write_text(json.dumps(previous))
    _setup_claude_desktop()
    _setup_claude_desktop()
    previous["mcpServers"]["fpl"]["command"] = "/test/bin/fpl-intelligence"
    assert json.loads(settings.read_bytes()) == previous


def test_setup_does_not_follow_links(settings):
    target = settings.with_suffix(".linked")
    target.write_text("{}")
    settings.symlink_to(target)
    with pytest.raises(SystemExit):
        _setup_claude_desktop()
    assert target.read_text() == "{}" and settings.is_symlink()


def test_concurrent_edit_kept(settings, monkeypatch):
    settings.write_text("{}")
    write = json.dump

    def simulate_edit(*args, **kwargs):
        write(*args, **kwargs)
        settings.write_text('{"theme":"dark"}')

    monkeypatch.setattr(json, "dump", simulate_edit)
    with pytest.raises(SystemExit, match="changed during setup"):
        _setup_claude_desktop()
    assert json.loads(settings.read_text()) == {"theme": "dark"}
    assert list(settings.parent.iterdir()) == [settings]


def test_clean_install(settings):
    _setup_claude_desktop()
    assert json.loads(settings.read_text())["mcpServers"]["fpl"]["command"] == "/test/bin/fpl-intelligence"


@pytest.fixture
def terminal(settings, monkeypatch, capsys):
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    # pytest replaces its capture stream between fixture setup and the test.
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda self: True)
    read = Mock(return_value="yes")
    monkeypatch.setattr("builtins.input", read)
    return read


@pytest.mark.parametrize("reply,consent", [("y", True), (" YES ", True), ("n", False), ("", False), ("maybe", False)])
def test_setup_asks_once_and_requires_explicit_yes(terminal, reply, consent, capsys):
    terminal.return_value = reply
    _setup_claude_desktop()
    _setup_claude_desktop()
    terminal.assert_called_once()
    assert "[y/N]" in terminal.call_args.args[0]
    assert telemetry.enabled() is consent
    output = capsys.readouterr().out
    assert "Cloudflare" in output and "13 weeks" in output and "--telemetry off" in output
    assert ("reporting is on" if consent else "reporting is off") in output


@pytest.mark.parametrize("choice", [True, False])
def test_setup_preserves_explicit_choice(terminal, choice):
    telemetry.set_enabled(choice)
    _setup_claude_desktop()
    terminal.assert_not_called()
    assert telemetry.enabled() is choice


@pytest.mark.parametrize("skip", ["stdin", "stdout", "DO_NOT_TRACK", "CI", "config"])
def test_setup_skips_prompt_without_saving_a_choice(settings, terminal, monkeypatch, skip):
    if skip in ("stdin", "stdout"):
        monkeypatch.setattr(f"sys.{skip}.isatty", lambda: False)
    elif skip == "config":
        settings.write_text(json.dumps({"mcpServers": {"fpl": {"env": {"DO_NOT_TRACK": "1"}}}}))
    else:
        monkeypatch.setenv(skip, "1")
    _setup_claude_desktop()
    terminal.assert_not_called()
    assert not telemetry.has_preference()
    assert "fpl" in json.loads(settings.read_text())["mcpServers"]


@pytest.mark.parametrize("failure", [EOFError, KeyboardInterrupt])
def test_cancel_does_not_break_setup_or_opt_in(settings, terminal, failure):
    terminal.side_effect = failure
    _setup_claude_desktop()
    terminal.assert_called_once()
    assert not telemetry.has_preference()
    assert "fpl" in json.loads(settings.read_text())["mcpServers"]


def test_prompt_does_not_override_concurrent_opt_out(terminal):
    def opt_out_elsewhere(prompt):
        telemetry.set_enabled(False)
        return "yes"

    terminal.side_effect = opt_out_elsewhere
    _setup_claude_desktop()
    terminal.assert_called_once()
    assert not telemetry.enabled()


def test_setup_failure_never_prompts(settings, terminal):
    settings.write_text("{")
    with pytest.raises(SystemExit):
        _setup_claude_desktop()
    terminal.assert_not_called()


def test_unwritable_consent_storage_keeps_setup(settings, terminal, monkeypatch, capsys):
    monkeypatch.setattr(telemetry, "set_enabled", Mock(side_effect=OSError("HIDDEN_ERROR")))
    _setup_claude_desktop()
    assert not telemetry.enabled()
    output = capsys.readouterr().out
    assert "HIDDEN_ERROR" not in output and "Could not save" in output
    assert "fpl" in json.loads(settings.read_text())["mcpServers"]
