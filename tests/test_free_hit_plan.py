from unittest.mock import AsyncMock

import pytest

from app import fpl_client
from app.algorithms.chips import _score_fh_for_gw
from app.algorithms.free_hit_plan import _budget


def test_resale_rounds_down_and_counts_bank_once():
    players = {1: {"now_cost": 95}, 2: {"now_cost": 61}}
    assert _budget([1, 2], players, {1: 80, 2: 65}, 54) == (202, 0)
    assert _budget([1, 2], players, {2: 65}, 54) == (210, 1)
    assert _budget([1, 2], players, {}, None) is None


def test_gain_takes_priority_over_generic_blanks():
    stats = {18: {"gain": 1.5, "blank_teams": 12}, 19: {"gain": 6, "blank_teams": 0}}
    assert _score_fh_for_gw(19, stats) > _score_fh_for_gw(18, stats)


async def test_deadline_rollover(monkeypatch):
    stale = {"events": [{"is_next": True, "deadline_time": "2020-01-01T00:00:00Z"}]}
    fresh = {"events": [{"is_next": True, "deadline_time": "2099-01-01T00:00:00Z"}]}
    fetch = AsyncMock(side_effect=[stale, fresh, stale, stale])
    monkeypatch.setattr(fpl_client, "_fetch", fetch)
    monkeypatch.setattr(fpl_client, "_cache", {"old": 1})
    assert await fpl_client.get_bootstrap() == fresh
    assert not fpl_client._cache
    with pytest.raises(ValueError, match="deadline"):
        await fpl_client.get_bootstrap()
