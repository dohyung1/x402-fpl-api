import pytest

from app.algorithms.validation import validate_squad


@pytest.fixture
def squad():
    roles = [1, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 1, 2, 2, 3]
    picks = [{"element": i, "position": i, "is_captain": i == 5, "is_vice_captain": i == 9} for i in range(1, 16)]
    players = {i: {"element_type": role, "team": i} for i, role in enumerate(roles, 1)}
    return picks, players, {i: {"id": i} for i in players}


def test_valid_unordered_squad(squad):
    picks, players, teams = squad
    assert validate_squad(picks[::-1], players, teams) == []


@pytest.mark.parametrize(
    "index, change, message",
    [
        (1, {"element": 3}, "unique"),
        (1, {"element": 99}, "Unknown player"),
        (1, {"position": 3}, "positions"),
        (1, {"position": None}, "11 starters"),
        (14, {"position": 16}, "4 bench"),
        (4, {"is_captain": False}, "captain"),
        (8, {"is_vice_captain": False}, "vice-captain"),
        (1, {"is_captain": True}, "captain"),
        (4, {"is_vice_captain": True}, "different"),
    ],
)
def test_invalid_pick(squad, index, change, message):
    squad[0][index].update(change)
    assert any(message in error for error in validate_squad(*squad))


@pytest.mark.parametrize(
    "starter,bench,reason", [(2, 15, "formation"), (1, 13, "formation"), (5, 15, "captain"), (9, 13, "vice-captain")]
)
def test_invalid_lineup(squad, starter, bench, reason):
    picks = squad[0]
    picks[starter - 1]["position"], picks[bench - 1]["position"] = bench, starter
    assert any(reason in error for error in validate_squad(*squad))


@pytest.mark.parametrize(
    "field,value,reason", [("team", 99, "team ID"), ("element_type", 5, "position"), ("element_type", 3, "5 MID")]
)
def test_invalid_bootstrap(squad, field, value, reason):
    squad[1][13][field] = value
    assert any(reason in error for error in validate_squad(*squad))


def test_incomplete_squad(squad):
    squad[0].pop()
    assert any("4 bench" in error for error in validate_squad(*squad))
