# FPL Intelligence — Fantasy Premier League MCP server

[![PyPI version](https://img.shields.io/pypi/v/fpl-intelligence)](https://pypi.org/project/fpl-intelligence/)
[![CI](https://github.com/dohyung1/x402-fpl-api/actions/workflows/ci.yml/badge.svg)](https://github.com/dohyung1/x402-fpl-api/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![MCP](https://img.shields.io/badge/MCP-compatible-green.svg)](https://modelcontextprotocol.io)
[![Downloads](https://img.shields.io/pypi/dw/fpl-intelligence)](https://pypistats.org/packages/fpl-intelligence)

[FPL Intelligence](https://fplintelligence.pages.dev/) is a free, read-only FPL MCP server for Claude Desktop and other compatible clients. Use your last published squad to compare captains, transfers and chip timing. No FPL password or API key is required.

[Find your FPL team ID](https://fplintelligence.pages.dev/fpl-team-id) · [Compare Free Hit weeks](https://fplintelligence.pages.dev/free-hit) · [Analyze mini-league rivals](https://fplintelligence.pages.dev/mini-league)

<!-- mcp-name: io.github.dohyung1/fpl-intelligence -->

[![FPL Intelligence MCP server](https://glama.ai/mcp/servers/dohyung1/x402-fpl-api/badges/card.svg)](https://glama.ai/mcp/servers/dohyung1/x402-fpl-api)

## Quick Start

### Step 1 — Install

Requires [Python 3.12+](https://www.python.org/downloads/). For isolated installs, follow the [macOS and Windows setup guide](https://fplintelligence.pages.dev/setup).

```bash
python3 -m pip install --upgrade fpl-intelligence
```

Run this in Terminal from any folder. On Windows, use `py -m pip` in place of `python3 -m pip`.

### Step 2 — Connect to Claude Desktop

```bash
fpl-intelligence --setup
```

Setup asks once about [optional weekly reporting](#optional-weekly-reporting). Press **Enter** to skip it or type **y** to participate. Both choices give you all features.

### Step 3 — Restart Claude Desktop

Quit (**Cmd+Q** on macOS) and reopen. Look for `fpl` under the MCP servers icon (hammer icon).

### Step 4 — Ask Claude anything about FPL

> "Analyze my FPL team **YOUR_TEAM_ID** — who should I captain, who should I transfer in, and when should I use my chips?"

That's it. The server uses your last published squad. It estimates free transfers from public history and cannot see changes made since the deadline.

### Where's my team ID?

Go to [fantasy.premierleague.com](https://fantasy.premierleague.com) → click **Points** → grab the number from the URL:

```
https://fantasy.premierleague.com/entry/YOUR_TEAM_ID/event/30
```

Your league ID is in the mini-league URL:

```
https://fantasy.premierleague.com/leagues/YOUR_LEAGUE_ID/standings/c
```

## Tools

| Tool | What it does |
|---|---|
| `fpl_manager_hub` | Full personalized analysis — captain, transfers, differentials, fixtures, price risks |
| `captain_pick` | Top 5 captain picks scored by form, xG, fixtures, and ICT index |
| `transfer_suggestions` | Who to bring in and ship out based on your squad and budget |
| `player_comparison` | Head-to-head compare 2-4 players across every metric |
| `is_hit_worth_it` | Should you take a -4? Projects net points over N gameweeks |
| `chip_strategy` | Compare two Free Hit timings including free transfers in the other week. Override the history estimate with `free_transfers` (0–5). Pass total funds including bank as `free_hit_budget_m` if known. |
| `chip_deadlines` | Chips at risk of expiring, deadlines in UK time and UTC, and Free Hit cooldowns |
| `league_exposure` | See who gains on each player point using published captain and bench multipliers |
| `fpl_dashboard` | View your XI and bench, then compare two alternative single transfers side by side in compatible MCP Apps clients |
| `differential_finder` | Hidden gems outperforming their ownership |
| `defensive_analysis` | Compare club clean sheets, goals conceded, home and away splits and upcoming opponents’ last five results |
| `fixture_outlook` | Teams ranked by upcoming fixture difficulty |
| `price_predictions` | Indicators of potential price changes |
| `live_points` | Live score, projected bonus, auto-sub scenarios |
| `decision_report` | Review captain points, chips, bench returns and transfer costs for up to 10 checked weeks |
| `rival_battle` | Test captain choices against one rival using fixed published lineups and 10,000 illustrative simulations |
| `rival_tracker` | Spy on mini-league rivals — differentials, weaknesses, predicted moves |
| `league_analyzer` | Experimental title simulations with coverage and uncertainty notes |
| `squad_scout` | Deep scout using FPL's hidden data — ep_next, set pieces, suspension risks |

## Make a weekly recap

> “Use decision_report for TEAM_ID over the last five checked gameweeks with recap_language set to en. Show only the draft.”

> “내 팀 TEAM_ID의 최근 확정 5주를 decision_report로 정리해 줘. recap_language는 ko로 설정하고 카톡에 붙여넣을 문구만 보여 줘.”

Each line shows how many weeks had usable data. The draft leaves out names and team IDs and does not post anywhere. Your MCP client still sees the team ID you enter. Check the text before sharing. Omit `recap_language` for the full report.

## Try it with your team

Replace TEAM_ID and LEAGUE_ID with this season’s IDs.

- “Use chip_deadlines for TEAM_ID. What expires if I wait a week? Can I Free Hit either side of the reset?”
- “Everyone in LEAGUE_ID owns my captain. For TEAM_ID, whose goals actually help me catch up?”
- “Open fpl_dashboard for TEAM_ID. Show me one transfer I can still afford after a £0.1m price rise. Flag any uncertain selling price.”
- “Compare my two best captain options for TEAM_ID. Give me one reason to go against the favourite.”
- “Run decision_report for TEAM_ID. How many extra points did my captains add over the last five checked gameweeks? Show missing results separately.”
- “Use rival_battle for TEAM_ID in league LEAGUE_ID. How often do I win the week versus finish ahead of my closest rival? Explain what could change.” The model uses the first standings page and holds transfers and chips fixed. These scenarios are uncalibrated.
- “Run league_analyzer for LEAGUE_ID. How much of the league did you cover, and which assumptions matter most?”

## How to read the results

Try “Compare my Free Hit options using projection_model set to components.” The default remains form. The experimental model estimates minutes and points by scoring category. Compare routes within the same model. Captain rankings use a separate score, and the risk index is a heuristic, not a probability. Player comparisons also show a separate forecast using recent match history.

Public picks reflect the last published deadline. Pending transfers, current chip activations and exact selling prices may be private. An upper-bound budget can overstate what you can spend. Verify funds in FPL before committing.

League exposure covers up to 50 managers on the first standings page. A player owned by everyone and captained by half has 150% effective ownership if the rest start them normally. The personal swing compares your multiplier with the other sampled managers’ average. Unpublished and invalid squads are excluded. Live substitutions can change these figures.

Title simulations are experimental. They use historical scores, the published squad and estimated chip gains. Results apply only to the managers modeled. They do not simulate future transfers or correlated player outcomes.

### Checking forecast accuracy

Run `uv run python scripts/evaluate_projections.py --refresh` to fetch checked results for saved pre-deadline snapshots. Omit the flag for offline scoring. The gameweek workflow saves the same report to its history artifact. Compare mean absolute error and signed bias against each baseline on matching player-weeks, including non-appearances. Empty metrics mean results are pending or unavailable.

The `frozen` section scores the component forecasts saved before each deadline and shows the package version for each week. Compare those forecasts with points per game and FPL's `ep_next`. A positive error reduction means the model made smaller errors. Older snapshots without forecasts only contribute to the replay using today's model.

### Reproduce a tool result offline

From a source checkout, run `uv run python scripts/accuracy_audit.py --snapshot data/snapshots/2026/gw_18.json` with the path to your saved pre-deadline snapshot. This checks captain picks, differentials, fixture outlook and price predictions against the same player and fixture data. It skips tools that need manager records or player histories, makes no live requests and leaves live audit reports unchanged. The checks detect inconsistent output. They do not measure future returns.

## Optional weekly reporting

**Off by default.** Installing, upgrading, connecting a client and enabling local usage counts leave reporting off. All features work without it. Interactive `--setup` asks once per home directory and only `y` or `yes` opts you in. An empty local reporting table remembers a refusal. Setup skips the question in CI, with redirected input or output, or with `DO_NOT_TRACK=1`. Review your choice with `fpl-intelligence --telemetry status`.

- To participate, run `fpl-intelligence --telemetry on` and restart your MCP client.
- To stop and clear the local reporting state, run `fpl-intelligence --telemetry off`. A report already in flight may finish. Existing aggregate counts remain.
- Setting `DO_NOT_TRACK=1` in the MCP process suppresses reporting while set. The preference is shared by processes using the same home directory. Avoid opting in on shared servers.

After a successful MCP tool call, an opted-in installation sends a weekly report to `https://fpl-weekly.dohyung1.workers.dev/v1/weekly`. The three fields are the UTC ISO week, whether last week's report was acknowledged, and a fresh random token for that week. A failed send can retry up to three times on later successful calls with the same token. No tool name, prompt, response, FPL ID, email, persistent installation ID or device fingerprint is included. The local consent flag, week and retry state live in `~/.fpl-intelligence/telemetry.sqlite3`.

The collector keeps weekly counts and a week-specific token digest for deduplication. Daily cleanup removes older weeks' digests and retains 13 weeks of totals. It does not write IP addresses to the database. Worker request logging is disabled. Cloudflare processes network metadata including IP addresses, and [infrastructure backups](https://developers.cloudflare.com/d1/reference/time-travel/) can outlive deletion. See [Cloudflare's privacy policy](https://www.cloudflare.com/privacypolicy/). Questions can go to fplintelligence@proton.me.

The dashboard is private. Its retention estimate divides repeat reports by the previous week's active reports. Missed reports, reinstalls, shared machines and opt-in bias affect this estimate. It cannot identify individual people.

## Optional local features

### Check your own MCP usage

Usage tracking is off by default. Set `FPL_USAGE_STATS=1` in the server process or add `"env": {"FPL_USAGE_STATS": "1"}` to your existing FPL server entry and restart the client. Keep any other environment variables in that entry.

Run `fpl-intelligence --usage` for a 28-day report, including the last two seven-day windows. Run `fpl-intelligence --clear-usage` to clear the counters. Remove the setting and restart to stop recording.

Only UTC dates, tool names and call and success counts are stored in `~/.fpl-intelligence/usage.sqlite3`. The next recorded call removes days outside the window. No arguments, team IDs or responses are recorded. These counters stay on your device, independent of the optional weekly report. Repeat activity counts calls on this installation and cannot identify returning users.

### Other options

- Run `fpl-intelligence --http` to serve Streamable HTTP at `http://127.0.0.1:8000/mcp` on your computer. The default transport remains stdio.
- Run `fpl-intelligence --briefing TEAM_ID` from your local scheduler hourly. It saves one private JSON file under `~/.fpl-intelligence/briefings/` during the 24 hours before each deadline. It does nothing outside that window. No scheduler is installed automatically.
- The dashboard falls back to text when a client cannot display MCP Apps. It previews moves only.

## Data sources

FPL Intelligence reads the [FPL API](https://fantasy.premierleague.com/api/bootstrap-static/) with short-lived caches. See the [community Postman collection](https://www.postman.com/fplassist/fpl-assist/collection/zqlmv01/fantasy-premier-league-api?sideView=agentMode). Chip analysis can also consult public fixture articles. Your MCP client receives the tool results.

### Install from Source

```bash
git clone https://github.com/dohyung1/x402-fpl-api.git
cd x402-fpl-api
uv sync
```

Then use the **full absolute path** to `uv` and the repo in your Claude Desktop config:

```json
{
  "mcpServers": {
    "fpl": {
      "command": "/full/path/to/uv",
      "args": ["run", "--directory", "/full/path/to/x402-fpl-api", "mcp_server.py"]
    }
  }
}
```

> Find your `uv` path with `which uv` (e.g. `/Users/you/.cargo/bin/uv`).

## Troubleshooting

<details>
<summary><strong>FPL API calls are blocked / 403 errors</strong></summary>

The FPL API blocks requests that don't look like they come from a browser.

**Test if the API is reachable:**

```bash
curl -s -o /dev/null -w "%{http_code}" \
  -H "User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)" \
  https://fantasy.premierleague.com/api/bootstrap-static/
```

Returns `200`? The API works — the issue is likely Claude Desktop's sandbox (see below). Returns `403`? Your network is blocking it.

**Claude Desktop sandbox:** Claude Desktop may prompt you to approve network access to `fantasy.premierleague.com`. If you dismissed this, restart Claude Desktop and watch for the prompt. Check logs at `~/Library/Logs/Claude/` (macOS).

**VPN / corporate network:** Some networks block `*.premierleague.com`. Try disconnecting from VPN or switching to a personal network.

**FPL API downtime:** The API goes down around deadline time and between seasons (June-July). Test in your browser: [fantasy.premierleague.com/api/bootstrap-static/](https://fantasy.premierleague.com/api/bootstrap-static/)

</details>

<details>
<summary><strong>Server won't start / "Failed to spawn process" / command not found</strong></summary>

First try re-running the auto-setup:

```bash
fpl-intelligence --setup
```

If that doesn't work, set it up manually:

**Step 1 — Find the binary:**

```bash
find ~ -name "fpl-intelligence" -type f 2>/dev/null
```

**Step 2 — Use the full path in your config:**

```json
{
  "mcpServers": {
    "fpl": {
      "command": "/full/path/to/fpl-intelligence"
    }
  }
}
```

**Step 3 — Make sure you're editing the right config file:**

```bash
# macOS — open the file directly
open ~/Library/Application\ Support/Claude/claude_desktop_config.json

# Windows
notepad %APPDATA%\Claude\claude_desktop_config.json
```

**Step 4 — Fully quit and reopen Claude Desktop** (Cmd+Q on macOS, not just close the window).

**Still not working?** Check Claude Desktop's logs for errors:
- **macOS:** `~/Library/Logs/Claude/`
- **Windows:** `%APPDATA%\Claude\logs\`

**Python version error:** Requires Python 3.12+. Check with `python3 --version`.

</details>

<details>
<summary><strong>Invalid team_id errors</strong></summary>

Use your FPL team ID (a number like `123456`), not your username. Find it at [fantasy.premierleague.com](https://fantasy.premierleague.com) → **Points** → check the URL.

</details>

<details>
<summary><strong>Still stuck?</strong></summary>

[Open an issue](https://github.com/dohyung1/x402-fpl-api/issues) with your OS, Python version, the error message, and the output of the curl test above.

</details>

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines.

## License

[MIT](LICENSE)
