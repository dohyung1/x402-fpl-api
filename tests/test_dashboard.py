from unittest.mock import AsyncMock

import pytest
from mcp import Client
from mcp.server import MCPServer

from app.dashboard import register_dashboard


@pytest.fixture
def hub():
    squad = [
        dict(slot=i, starter=i <= 11, element_id=i, name=f"P{i}", position="MID", team="AAA", cost=5.1)
        for i in range(1, 16)
    ]
    squad[11]["name"] = squad[0]["name"]
    return {
        "team_id": 42,
        "bank": 0.5,
        "squad_valid": True,
        "squad": squad[::-1],
        "transfer_suggestions": [
            {
                "transfer_out": {"id": 12},
                "transfer_in_options": [
                    dict(id=16, name="<img src=x onerror=alert(1)>", team="BBB", position="MID", cost=5.4),
                    dict(id=17, name="B", team="CCC", position="MID", cost=4.9),
                ],
            }
        ],
    }


@pytest.fixture
def server(hub):
    mcp = MCPServer("test")
    get_hub = AsyncMock(return_value=hub)
    register_dashboard(mcp, get_hub)
    return mcp, get_hub


async def test_app_resource_and_result(server):
    mcp, get_hub = server
    async with Client(mcp) as client:
        (tool,) = (await client.list_tools()).tools
        (resource,) = (await client.list_resources()).resources
        assert tool.meta["ui"]["resourceUri"] == str(resource.uri)
        assert tool.annotations.read_only_hint
        assert resource.mime_type == "text/html;profile=mcp-app"
        assert resource.meta["ui"]["csp"] == {"connectDomains": [], "resourceDomains": []}
        (view,) = (await client.read_resource(resource.uri)).contents
        result = await client.call_tool("fpl_dashboard", {"team_id": 42})
    get_hub.assert_awaited_once_with(42)
    assert not result.is_error
    data = result.structured_content
    assert [p["element_id"] for p in data["starters"]] == list(range(1, 12))
    assert [p["element_id"] for p in data["bench"]] == [12, 13, 14, 15]
    assert [
        (m["out_id"], m["incoming"]["element_id"], m["estimated_cost"], m["estimated_bank"]) for m in data["scenarios"]
    ] == [(12, 16, 0.3, 0.2), (12, 17, -0.2, 0.7)]
    assert data["scenarios"][0]["incoming"]["name"].startswith("<img")
    assert "<img" not in view.text and "innerHTML" not in view.text
    for token in (
        "ui/initialize",
        "ui/notifications/initialized",
        "ui/notifications/tool-result",
        "source !== window.parent",
        "textContent",
        'addEventListener("change"',
    ):
        assert token in view.text
    fallback = result.content[0].text
    assert "<img" not in fallback
    for token in ("Starting XI", "Bench", "P15", "£+0.3m", "£0.7m", "selling prices"):
        assert token in fallback


@pytest.mark.parametrize(
    "change",
    [
        lambda h: h["squad"].pop(),
        lambda h: h["squad"][0].update(starter=True),
        lambda h: h["squad"][0].update(element_id=1),
        lambda h: h["squad"][0].update(slot=14),
        lambda h: h.update(squad_valid=False),
        lambda h: h.update(num_starters=12),
        lambda h: h.update(bank=float("nan")),
        lambda h: h.update(team_id=43),
        lambda h: h.update(isError=True, error="private"),
    ],
)
async def test_invalid_hub(server, hub, change):
    change(hub)
    result = await server[0].call_tool("fpl_dashboard", {"team_id": 42})
    assert result.is_error and result.structured_content is None
    assert "private" not in result.content[0].text


async def test_skip_invalid_options(server, hub):
    suggestion = hub["transfer_suggestions"][0]
    option = suggestion["transfer_in_options"][0]
    suggestion["transfer_in_options"] = [
        None,
        dict(option, id=2),
        dict(option, position="DEF"),
        dict(option, cost=None),
    ]
    hub["transfer_suggestions"].append(dict(suggestion, transfer_out={"id": 100}, transfer_in_options=[option]))
    result = await server[0].call_tool("fpl_dashboard", {"team_id": 42})
    assert result.structured_content["scenarios"] == []
    assert "No listed alternatives" in result.content[0].text


async def test_bad_id_and_upstream_failure(server):
    mcp, get_hub = server
    assert (await mcp.call_tool("fpl_dashboard", {"team_id": 0})).is_error
    get_hub.assert_not_awaited()
    get_hub.side_effect = RuntimeError("private")
    result = await mcp.call_tool("fpl_dashboard", {"team_id": 42})
    assert result.is_error and "private" not in result.content[0].text


@pytest.fixture
def legal_hub(hub):
    positions = ["GKP"] + ["DEF"] * 4 + ["MID"] * 4 + ["FWD"] * 2 + ["MID", "GKP", "DEF", "FWD"]
    for p in hub["squad"]:
        slot = p["slot"]
        p.update(position=positions[slot - 1], team=f"T{slot % 5}", points_per_game=4.1)
    return hub


async def test_independent_previews(server, legal_hub):
    suggestion = legal_hub["transfer_suggestions"][0]
    suggestion["selling_price_m"] = 5.0
    suggestion["transfer_in_options"][0].update(form=5.5, ppg=4.3)
    result = await server[0].call_tool("fpl_dashboard", {"team_id": 42})
    data = result.structured_content
    assert data["formation"] == "4-4-2"
    assert data["bank"] == 0.5
    assert data["bench"][0]["element_id"] == 12
    assert data["bench"][0]["ppg"] == 4.1
    first, second = data["scenarios"]
    assert first["incoming"]["form"] == 5.5 and first["incoming"]["ppg"] == 4.3
    assert all(m["preview_available"] and not m["bank_is_upper_bound"] for m in (first, second))
    assert [m["estimated_bank"] for m in (first, second)] == [0.1, 0.6]
    assert "4-4-2" in result.content[0].text and "<img" not in result.content[0].text


@pytest.mark.parametrize("slots", [(1, 12), (2, 12), (10, 12)])
async def test_formation_checks(server, legal_hub, slots):
    rows = {p["slot"]: p for p in legal_hub["squad"]}
    a, b = (rows[i] for i in slots)
    a["position"], b["position"] = b["position"], a["position"]
    legal_hub["transfer_suggestions"][0]["transfer_out"]["id"] = 6
    result = await server[0].call_tool("fpl_dashboard", {"team_id": 42})
    data = result.structured_content
    assert data["formation"] == {1: None, 2: "3-5-2", 10: "4-5-1"}[slots[0]]
    assert data["scenarios"][0]["preview_available"] is (slots[0] != 1)


@pytest.mark.parametrize("position", ["?", "GKP", "DEF"])
async def test_invalid_squad_distribution_preserves_read_only_view(server, legal_hub, position):
    legal_hub["squad"][0]["position"] = position
    result = await server[0].call_tool("fpl_dashboard", {"team_id": 42})
    assert result.structured_content["formation"] is None
    assert not any(m["preview_available"] for m in result.structured_content["scenarios"])
    assert "Price estimates only" in result.content[0].text


async def test_projection_limits_and_sale_basis(server, legal_hub):
    suggestion = legal_hub["transfer_suggestions"][0]
    option = suggestion["transfer_in_options"][0]
    suggestion["transfer_in_options"] = [
        dict(option, team="T1"),
        dict(option, cost=5.7),
        dict(option, team="T2", cost=5.6),
    ]
    result = await server[0].call_tool("fpl_dashboard", {"team_id": 42})
    (move,) = result.structured_content["scenarios"]
    assert move["estimated_bank"] == 0 and move["bank_is_upper_bound"]
    assert move["selling_price"] == 5.1
    suggestion["selling_price_m"] = 5.2
    result = await server[0].call_tool("fpl_dashboard", {"team_id": 42})
    assert result.structured_content["scenarios"] == []


async def test_accessible_static_comparison(server):
    async with Client(server[0]) as client:
        (resource,) = (await client.list_resources()).resources
        (view,) = (await client.read_resource(resource.uri)).contents
    for token in (
        '"Plan A"',
        '"Plan B"',
        'element("button"',
        'element("label"',
        'element("select"',
        ":focus-visible",
        '"aria-live", "polite"',
        'version:"0.29.0"',
    ):
        assert token in view.text
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "fetch("):
        assert unsafe not in view.text
