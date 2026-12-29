"""Offline schema regressions. All tool calls and reference feeds are synthetic."""

from unittest.mock import AsyncMock

import pytest

from scripts import accuracy_audit as audit

TOOLS = {
    "captain": "get_captain_picks",
    "differentials": "get_differentials",
    "compare": "compare_players",
    "fixtures": "get_fixture_outlook",
    "prices": "get_price_predictions",
    "scout": "get_squad_scout",
    "transfers": "get_transfer_suggestions",
    "chips": "get_chip_strategy",
}


def player(pid, **changes):
    return {"id": pid, "name": f"P{pid}", "team": f"T{pid}", "position": "MID" if pid != 4 else "DEF", **changes}


def squad():
    rows = []
    for slot in range(1, 16):
        row = player(slot, slot=slot, starter=slot <= 11)
        del row["id"]
        rows.append(row)
    return rows


@pytest.fixture
def run(monkeypatch):
    teams = {i: {"id": i, "short_name": f"T{i}", "name": f"Club {i}"} for i in range(1, 21)}
    players = {
        i: {
            "id": i,
            "web_name": f"P{i}",
            "team": i,
            "element_type": 3 if i != 4 else 2,
            "status": "a",
            "now_cost": 50,
            "transfers_in_event": 1,
        }
        for i in teams
    }
    bootstrap = {
        "elements": list(players.values()),
        "teams": list(teams.values()),
        "events": [{"id": 2, "is_next": True}],
    }
    fixtures = [{"event": 2, "team_h": 1, "team_a": 2}, {"event": 3, "team_h": 3, "team_a": 4}]
    monkeypatch.setattr(audit, "get_bootstrap", AsyncMock(return_value=bootstrap))
    monkeypatch.setattr(audit, "get_fixtures", AsyncMock(return_value=fixtures))

    async def invoke(tool, response):
        monkeypatch.setattr(f"app.algorithms.{tool}.{TOOLS[tool]}", AsyncMock(return_value=response))
        checks = await audit.run_audit(101, tool)
        checks = [c for c in checks if c.tool == tool]
        assert checks and not any(c.check in {"audit_crash", "tool_crash"} for c in checks), checks
        errors = {c.check for c in checks if not c.passed and c.severity == "error"}
        if errors:
            assert not any(c.check == "all_checks" for c in checks)
        return errors

    return invoke


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("payload", [{}, {"error": "Unavailable"}, None])
async def test_bad_responses(run, tool, payload):
    assert await run(tool, payload)


@pytest.mark.parametrize(
    ("tool", "payload"),
    [
        ("transfers", {"transfer_suggestions": []}),
        ("transfers", {"suggestions": [{"sell": player(1)}]}),
        ("chips", {"recommendations": [], "chips_remaining": ["Wildcard"]}),
        ("captain", {"picks": []}),
        ("differentials", {"differentials": []}),
        ("prices", {"likely_risers": [], "likely_fallers": []}),
        ("scout", {"squad_report": []}),
        ("compare", {"players": []}),
        ("fixtures", {"teams_by_difficulty": [], "players_to_target": []}),
    ],
)
async def test_no_vacuous_pass(run, tool, payload):
    assert await run(tool, payload)


@pytest.mark.parametrize("pid", [None, 0, True, 1.0, 999])
async def test_price_identity(run, pid):
    payload = {"likely_risers": [], "likely_fallers": [{"player": player(1, id=pid)}]}
    assert "ghost_player" in await run("prices", payload)


async def test_prices_are_not_recommendations(run):
    payload = {"likely_risers": [{"player": player(3)}], "likely_fallers": []}
    assert not await run("prices", payload)
    payload["likely_risers"][0]["player"].update(team="T1", name="P1", position="DEF")
    assert await run("prices", payload) == {"team_assignment", "name_mismatch", "position_mismatch"}


@pytest.mark.parametrize(("tool", "key"), [("captain", "picks"), ("differentials", "differentials")])
async def test_picks(run, tool, key):
    pick = {"player": player(1), "score": 3}
    assert not await run(tool, {key: [pick]})
    pick["player"] = player(5, team="T2", name="P2", team_full_name="Club 2")
    assert await run(tool, {key: [pick]}) == {"blank_gw_leak", "team_assignment", "name_mismatch"}


async def test_transfers(run):
    move = {"transfer_out": player(3), "transfer_in_options": []}
    payload = {"transfer_suggestions": [move]}
    assert not await run("transfers", payload)
    move["transfer_in_options"] = [player(1)]
    assert not await run("transfers", payload)
    move["transfer_in_options"] = [player(4, team="T2"), player(999)]
    assert await run("transfers", payload) == {"ghost_player", "blank_gw_leak", "team_assignment", "position_mismatch"}
    move.update(transfer_out=player(999), transfer_in_options=[])
    assert "ghost_player" in await run("transfers", payload)


async def test_fixtures(run):
    target = player(1)
    target["player_id"] = target.pop("id")
    teams = [{"team_id": i, "team": f"T{i}"} for i in range(1, 21)]
    payload = {"teams_by_difficulty": teams, "players_to_target": [target]}
    assert not await run("fixtures", payload)
    target["player_id"] = 999
    assert "ghost_player" in await run("fixtures", payload)
    target["player_id"] = 3
    assert await run("fixtures", payload) == {"name_mismatch", "team_assignment", "blank_gw_leak"}
    teams[0] = teams[1]
    payload["players_to_target"] = []
    assert await run("fixtures", payload) == {"team_count", "empty_output"}


async def test_scout(run):
    rows = squad()
    payload = {"squad_report": rows, "squad_size": 15}
    assert not await run("scout", payload)
    rows[0]["team"] = "T2"
    assert await run("scout", payload) == {"ghost_player"}
    rows[0] = dict(rows[1], slot=1)
    assert await run("scout", payload) == {"duplicate_player"}
    rows[0].update(starter=False, slot=12)
    assert {"lineup_count", "invalid_slots"} <= await run("scout", payload)
    rows.pop()
    assert "lineup_count" in await run("scout", payload)


async def test_scout_namesake(run):
    bootstrap = await audit.get_bootstrap()
    bootstrap["elements"].insert(0, dict(bootstrap["elements"][0], id=31, ep_next="7.0"))
    rows = squad()
    rows[1] = dict(rows[0], slot=2, ep_next=7)
    assert not await run("scout", {"squad_report": rows})


async def test_chips_use_recommended_week(run):
    assert not await run("chips", {"recommendations": [], "chips_remaining": []})
    rec = {
        "chip": "Triple Captain",
        "recommended_gameweek": 3,
        "suggested_captain": {"id": 3, "name": "P3", "team": "T3"},
    }
    assert not await run("chips", {"recommendations": [rec]})
    rec["recommended_gameweek"] = 2
    assert await run("chips", {"recommendations": [rec]}) == {"blank_gw_leak"}
    rec["recommended_gameweek"] = None
    assert await run("chips", {"recommendations": [rec]}) == {"invalid_gw"}


async def test_compare_requested_players(run):
    profiles = [player(1, cost=5), player(2, cost=5)]
    assert not await run("compare", {"players": profiles})
    profiles[1] = player(3, cost=5, blank_gameweeks=[2])
    assert await run("compare", {"players": profiles}) == {"wrong_players"}


@pytest.mark.parametrize("feed", ["get_bootstrap", "get_fixtures"])
async def test_missing_reference_data(run, monkeypatch, feed):
    monkeypatch.setattr(audit, feed, AsyncMock(return_value=[]))
    checks = await audit.run_audit(101, "captain")
    assert any(c.severity == "error" and not c.passed for c in checks)


async def test_unknown_fixture_club(run):
    fixtures = await audit.get_fixtures()
    fixtures[0]["team_a"] = 999
    checks = await audit.run_audit(101, "captain")
    assert checks[0].check == "invalid_fixture" and not checks[0].passed


async def test_scout_blank_only_fails_for_recommendations(run):
    payload = {"squad_report": squad(), "insights": {"ep_captain_suggestion": {"suggested_captain": "P3"}}}
    assert await run("scout", payload) == {"blank_gw_leak"}
    payload["insights"] = {"set_piece_targets_outside_squad": [player(16)]}
    assert await run("scout", payload) == {"blank_gw_leak"}


async def test_unselectable_transfer(run):
    bootstrap = await audit.get_bootstrap()
    bootstrap["elements"][0]["can_select"] = False
    move = {"transfer_out": player(3), "transfer_in_options": [player(1)]}
    assert await run("transfers", {"transfer_suggestions": [move]}) == {"injured_recommended"}
