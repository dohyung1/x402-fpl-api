import json
import subprocess
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from scripts import snapshot_gw as snapshot

NOW = datetime(2027, 1, 2, 12, tzinfo=UTC)


def event(number, time, finished=False, checked=False):
    return {"id": number, "deadline_time": time.isoformat(), "finished": finished, "data_checked": checked}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(snapshot, "SNAPSHOT_DIR", tmp_path / "data/snapshots")
    monkeypatch.setattr(snapshot, "REPORT_DIR", tmp_path / "data/backtests")
    clock = Mock(wraps=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr(snapshot, "datetime", clock)
    data = {
        "events": [
            event(9, NOW + timedelta(hours=24)),
            event(1, datetime(2026, 8, 15, tzinfo=UTC), True, True),
            event(8, NOW - timedelta(hours=2)),
        ],
        "elements": [{"id": 1, "extra": "full"}],
        "teams": [{"id": 3, "extra": 123}],
    }
    monkeypatch.setattr(snapshot, "get_bootstrap", AsyncMock(return_value=data))
    monkeypatch.setattr(snapshot, "get_fixtures", AsyncMock(return_value=[{"event": 8}, {"event": 9}]))
    return data


async def test_full_snapshot_and_refresh(api, tmp_path, monkeypatch):
    forecast = {"version": "test", "points": {"1": 3.0}}
    monkeypatch.setattr(snapshot, "freeze", Mock(return_value=forecast))
    path = await snapshot.take_snapshot()
    assert path == tmp_path / "data/snapshots/2026/gw_09.json"
    assert json.loads(path.read_text()) == {
        **api,
        "forecast": forecast,
        "fixtures": [{"event": 8}, {"event": 9}],
        "season": "2026",
        "gameweek": 9,
        "backfill": False,
        "captured_at": NOW.isoformat(),
        "deadline_time": api["events"][0]["deadline_time"],
    }
    api["elements"][0]["extra"] = "updated"
    snapshot.datetime.now.return_value = NOW + timedelta(hours=23)
    assert await snapshot.take_snapshot() == path
    updated = path.read_bytes()
    assert json.loads(updated)["elements"] == api["elements"]
    snapshot.datetime.now.return_value = NOW
    await snapshot.take_snapshot()
    api["events"][0]["finished"] = True
    await snapshot.take_snapshot(backfill=True)
    assert path.read_bytes() == updated


@pytest.mark.parametrize("seconds", [-1, 0, 86401])
async def test_outside_window_even_when_explicit(api, seconds):
    api["events"][0] = event(9, NOW + timedelta(seconds=seconds))
    assert await snapshot.take_snapshot() is None
    assert await snapshot.take_snapshot(gw=9) is None
    snapshot.get_fixtures.assert_not_awaited()


async def test_deadline_during_fetch(api):
    snapshot.datetime.now.side_effect = [NOW, NOW + timedelta(days=1)]
    assert await snapshot.take_snapshot() is None
    assert not snapshot.SNAPSHOT_DIR.exists()


async def test_explicit_backfill_only(api):
    assert await snapshot.take_snapshot(gw=1) is None
    path = await snapshot.take_snapshot(backfill=True)
    assert path.name == "gw_01.json"
    assert json.loads(path.read_text())["backfill"] is True


async def test_checked_only_and_durable_reports(api, monkeypatch, tmp_path):
    api["events"] += [event(2, NOW, True), event(3, NOW, False, True), event(4, NOW, True, True)]

    def run(command, cwd, check):
        assert cwd == tmp_path and check
        assert command[:-1] == ["uv", "run", "python", "scripts/backtest_full.py", "--gameweeks"]
        number = command[-1]
        snapshot.save_json(
            cwd / "data/backtest_full.json", {"gw_range": f"GW{number}--GW{number}", "gameweeks_tested": 1}
        )

    runner = Mock(side_effect=run)
    monkeypatch.setattr(snapshot.subprocess, "run", runner)
    monkeypatch.setattr(snapshot, "load_snapshot", lambda *_: {})
    for n in (1, 2, 3, 4):
        snapshot.save_json(snapshot.snapshot_path("2026", n), {})
    await snapshot.process_finished()
    await snapshot.process_finished()
    assert [call.args[0][-1] for call in runner.call_args_list] == ["1", "4"]
    for number in (1, 4):
        report = tmp_path / f"data/backtests/2026/gw_{number:02d}.json"
        assert json.loads(report.read_text())["gw_range"] == f"GW{number}--GW{number}"


async def test_failed_or_stale_backtest_is_retryable(api, monkeypatch, tmp_path):
    snapshot.save_json(tmp_path / "data/backtest_full.json", {"gw_range": "GW1--GW1", "gameweeks_tested": 1})
    runner = Mock(side_effect=[subprocess.CalledProcessError(1, "uv"), None])
    monkeypatch.setattr(snapshot.subprocess, "run", runner)
    monkeypatch.setattr(snapshot, "load_snapshot", lambda *_: {})
    for n in (1, 2, 3, 4):
        snapshot.save_json(snapshot.snapshot_path("2026", n), {})
    with pytest.raises(subprocess.CalledProcessError):
        await snapshot.process_finished()
    with pytest.raises(RuntimeError, match="Missing fresh"):
        await snapshot.process_finished()
    assert not snapshot.REPORT_DIR.exists()


async def test_no_historical_snapshot_skipped(api, monkeypatch):
    runner = Mock()
    monkeypatch.setattr(snapshot.subprocess, "run", runner)
    await snapshot.process_finished()
    runner.assert_not_called()


async def test_never_save_if_computation_crosses_deadline(api, monkeypatch):
    monkeypatch.setattr(snapshot, "freeze", Mock(return_value={"version": "a", "points": {"1": 2.0}}))
    snapshot.datetime.now.side_effect = [NOW, NOW, NOW + timedelta(days=1)]
    assert await snapshot.take_snapshot() is None
    assert not snapshot.SNAPSHOT_DIR.exists()
