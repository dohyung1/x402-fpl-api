"""Regression tests for missing or unreliable opponent ratings."""

from unittest.mock import AsyncMock

import pytest

from app.algorithms import fixtures
from app.algorithms.captain import _blend_fdr, _build_fixture_map, _build_reasoning
from app.algorithms.transfers import _sell_reason

FIXTURE = {"event": 1, "team_h": 1, "team_a": 2, "team_h_difficulty": 5, "team_a_difficulty": 2}


@pytest.mark.parametrize(
    "strength",
    [None, 0, -1, False, True, "", "invalid", [], {}, float("nan"), float("inf"), float("-inf"), 999, 1401],
)
def test_unusable_strength_preserves_official_fdr(strength):
    for fdr in range(1, 6):
        assert _blend_fdr(fdr, strength) == fdr


@pytest.mark.parametrize("strength, expected", [(1000, 1.8), (1200, 3), (1255.0, 3.33), (1400, 4.2)])
def test_valid_strength_keeps_original_blend(strength, expected):
    assert _blend_fdr(3, strength) == expected


def test_captain_uses_opponent_defence_independently():
    teams = {1: {"strength_defence_home": 1300}, 2: {}}
    games = _build_fixture_map([FIXTURE], 1, teams)
    assert games[1][0]["fdr"] == 5
    assert games[2][0]["fdr"] == 3.2

    teams = {1: {"strength_defence_home": 0}, 2: {"strength_defence_away": 1100}}
    games = _build_fixture_map([FIXTURE], 1, teams)
    assert games[1][0]["fdr"] == 3.2
    assert games[2][0]["fdr"] == 2


@pytest.mark.parametrize(
    "home, away, expected",
    [
        ({}, {"strength_attack_away": 0}, (5, 2)),
        ({"strength_attack_home": 1200}, {"strength_attack_away": 1300}, (4.4, 2.6)),
    ],
)
async def test_outlook_uses_opponent_attack_before_home_weight(monkeypatch, home, away, expected):
    bootstrap = {
        "events": [{"id": 1, "is_current": False, "is_next": True}],
        "teams": [
            {"id": 1, "name": "Home", "short_name": "H", **home},
            {"id": 2, "name": "Away", "short_name": "A", **away},
        ],
        "elements": [],
    }
    monkeypatch.setattr(fixtures, "get_bootstrap", AsyncMock(return_value=bootstrap))
    monkeypatch.setattr(fixtures, "get_fixtures", AsyncMock(return_value=[FIXTURE]))
    outlook = await fixtures.get_fixture_outlook(1)
    games = {team["team_id"]: team["fixtures"][0] for team in outlook["teams_by_difficulty"]}
    assert (games[1]["fdr"], games[2]["fdr"]) == expected
    assert games[1]["weighted_fdr"] == pytest.approx(expected[0] * 0.85)
    assert games[2]["weighted_fdr"] == expected[1]


def test_reasons_preserve_fractional_fdr():
    fixture = {"fdr": 4.68, "is_home": False}
    assert "fdr 4.68" in _build_reasoning({}, [fixture], 1).lower()
    assert "fdr 4.68" in _sell_reason({"form": 3, "status": "a", "fixture": fixture}).lower()
    assert "fdr 1.82" in _build_reasoning({}, [{"fdr": 1.82, "is_home": True}], 1).lower()
