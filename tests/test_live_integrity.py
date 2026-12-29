"""Offline scoring and fixture reconciliation regressions."""

from unittest.mock import AsyncMock

import pytest

from app.algorithms import live


def fixture(fid, opponent, *, finished=False, stats=()):
    return {
        "id": fid,
        "event": 7,
        "team_h": 5,
        "team_a": opponent,
        "started": True,
        "finished": finished,
        "stats": stats,
    }


def stat(identifier, *rows):
    return {"identifier": identifier, "h": [{"element": pid, "value": value} for pid, value in rows], "a": []}


@pytest.fixture
def feeds(monkeypatch):
    roles = [1, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 1, 2, 2, 3]
    players = [{"id": i, "team": i, "element_type": role, "web_name": f"P{i}"} for i, role in enumerate(roles, 1)]
    picks = [
        {
            "element": i,
            "position": i,
            "is_captain": i == 5,
            "is_vice_captain": i == 9,
            "multiplier": 2 if i == 5 else int(i <= 11),
        }
        for i in range(1, 16)
    ]
    data = {
        "get_bootstrap": {
            "elements": players,
            "teams": [{"id": i, "short_name": f"T{i}"} for i in range(1, 16)],
            "events": [{"id": 7, "is_current": True, "is_next": False, "top_element": 5}],
        },
        "get_team_picks": {"picks": picks},
        "fpl_live": {"elements": [{"id": 5, "stats": {"minutes": 90, "total_points": 9, "bonus": 0, "bps": 40}}]},
        "get_team_history": {},
        "get_event_status": {"status": [{"bonus_added": False}]},
        "get_fixtures": [fixture(101, 6)],
    }
    for name, value in data.items():
        monkeypatch.setattr(live, name, AsyncMock(return_value=value))
    return data


@pytest.mark.parametrize("final,award,pending", [(False, 0, 3), (True, 3, 0), (True, 0, 0)])
async def test_live_total_and_pending_bonus(feeds, final, award, pending):
    feeds["get_event_status"]["status"][0]["bonus_added"] = final
    feeds["get_fixtures"][0]["finished"] = final
    feeds["fpl_live"]["elements"][0]["stats"]["bonus"] = award
    result = await live.get_live_points(42)
    captain = result["starters"][4]
    assert captain["live_points"] == result["top_scorer"]["points"] == 9
    assert captain["contributed_points"] == result["live_total"] == 18
    assert captain["confirmed_bonus"] == award
    assert result["bonus_status"] == ("confirmed" if final else "provisional")
    assert captain["bonus_status"] == ("confirmed" if final else "projected")
    assert captain["projected_bonus"] == captain["bonus_projection"]["projected_bonus"] == pending
    assert captain["bonus_projection"]["fixtures"][0]["projected_bonus"] == pending
    assert result["match_bps"][0]["top_bps"][0]["projected_bonus"] == pending


@pytest.mark.parametrize("first_bps", [True, False])
async def test_dgw_first_award_does_not_cancel_second_projection(feeds, first_bps):
    player = feeds["fpl_live"]["elements"][0]
    player["stats"].update(bonus=3, minutes=150, bps=99)
    player["explain"] = [{"fixture": 101, "stats": [{"identifier": "bonus", "value": 3}]}]
    feeds["fpl_live"]["elements"].append({"id": 7, "stats": {"minutes": 60, "bps": 25}})
    feeds["get_fixtures"][:] = [
        fixture(101, 6, finished=True, stats=[stat("bps", (5, 35))] if first_bps else []),
        fixture(102, 7, stats=[stat("bps", (5, 15))]),
    ]
    feeds["get_event_status"]["status"][0]["bonus_added"] = True  # Only the first day has reported.
    result = await live.get_live_points(42)
    captain = result["starters"][4]
    projection = captain["bonus_projection"]
    assert captain["confirmed_bonus"] == 3
    assert captain["projected_bonus"] == 2
    assert projection["bps"] == (50 if first_bps else 15)
    assert [(m["fixture_id"], m["projected_bonus"]) for m in projection["fixtures"]] == (
        [(101, 0), (102, 2)] if first_bps else [(102, 2)]
    )
    assert result["live_total"] == 18
    assert result["bonus_status"] == "provisional"


async def test_fixture_rows_cannot_create_phantom_competitors(feeds):
    feeds["get_fixtures"][0]["stats"] = [stat("bps", (999, 80), (6, 60), (8, 50), (5, 40))]
    feeds["fpl_live"]["elements"].append({"id": 8, "stats": {"minutes": 90, "bps": 50}})
    result = await live.get_live_points(42)
    assert [r["element_id"] for r in result["match_bps"][0]["top_bps"]] == [5]
    assert result["starters"][4]["projected_bonus"] == 3


@pytest.mark.parametrize(
    "invalid,reason", [("unknown", "Unknown player"), ("duplicate", "unique"), ("formation", "formation")]
)
async def test_invalid_lineups_never_return_scores(feeds, invalid, reason):
    picks = feeds["get_team_picks"]["picks"]
    if invalid == "formation":
        picks[1]["position"], picks[14]["position"] = 15, 2
    else:
        picks[1]["element"] = 999 if invalid == "unknown" else 3
    result = await live.get_live_points(42)
    assert result["squad_valid"] is False
    assert any(reason in error for error in result["validation_errors"])
    assert "live_total" not in result and "starters" not in result


async def test_aggregate_award_does_not_clear_both_finished_matches(feeds):
    feeds["fpl_live"]["elements"][0]["stats"].update(bonus=3, minutes=180)
    feeds["get_fixtures"][:] = [
        fixture(101, 6, finished=True, stats=[stat("bps", (5, 40))]),
        fixture(102, 7, finished=True, stats=[stat("bps", (5, 30))]),
    ]
    result = await live.get_live_points(42)
    captain = result["starters"][4]
    assert captain["projected_bonus"] == 3
    assert [m["projected_bonus"] for m in captain["bonus_projection"]["fixtures"]] == [0, 3]


async def test_no_minutes_in_second_match_excludes_fixture_bps(feeds):
    feeds["fpl_live"]["elements"][0]["explain"] = [{"fixture": 102, "stats": [{"identifier": "minutes", "value": 0}]}]
    feeds["get_fixtures"].append(fixture(102, 7, stats=[stat("bps", (5, 30))]))
    result = await live.get_live_points(42)
    assert result["match_bps"][1]["top_bps"] == []
    assert result["starters"][4]["projected_bonus"] == 0


async def test_previous_event_cannot_confirm_bonus(feeds):
    feeds["get_fixtures"][0]["finished"] = True
    feeds["get_event_status"]["status"] = [{"bonus_added": True, "event": 6}]
    result = await live.get_live_points(1)
    assert result["bonus_status"] == "provisional"


async def test_scout_uses_fixtures_and_rejects_duplicate_squad(feeds, monkeypatch):
    from app.algorithms import scout

    for func in ("get_bootstrap", "get_team_picks", "get_fixtures"):
        monkeypatch.setattr(scout, func, AsyncMock(return_value=feeds[func]))
    bootstrap = feeds["get_bootstrap"]
    bootstrap["events"].append({"id": 8, "is_next": True})
    feeds["get_fixtures"][0]["event"] = 8
    for p in bootstrap["elements"]:
        p.update(now_cost=50, ep_next=9, status="a")
    bootstrap["elements"][4]["scout_risks"] = [{"notes": "No injury concern"}]
    bootstrap["elements"].append(dict(bootstrap["elements"][0], id=16, penalties_order=1))
    result = await scout.get_squad_scout(1)
    insights = result["insights"]
    assert result["squad_size"] == 15
    assert {r["id"] for r in insights["ep_rankings"]} == {5, 6}
    assert len(insights["blank_gw_warnings"]) == 9
    assert not insights["set_piece_targets_outside_squad"]
    feeds["get_team_picks"]["picks"][2]["element"] = 2
    assert (await scout.get_squad_scout(1))["squad_valid"] is False
