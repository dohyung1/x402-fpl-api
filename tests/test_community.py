from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from mcp.client import Client

from app.algorithms.deadline import chip_capacity
from app.algorithms.exposure import exposure_report
from mcp_server import mcp

NOW = datetime(2026, 12, 28, tzinfo=UTC)


def schedule():
    return {
        "events": [
            {"id": i, "deadline_time": (NOW + timedelta(days=i - 17)).isoformat(), "is_next": i == 18}
            for i in (18, 19, 20)
        ],
        "chips": [
            {"name": c, "start_event": start, "stop_event": end}
            for c in ("freehit", "bboost", "3xc", "wildcard")
            for start, end in [(2, 19), (20, 38)]
        ],
    }


def test_more_chips_than_weeks():
    r = chip_capacity(schedule(), {"chips": []}, NOW)
    assert r["max_playable"] == 2 and r["unavoidable_expirations"] == 2
    assert r["expirations_if_skipping_next"] == 3
    assert r["must_play_now_to_minimize_expiry"]
    assert "GW20" in r["free_hit_warning"]


def test_room_to_wait_and_unknown_history():
    r = chip_capacity(
        schedule(), {"chips": [{"event": i, "name": c} for i, c in enumerate(("freehit", "bboost", "3xc"), 2)]}, NOW
    )
    assert r["expiring_unused"] == ["wildcard"] and not r["must_play_now_to_minimize_expiry"]
    assert r["free_hit_warning"] is None
    assert "error" in chip_capacity(schedule(), {}, NOW)
    assert "error" in chip_capacity(schedule(), {"chips": []}, NOW + timedelta(days=1))


def test_league_multipliers_and_skipped_data():
    roles = [1, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 1, 2, 2, 3]
    bootstrap = {
        "elements": [{"id": i, "team": i, "element_type": role, "web_name": str(i)} for i, role in enumerate(roles, 1)],
        "teams": [{"id": i, "short_name": str(i)} for i in range(1, 16)],
    }

    def picks(captain):
        return {
            "picks": [
                {
                    "element": i,
                    "position": i,
                    "is_captain": i == captain,
                    "is_vice_captain": i == 3,
                    "multiplier": 2 if i == captain else int(i <= 11),
                }
                for i in range(1, 16)
            ]
        }

    args = (bootstrap, [{"event": 17, "team_h": 1, "team_a": 2}], 17, [1, 2, 3], [picks(1), picks(2), Exception()])
    r = exposure_report(*args, team_id=1)
    assert r["partial"] and r["validated"] == 2
    assert r["highest_exposure"][0]["effective_ownership_pct"] == 150
    assert r["your_upside"][0]["swing_per_point_vs_other_managers"] == 1
    assert r["your_threats"][0]["swing_per_point_vs_other_managers"] == -1
    assert not exposure_report(*args, team_id=3)["your_upside"]


@pytest.mark.parametrize("name,args", [("chip_deadlines", {"team_id": 0}), ("league_exposure", {"league_id": -1})])
async def test_tool_validation(name, args):
    async with Client(mcp) as client:
        result = await client.call_tool(name, args)
        assert result.structured_content["isError"]


async def test_chip_tool(monkeypatch):
    monkeypatch.setattr("app.algorithms.deadline.get_deadline_check", AsyncMock(return_value={"gameweek": 18}))
    async with Client(mcp) as client:
        assert (await client.call_tool("chip_deadlines", {"team_id": 1})).structured_content == {"gameweek": 18}


async def test_local_briefing_once_and_rollback(tmp_path, monkeypatch):
    from app.briefing import save_briefing

    monkeypatch.setattr("app.briefing.get_bootstrap", AsyncMock(return_value=schedule()))
    hub = AsyncMock(return_value={"squad_valid": False})
    assert await save_briefing(1, hub, tmp_path, NOW - timedelta(days=1)) is None
    with pytest.raises(RuntimeError):
        await save_briefing(1, hub, tmp_path, NOW)
    hub.return_value = {"squad_valid": True, "prepping_for": "GW18"}
    path = await save_briefing(1, hub, tmp_path, NOW)
    assert path.is_file() and "GW18" in path.read_text()
    assert await save_briefing(1, hub, tmp_path, NOW) is None
    assert hub.await_count == 2


async def test_hub_rejects_twelfth_starter_before_recommending(monkeypatch):
    import app.fpl_client as api
    from mcp_server import fpl_manager_hub

    roles = [1, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 1, 2, 2, 3]
    data = {
        "events": [{"id": 17, "is_current": True, "is_next": False}, {"id": 18, "is_next": True}],
        "teams": [{"id": 1}],
        "elements": [dict(id=i, team=1, element_type=role) for i, role in enumerate(roles, 1)],
    }
    picks = [
        dict(element=i, position=min(i, 11) if i == 12 else i, is_captain=i == 3, is_vice_captain=i == 4)
        for i in range(1, 16)
    ]
    for name, value in (
        ("get_bootstrap", data),
        ("get_manager_status", {}),
        ("get_team_picks", {"picks": picks}),
        ("get_team_history", {}),
        ("get_fixtures", []),
    ):
        monkeypatch.setattr(api, name, AsyncMock(return_value=value))
    result = await fpl_manager_hub(42)
    assert result["squad_valid"] is False
    assert result["isError"] and "captain_recommendation" not in result
