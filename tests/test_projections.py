from copy import deepcopy

import pytest

from app.algorithms.projections import build_context, project

HOME = {"id": 101, "event": 11, "team_h": 1, "team_a": 2, "team_h_difficulty": 3}
AWAY = {"id": 102, "event": 11, "team_h": 3, "team_a": 1, "team_a_difficulty": 4}
PLAYER = dict(
    team=1,
    element_type=3,
    minutes=900,
    starts=10,
    expected_goals="4.0",
    expected_assists="2.0",
    expected_goals_conceded="10.0",
    bonus=6,
    defensive_contribution_per_90=11,
    saves=40,
)


def forecast(**kwargs):
    return project(PLAYER | kwargs, build_context({}, [HOME], 11))


def test_double_and_blank():
    double = project(PLAYER, build_context({}, [AWAY, HOME], 11))
    away = project(PLAYER, build_context({}, [AWAY], 11))
    assert double["points"] == pytest.approx(forecast()["points"] + away["points"])
    assert double["expected_minutes"] == 180
    assert [f["fixture"] for f in double["fixtures"]] == [101, 102]
    assert forecast()["points"] > away["points"]
    blank = project(PLAYER, build_context({}, [HOME], 12))
    assert blank["points"] == blank["expected_minutes"] == 0
    assert not any(blank["components"].values())


@pytest.mark.parametrize("pos", [1, 2, 3, 4])
def test_scoring_and_availability(pos):
    full = forecast(element_type=pos)
    assert isinstance(full["points"], float)
    assert sum(full["components"].values()) == full["points"]
    half = forecast(element_type=pos, chance_of_playing_next_round="50")
    assert half["points"] == pytest.approx(full["points"] / 2)
    assert half["expected_minutes"] == 45
    assert 0 <= full["uncertainty"] < half["uncertainty"] <= 1
    assert forecast(element_type=pos, chance_of_playing_next_round=0)["points"] == 0
    assert forecast(element_type=pos, status="s")["points"] == 0


def test_position_rules():
    gk, defender, mid, fwd = [forecast(element_type=p)["components"] for p in range(1, 5)]
    assert gk["clean_sheet"] == defender["clean_sheet"] == 4 * mid["clean_sheet"] > fwd["clean_sheet"] == 0
    assert gk["goals_conceded"] == defender["goals_conceded"] < mid["goals_conceded"] == fwd["goals_conceded"] == 0
    assert gk["saves"] > defender["saves"] == mid["saves"] == fwd["saves"] == 0
    assert (
        2
        > defender["defensive_contribution"]
        > mid["defensive_contribution"]
        > fwd["defensive_contribution"]
        > gk["defensive_contribution"]
        == 0
    )
    for pos, value in enumerate([10, 6, 5, 4], 1):
        c = forecast(element_type=pos, minutes=900, expected_goals_per_90=1)["components"]
        baseline = forecast(element_type=pos, expected_goals_per_90=0)["components"]
        assert c["goals"] - baseline["goals"] == pytest.approx(1.08 * value * 10 / 16)


def test_rates_and_penalty_prior():
    c = forecast()["components"]
    assert forecast(expected_goals_per_90="0.4", expected_assists_per_90="0.2")["components"] == c
    assert forecast(expected_assists="5")["components"]["assists"] > c["assists"]
    assert forecast(expected_goals_conceded="20")["components"]["clean_sheet"] < c["clean_sheet"]
    assert forecast(bonus=0)["components"]["bonus"] < c["bonus"]
    pen = forecast(penalties_order=1)["components"]
    assert pen["goals"] == c["goals"]
    assert 0 < pen["penalties"] < forecast(minutes=90, starts=1, penalties_order=1)["components"]["penalties"] * 10
    assert forecast(penalties_order=2)["components"] == c


def test_history_and_sparse_minutes():
    ctx = build_context({}, [HOME], 11)
    rows = [{"round": i, "minutes": 0} for i in range(5, 11)]
    reduced = project(PLAYER, ctx, {"history": rows})
    assert reduced["expected_minutes"] == 30
    assert project(PLAYER, ctx, [{"round": 11, "minutes": 90}, *reversed(rows)]) == reduced
    assert forecast(minutes=0, starts=0)["points"] == 0
    assert forecast(minutes=90, starts=1)["expected_minutes"] == 9
    assert forecast(minutes=100, starts=0)["components"]["clean_sheet"] == 0
    assert project(PLAYER | {"minutes": 0, "starts": 0}, ctx, [{"minutes": 90}])["expected_minutes"] == 22.5


def test_only_previous_completed_same_venue_evidence():
    def score(h, a, gf, ga, **extra):
        return dict(event=10, finished=True, team_h=h, team_a=a, team_h_score=gf, team_a_score=ga) | extra

    def factors(*rows):
        return build_context({}, [*rows, HOME], 11)["fixtures"][1][0]

    base = factors()
    assert factors(score(1, 3, 5, 0))["attack"] > base["attack"]
    assert factors(score(3, 2, 5, 0))["attack"] > base["attack"]
    assert factors(score(1, 3, 0, 5))["risk"] > base["risk"]
    assert factors(score(3, 2, 0, 5))["risk"] > base["risk"]
    assert (
        factors(score(3, 1, 0, 5), score(2, 3, 5, 0), score(1, 3, 5, 0, finished=False), score(3, 2, 5, 0, event=12))
        == base
    )
    recent = [score(1, 3, 1, 1, event=i) for i in range(4, 10)]
    assert factors(*recent, score(1, 3, 5, 5, event=3)) == factors(*recent)


def test_purity_and_team_strength():
    inputs = ({"teams": [{"id": 2, "strength_defence_away": 1300}]}, [HOME], PLAYER, [{"round": 10, "minutes": 90}])
    original = deepcopy(inputs)
    bootstrap, fixtures, player, rows = inputs
    ctx = build_context(bootstrap, fixtures, 11)
    result = project(player, ctx, rows)
    assert result == project(player, ctx, rows)
    assert result["points"] < forecast()["points"]
    assert inputs == original


@pytest.mark.parametrize("rating", [None, "1300", {}, 999, 1401, float("nan"), float("inf"), -float("inf")])
def test_bad_strength_is_neutral(rating):
    teams = [{"id": 2, "strength_defence_away": rating, "strength_attack_away": rating}]
    assert build_context({"teams": teams}, [HOME], 11) == build_context({}, [HOME], 11)


def test_kickoff_takes_precedence_over_round():
    rows = [
        dict(
            team_h=1,
            team_a=3,
            event=i,
            finished=True,
            team_h_score=1,
            team_a_score=1,
            kickoff_time=f"2026-02-{i:02}T15:00:00Z",
        )
        for i in range(1, 8)
    ]

    def attack():
        return build_context({}, [HOME, *reversed(rows)], 11)["fixtures"][1][0]["attack"]

    base = attack()
    rows[0].update(team_h_score=5, kickoff_time="2026-03-01T15:00:00Z")
    assert attack() > base


def test_recent_rates_are_pooled_and_shrunk():
    ctx = build_context({}, [HOME], 11)
    rows = [
        dict(round=9, minutes=30, expected_goals="0.5", expected_assists="0.25", expected_goals_conceded="0"),
        dict(round=10, minutes=90, expected_goals="0.5", expected_assists="0.25", expected_goals_conceded="0"),
    ]
    base = project(PLAYER, ctx, [dict(round=r["round"], minutes=r["minutes"]) for r in rows])
    result = project(PLAYER, ctx, {"history": rows})
    scale = result["expected_minutes"] / 90 * 1.08
    for key, value, total in [("goals", 5, 1), ("assists", 3, 0.5)]:
        expected = (900 * base["components"][key] + 90 * total * value * scale) / 1020
        assert result["components"][key] == pytest.approx(expected)
    assert result["components"]["clean_sheet"] > base["components"]["clean_sheet"]


def test_recent_window_skips_missing_invalid_and_future_stats():
    ctx = build_context({}, [HOME], 11)
    valid = [dict(round=i, minutes=90, expected_goals="0.9") for i in range(3, 8)]
    baseline = project(PLAYER, ctx, valid)
    assert baseline["points"] > forecast()["points"]
    extra = [dict(round=i, minutes=90, expected_goals=0) for i in [1, 2, 11, 12, None]]
    extra += [
        dict(round=8, minutes=90, expected_goals="NaN"),
        dict(round=9, minutes=90, expected_goals=-1),
        dict(minutes=90, expected_goals=0),
        dict(round=10, minutes=90),
    ]
    assert project(PLAYER, ctx, list(reversed(valid + extra))) == baseline
