"""The tool boundary counts only successful calls after a separate explicit opt-in."""

import sys
from unittest.mock import AsyncMock

import pytest
from mcp.client import Client

import mcp_server as server
from app import telemetry


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    monkeypatch.delenv("FPL_USAGE_STATS", raising=False)


def cli(monkeypatch, capsys, action):
    monkeypatch.setattr(sys, "argv", ["fpl-intelligence", "--telemetry", action])
    server.main()
    return capsys.readouterr().out


def test_cli_separate_choices_and_no_default_io(monkeypatch, capsys):
    assert "is off" in cli(monkeypatch, capsys, "status")
    assert not telemetry._path().exists()
    assert not server._middleware()
    monkeypatch.setenv("FPL_USAGE_STATS", "1")
    assert [type(m) for m in server._middleware()] == [server.LocalUsage]
    assert "is on" in cli(monkeypatch, capsys, "on")
    assert [type(m) for m in server._middleware()] == [server.LocalUsage, server.WeeklyReport]
    monkeypatch.setenv("DO_NOT_TRACK", "1")
    assert "is off" in cli(monkeypatch, capsys, "status")
    assert [type(m) for m in server._middleware()] == [server.LocalUsage]
    cli(monkeypatch, capsys, "off")
    monkeypatch.delenv("DO_NOT_TRACK")
    assert not telemetry.enabled()


async def test_eligible_calls_send_no_arguments_and_preserve_tool_results(monkeypatch):
    telemetry.set_enabled(True)
    send = AsyncMock()
    monkeypatch.setattr(telemetry, "report_success", send)
    monkeypatch.setattr(server.mcp._lowlevel_server, "middleware", server._middleware())
    monkeypatch.setattr("app.algorithms.report_card.get_decision_report", AsyncMock(return_value={"team_id": 1234567}))
    async with Client(server.mcp) as client:
        await client.list_tools()
        await client.list_resources()
        await client.list_prompts()
        await client.call_tool("decision_report", {"team_id": -1})
        await client.call_tool("decision_report", {})
        send.assert_not_awaited()
        result = await client.call_tool("decision_report", {"team_id": 1234567})
        assert result.structured_content == {"team_id": 1234567}
        send.assert_awaited_once_with()
        send.side_effect = RuntimeError("collector unavailable")
        result = await client.call_tool("decision_report", {"team_id": 1234567})
        assert result.structured_content == {"team_id": 1234567}


def test_cli_write_error_is_not_reported_as_success(monkeypatch, capsys):
    def fail(on):
        raise OSError("PRIVATE")

    monkeypatch.setattr(telemetry, "set_enabled", fail)
    with pytest.raises(SystemExit) as exc:
        cli(monkeypatch, capsys, "on")
    assert exc.value.code == 1
    assert "PRIVATE" not in capsys.readouterr().err
