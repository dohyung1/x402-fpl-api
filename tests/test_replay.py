"""Replay must never fill historical inputs with present-day information."""

import json
import sys

import httpx
import pytest

from app import replay
from app.algorithms import captain
from app.algorithms import weight_optimizer as optimizer
from scripts import backtest, backtest_full, evaluate_gw


@pytest.fixture
def season(tmp_path, monkeypatch):
    root = tmp_path / "data" / "snapshots"
    directory = root / "2023"
    directory.mkdir(parents=True)
    monkeypatch.setattr(replay, "SNAPSHOT_DIR", root)
    for module in (backtest, backtest_full):
        monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    events = [
        {"id": gw, "deadline_time": date + "T12:00:00Z", "finished": True, "data_checked": True}
        for gw, date in enumerate(("2023-08-01", "2023-09-01", "2024-01-01"), 1)
    ]
    live = {"elements": [{"id": i, "stats": {"minutes": 90, "total_points": i}} for i in (1, 2)]}
    calls = []

    async def fetch(path, ttl):
        assert ttl == 0
        if path == "/bootstrap-static/":
            return {"events": events, "elements": [{"web_name": "Future"}]}
        assert path.endswith("/live/")
        calls.append(path)
        return live

    monkeypatch.setattr(replay.fpl_client, "_fetch", fetch)

    def save(gw, **updates):
        deadline = events[gw - 1]["deadline_time"]
        data = {
            "gameweek": gw,
            "season": "2023",
            "deadline_time": deadline,
            "backfill": False,
            "captured_at": deadline.replace("12:", "11:"),
            "events": [dict(e, finished=False, data_checked=False) for e in events],
            "teams": [{"id": 1}, {"id": 2}],
            "elements": [
                {
                    "id": i,
                    "web_name": f"Player {gw}-{i}",
                    "team": i,
                    "element_type": 3,
                    "form": "9" if i == gw else "1",
                    "minutes": 270,
                    "status": "a",
                    "points_per_game": "5",
                    "now_cost": 80,
                    "selected_by_percent": "2",
                }
                for i in (1, 2)
            ],
            "fixtures": [
                {
                    "event": gw,
                    "team_h": 1,
                    "team_a": 2,
                    "team_h_difficulty": 3,
                    "team_a_difficulty": 3,
                    "started": False,
                }
            ],
        }
        data.update(updates)
        (directory / f"gw_{gw:02d}.json").write_text(json.dumps(data))

    return save, calls, events, live


@pytest.mark.parametrize(
    "invalid",
    [
        {"backfill": True},
        {"backfill": 0},
        {"season": "2022"},
        {"gameweek": 2},
        {"captured_at": "2023-08-01T14:00:00+02:00"},
        {"captured_at": "2023-08-01T12:01:00Z"},
        {"captured_at": "2023-08-01T11:00:00"},
        {"deadline_time": "2023-08-02T12:00:00Z"},
        {"fixtures": []},
        {"teams": None},
        {"events": []},
        {"elements": [{"id": 1}]},
    ],
)
async def test_invalid_snapshot_never_requests_outcomes(season, invalid):
    save, calls, _, _ = season
    save(1, **invalid)
    assert await replay.load_replays(1, 1) == {}
    assert not calls


async def test_only_eligible_rounds_and_snapshot_features(season):
    save, calls, _, _ = season
    save(1)
    save(2)
    result = await backtest.run_backtest(do_suggest_weights=True)
    assert [r["our_pick"] for r in result["gameweek_results"]] == ["Player 1-1", "Player 2-2"]
    assert result["weights_used"] == captain.DEFAULT_WEIGHTS
    assert len(calls) == 2
    assert (await evaluate_gw.evaluate_gameweek(2))["captain_name"] == "Player 2-2"
    assert await evaluate_gw.evaluate_gameweek(3) is None


def test_single_week_workflow(season, tmp_path, monkeypatch):
    save, calls, _, _ = season
    monkeypatch.setattr(sys, "argv", ["scripts/backtest_full.py", "--gameweeks", "3"])
    output = tmp_path / "data" / "backtest_full.json"
    backtest_full.main()
    assert not calls and not output.exists()
    save(3)
    backtest_full.main()
    result = json.loads(output.read_text())
    assert result["gw_range"] == "GW3--GW3"
    assert result["gameweeks_tested"] == 1
    assert result["season"] == "2023"
    assert result["bps_summary"]["gws_evaluated"] == 0
    assert calls == ["/event/3/live/"]


async def test_unfinished_and_incomplete_outcomes(season):
    save, calls, events, live = season
    for gw in range(1, 4):
        save(gw)
    events[0]["finished"] = False
    events[1]["data_checked"] = False
    live["elements"].pop()
    assert not await replay.load_replays()
    assert calls == ["/event/3/live/"]


async def test_failed_fetch(monkeypatch):
    async def unavailable(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(replay.fpl_client, "_fetch", unavailable)
    assert not await replay.load_replays()


def test_optimizer_requires_three_verified_rounds(season):
    save, _, _, _ = season
    save(1)
    save(2)
    save(3, backfill=True)
    assert optimizer.optimize_weights() is None
    save(3)
    assert optimizer.optimize_weights()
    assert optimizer.get_optimized_weights() is None


async def test_legacy_files_and_corrupt_snapshots_are_ignored(season):
    save, calls, _, _ = season
    save(1)
    path = replay.SNAPSHOT_DIR / "2023" / "gw_01.json"
    path.rename(replay.SNAPSHOT_DIR / "gw1.json")
    assert not await replay.load_replays(1, 1)
    path.write_text("{")
    assert not await replay.load_replays(1, 1)
    assert not calls


@pytest.mark.parametrize("reverse", [False, True])
async def test_ties_across_cutoffs_use_shared_ranks(season, reverse):
    save, _, _, live = season
    save(1)
    snapshot, _ = (await replay.load_replays(1, 1))[1]
    # Two leaders, 47 tied at third, then two tied at 50th. Only one
    # of each tied group is selectable. A non-playing pick must miss.
    template = snapshot["elements"][0]
    snapshot["elements"] = [
        dict(template, id=i, web_name=f"P{i}", status="a" if i in (49, 51, 52) else "i", form="9" if i == 49 else "1")
        for i in range(1, 53)
    ]
    live["elements"] = [
        {
            "id": i,
            "stats": {
                "minutes": 90 if i < 52 else 0,
                "total_points": 15 if i <= 2 else 8 if i <= 49 else 6 if i <= 51 else 0,
            },
        }
        for i in range(1, 53)
    ]
    if reverse:
        live["elements"].reverse()
        snapshot["elements"].reverse()
    save(1, elements=snapshot["elements"])
    weekly = await evaluate_gw.evaluate_gameweek(1)
    classic = (await backtest.run_backtest())["gameweek_results"][0]
    full = backtest_full.backtest_differentials_gw(snapshot, snapshot["fixtures"], live, 1)
    assert weekly["captain_name"] == "P49"
    assert weekly["captain_rank"] == classic["our_pick_rank"] == 3
    assert weekly["top3_hit"] and classic["in_top_3"]
    assert weekly["diff_hits_top50"] == 2
    assert {p["name"]: p["rank"] for p in full["picks"]} == {"P49": 3, "P51": 50, "P52": 52}
    assert full["hit_rate_top50"] == 66.7
    assert weekly["algo_version"] == captain.ALGORITHM_VERSION


async def test_no_minutes_never_counts_as_hit_in_small_samples(season):
    save, _, _, live = season
    save(1)
    live["elements"][0]["stats"] = {"minutes": 0, "total_points": 0}
    weekly = await evaluate_gw.evaluate_gameweek(1)
    assert not weekly["top10_hit"]
    assert weekly["diff_hits_top50"] == 1


def test_weight_diagnostics_use_paired_tie_aware_correlations():
    players = [{"id": i, "team": 1, "form": str(i % 2)} for i in range(20)]
    entries = [{"id": i, "stats": {"total_points": 1 - i % 2, "minutes": 90}} for i in range(21)]
    data = {1: ({"elements": players, "fixtures": []}, {"elements": entries})}
    for _ in range(2):
        correlations = backtest.compute_feature_correlations(data)
        assert correlations["form"] == pytest.approx(-1)
        assert "ppg" not in correlations
        assert backtest.suggest_weights({"form": 0.5})["ppg"] == captain.WEIGHTS["ppg"]
        entries.reverse()
