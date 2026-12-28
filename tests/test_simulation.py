"""Offline league scenarios using the public analyzer entry point."""

import random
from unittest.mock import AsyncMock, Mock

import pytest

from app.algorithms import league_analyzer as league


@pytest.fixture
def season(monkeypatch):
    bootstrap = {
        "events": [
            dict(id=i, finished=i < 38, is_current=i == 37, is_next=i == 38, average_entry_score=52)
            for i in range(1, 39)
        ],
        "elements": [dict(id=i, team=1, form="4", points_per_game="4", now_cost=50) for i in range(1, 16)],
        "chips": [dict(name="3xc", start_event=37, stop_event=38)],
    }
    page = {"results": [dict(entry=i, rank=i, total=2000, player_name=str(i)) for i in (1, 2)], "has_next": False}
    picks = {
        "picks": [dict(position=i, element=i, is_captain=i == 1) for i in range(1, 16)],
        "entry_history": {"bank": 8},
    }
    history = {"current": [dict(event=i, points=56, event_transfers_cost=4) for i in range(32, 38)], "chips": []}
    fixtures = [dict(event=38, team_h=1, team_a=2, team_h_difficulty=3, team_a_difficulty=3)]
    for name, value in dict(
        get_bootstrap=bootstrap,
        get_league_standings={"standings": page},
        get_team_history=history,
        get_team_picks=picks,
        get_fixtures=fixtures,
    ).items():
        monkeypatch.setattr(league, name, AsyncMock(return_value=value))
    return bootstrap, page, history


async def test_reproducible_and_split_credit(season):
    state = random.getstate()
    result = await league.analyze_league(42)
    assert result == await league.analyze_league(42)
    assert state == random.getstate()
    sim = result["simulation"]
    assert sim["experimental"] and sim["iterations"] == 5000
    assert result["coverage"]["complete"]
    assert 0 < sim["tie_probability"] < 10
    for m in result["managers"]:
        assert m["weekly_edge"] == 0 and m["momentum_last_5gw"] == 52
        assert m["bank"] == 0.8 and m["team_value"] == 75
        assert 46 < m["win_probability"] < 54
        assert m["tied_first_probability"] == sim["tie_probability"]
        assert m["win_probability"] == pytest.approx(
            m["outright_win_probability"] + sim["tie_probability"] / 2, abs=0.011
        )
    assert sum(m["win_probability"] for m in result["managers"]) == pytest.approx(100)
    other = await league.analyze_league(42, seed=92)
    assert other["managers"] != result["managers"]


async def test_gap_and_horizon(season):
    bootstrap, page, _ = season
    page["results"][1]["total"] -= 35
    short = await league.analyze_league(42)
    for e in bootstrap["events"]:
        e.update(finished=e["id"] <= 32, is_current=e["id"] == 32, is_next=e["id"] == 33)
    long = await league.analyze_league(42)
    assert short["managers"][0]["win_probability"] > 95
    assert 50 < long["managers"][0]["win_probability"] < short["managers"][0]["win_probability"]


async def test_chip_window_and_live_history(season, monkeypatch):
    bootstrap, _, history = season
    bootstrap["events"][-2]["finished"] = False
    history["current"][-1]["points"] = 200
    used = [{"name": "3xc", "event": 37}]
    league.get_team_history.side_effect = [dict(history, chips=used), history]
    helper = Mock(wraps=league.get_chips_remaining)
    monkeypatch.setattr(league, "get_chips_remaining", helper)
    result = await league.analyze_league(42)
    helper.assert_any_call(bootstrap, used, 38)
    a, b = result["managers"]
    assert a["momentum_last_5gw"] == 52
    assert a["chips_remaining"] == [] and b["chips_remaining"] == ["3xc"]
    assert b["win_probability"] > 55
    assert result["simulation"]["reliability"] == "limited"


@pytest.mark.parametrize("gap,shares", [(0, [50, 50, 0]), (1, [100, 0, 0])])
async def test_final_points_without_detail_requests(season, gap, shares):
    bootstrap, page, _ = season
    bootstrap["events"][-1].update(is_next=False, is_current=True, finished=True)
    bootstrap["events"][-2]["is_current"] = False
    page["results"][1]["total"] -= gap
    page["results"].append(dict(entry=3, total=1995))
    result = await league.analyze_league(42)
    assert [m["win_probability"] for m in result["managers"]] == shares
    assert result["simulation"]["tie_probability"] == (0 if gap else 100)
    assert result["simulation"]["iterations"] == 0
    for fn in (league.get_team_history, league.get_team_picks, league.get_fixtures):
        fn.assert_not_awaited()


@pytest.mark.parametrize("extra,paged", [(0, True), (1, False)])
async def test_bounded_partial_coverage(season, extra, paged):
    _, page, _ = season
    page.update(results=[dict(entry=i, total=500) for i in range(league.MAX_ANALYZED + extra)], has_next=paged)
    result = await league.analyze_league(42, simulations=200)
    coverage = result["coverage"]
    assert not coverage["complete"]
    assert coverage["league_size"] == (None if paged else len(page["results"]))
    assert coverage["cutoff_tied"] is (None if paged else True)
    assert league.get_team_history.await_count == league.get_team_picks.await_count == league.MAX_ANALYZED
    league.get_league_standings.assert_awaited_once_with(42)
    assert any("Partial" in s for s in result["insights"])


async def test_failures_do_not_eliminate_contenders(season):
    league.get_team_history.side_effect = TimeoutError()
    league.get_team_picks.side_effect = TimeoutError()
    league.get_fixtures.side_effect = TimeoutError()
    result = await league.analyze_league(42)
    assert result["coverage"]["limited_data"] == 2
    assert result["simulation"]["reliability"] == "limited"
    for m in result["managers"]:
        assert m["chips_remaining"] is None and m["squad_quality"] is None
        assert m["data_issues"] and 45 < m["win_probability"] < 55


@pytest.mark.parametrize("count", [0, -1, True, 1.5, league.MAX_SIMULATIONS + 1])
async def test_reject_unbounded_work_before_fetching(season, count):
    with pytest.raises(ValueError):
        await league.analyze_league(42, simulations=count)
    league.get_bootstrap.assert_not_awaited()


async def test_captain_availability_and_bench(season):
    bootstrap, _, _ = season
    bootstrap["elements"][0].update(status="i", chance_of_playing_next_round=0)
    healthy = league.get_team_picks.return_value
    swapped = [dict(p, element={1: 12, 12: 1}.get(p["element"], p["element"])) for p in healthy["picks"]]
    league.get_team_picks.side_effect = [healthy, dict(picks=swapped)]
    a, b = (await league.analyze_league(42))["managers"]
    assert a["injured_starters"] == 1 and b["injured_starters"] == 0
    assert a["squad_quality"] < b["squad_quality"]
    assert b["win_probability"] > 55


async def test_history_advantage_survives_missing_picks(season):
    _, _, history = season
    league.get_team_history.side_effect = [
        history,
        dict(history, current=[dict(row, points=68) for row in history["current"]]),
    ]
    league.get_team_picks.side_effect = TimeoutError()
    a, b = (await league.analyze_league(42))["managers"]
    assert 0 < b["weekly_edge"] < 12
    assert a["win_probability"] < 45
    assert b["data_issues"] == ["Incomplete starting XI"]


async def test_empty_league_avoids_optional_requests(season):
    _, page, _ = season
    page["results"].clear()
    assert "error" in await league.analyze_league(42)
    league.get_fixtures.assert_not_awaited()
    league.get_team_history.assert_not_awaited()
