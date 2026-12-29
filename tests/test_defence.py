from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from app.algorithms import defence


@pytest.fixture
def bootstrap():
    return {
        "teams": [{"id": i, "short_name": name} for i, name in enumerate(["AAA", "BBB", "CCC", "DDD"], 1)],
        "events": [{"id": 7, "is_next": True, "deadline_time": "2026-09-07T12:00:00Z"}],
    }


def fixture(number, event, home, away, scores=(0, 0), finished=True):
    return {
        "id": number,
        "event": event,
        "team_h": home,
        "team_a": away,
        "team_h_score": scores[0],
        "team_a_score": scores[1],
        "finished": finished,
        "kickoff_time": f"2026-09-{number:02d}T12:00:00Z",
    }


def test_last_five_by_kickoff_and_venue(bootstrap):
    games = [
        fixture(1, 1, 1, 2, (0, 6)),
        fixture(2, 2, 2, 1, (1, 0)),
        fixture(3, 3, 1, 2),
        fixture(4, 4, 2, 1, (0, 3)),
        fixture(5, 5, 1, 2, (1, 2)),
        fixture(6, 5, 2, 1),
    ]
    row = defence.defensive_table(bootstrap, games[::-1], 7)["teams"][0]
    assert row["season"] == {
        "played": 6,
        "goals_conceded": 9,
        "clean_sheets": 3,
        "goals_conceded_per_game": 1.5,
        "clean_sheet_rate": 0.5,
    }
    assert row["home"]["played"] == row["away"]["played"] == 3
    assert row["home"]["goals_conceded"] == 8
    assert row["away"]["clean_sheets"] == 2
    recent = row["last_five"]
    assert recent["played"] == 5
    assert recent["goals_conceded"] == 3
    assert [m["fixture_id"] for m in recent["results"]] == [2, 3, 4, 5, 6]


def test_double_blank_and_opponent_form(bootstrap):
    games = [fixture(i, i, 2, 3, (i, 0)) for i in range(1, 7)]
    games += [fixture(8, 7, 3, 1, (None, None), False), fixture(7, 7, 1, 2, (9, 9))]
    original = deepcopy(games)
    result = defence.defensive_table(bootstrap, games, 7)
    assert games == original
    assert result["limitations"]
    first, second, third, blank = result["teams"]
    assert first["is_double"] and first["fixture_count"] == 2
    home, away = first["next_opponents"]
    assert (home["opponent"], home["venue"]) == ("BBB", "H")
    assert home["recent_attack"] == {"played": 5, "goals_scored": 20, "goals_per_game": 4}
    assert (away["opponent"], away["venue"]) == ("CCC", "A")
    assert away["recent_attack"]["goals_per_game"] == 0
    assert second["next_opponents"][0]["recent_attack"]["goals_per_game"] is None
    assert third["fixture_count"] == 1
    assert blank["is_blank"] and blank["next_opponents"] == []
    assert blank["season"]["played"] == 0
    assert blank["season"]["clean_sheet_rate"] is None
    assert blank["last_five"]["goals_conceded_per_game"] is None


def test_excludes_incomplete_unassigned_and_late_results(bootstrap):
    games = [
        fixture(1, None, 1, 2),
        fixture(2, 2, 1, 2, (0, 2), False),
        fixture(3, 3, 1, 2, (None, 1)),
        fixture(4, 4, 1, 2, (0, None)),
        fixture(7, 6, 1, 2),
        fixture(8, 5, 1, 2),
        fixture(9, 8, 1, 2),
    ]
    assert defence.defensive_table(bootstrap, games, 7) == defence.defensive_table(bootstrap, [], 7)


@pytest.mark.parametrize("gw", [0, 39])
def test_invalid_gameweek(bootstrap, gw):
    with pytest.raises(ValueError, match="gameweek"):
        defence.defensive_table(bootstrap, [], gw)


@pytest.mark.parametrize("gw", [None, 1])
async def test_client_and_default_gameweek(monkeypatch, bootstrap, gw):
    games = [fixture(1, 1, 1, 2)]
    monkeypatch.setattr(defence, "get_bootstrap", AsyncMock(return_value=bootstrap))
    monkeypatch.setattr(defence, "get_fixtures", AsyncMock(return_value=games))
    assert await defence.get_defensive_analysis(gw) == defence.defensive_table(bootstrap, games, gw or 7)
    defence.get_bootstrap.assert_awaited_once_with()
    defence.get_fixtures.assert_awaited_once_with()


def test_partial_kickoff_times_use_gameweek_order(bootstrap):
    games = [fixture(i, i, 1, 2) for i in range(6, 0, -1)]
    games[0]["kickoff_time"] = None
    row = defence.defensive_table(bootstrap, games, 7)["teams"][0]
    assert [m["gameweek"] for m in row["last_five"]["results"]] == [2, 3, 4, 5, 6]
