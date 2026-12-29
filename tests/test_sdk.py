import json
import sys
from unittest.mock import AsyncMock, Mock

import pytest
from mcp.client import Client

import mcp_server as server


async def test_sdk_discovery_and_calls(monkeypatch):
    bootstrap = AsyncMock(return_value={"teams": [{"id": 1, "name": "Arsenal", "short_name": "ARS"}]})
    monkeypatch.setattr("app.fpl_client.get_bootstrap", bootstrap)
    async with Client(server.mcp) as client:
        tools = (await client.list_tools()).tools
        assert {"captain_pick", "fpl_manager_hub"} <= {tool.name for tool in tools}
        assert "fpl_dashboard" in {tool.name for tool in tools}
        assert all(callable(getattr(server, tool.name)) for tool in tools if tool.name != "fpl_dashboard")
        result = await client.call_tool("captain_pick", {"gameweek": 0})
        assert result.structured_content == await server.captain_pick(gameweek=0)
        assert result.structured_content["isError"] is True

        prompts = (await client.list_prompts()).prompts
        assert "analyze_my_fpl_team" in {prompt.name for prompt in prompts}
        prompt = await client.get_prompt("analyze_my_fpl_team", {"team_id": "123"})
        assert prompt.messages[0].content.text == server.analyze_my_fpl_team("123")

        resources = (await client.list_resources()).resources
        assert {"fpl://teams", "fpl://status"} <= {resource.uri for resource in resources}
        teams = await client.read_resource("fpl://teams")
        assert json.loads(teams.contents[0].text) == bootstrap.return_value["teams"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], {"transport": "stdio"}),
        (["--http"], {"transport": "streamable-http", "host": "127.0.0.1", "port": 8000}),
        (["--http", "--port", "9001"], {"transport": "streamable-http", "host": "127.0.0.1", "port": 9001}),
        (["--setup"], None),
    ],
)
def test_server_mode(monkeypatch, args, expected):
    run, setup = Mock(), Mock()
    monkeypatch.setattr(sys, "argv", ["fpl-intelligence", *args])
    monkeypatch.setattr(server.mcp, "run", run)
    monkeypatch.setattr(server, "_setup_claude_desktop", setup)
    server.main()
    if expected is None:
        setup.assert_called_once_with()
        run.assert_not_called()
    else:
        setup.assert_not_called()
        run.assert_called_once_with(**expected)


@pytest.mark.parametrize(
    "args", [["--setup", "--http"], ["--port", "80"], ["--http", "--port", "65536"], ["--http", "--host", "0.0.0.0"]]
)
def test_invalid_mode(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["fpl-intelligence", *args])
    monkeypatch.setattr(server.mcp, "run", Mock())
    monkeypatch.setattr(server, "_setup_claude_desktop", Mock())
    with pytest.raises(SystemExit, match="2"):
        server.main()


async def test_defensive_analysis_via_sdk(monkeypatch):
    data = {"events": [{"id": 4, "is_next": True}], "teams": [{"id": i, "short_name": str(i)} for i in [1, 2]]}
    monkeypatch.setattr("app.algorithms.defence.get_bootstrap", AsyncMock(return_value=data))
    monkeypatch.setattr("app.algorithms.defence.get_fixtures", AsyncMock(return_value=[]))
    async with Client(server.mcp) as client:
        valid = await client.call_tool("defensive_analysis", {})
        assert valid.structured_content["gameweek"] == 4
        assert all(row["is_blank"] for row in valid.structured_content["teams"])
        invalid = await client.call_tool("defensive_analysis", {"gameweek": 39})
        assert invalid.structured_content["isError"]
