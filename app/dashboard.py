"""Read-only MCP App for exploring one listed transfer at a time."""

from collections.abc import Awaitable, Callable
from decimal import Decimal
from html import escape

from mcp import types
from mcp.server import MCPServer

_URI = "ui://fpl/squad-dashboard.html"
_NOTE = "Unverified selling prices use market value. Remaining funds may be lower. No transfers are submitted."


def _price(value):
    if type(value) not in (int, float) or not 0 <= value < 1000:
        raise ValueError
    units = Decimal(str(value)) * 10
    if units != int(units):
        raise ValueError
    return int(units)


def _positive_id(value):
    if type(value) is not int or value <= 0:
        raise ValueError
    return value


def _player(row, id_key):
    if not isinstance(row, dict):
        raise ValueError
    fields = {}
    for key in ("name", "team", "position"):
        value = row[key]
        if not isinstance(value, str) or not value.strip():
            raise ValueError
        fields[key] = " ".join(value.split())
    return dict(fields, element_id=_positive_id(row[id_key]), cost=_price(row["cost"]) / 10)


def _scenarios(suggestions, squad, bank):
    if not isinstance(suggestions, list):
        return
    for suggestion in suggestions:
        try:
            outgoing = squad[_positive_id(suggestion["transfer_out"]["id"])]
            options = suggestion["transfer_in_options"]
        except (KeyError, TypeError, ValueError):
            continue
        if not isinstance(options, list):
            continue
        for option in options:
            try:
                incoming = _player(option, "id")
            except (KeyError, ValueError):
                continue
            if incoming["element_id"] in squad or incoming["position"] != outgoing["position"]:
                continue
            selling = suggestion.get("selling_price_m")
            cost = _price(incoming["cost"]) - _price(outgoing["cost"] if selling is None else selling)
            yield {
                "out_id": outgoing["element_id"],
                "incoming": incoming,
                "estimated_cost": cost / 10,
                "estimated_bank": (bank - cost) / 10,
            }


def _dashboard(hub, team_id):
    if not isinstance(hub, dict) or hub.get("isError") or hub.get("error"):
        raise ValueError
    expected = {"team_id": team_id, "squad_size": 15, "num_starters": 11, "num_bench": 4, "squad_valid": True}
    for key, value in expected.items():
        if key in hub and (type(hub[key]) is not type(value) or hub[key] != value):
            raise ValueError

    rows = hub["squad"]
    if not isinstance(rows, list) or len(rows) != 15:
        raise ValueError
    squad = {}
    slots = set()
    for row in rows:
        player = _player(row, "element_id")
        slot = _positive_id(row["slot"])
        if slot > 15 or slot in slots or row["starter"] is not (slot <= 11) or player["element_id"] in squad:
            raise ValueError
        slots.add(slot)
        player.update(slot=slot, starter=row["starter"], captain=row.get("is_captain") is True)
        squad[player["element_id"]] = player

    ordered = sorted(squad.values(), key=lambda p: p["slot"])
    bank = _price(hub["bank"])
    scenarios = list(_scenarios(hub.get("transfer_suggestions"), squad, bank))
    data = {
        "team_id": team_id,
        "bank": bank / 10,
        "starters": ordered[:11],
        "bench": ordered[11:],
        "scenarios": scenarios,
    }
    lines = [f"Team {team_id} · Bank £{bank / 10:.1f}m"]
    for label, players in (("Starting XI", data["starters"]), ("Bench", data["bench"])):
        lines.append(label)
        for p in players:
            captain = " (C)" if p["captain"] else ""
            lines.append(f"{p['position']} · {p['name']}{captain} ({p['team']}) £{p['cost']:.1f}m")
    lines.append("Single transfer estimates" if scenarios else "No listed alternatives.")
    for scenario in scenarios:
        old = squad[scenario["out_id"]]
        new = scenario["incoming"]
        lines.append(
            f"{old['name']} ({old['team']}) → {new['name']} ({new['team']}) "
            f"£{new['cost']:.1f}m · net £{scenario['estimated_cost']:+.1f}m · bank £{scenario['estimated_bank']:.1f}m"
        )
    lines.append(_NOTE)
    return types.CallToolResult(
        content=[types.TextContent(text=escape("\n".join(lines), quote=False))], structuredContent=data
    )


PUBLIC_FPL_READ = types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)


def register_dashboard(mcp: MCPServer, get_hub: Callable[[int], Awaitable[dict]]) -> None:
    """Register the static view and its read-only data tool."""

    @mcp.resource(
        _URI,
        mime_type="text/html;profile=mcp-app",
        meta={"ui": {"csp": {"connectDomains": [], "resourceDomains": []}}},
    )
    def squad_dashboard() -> str:
        """Interactive FPL squad and single-transfer preview."""
        return _HTML

    @mcp.tool(meta={"ui": {"resourceUri": _URI}}, annotations=PUBLIC_FPL_READ)
    async def fpl_dashboard(team_id: int) -> types.CallToolResult:
        """Show the starting XI, bench and estimated cost of each listed single transfer."""
        if not 1 <= team_id <= 20_000_000:
            message = "Invalid FPL team ID."
        else:
            try:
                hub = await get_hub(team_id)
            except Exception:
                message = "Could not load the FPL team. Check the team ID and try again."
            else:
                try:
                    return _dashboard(hub, team_id)
                except (KeyError, TypeError, ValueError):
                    message = "Could not verify the squad, prices and bank for 11 starters and 4 bench players."
        return types.CallToolResult(isError=True, content=[types.TextContent(text=message)])


_HTML = (
    """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Squad planner</title>
<style>
:root{color-scheme:light dark;font:14px/1.45 system-ui;--accent:light-dark(#00644c,#6ee7bd)}
body{margin:0;padding:16px;color:CanvasText;background:Canvas}
h1{font-size:20px;margin:0 0 12px} h2{font-size:16px;margin:16px 0 6px}
select{display:block;width:100%;font:inherit;padding:9px;border-radius:8px;margin:5px 0 10px}
output{display:block;font-weight:650;color:var(--accent);font-variant-numeric:tabular-nums}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,155px),1fr));gap:7px}
article{padding:9px;border-radius:8px;background:color-mix(in srgb,CanvasText 6%,Canvas);overflow-wrap:anywhere}
strong{display:block}small,footer{font-size:12px;opacity:.8}
.new{box-shadow:inset 0 0 0 2px var(--accent);color:var(--accent)}
footer{margin-top:14px}
</style></head><body>
<h1>Squad planner</h1>
<main>Loading squad…</main>
<footer>"""
    + _NOTE
    + """</footer>
<script>
const main = document.querySelector("main");
function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}
const money = n => (n < 0 ? "−" : "") + "£" + Math.abs(n).toFixed(1) + "m";
function show(data) {
  const players = [...data.starters, ...data.bench];
  const label = element("label", "Team " + data.team_id + " · Preview one transfer");
  const select = element("select", "");
  select.append(element("option", "Keep current squad"));
  for (const move of data.scenarios) {
    const old = players.find(p => p.element_id === move.out_id);
    const next = move.incoming;
    select.append(element("option", old.name+" ("+old.team+") → "+next.name+" ("+next.team+")"));
  }
  select.disabled = !data.scenarios.length;
  if (select.disabled) select.options[0].textContent = "No listed alternatives";
  label.append(select);
  const summary = element("output", "");
  const grid = element("div", "");
  main.replaceChildren(label, summary, grid);
  function render() {
    const move = data.scenarios[select.selectedIndex - 1];
    summary.textContent = move
      ? "Est. net cost " + money(move.estimated_cost) + " · Bank " + money(move.estimated_bank)
      : "Bank " + money(data.bank);
    grid.replaceChildren();
    for (const [title, group] of [["Starting XI", data.starters], ["Bench · 4", data.bench]]) {
      const section = element("section", "");
      grid.append(element("h2", title), section);
      for (const player of group) {
        const changed = move?.out_id === player.element_id;
        const p = changed ? move.incoming : player;
        const card = element("article", "");
        if (changed) card.className = "new";
        card.append(element("strong", p.name + (changed ? " · IN" : p.captain ? " (C)" : "")),
                    element("small", p.position+" · "+p.team+" · "+money(p.cost)));
        section.append(card);
      }
    }
  }
  select.addEventListener("change", render);
  render();
}
const send = message => window.parent.postMessage({jsonrpc:"2.0", ...message}, "*");
let ready = false;
window.addEventListener("message", ({source, data}) => {
  if (source !== window.parent || data?.jsonrpc !== "2.0") return;
  if (!ready && data.id === 1 && !data.method) {
    if (!data.result?.protocolVersion) {
      main.textContent = "Dashboard unavailable. See the text result.";
      return;
    }
    ready = true;
    send({method:"ui/notifications/initialized", params:{}});
    new ResizeObserver(() => send({method:"ui/notifications/size-changed",
      params:{height:document.body.offsetHeight}})).observe(document.body);
  } else if (ready && data.method === "ui/notifications/tool-result") {
    try {
      show(data.params.structuredContent);
    } catch {
      main.textContent = "Squad unavailable. See the text result.";
    }
  } else if (ready && data.method === "ui/resource-teardown") {
    send({id:data.id, result:{}});
  }
});
send({id:1, method:"ui/initialize", params:{protocolVersion:"2026-01-26",
  appInfo:{name:"fpl-planner", version:"1.0.0"}, appCapabilities:{}}});
</script></body></html>"""
)
