import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from unittest.mock import Mock

import pytest

from app import usage


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FPL_USAGE_STATS", "1")
    return tmp_path / ".fpl-intelligence" / "usage.sqlite3"


@pytest.mark.parametrize("flag", [None, "", "0", "true", "yes", " 1"])
def test_requires_exact_opt_in_before_io(monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv("FPL_USAGE_STATS")
    else:
        monkeypatch.setenv("FPL_USAGE_STATS", flag)
    path = Mock(side_effect=AssertionError)
    connect = Mock(side_effect=AssertionError)
    monkeypatch.setattr(usage, "_path", path)
    monkeypatch.setattr(sqlite3, "connect", connect)
    assert usage.record("captain_pick", True) is None
    path.assert_not_called()
    connect.assert_not_called()


async def test_allowlist_matches_registered_tools():
    from mcp.client import Client

    import mcp_server

    async with Client(mcp_server.mcp) as client:
        assert usage._TOOLS == {tool.name for tool in (await client.list_tools()).tools}


def test_rejects_unknown_names_and_non_boolean_outcomes(database):
    for tool in ["captain_pick team_id=987654", "192.0.2.1", "gameweek_status", "squad_dashboard", None, []]:
        usage.record(tool, True)
    for outcome in ["192.0.2.1", 987654, 1, None, {"team_id": 123}]:
        usage.record("captain_pick", outcome)
    assert not database.parent.exists()


def test_daily_counters_only(database, monkeypatch):
    clock = Mock()
    clock.now.return_value = datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC)
    monkeypatch.setattr(usage, "datetime", clock)
    usage.record("captain_pick", True)
    usage.record("captain_pick", False)
    usage.record("captain_pick", True)
    usage.record("fpl_dashboard", False)
    clock.now.assert_called_with(UTC)

    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("daily",)]
        assert db.execute("SELECT * FROM daily ORDER BY tool").fetchall() == [
            ("2026-01-01", "captain_pick", 3, 2),
            ("2026-01-01", "fpl_dashboard", 1, 0),
        ]
    report = usage.summary()
    assert report["total_calls"] == 4
    assert report["successful_calls"] == 2
    assert report["per_tool"] == {
        "captain_pick": {"calls": 3, "successes": 2},
        "fpl_dashboard": {"calls": 1, "successes": 0},
    }
    assert report["active_days"] == 1
    assert not report["used_in_both"]
    assert "local instance" in report["scope"]


def test_rolling_windows_filter_before_pruning_on_write(database, monkeypatch):
    today = date(2026, 1, 3)
    current = today
    monkeypatch.setattr(usage, "_today", lambda: current)
    for age in [28, 27, 14, 13, 7, 6, 1]:
        current = today - timedelta(days=age)
        usage.record("live_points", age % 2 == 0)
    current = today
    report = usage.summary()
    assert report["total_calls"] == 6
    assert report["successful_calls"] == 2
    assert report["active_days"] == 6
    assert report["recent_7_days"] == {"calls": 2, "successes": 1}
    assert report["prior_7_days"] == {"calls": 2, "successes": 0}
    assert report["used_in_both"] is True

    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT COUNT(*) FROM daily").fetchone() == (7,)
        usage.record("live_points", True)
        assert db.execute("SELECT MIN(day), MAX(day), COUNT(*) FROM daily").fetchone() == (
            (today - timedelta(days=27)).isoformat(),
            today.isoformat(),
            7,
        )
    assert usage.summary()["recent_7_days"] == {"calls": 3, "successes": 2}


def test_future_dates_excluded_after_clock_change(database, monkeypatch):
    usage.record("live_points", True)
    yesterday = usage._today() - timedelta(days=1)
    monkeypatch.setattr(usage, "_today", lambda: yesterday)
    assert usage.summary()["total_calls"] == 0
    usage.record("live_points", False)
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT day FROM daily").fetchall() == [(yesterday.isoformat(),)]


def test_cli_works_while_disabled(database, monkeypatch):
    empty = usage.summary()
    usage.clear()
    assert not database.parent.exists()
    assert empty["total_calls"] == empty["active_days"] == 0
    assert empty["per_tool"] == {}
    usage.record("captain_pick", True)
    monkeypatch.delenv("FPL_USAGE_STATS")
    usage.record("captain_pick", False)
    command = [sys.executable, "-m", "app.usage"]
    output = subprocess.check_output([*command, "summary"], text=True)
    assert json.loads(output) == usage.summary()
    assert usage.summary()["total_calls"] == 1
    subprocess.run([*command, "clear"], check=True)
    assert usage.summary() == empty
    usage.clear()


def test_record_handles_unavailable_home(monkeypatch):
    monkeypatch.setattr(usage, "_path", Mock(side_effect=RuntimeError("home unavailable")))
    assert usage.record("live_points", False) is None


def test_record_handles_corruption_silently(database, capsys):
    database.parent.mkdir()
    database.write_bytes(b"invalid database")
    assert usage.record("live_points", True) is None
    assert capsys.readouterr() == ("", "")


def test_locked_write_does_not_break_call_or_change_counters(database):
    usage.record("live_points", True)
    with closing(sqlite3.connect(database)) as db:
        db.execute("BEGIN IMMEDIATE")
        assert usage.record("live_points", False) is None
    assert usage.summary()["total_calls"] == 1
