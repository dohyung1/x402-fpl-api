import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, call

import pytest

from app import fpl_client as client

BEFORE = datetime(2020, 1, 1, tzinfo=UTC)
DEADLINE = datetime(2020, 1, 2, tzinfo=UTC)
BOOTSTRAP = {"events": [{"is_next": True, "deadline_time": DEADLINE.isoformat()}]}


@pytest.fixture(autouse=True)
def isolate_live_client(monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(client.httpx, "AsyncClient", no_network)
    url = f"{client.settings.fpl_base_url}/fixtures/"
    monkeypatch.setattr(client, "_cache", {url: (["live"], float("inf"))})


def test_rejects_naive_clock():
    with (
        pytest.raises(ValueError, match="timezone-aware"),
        client.use_provider(AsyncMock(), as_of=datetime(2020, 1, 1)),
    ):
        pytest.fail("Entered scope with a naive clock")


async def test_nested_sources_restore_after_stale_bootstrap():
    outer = AsyncMock(return_value=BOOTSTRAP)
    inner = AsyncMock(return_value=BOOTSTRAP)
    with client.use_provider(outer, as_of=BEFORE):
        assert await client.get_bootstrap() == BOOTSTRAP
        with pytest.raises(ValueError, match="elapsed deadline"), client.use_provider(inner, as_of=DEADLINE):
            await client.get_bootstrap()
        assert await client.get_bootstrap() == BOOTSTRAP
    assert inner.await_args_list == [call("/bootstrap-static/", ttl=None), call("/bootstrap-static/", ttl=0)]
    assert outer.await_count == 2
    assert await client.get_fixtures() == ["live"]


async def test_missing_data_never_falls_back_to_cache_or_network():
    fetch = AsyncMock(side_effect=KeyError("missing"))
    for getter in (client.get_fixtures, client.get_bootstrap):
        with pytest.raises(KeyError, match="missing"), client.use_provider(fetch, as_of=BEFORE):
            await getter()
        assert await client.get_fixtures() == ["live"]
    assert fetch.await_count == 2


async def test_provider_bypasses_live_cache_and_forwards_ttl():
    cached = client._cache.copy()
    fetch = AsyncMock(side_effect=[["offline"], {"elements": []}])
    with client.use_provider(fetch, as_of=BEFORE):
        assert await client.get_fixtures() == ["offline"]
        assert await client.get_live_points(8) == {"elements": []}
    assert fetch.await_args_list == [call("/fixtures/", ttl=None), call("/event/8/live/", ttl=30)]
    assert client._cache == cached
    assert await client.get_fixtures() == ["live"]


async def test_concurrent_tasks_have_independent_sources_and_clocks():
    async def read(label, as_of):
        fetch = AsyncMock(return_value={**BOOTSTRAP, "source": label})
        with client.use_provider(fetch, as_of=as_of):
            await asyncio.sleep(0)
            return await client.get_bootstrap()

    early, late = await asyncio.gather(read("early", BEFORE), read("late", DEADLINE), return_exceptions=True)
    assert early == {**BOOTSTRAP, "source": "early"}
    assert isinstance(late, ValueError)
