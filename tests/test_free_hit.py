from collections import Counter

import pytest

from app.algorithms.free_hit import optimize_free_hit


@pytest.fixture
def league():
    # Two complete squads. All clubs with players are home to equal opposition.
    players = []
    for i, role in enumerate(([1] * 2 + [2] * 5 + [3] * 5 + [4] * 3) * 2, 1):
        players.append(
            {
                "id": i,
                "team": (i - 1) % 10 + 1,
                "element_type": role,
                "status": "a",
                "now_cost": 50,
                "minutes": 900,
                "form": "4",
                "points_per_game": "4",
            }
        )
    fixtures = [
        {"event": 10, "team_h": i, "team_a": i + 10, "team_h_difficulty": 3, "team_a_difficulty": 3}
        for i in range(1, 11)
    ]
    return {"elements": players, "teams": [{"id": i} for i in range(1, 21)]}, fixtures, list(range(1, 16))


def test_best_legal_baseline_and_personal_gain(league):
    b, fixtures, ids = league
    for p in b["elements"]:
        if p["element_type"] == 2:
            p.update(form="2", points_per_game="2")
    b["elements"][14].update(form="8", points_per_game="8")
    b["elements"][29].update(form="10", points_per_game="10", now_cost=60)
    result = optimize_free_hit(b, fixtures, ids, 10, 760)
    assert result["baseline_points"] == pytest.approx(3 * 2.3 + 7 * 4.6 + 2 * 9.2)
    assert result["gain"] == pytest.approx(11.5 - 4.6 + 11.5 - 9.2)
    assert result["captain_id"] == 30
    assert result["cost_tenths"] == 760
    assert optimize_free_hit(b, fixtures, result["starting_xi"] + result["bench"], 10, 760)["gain"] == 0
    assert optimize_free_hit(b, fixtures, ids, 10, 759)["gain"] == 0


def test_eligibility_and_determinism(league):
    b, fixtures, ids = league
    players = {p["id"]: p for p in b["elements"]}
    fixtures.pop()
    for i, changes in enumerate(
        [
            {"status": "i"},
            {"minutes": 0},
            {"team": 0},
            {"team": 99},
            {"can_select": False},
            {"chance_of_playing_next_round": 0},
        ],
        4,
    ):
        players[i].update(form="50", now_cost=1, **changes)
    fixtures.extend({"event": 10, "team_h": team, "team_a": 20} for team in (0, 99))
    for i in (11, 12, 13, 14, 15):
        players[i].update(team=1, form="9")
    result = optimize_free_hit(b, fixtures, ids, 10, 750)
    xi, bench = result["starting_xi"], result["bench"]
    all_ids = xi + bench
    assert len(xi) == 11 and len(bench) == 4 and len(set(all_ids)) == 15
    assert not set(all_ids).intersection({4, 5, 6, 7, 8, 9, 10, 20, 30})
    assert Counter(players[i]["element_type"] for i in all_ids) == {1: 2, 2: 5, 3: 5, 4: 3}
    roles = Counter(players[i]["element_type"] for i in xi)
    assert roles[1] == 1 and roles[2] >= 3 and roles[3] >= 2 and roles[4] >= 1
    assert max(Counter(players[i]["team"] for i in all_ids).values()) <= 3
    b["elements"].reverse()
    assert result == optimize_free_hit(b, fixtures[::-1], ids[::-1], 10, 750)


def test_double_and_single_chance_adjustment(league):
    b, fixtures, ids = league
    fixtures.append(dict(fixtures[0], team_a=20))
    for p in b["elements"]:
        if p["team"] == 1:
            p["chance_of_playing_next_round"] = 75
    result = optimize_free_hit(b, fixtures, ids, 10, 750)
    assert result["baseline_points"] == pytest.approx(9 * 4.6 + 3 * 6.9)
    assert result["free_hit_points"] == pytest.approx(8 * 4.6 + 4 * 6.9)


def test_match_strength_minutes_and_future_inputs(league):
    b, fixtures, ids = league
    for team in b["teams"]:
        team.update(strength_defence_away=0, strength_overall_away=4)
    for event in range(1, 10):
        fixtures.append(dict(event=event, finished=True, team_h=11, team_a=12, team_h_score=0, team_a_score=3))
        fixtures.append(dict(event=event, finished=True, team_h=1, team_a=2, team_h_score=1, team_a_score=1))
    b["elements"][10].update(minutes=15, form="30")
    result = optimize_free_hit(b, fixtures, ids, 10, 750)
    assert result["captain_id"] in {1, 21}
    assert 11 not in result["starting_xi"]
    assert result["free_hit_points"] > 12 * 4.6
    b["elements"][1]["ep_next"] = "1000"
    assert result == optimize_free_hit(b, fixtures, ids, 10, 750)


def test_errors_without_fabricated_projections(league):
    b, fixtures, ids = league
    for squad, budget in [(ids, 749), (ids, None), (ids[:-1], 750), (ids[:-1] + [1], 750), (ids[:-1] + [99], 750)]:
        assert "error" in optimize_free_hit(b, fixtures, squad, 10, budget)
    assert "error" in optimize_free_hit(b, fixtures, ids, 11, 750)
    for player in b["elements"]:
        player.update(form="0", points_per_game="0", ep_next="9")
    assert "error" in optimize_free_hit(b, fixtures, ids, 10, 750)


def test_impossible_club_limit(league):
    b, fixtures, ids = league
    for player in b["elements"]:
        if player["element_type"] == 2:
            player["team"] = 1
    assert "error" in optimize_free_hit(b, fixtures, ids, 10, 750)
