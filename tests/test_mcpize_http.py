"""Check the hosted transport without a subprocess bridge or any FPL requests."""

import asyncio
from contextlib import asynccontextmanager

import httpx

from mcpize_server import create_app


@asynccontextmanager
async def hosted_client():
    app = create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://example-revision.run.app",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client:
            yield client


async def rpc(client, mid, method, params):
    response = await client.post("/mcp", json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
    assert response.status_code == 200, response.text
    assert "mcp-session-id" not in response.headers
    assert response.json()["id"] == mid
    return response.json()["result"]


async def test_initialize_then_independent_requests():
    async with hosted_client() as hosted:
        assert (await hosted.get("/ping")).text == "ok"
        result = await rpc(
            hosted,
            0,
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "integration", "version": "1"},
            },
        )
        assert result["serverInfo"]["name"] == "FPL Intelligence"
        notification = await hosted.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notification.status_code == 202
        assert "decision_report" in {tool["name"] for tool in (await rpc(hosted, 1, "tools/list", {}))["tools"]}


async def test_parallel_tool_calls_cannot_cross_responses():
    async with hosted_client() as hosted:

        async def invalid(i):
            tool, args = ("captain_pick", {"gameweek": 0}) if i % 2 else ("live_points", {"team_id": 0})
            result = await rpc(hosted, i, "tools/call", {"name": tool, "arguments": args})
            error = result["structuredContent"]
            assert error["isError"]
            assert ("gameweek" if i % 2 else "team_id") in error["error"].lower()

        await asyncio.gather(*(invalid(i) for i in range(1, 13)))
        assert (await rpc(hosted, 13, "tools/list", {}))["tools"]


async def test_host_and_origin_checks():
    async with hosted_client() as hosted:
        assert (await hosted.get("/ping", headers={"Host": "unknown.invalid"})).status_code == 400
        response = await hosted.post("/mcp", json={}, headers={"Origin": "https://unknown.invalid"})
        assert response.status_code == 403


async def test_cancel_slow_request_then_retry(monkeypatch):
    from app.algorithms import captain

    started = asyncio.Event()

    async def blocked(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(captain, "get_captain_picks", blocked)
    async with hosted_client() as hosted:
        call = asyncio.create_task(rpc(hosted, 5, "tools/call", {"name": "captain_pick", "arguments": {}}))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            assert (await rpc(hosted, 6, "tools/list", {}))["tools"]
        finally:
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
        assert call.cancelled()
        assert (await rpc(hosted, 7, "tools/list", {}))["tools"]
