import json
from pathlib import Path

import pytest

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
