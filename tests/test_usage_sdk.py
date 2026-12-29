"""Check metrics at the MCP boundary, including errors the SDK converts to results."""

from unittest.mock import AsyncMock, Mock, call

from mcp.client import Client

import mcp_server as server
from app import usage


async def test_tool_usage_only(monkeypatch):
    mock = Mock()
    monkeypatch.setattr(usage, "record", mock)
    monkeypatch.setattr(server.mcp._lowlevel_server, "middleware", [server.LocalUsage()])
    monkeypatch.setattr(
        "app.algorithms.defence.get_bootstrap",
        AsyncMock(return_value={"events": [{"id": 4, "is_next": True}], "teams": [{"id": 1, "short_name": "TST"}]}),
    )
    monkeypatch.setattr("app.algorithms.defence.get_fixtures", AsyncMock(return_value=[]))
    async with Client(server.mcp) as client:
        await client.list_tools()
        await client.list_prompts()
        mock.assert_not_called()
        result = await client.call_tool("defensive_analysis", {})
        assert result.structured_content["gameweek"] == 4
        result = await client.call_tool("live_points", {"team_id": -555})
        assert result.structured_content["isError"]
        result = await client.call_tool("live_points", {})
        assert result.is_error
        assert mock.call_args_list == [
            call("defensive_analysis", True),
            call("live_points", False),
            call("live_points", False),
        ]
        mock.side_effect = OSError("read-only storage")
        result = await client.call_tool("defensive_analysis", {})
        assert result.structured_content["gameweek"] == 4
