from copy import deepcopy
from unittest.mock import AsyncMock, call

import pytest

from app.algorithms import battle


@pytest.fixture
def data(monkeypatch):
    roles = [1, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 1, 2, 2, 3, 4]
    bootstrap = {
        "events": [{"id": 5, "is_current": True}, {"id": 6, "is_next": True}],
        "teams": [{"id": 1}, {"id": 2}],
        "elements": [
            {"id": i, "team": 1 + i % 2, "element_type": role, "status": "a", "minutes": 360, "web_name": f"P{i}"}
            for i, role in enumerate(roles, 1)
        ],
    }
    picks = [
        {"position": i, "element": i, "is_captain": i == 9, "is_vice_captain": i == 10, "multiplier": 3}
        for i in range(1, 16)
    ]
    squads = {i: {"picks": deepcopy(picks)} for i in (101, 102, 103)}
    standings = {"has_next": True, "results": [{"entry": i, "total": t} for i, t in [(102, 55), (101, 50), (103, 49)]]}
    fixtures = [{"event": 6, "team_h": 1, "team_a": 2}]
    monkeypatch.setattr(battle, "get_bootstrap", AsyncMock(return_value=bootstrap))
    monkeypatch.setattr(battle, "get_fixtures", AsyncMock(return_value=fixtures))
    monkeypatch.setattr(battle, "get_league_standings", AsyncMock(return_value={"standings": standings}))
    monkeypatch.setattr(battle, "get_team_picks", AsyncMock(side_effect=lambda entry, gw: squads[entry]))
    return bootstrap, squads, standings, fixtures


async def test_shared_xi_real_projections_and_default_rival(data):
    result = await battle.simulate_battle(1, 101)
    assert result["partial"] and result["rival_id"] == 103
    assert result["gameweek"] == 6 and result["current_gap"] == 1
    assert battle.get_team_picks.await_args_list == [call(101, 5), call(103, 5)]
    assert result["shared_starters"] == 11
    scenarios = result["captain_scenarios"]
    assert {s["captain_id"] for s in scenarios} == set(range(1, 12))
    baseline = next(s for s in scenarios if s["published_captain"])
    assert baseline["gameweek"]["tie_pct"] == 100
    assert baseline["standings_after"]["win_pct"] == 100
    assert baseline["expected_gw_margin"] == 0
    assert any(s["gameweek"]["win_pct"] > 0 for s in scenarios)
    assert result["uncertainty"]


async def test_differential_captain_and_standings_ties(data, monkeypatch):
    _, squads, standings, _ = data
    standings["has_next"] = False
    squads[102]["picks"][10]["element"] = 16
    monkeypatch.setattr(battle, "project", lambda p, c: {"points": 3 if p["id"] == 11 else 0})
    result = await battle.simulate_battle(1, 101, 102, 2000)
    assert result == await battle.simulate_battle(1, 101, 102, 2000)
    assert not result["partial"] and result["current_gap"] == -5
    assert result["shared_starters"] == 10
    best, *rest = result["captain_scenarios"]
    assert best["captain_id"] == 11
    assert best["expected_gap_after"] == 1
    # Twice an integer cannot tie a five-point deficit.
    assert best["standings_after"]["tie_pct"] == 0
    assert rest[0]["standings_after"]["tie_pct"] > 0
    assert rest[0]["gameweek"]["tie_pct"] == best["gameweek"]["tie_pct"]
    for row in [best, *rest]:
        for key in ("gameweek", "standings_after"):
            assert sum(row[key].values()) == pytest.approx(100, abs=0.011)


async def test_tied_standings(data):
    data[2]["results"][0]["total"] = 50
    result = await battle.simulate_battle(1, 101, simulations=100)
    assert result["rival_id"] == 102
    for row in result["captain_scenarios"]:
        assert row["gameweek"] == row["standings_after"]


@pytest.mark.parametrize(
    "args", [(0, 101), (1, True), (1, 101, 101), (1, 101, 0), (1, 101, 102, 0), (1, 101, 102, 100001)]
)
async def test_invalid_inputs(data, args):
    assert "error" in await battle.simulate_battle(*args)
    battle.get_bootstrap.assert_not_awaited()


@pytest.mark.parametrize("team,rival", [(999, None), (101, 999)])
async def test_missing_from_partial_page(data, team, rival):
    result = await battle.simulate_battle(1, team, rival)
    assert result["partial"] and "page" in result["error"]
    battle.get_team_picks.assert_not_awaited()


@pytest.mark.parametrize("case", ["preseason", "finished", "fixtures", "duplicate", "total", "squad", "fetch", "nan"])
async def test_bad_data(data, case, monkeypatch):
    bootstrap, squads, standings, fixtures = data
    if case == "preseason":
        bootstrap["events"].pop(0)
    elif case == "finished":
        bootstrap["events"].pop()
    elif case == "fixtures":
        fixtures.clear()
    elif case == "duplicate":
        standings["results"].append(standings["results"][0])
    elif case == "total":
        standings["results"][0]["total"] = None
    elif case == "squad":
        squads[101]["picks"][0]["element"] = 2
    elif case == "fetch":
        battle.get_team_picks.side_effect = RuntimeError("unpublished")
    else:
        monkeypatch.setattr(battle, "project", lambda p, c: {"points": float("nan")})
    assert "error" in await battle.simulate_battle(1, 101)


async def test_wrong_published_week(data):
    data[1][103]["entry_history"] = {"event": 4}
    assert "error" in await battle.simulate_battle(1, 101)


async def test_unknown_fixture_team(data):
    data[3][0]["team_h"] = 999
    assert "error" in await battle.simulate_battle(1, 101)
    battle.get_team_picks.assert_not_awaited()


async def test_sdk_excludes_flagged_and_blank_captains(data):
    from mcp.client import Client

    from mcp_server import mcp

    b, _, _, fixtures = data
    b["teams"].append({"id": 3})
    fixtures[0]["team_a"] = 3
    b["elements"][1]["status"] = "s"
    async with Client(mcp) as cli:
        args = {"league_id": 1, "team_id": 101}
        result = (await cli.call_tool("rival_battle", args)).structured_content
        assert {r["captain_id"] for r in result["captain_scenarios"]} == {4, 6, 8, 10}
        bad = await cli.call_tool("rival_battle", {**args, "rival_id": 101})
        assert bad.structured_content["isError"]
