"""2026/27 deadline, chip sequencing and transfer balance regressions."""

from unittest.mock import AsyncMock

import pytest

from app import fpl_client
from app.algorithms import chips
from app.fpl_client import get_chip_deadlines, get_chips_remaining


def window(name, start, stop):
    return {"name": name, "start_event": start, "stop_event": stop}


def bootstrap(current, windows):
    return {
        "events": [
            {"id": gw, "is_current": gw == current, "is_next": gw == current + 1, "finished": gw < current}
            for gw in range(1, 39)
        ],
        "chips": windows,
        "teams": [],
        "elements": [],
    }


def test_api_windows_override_halves():
    data = {"chips": [window("3xc", 1, 17), window("3xc", 18, 22), window("bboost", 19, 21)]}
    used = [{"name": "3xc", "event": 17}]
    assert get_chip_deadlines(data, used, 18) == {"3xc": 22}
    assert get_chips_remaining(data, used, 21) == ["3xc", "bboost"]
    assert get_chips_remaining(data, used, 23) == []
    used.append({"name": "3xc", "event": 19})
    assert get_chips_remaining(data, used, 20) == ["bboost"]


def test_freehit_cooldown_without_metadata():
    used = [{"name": "freehit", "event": 19}]
    assert "freehit" not in get_chips_remaining({}, used, 20)
    assert "freehit" in get_chips_remaining({}, used, 21)


@pytest.mark.parametrize("chip", ["freehit", "wildcard"])
async def test_status_plans_for_refresh_and_preserves_bank(monkeypatch, chip):
    data = bootstrap(19, [window(name, 20, 38) for name in ["wildcard", "freehit", "3xc"]])
    history = {
        "current": [{"event": gw, "event_transfers": 0} for gw in range(16, 20)],
        "chips": [{"name": "3xc", "event": 13}, {"name": chip, "event": 19}],
    }
    monkeypatch.setattr(fpl_client, "get_team_history", AsyncMock(return_value=history))
    monkeypatch.setattr(fpl_client, "get_team_picks", AsyncMock(return_value={"entry_history": {"event_transfers": 9}}))
    status = await fpl_client.get_manager_status(1, data)
    assert status["free_transfers"] == 4
    assert status["chip_active_this_gw"] == chip
    expected = ["3xc", "wildcard"] if chip == "freehit" else ["3xc", "freehit", "wildcard"]
    assert status["chips_remaining"] == expected


def test_transfer_replay_cap_and_spending():
    rows = [{"event": gw, "event_transfers": 0} for gw in range(1, 9)]
    history = {"current": rows, "chips": [{"name": "wildcard", "event": 7}]}
    replay = fpl_client._next_free_transfers
    assert replay({}, history, {}, 1) == 1
    assert replay({}, history, {}, 2) == 2
    assert replay({}, history, {"event_transfers": 2}, 8) == 4
    assert replay({"game_settings": {"max_extra_free_transfers": 2}}, history, {}, 8) == 3


async def strategy(monkeypatch, data, used):
    for name, result in {
        "get_bootstrap": data,
        "get_fixtures": [],
        "get_team_history": {"chips": used},
        "get_team_picks": {},
        "fetch_community_dgw_intel": {},
    }.items():
        monkeypatch.setattr(chips, name, AsyncMock(return_value=result))
    return await chips.get_chip_strategy(1)


async def test_freehit_assignment_skips_gw20_even_when_best(monkeypatch):
    data = bootstrap(19, [window("freehit", 2, 19), window("freehit", 20, 38)])
    monkeypatch.setattr(chips, "_score_fh_for_gw", lambda gw, stats: 100 - gw)
    result = await strategy(monkeypatch, data, [{"name": "freehit", "event": 19}])
    assert result["chips_remaining"] == []
    assert result["recommendations"][0]["recommended_gameweek"] == 21


async def test_partial_plan_before_reset(monkeypatch):
    data = bootstrap(
        18,
        [
            window(name, start, stop)
            for name in ("bboost", "wildcard", "freehit")
            for start, stop in [(2, 19), (20, 38)]
        ],
    )
    result = await strategy(monkeypatch, data, [])
    assert result["scan_window"] == "GW19-GW19"
    assert [r["recommended_gameweek"] for r in result["recommendations"]] == [19]


async def test_individual_deadlines_and_no_collisions(monkeypatch):
    data = bootstrap(17, [window("freehit", 2, 18), window("bboost", 1, 20)])
    monkeypatch.setattr(chips, "_score_fh_for_gw", lambda gw, stats: gw)
    result = await strategy(monkeypatch, data, [])
    plan = {r["chip_code"]: r["recommended_gameweek"] for r in result["recommendations"]}
    assert plan["freehit"] == 18
    assert plan["bboost"] in (19, 20)


async def test_no_recommendations_after_final_deadline(monkeypatch):
    result = await strategy(monkeypatch, bootstrap(38, [window("3xc", 20, 38)]), [])
    assert result["recommendations"] == []
