"""Distinguish published picks from future fixtures in rival reports."""

from unittest.mock import AsyncMock

import pytest

from app.algorithms import rivals


@pytest.fixture
def feeds(monkeypatch):
    def player(pid, team, form="6", **extra):
        return {"id": pid, "web_name": f"Player{pid}", "team": team, "status": "a", "form": form, **extra}

    def game(gw, home, away):
        return {"event": gw, "team_h": home, "team_a": away, "team_h_difficulty": 3, "team_a_difficulty": 3}

    events = [
        {"id": 18, "is_current": True, "is_next": False, "finished": False},
        {"id": 19, "is_current": False, "is_next": True, "finished": False},
    ]
    bootstrap = {
        "events": events,
        "teams": [{"id": i, "short_name": f"T{i}"} for i in range(1, 7)],
        "elements": [
            player(1, 1, "10"),
            player(2, 2, "9", removed=True),
            player(3, 3, "8"),
            player(4, 4),
            player(5, 2, "12", can_select=False),
            player(6, 2, "12", chance_of_playing_next_round=0),
            player(7, 3, "9", status="s"),
            player(8, 1, "10"),
            player(9, 2),
            *[player(i, 1 + (i - 10) // 2, "4") for i in range(10, 22)],
        ],
    }
    fixtures = [game(18, 1, 3), game(19, 3, 2), game(19, 2, 4)]
    standings = [
        {
            "entry": i,
            "player_name": f"Manager{i}",
            "rank": i,
            "total": 100 - i,
            "event_total": 20,
            "entry_name": f"Team{i}",
        }
        for i in (1, 2)
    ]

    async def picks(entry, gw):
        assert gw == 18
        ids = [1, 2, 3] if entry == 2 else [4, 7, 9]
        return {
            "picks": [
                {"element": pid, "position": pos, "is_captain": pos == 1}
                for pos, pid in enumerate([*ids, *range(10, 22)], 1)
            ]
        }

    monkeypatch.setattr(rivals, "get_bootstrap", AsyncMock(return_value=bootstrap))
    monkeypatch.setattr(rivals, "get_fixtures", AsyncMock(return_value=fixtures))
    monkeypatch.setattr(rivals, "get_league_standings", AsyncMock(return_value={"standings": {"results": standings}}))
    monkeypatch.setattr(rivals, "get_team_picks", picks)
    monkeypatch.setattr(rivals, "get_manager_transfers", AsyncMock(return_value=[]))
    return events, fixtures


@pytest.mark.parametrize("finished", [False, True])
async def test_published_captains_are_not_upcoming_selections(feeds, finished):
    events, _ = feeds
    events[0]["finished"] = finished
    result = await rivals.get_rival_analysis(42, 2)
    assert result["gameweek"] == 19
    assert result["standings_as_of_gw"] == result["picks_gameweek"] == 18
    rival = result["rivals"][0]
    assert rival["captain"]["gameweek"] == 18
    diffs = {p["player_id"]: p["next_fixture"] for p in rival["your_differentials"]}
    assert diffs == {1: "Blank", 2: "T3(A), T4(H)", 3: "T2(H)"}
    tips = " ".join(result["strategy"])
    assert "double the margin" not in tips
    assert "Player1 " not in tips and "Player2 " not in tips
    assert "Player3 " in tips


async def test_rival_transfer_targets_must_be_selectable_and_scheduled(feeds):
    result = await rivals.get_rival_analysis(42, 2)
    ins = result["rivals"][0]["transfer_prediction"]["likely_transfers_in"]
    assert [p["player_id"] for p in ins] == [3]


@pytest.mark.parametrize("no_next_event", [False, True])
async def test_missing_future_schedule_does_not_invent_blanks(feeds, no_next_event):
    events, fixtures = feeds
    fixtures[:] = fixtures[:1]
    if no_next_event:
        events.pop()
    result = await rivals.get_rival_analysis(42, 2)
    rival = result["rivals"][0]
    assert result["planning_gameweek"] is None
    assert "transfer_prediction" not in rival
    assert not rival["weaknesses"]
    assert all(p["next_fixture"] == "Unknown" for p in rival["your_differentials"])
    assert "unavailable" in " ".join(result["strategy"]).lower()


async def test_leader_sees_only_available_threats_in_strategy(feeds):
    result = await rivals.get_rival_analysis(42, 1)
    assert "1 point ahead" in result["strategy"][0]
    assert "1 playable differential" in result["strategy"][0]
