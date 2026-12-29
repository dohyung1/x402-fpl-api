import asyncio
from unittest.mock import AsyncMock, call

import pytest

from app.algorithms import report_card as report


@pytest.fixture
def data(monkeypatch):
    bootstrap = {
        "events": [{"id": 1, "finished": True, "data_checked": True}],
        "elements": [{"id": i, "web_name": f"P{i}"} for i in range(1, 16)],
    }
    history = {
        "current": [{"event": 1, "event_transfers_cost": 4, "points_on_bench": 7}],
        "chips": [],
    }
    public = {
        "picks": [
            {
                "element": i,
                "position": i,
                "is_captain": i == 1,
                "is_vice_captain": i == 2,
                "multiplier": 2 if i == 1 else int(i <= 11),
            }
            for i in range(1, 16)
        ],
        "active_chip": None,
    }
    live = {"elements": [{"id": i, "stats": {"minutes": 90, "total_points": i}} for i in range(1, 16)]}
    for fn, value in [
        ("get_bootstrap", bootstrap),
        ("get_team_history", history),
        ("get_team_picks", public),
        ("get_live_points", live),
    ]:
        monkeypatch.setattr(report, fn, AsyncMock(return_value=value))
    return bootstrap, history, public, live


async def test_only_checked_and_finished(data):
    bootstrap, history, _, _ = data
    bootstrap["events"] += [
        {"id": 2, "finished": True},
        {"id": 3, "finished": False, "data_checked": True},
        {"id": 4, "finished": True, "data_checked": False},
    ]
    history["chips"] = [{"event": 2, "name": "wildcard"}]
    result = await report.get_decision_report(123)
    report.get_team_picks.assert_awaited_once_with(123, 1)
    report.get_live_points.assert_awaited_once_with(1)
    (week,) = result["weeks"]
    assert week["captain"]["name"] == "P1"
    assert week["captain"]["return_points"] == 2
    assert week["best_alternative"]["player_id"] == 11
    assert week["hindsight_gap"] == 10
    assert result["summary"]["transfer_cost"] == {"total": 4, "weeks": 1}
    assert result["summary"]["bench_points"] == {"total": 7, "weeks": 1}
    assert result["chips"] == []
    assert "achievable" in " ".join(result["limitations"])


async def test_triple_negative_score_and_auto_sub(data):
    _, history, public, live = data
    public["picks"][0]["multiplier"] = 3
    public["active_chip"] = "3xc"
    history["chips"].append({"event": 1, "name": "3xc"})
    live["elements"][0]["stats"]["total_points"] = -2
    live["elements"][10]["stats"]["minutes"] = 0
    public["picks"][10]["position"], public["picks"][14]["position"] = 15, 11
    public["automatic_subs"] = [{"element_out": 11, "element_in": 15}]
    result = await report.get_decision_report(1)
    assert result["chips"] == [{"gameweek": 1, "name": "3xc"}]
    assert result["summary"]["captain_returns"]["total"] == -6
    assert result["summary"]["captain_extra_points"]["total"] == -4
    assert result["weeks"][0]["best_alternative"]["player_id"] == 10
    assert result["summary"]["hindsight_gap"]["total"] == 24


async def test_bench_boost_and_winning_captain(data):
    _, history, public, live = data
    history["current"][0].update(event_transfers_cost=0, points_on_bench=0)
    public["active_chip"] = "bboost"
    for p in public["picks"][11:]:
        p["multiplier"] = 1
    live["elements"][0]["stats"]["total_points"] = 12
    result = await report.get_decision_report(1)
    assert result["weeks"][0]["hindsight_gap"] == 0
    assert result["summary"]["bench_points"] == {"total": 0, "weeks": 1}
    assert result["chips"][0]["name"] == "bboost"


@pytest.mark.parametrize("vice", [True, False])
async def test_absent_captain(data, vice):
    _, _, public, live = data
    live["elements"][0]["stats"].update(minutes=0, total_points=0)
    public["picks"][0]["multiplier"] = 0
    if vice:
        public["picks"][1]["multiplier"] = 2
    result = await report.get_decision_report(1)
    week = result["weeks"][0]
    assert week["notes"]
    assert result["summary"]["hindsight_gap"] == {"total": None, "weeks": 0}
    if vice:
        assert week["captain"]["vice_captain"]
        assert week["captain"]["return_points"] == 4
    else:
        assert week["captain"] is None


async def test_missing_alternative_preserves_observed_return(data):
    data[3]["elements"][3]["stats"].pop("total_points")
    week = (await report.get_decision_report(1))["weeks"][0]
    assert week["captain"]["return_points"] == 2
    assert week["hindsight_gap"] is None and week["notes"]


async def test_partial_failures_keep_history(data):
    bootstrap, history, public, live = data
    bootstrap["events"].append({"id": 2, "finished": True, "data_checked": True})
    history["chips"].append({"event": 1, "name": "freehit"})
    report.get_team_picks.side_effect = [RuntimeError("private"), public]
    report.get_live_points.side_effect = [live, RuntimeError("unavailable")]
    result = await report.get_decision_report(1)
    assert result["summary"]["bench_points"] == {"total": 7, "weeks": 1}
    assert result["weeks"][0]["chips"] == ["freehit"]
    assert result["weeks"][1]["transfer_cost"] is None
    assert all(w["notes"] and w["captain"] is None for w in result["weeks"])


async def test_history_fallback(data):
    report.get_team_history.side_effect = RuntimeError()
    data[2]["entry_history"] = {"event": 1, "event_transfers_cost": 8, "points_on_bench": -1}
    result = await report.get_decision_report(1)
    assert result["notes"]
    assert result["weeks"][0]["transfer_cost"] == 8
    assert result["weeks"][0]["bench_points"] == -1


async def test_empty_season(data):
    data[0]["events"].clear()
    result = await report.get_decision_report(1)
    assert not result["weeks"] and result["notes"]
    report.get_team_history.assert_not_awaited()
    report.get_team_picks.assert_not_awaited()
    report.get_live_points.assert_not_awaited()


async def test_latest_weeks_and_request_limits(data):
    bootstrap, _, public, live = data
    bootstrap["events"] = [{"id": i, "finished": True, "data_checked": True} for i in range(38, 0, -1)]
    active = peak = 0

    async def fetch(*args):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0)
        active -= 1
        return public if len(args) == 2 else live

    report.get_team_picks.side_effect = report.get_live_points.side_effect = fetch
    result = await report.get_decision_report(1, 100)
    assert peak <= 4
    assert report.get_team_picks.await_args_list == [call(1, i) for i in range(29, 39)]
    assert report.get_live_points.await_count == 10
    assert len(result["weeks"]) == 10 and result["notes"]


@pytest.mark.parametrize("team,weeks", [(0, 5), (1, 0), (1, -1)])
async def test_invalid_input(data, team, weeks):
    with pytest.raises(ValueError):
        await report.get_decision_report(team, weeks)
    report.get_bootstrap.assert_not_awaited()


@pytest.mark.parametrize("issue", ["positions", "sub", "minutes", "zero"])
async def test_uncertain_starters_prevent_comparison(data, issue):
    _, _, public, live = data
    if issue == "positions":
        public["picks"][2]["position"] = 2
    elif issue == "sub":
        public["automatic_subs"] = [{"element_in": 12}]
    elif issue == "minutes":
        live["elements"][1]["stats"].pop("minutes")
    else:
        live["elements"][0]["stats"].update(minutes=0, total_points=0)
    week = (await report.get_decision_report(1))["weeks"][0]
    assert week["captain"] and week["notes"]
    assert week["hindsight_gap"] is None


async def test_mismatched_public_week(data):
    data[2]["entry_history"] = {"event": 2}
    week = (await report.get_decision_report(1))["weeks"][0]
    assert week["captain"] is None and week["notes"]
    assert week["transfer_cost"] == 4


async def test_report_sdk_empty_and_invalid(monkeypatch):
    from unittest.mock import AsyncMock

    from mcp.client import Client

    from mcp_server import mcp

    mock = AsyncMock(return_value={"events": []})
    monkeypatch.setattr("app.algorithms.report_card.get_bootstrap", mock)
    async with Client(mcp) as cli:
        for n in (0, 11):
            bad = await cli.call_tool("decision_report", {"team_id": 1, "gameweeks": n})
            assert bad.structured_content["isError"]
        mock.assert_not_called()
        response = await cli.call_tool("decision_report", {"team_id": 1})
        assert response.structured_content["summary"]["captain_returns"] == {"weeks": 0, "total": None}
