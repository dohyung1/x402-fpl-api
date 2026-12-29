"""Read-only MCP App for comparing independent single-transfer projections."""

from collections import Counter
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
    for key, source in (("form", "form"), ("ppg", "ppg" if id_key == "id" else "points_per_game")):
        value = row.get(source)
        if type(value) in (int, float) and -100 <= value <= 100:
            fields[key] = value
    return dict(fields, element_id=_positive_id(row[id_key]), cost=_price(row["cost"]) / 10)


def _formation(players):
    totals = Counter(p["position"] for p in players)
    xi = Counter(p["position"] for p in players if p["starter"])
    if totals != {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}:
        return None
    if xi["GKP"] != 1 or xi["DEF"] < 3 or xi["MID"] < 2 or xi["FWD"] < 1:
        return None
    return f"{xi['DEF']}-{xi['MID']}-{xi['FWD']}"


def _scenarios(suggestions, squad, bank, formation):
    if not isinstance(suggestions, list):
        return
    for suggestion in suggestions:
        try:
            outgoing = squad[_positive_id(suggestion["transfer_out"]["id"])]
            options = suggestion["transfer_in_options"]
            selling = suggestion.get("selling_price_m")
            market = _price(outgoing["cost"])
            proceeds = market if selling is None else _price(selling)
            if proceeds > market:
                continue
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
            cost = _price(incoming["cost"]) - proceeds
            if cost > bank:
                continue
            # Keep price comparisons for incomplete position data, never project an invalid XI.
            clubs = Counter(p["team"] for p in squad.values())
            clubs[outgoing["team"]] -= 1
            clubs[incoming["team"]] += 1
            if formation and max(clubs.values()) > 3:
                continue
            yield {
                "out_id": outgoing["element_id"],
                "incoming": incoming,
                "selling_price": proceeds / 10,
                "bank_is_upper_bound": selling is None,
                "preview_available": formation is not None,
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
    formation = _formation(ordered)
    scenarios = list(_scenarios(hub.get("transfer_suggestions"), squad, bank, formation))
    data = {
        "team_id": team_id,
        "bank": bank / 10,
        "formation": formation,
        "starters": ordered[:11],
        "bench": ordered[11:],
        "scenarios": scenarios,
    }
    lines = [f"Team {team_id} · Bank £{bank / 10:.1f}m"]
    lines.append(f"Formation {formation}" if formation else "Invalid squad formation. Price estimates only.")
    for label, players in (("Starting XI", data["starters"]), ("Bench", data["bench"])):
        lines.append(label)
        for p in players:
            captain = " (C)" if p["captain"] else ""
            lines.append(f"{p['position']} · {p['name']}{captain} ({p['team']}) £{p['cost']:.1f}m")
    lines.append("Single transfer estimates" if scenarios else "No listed alternatives.")
    for scenario in scenarios:
        old = squad[scenario["out_id"]]
        new = scenario["incoming"]
        basis = "upper bound" if scenario["bank_is_upper_bound"] else "estimated"
        role = "Starting XI" if old["starter"] else "Bench"
        lines.append(
            f"{role} · {old['name']} ({old['team']}) → {new['name']} ({new['team']}) "
            f"£{new['cost']:.1f}m · net £{scenario['estimated_cost']:+.1f}m · bank £{scenario['estimated_bank']:.1f}m ({basis})"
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
        """Compare two independent single transfers, starting XIs, benches and estimated bank balances."""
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
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-bottom:6px}
label{min-width:0;font-weight:650}
button{font:inherit;padding:7px 12px;border-radius:8px}
:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
output{margin:10px 0;overflow-wrap:anywhere}
p{margin:5px 0 12px}
article{font-variant-numeric:tabular-nums}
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
  const moves = data.scenarios.filter(move => data.formation && move.preview_available);
  const intro = element("p", "Team " + data.team_id + " · " + (data.formation
    ? "Formation " + data.formation + " · Each plan starts from the same squad and bank."
    : "Invalid squad formation. Transfers disabled. See text result for price estimates."));
  const controls = element("div", "");
  controls.className = "pair";
  const summary = element("output", "");
  summary.className = "pair";
  summary.setAttribute("aria-live", "polite");
  summary.setAttribute("aria-atomic", "true");
  const grid = element("div", "");
  const reset = element("button", "Reset both plans");
  reset.disabled = !moves.length;
  const describe = p => p.name + " (" + p.team + ")";
  const selects = ["Plan A", "Plan B"].map((name, column) => {
    const label = element("label", name);
    const select = element("select", "");
    select.append(element("option", moves.length ? "Current squad" : "No listed alternatives"));
    for (const move of moves) {
      const old = players.find(p => p.element_id === move.out_id);
      select.append(element("option", describe(old) + " → " + describe(move.incoming)));
    }
    select.disabled = !moves.length;
    select.selectedIndex = moves.length ? column : 0;
    select.addEventListener("change", render);
    label.append(select);
    controls.append(label);
    return select;
  });
  function render() {
    const plans = selects.map(select => moves[select.selectedIndex - 1]);
    summary.replaceChildren(...plans.map((move, i) => {
      const title = i ? "Plan B" : "Plan A";
      if (!move) return element("span", title + " · Current bank " + money(data.bank));
      const bank = move.bank_is_upper_bound ? "Bank at most " : "Est. bank ";
      return element("span", title + " · Net cost " + money(move.estimated_cost) + " · " + bank + money(move.estimated_bank));
    }));
    grid.replaceChildren();
    function pair(makeCard) {
      const row = element("div", "");
      row.className = "pair";
      plans.forEach((move, i) => {
        const card = element("article", "");
        card.setAttribute("aria-label", i ? "Plan B" : "Plan A");
        makeCard(card, move);
        row.append(card);
      });
      grid.append(row);
    }
    pair((card, move) => {
      if (!move) {
        card.textContent = "Current squad · No transfer";
        return;
      }
      const old = players.find(p => p.element_id === move.out_id);
      card.append(element("strong", "Out · " + describe(old) + " · " + money(move.selling_price)),
                  element("strong", "In · " + describe(move.incoming) + " · " + money(move.incoming.cost)),
                  element("small", (old.starter ? "Starting XI" : "Bench") +
                    (old.captain ? " · Choose a new captain" : "") +
                    (move.bank_is_upper_bound ? " · Market value used" : " · Estimated sale")));
    });
    for (const [title, group] of [["Starting XI", data.starters], ["Bench · 4", data.bench]]) {
      grid.append(element("h2", title));
      for (const player of group) {
        pair((card, move) => {
          const changed = move?.out_id === player.element_id;
          const p = changed ? move.incoming : player;
          if (changed) card.className = "new";
          const details = [p.position, p.team, money(p.cost)];
          if (Number.isFinite(p.form)) details.push("Form " + p.form);
          if (Number.isFinite(p.ppg)) details.push(p.ppg + " pts/game");
          card.append(element("strong", p.name + (changed ? " · IN" : p.captain ? " (C)" : "")),
                      element("small", details.join(" · ")));
        });
      }
    }
  }
  reset.addEventListener("click", () => {
    for (const select of selects) select.selectedIndex = 0;
    render();
  });
  main.replaceChildren(intro, controls, reset, summary, grid);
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
  appInfo:{name:"fpl-planner", version:"0.29.0"}, appCapabilities:{}}});
</script></body></html>"""
)
