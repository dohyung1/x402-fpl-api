from unittest.mock import AsyncMock, call

import pytest

from app.algorithms import transfers


def move(event, incoming=1, outgoing=20, cost=50):
    return {"event": event, "element_in": incoming, "element_out": outgoing, "element_in_cost": cost}


@pytest.fixture
def setup_team(monkeypatch):
    def player(pid, team, cost, form=8):
        return dict(status="a", id=pid, team=team, now_cost=cost, web_name=str(pid), element_type=3, form=form)

    players = [player(1, 1, 53, 0), player(2, 1, 50), player(3, 1, 50)]
    players.extend(player(i, 2, 50) for i in range(4, 7))
    players.extend([player(7, 1, 52), player(8, 2, 50), player(9, 3, 51), player(10, 3, 53)])
    bootstrap = {
        "events": [dict(id=7, is_current=True, is_next=False), dict(id=8, is_next=True)],
        "teams": [dict(id=i, short_name=str(i)) for i in range(1, 5)],
        "elements": players,
    }
    fixtures = [dict(event=8, team_h=i, team_a=i + 1, team_h_difficulty=3, team_a_difficulty=3) for i in (1, 3)]
    picks = {"picks": [{"element": i} for i in range(1, 7)]}
    for name, data in (
        ("get_bootstrap", bootstrap),
        ("get_fixtures", fixtures),
        ("get_team_picks", picks),
        ("get_team_history", {"chips": []}),
        ("get_manager_transfers", [move(3)]),
    ):
        monkeypatch.setattr(transfers, name, AsyncMock(return_value=data))
    return picks


async def test_tax_headroom_and_club_limit(setup_team):
    result = await transfers.get_transfer_suggestions(42, bank_m=0.1)
    transfers.get_team_picks.assert_awaited_once_with(42, 7)
    assert result["picks_gameweek"] == 7
    assert result["gameweek"] == 8
    suggestion = result["transfer_suggestions"][0]
    assert suggestion["selling_price_m"] == 5.1
    assert suggestion["budget_available"] == 5.2
    assert suggestion["budget_is_upper_bound"] is False
    options = {p["id"]: p for p in suggestion["transfer_in_options"]}
    assert set(options) == {7, 9}  # same-club swap legal, fourth player and overpriced player excluded
    assert options[7]["headroom_m"] == 0
    assert options[7]["affordable_now"] is True
    assert options[7]["affordable_after_0_1_rise"] is False
    assert options[9]["headroom_m"] == 0.1
    assert options[9]["affordable_after_0_1_rise"] is True


@pytest.mark.parametrize(("paid", "sale"), [(49, 5.1), (52, 5.2), (53, 5.3), (56, 5.3)])
async def test_latest_permanent_purchase(setup_team, paid, sale):
    transfers.get_manager_transfers.return_value = [
        move(6, cost=40),
        move(2),
        move(3, 20, 1),
        move(4, cost=paid),
        move(8, cost=41),
    ]
    transfers.get_team_history.return_value = {"chips": [{"event": 6, "name": "freehit"}]}
    result = await transfers.get_transfer_suggestions(42)
    suggestion = result["transfer_suggestions"][0]
    assert suggestion["purchase_price_m"] == paid / 10
    assert suggestion["selling_price_m"] == sale


@pytest.mark.parametrize(
    "history,moves",
    [
        (RuntimeError(), [move(3)]),
        ({}, [move(3)]),
        ({"chips": [None]}, [move(3)]),
        ({"chips": []}, RuntimeError()),
        ({"chips": []}, []),
        ({"chips": []}, [None]),
        ({"chips": []}, [move(3), move(4, cost=None)]),
        ({"chips": []}, [move(3), move(4, 20, 1)]),
        ({"chips": []}, [move(3), move(3, 20, 1)]),
        ({"chips": [{"event": 3, "name": "freehit"}]}, [move(3)]),
    ],
)
async def test_unverified_upper_bound(setup_team, history, moves):
    for mock, data in [(transfers.get_team_history, history), (transfers.get_manager_transfers, moves)]:
        if isinstance(data, Exception):
            mock.side_effect = data
        else:
            mock.return_value = data
    result = await transfers.get_transfer_suggestions(42)
    suggestion = result["transfer_suggestions"][0]
    assert suggestion["budget_is_upper_bound"] is True
    assert suggestion["budget_available"] == 5.3
    assert suggestion["selling_price_m"] is None
    options = {p["id"]: p for p in suggestion["transfer_in_options"]}
    assert all(p["affordable_now"] is None and p["headroom_is_upper_bound"] for p in options.values())
    assert options[10]["affordable_after_0_1_rise"] is False
    assert options[7]["affordable_after_0_1_rise"] is None


@pytest.mark.parametrize("available", [True, False])
async def test_revert_free_hit_squad(setup_team, available):
    transfers.get_team_history.return_value = {"chips": [{"event": 7, "name": "freehit"}]}
    transfers.get_team_picks.side_effect = [
        {"active_chip": "freehit", "picks": [{"element": 9}]},
        setup_team if available else RuntimeError(),
    ]
    result = await transfers.get_transfer_suggestions(42)
    assert transfers.get_team_picks.await_args_list == [call(42, 7), call(42, 6)]
    if available:
        assert result["picks_gameweek"] == 6
        assert result["transfer_suggestions"][0]["transfer_out"]["id"] == 1
    else:
        assert "error" in result


async def test_current_picks_failure_does_not_probe_future_weeks(setup_team):
    transfers.get_team_picks.side_effect = RuntimeError()
    result = await transfers.get_transfer_suggestions(42)
    assert "error" in result
    transfers.get_team_picks.assert_awaited_once_with(42, 7)
    transfers.get_manager_transfers.assert_not_awaited()
