# Changelog

All notable changes to this project will be documented in this file.

## [0.32.3] - 2026-12-31

- Give players on equal points the same replay rank across all three evaluation scripts. Include ties at hit thresholds and exclude players with no minutes from hits. Count missed appearances one place below the field in rank averages.
- Use paired Spearman correlations with average ranks for ties. Preserve weights when evidence is missing or constant.
- Report the captain algorithm version used for replay and the actual number of differential picks. Live scores and recommendation weights are unchanged.

## [0.32.2] - 2026-12-30

- Separate published squads and captains from next-gameweek fixture advice in the rival tracker. Remove the incorrect automatic double-margin claim.
- Skip unavailable players and blanks in rival transfer targets and differential tips. Withhold predictions if the upcoming schedule is unavailable.

## [0.32.1] - 2026-12-29

- Offer weekly reporting once during interactive Claude Desktop setup. Press Enter to decline. Existing choices are respected and automated installs stay unattended.

## [0.32.0] - 2026-12-29

- Add optional weekly participation reports with separate consent, weekly retry tokens and local controls. Default settings send no reports.
- Add a private Korean dashboard for weekly active and repeat installations. Keep local tool counts separate.
- Test the reporting client, duplicate handling, data retention and dashboard access in CI.

## [0.31.1] - 2026-12-29

- Run the accuracy audit against a saved deadline snapshot. Isolate its data and deadline clock from the live client and reject incomplete or late snapshots.

## [0.31.0] - 2026-12-29

- Ask `decision_report` for a short English or Korean recap. It returns only the draft, with separate coverage counts for captaincy, transfers and bench points.
- Keep full reports as the default. Remove automatic promotional footers from unrelated answers.

## [0.30.0] - 2026-12-29

- Reconcile projected and awarded bonus per fixture, including double gameweeks. Validate live and scout squads before returning a lineup.
- Check player identity, club, squad slots and scheduling in the accuracy audit. Use the fixture list for scout blank warnings.
- Save versioned pre-deadline component forecasts and score them separately from replays on checked results.
- Add optional local MCP usage counts with `--usage` and `--clear-usage`. Tracking is off by default.
- Separate PyPI download windows from GitHub traffic in the maintainer stats report.

## [0.29.1] - 2026-12-29

- Protect Claude Desktop settings during setup. Preserve other integrations and reject malformed, linked or concurrently edited files. Clarify installation commands.

## [0.29.0] - 2026-12-29

- Review checked gameweeks with decision_report, keeping captain multipliers separate from extra points. Preview two alternative transfers side by side in the dashboard.

## [0.28.0] - 2026-12-29

- Compare next-week captain scenarios against a single rival on published lineups. Separate weekly wins from closing the standings gap. Frequencies are illustrative and uncalibrated.

## [0.27.0] - 2026-12-29

- Evaluate pre-deadline forecasts against checked results and paired baselines. Reject duplicate IDs and invalid Free Hit lineups.

## [0.26.0] - 2026-12-29

- Add experimental position-aware point projections with scoring breakdowns and opt-in Free Hit modeling.

## [0.25.0] - 2026-12-29

- Compare two Free Hit timings with available transfers and estimated resale proceeds. Add defensive_analysis with completed-match samples and venue splits.

## [0.24.0] - 2026-12-28

- Compare Free Hit drafts against the strongest legal XI from the last permanent squad, including captaincy, resale estimates and a total budget override.
- Ignore unverified or stale community predictions and refresh expired gameweek data.
- Preserve official fixture difficulty when team strength ratings are unusable.

## [0.23.0] - 2026-12-28

- Add chip expiry checks, mini-league exposure, a squad dashboard and opt-in local deadline briefs.
- Validate squad IDs, structure and formation. Restrict personal captain picks to eligible squad members.
- Account for transfer profit, the three-player club limit, Free Hits and price-rise headroom.
- Use experimental, seeded league simulations with explicit coverage and tie handling.
- Restore deadline snapshots and reject historical evaluations without verified pre-deadline data.
- Migrate to MCP 2.x with local Streamable HTTP. Player comparison now reports sample size and observed points dispersion instead of the previous consistency proxy.

## [0.22.1] - 2026-12-28

### Fixed
- **Fresh installs from PyPI failed with `ModuleNotFoundError: No module named 'mcp.server.fastmcp'`** — the `mcp[cli]` dependency was unbounded, so pip resolved SDK 2.0.0, which removed `mcp.server.fastmcp`. Capped at `<2` until the server migrates to the 2.x `MCPServer` API (#9)

## [0.22.0] - 2026-03-23

### Fixed
- **BPS double-counting bug** — bonus points were added on top of total_points that already included confirmed bonus (e.g., Wilson showed 11 instead of 9)
- **Squad value inflation** — was summing current market prices (~104.9m) instead of using FPL API's real selling value (~99.3m)
- **Anti-hallucination guardrails** — explicit count fields, squad validation, player IDs, match confidence tiers, and enhanced MCP instructions across all tools

### Added
- **Comprehensive backtest** (`scripts/backtest_full.py`) — tests differentials, transfers, BPS accuracy, and blank-GW detection across all finished GWs
- `confirmed_bonus` and `bonus_status` fields in live points output
- `squad_valid`, `squad_value`, `bank`, `total_budget` fields in hub output

## [0.21.0] - 2026-03-23

### Added
- **Set piece intelligence** in squad scout — corners, free kicks, and penalty taker duties with ordinal rankings (1st/2nd/3rd choice) per player
- **Suspension risk tracker** in squad scout — yellow card accumulation tracking against PL thresholds (5/10/15), risk levels (high/medium/low), and ban warnings
- **GW evaluation in CI** — post-GW accuracy evaluation and audit now run automatically in the snapshot workflow
- 14 new tests for suspension risk logic

## [0.20.0] - 2026-03-23

### Added
- **Hot streak / cold streak detection** — captain picks and differentials now tag players as "hot", "cold", or "neutral" based on form vs season PPG
- **Home/away form splits** — player comparison shows avg points from last 5 home and away games with insight text
- **Captain team diversity cap** — max 2 players per team in captain picks to avoid over-concentration

## [0.19.0] - 2026-03-23

### Added
- **BPS bonus tracker** in `live_points` tool — projected bonus points per player with BPS rankings, tie-handling per FPL rules, match-level BPS breakdowns, and "on track for X bonus" / "X BPS behind bonus" messaging
- **MCPize marketplace deployment** — `mcpize.yaml` manifest for paid tier distribution
- **Smithery registry config** — `smithery.yaml` for discovery on Smithery.ai
- **Official MCP registry identifier** — `mcp-name` tag in README for registry.modelcontextprotocol.io
- **Branding** — "Powered by FPL Intelligence" in MCP instructions and hub output
- **Weekly downloads badge** on README

### Fixed
- README: removed stale `community_consensus` references, corrected tool count to 12

## [0.18.0] - 2026-03-22

### Added
- **Accuracy audit system** (`scripts/accuracy_audit.py`) — validates all MCP tools against live FPL API data, catches team assignment errors, ghost players, blank-GW leaks, injured player recommendations, and stale data
- **CI accuracy workflow** — runs Mon/Thu and on push to main, uploads audit reports as artifacts
- **Blank-GW visibility in compare tool** — player comparison now explicitly shows blank gameweeks as `"opponent": "BLANK"` with a `blank_gameweeks` field

### Fixed
- **Doubtful/suspended player filtering** — differentials, fixtures, transfers, scout, and prices now use `INJURY_STATUSES` (i/d/s/u) instead of only filtering injured/unavailable (i/u)
- **Transfer inner loop efficiency** — squad ID set computed once instead of per-candidate

## [0.17.1] - 2026-03-20

### Fixed
- **Blank-GW player exclusion** — captain picks, differentials, transfer suggestions, and fixture outlook no longer recommend players with no fixture in the current gameweek
- **Player team hallucination prevention** — added `team_full_name` to all tool outputs and MCP server instructions telling Claude to always trust API data over training knowledge for player-team assignments

## [0.17.0] - 2026-03-20

### Removed
- **`community_consensus` tool** — removed YouTube transcript-based consensus feature due to unreliable YouTube transcript API (IP blocking, rate limiting). Reduces dependencies and attack surface.
- **`youtube-transcript-api` dependency** — no longer needed

### Fixed
- **Player name matching accuracy** — consensus name extraction no longer matches inactive/departed players (e.g., Bamford with 0 minutes) or produces false positives from short names (Ba, Son, Cox)

## [0.16.0] - 2026-03-19

### Changed
- **Captain algorithm v3.0** — multiplicative fixture model replaces additive
  - Fixtures now SCALE base score instead of adding to it — a premium player with a tough fixture can now lose to a mid-tier player with an easy fixture
  - Base score compression (0.9 exponent) narrows the gap between top players so fixtures can swing picks
  - Backtest: 191→198 pts (+3.7%), now 3 pts AHEAD of Haaland baseline (was 4 behind)
  - Top 5 accuracy: 17.2%→20.7%, Top 10: 24.1%→27.6%
  - Pick diversity improved: 4 unique players vs 3 in v2.5
  - Updated weights from backtest correlation analysis (ppg 4.55→5.92, form 3.1→3.43, penalty 1.69→1.90)
- Weight optimizer BASE_WEIGHTS synced to v3.0 defaults

## [0.15.0] - 2026-03-18

### Added
- **Most-captained consensus** — captain pick output now shows who the community is most-captaining and at what %
- **Chip usage trends** — chip strategy output includes `chip_plays_by_gw` showing how many managers played each chip per GW
- **Bonus confirmation status** — live points now shows whether bonus points are confirmed or provisional (via `/event-status/` API)
- **GW context in live points** — highest score, top scorer, and points vs average for richer live analysis
- **`GET /event-status/`** — new FPL API endpoint in client for bonus finalization status

### Changed
- **Consolidated shared constants** — `POSITION_MAP` and `INJURY_STATUSES` now defined once in `app/algorithms/__init__.py` instead of duplicated across 8+ files
- **Removed deprecated `[tool.uv]`** — migrated fully to `[dependency-groups]` format in `pyproject.toml`
- **Backlog updated** — Sprint 2 and Sprint 3 items marked as complete

### Fixed
- 8 ruff lint errors in `scripts/evaluate_gw.py` (unused import, extraneous f-strings)

## [0.14.0] - 2026-03-18

### Added
- **Captain v2.5** — three new scoring signals:
  - Set-piece taker bonus (corners + direct free kicks)
  - Dream team consistency (dreamteam_count / starts)
  - FDR blend reweighted to 60% team strength / 40% raw FDR
- **Multi-GW transfer scoring** — transfer value now averages fixture difficulty over next 3 gameweeks instead of just the next one
- Backtest: 184→191 pts (+3.8%), gap to Haaland baseline closed from 11→4 pts

## [0.13.0] - 2026-03-18

### Added
- **`fpl-intelligence --setup`** — one-command auto-configuration for Claude Desktop (finds binary path, writes config, preserves existing settings)

### Changed
- **README Quick Start** — simplified from 5 steps to 4 with auto-setup replacing manual config editing

## [0.12.1] - 2026-03-17

### Fixed
- **Chip strategy bug** — manager hub reported all chips as used in the second half of the season (first-half chips reset after GW19 but weren't labeled)
- Hub now includes `chips_remaining` and marks first-half chips as "has reset"

### Changed
- **README setup guide** — full-path install instructions to prevent "Failed to spawn process" errors, expanded troubleshooting

## [0.11.0] - 2026-03-18

### Added
- **News/injury integration** — player news keywords (hamstring, suspended, unknown return, etc.) now penalise captain picks, transfer suggestions, and surface in comparison and scout reports
- **Defensive contribution scoring** — DEF/MID players get scored on `defensive_contribution_per_90` across captain, transfer, and comparison tools

### Changed
- **Captain algorithm v2.4** — weights tuned from GW1-29 backtest correlation analysis
  - ppg 3.5→4.55, form 2.8→3.1, penalty 1.5→1.69, bonus_pg 1.1→1.2
  - ep_next 1.0→0.7, xg90 1.5→1.27, xa90 1.2→1.05, def_contrib 1.2→0.84
  - Backtest: 167→184 pts (+10.2%), gap to Haaland baseline closed from 28→11 pts
  - Top 3 accuracy doubled (3.4%→6.9%), Top 10 accuracy 17.2%→24.1%
- Rolling weight optimizer BASE_WEIGHTS synced to v2.4 defaults

## [0.10.0] - 2026-03-17

### Fixed
- **Chip strategy completely rewritten** — v2 algorithm uses multi-chip sequencing instead of scoring each chip independently
  - WC→BB combo: Wildcard placed 1 GW before Bench Boost to rebuild squad for mega DGW
  - BB heavily weighted toward confirmed DGW team count (mega DGW with 12 teams dominates)
  - FH heavily weighted toward BGW blank team count (BGW with 16 teams blanking → FH essential)
  - TC targets DGWs where premium captain plays twice
  - Constraint solver ensures no two chips in same GW
  - Previous v1 scored chips independently and recommended wrong sequence (WC33 instead of community consensus WC32→BB33→FH34→TC36)
- **Captain algorithm v2.3** — normalized scoring fixes "always picks same player" bug
  - All factors normalized to 0-1 scale before weighting (PPG, form, xG/xA, ICT, etc.)
  - Fixture-dependent factors (FDR, home/away) now actually differentiate picks across GWs
  - v2.2 picked B.Fernandes 29/29 GWs; v2.3 picks from 6 different players based on matchups
  - Backtest: Top 5 hit rate 10.3%→17.2%, total captain points 166→192, nearly matches "always Haaland" baseline
  - Weights updated from backtest GW1-29: fdr 2.0→3.0, home 2.0→3.0, ppg 3.0→3.5, xg90 2.0→1.5

## [0.9.0] - 2026-03-17

### Added
- Team strength blending — fixture difficulty now uses FPL's dynamic `strength_attack_home/away` fields (updated weekly) instead of relying solely on static FDR ratings. Affects all tools: captain, transfers, fixtures, differentials, chips, rivals, league analyzer.
- `xGC/90` (expected goals conceded per 90) for defenders and goalkeepers in player comparison
- `ep_next` (FPL expected points) shown in player comparison output

### Fixed
- Auto-sub logic now follows FPL rules: GKP can only sub for GKP, outfield subs follow bench order, prevents GKP subbing for outfield players
- Fixture outlook now uses blended difficulty scores instead of raw FDR

## [0.8.1] - 2026-03-17

### Added
- `ep_next` (FPL's own expected points prediction) integrated into captain scoring algorithm (v2.2)
- Blank GW warning in captain pick reasoning — "NO FIXTURE this GW — do not captain"
- FPL expected points shown in captain pick stats output
- Budget disclaimer in transfer suggestions — warns that FPL selling prices may differ
- `scripts/stats_snapshot.py` — daily PyPI download + GitHub metrics tracker

### Fixed
- Captain `bonus_per_game` now uses starts instead of 90s played (more accurate denominator)

## [0.8.0] - 2026-03-17

### Added
- `league_analyzer` MCP tool — predict who will win a mini-league
  - Win probability for each top manager based on points gap, squad quality, chips remaining, momentum, team value, and injuries
  - Only requires league ID — no team ID needed
  - Narrative insights: title race closeness, chip advantages, hot streaks, injury concerns

## [0.7.1] - 2026-03-17

### Fixed
- Rival tracker GW bug — now plans for next gameweek when current GW fixtures are finished
- Ruff lint/format errors in test files

### Changed
- Reorganized repo — moved internal docs (BACKLOG, PLAN, MARKETING_*) to `docs/`
- Updated CLAUDE.md with current project structure, tools, and algorithm
- Updated CONTRIBUTING.md with lint/format instructions
- Updated SECURITY.md supported versions to 0.7.x

## [0.7.0] - 2026-03-16

### Added
- `rival_tracker` MCP tool — mini-league rival intelligence (Sprint 1)
  - League standings with point gaps and rank changes
  - Squad comparison: differentials (players you have vs they don't)
  - Rival captain picks revealed
  - Rival weakness detection (injuries, blank GWs, poor form, tough fixtures)
  - Transfer prediction engine: predicts rival's likely next moves
  - Counter-strategy suggestions to overtake rivals
- New FPL API endpoints: league standings, manager transfers, manager info
- Product backlog (`BACKLOG.md`) with 6-sprint development roadmap

## [0.6.0] - 2026-03-16

### Fixed
- FPL API 403 errors — User-Agent header changed from `x402-fpl-api/1.0` to browser-like string, fixing blocked requests for many users

### Added
- Troubleshooting section in README (FPL API 403s, Claude Desktop sandbox, install issues)
- Product backlog (`BACKLOG.md`) with 6-sprint development roadmap

## [0.5.0] - 2026-03-16

### Added
- DGW/BGW prediction engine — detects postponed fixtures (`event: null`) from FPL API to predict future Double Gameweeks
- Community intelligence scraper (`dgw_intel.py`) — scrapes premierleague.com and AllAboutFPL for confirmed/predicted DGW and BGW data
- Team alias matching for 20+ PL teams (handles "Man City", "Spurs", "Wolves", etc.)
- Predicted DGW data merged into chip strategy scoring (TC, BB, FH all benefit)
- `pending_dgws` section in chip strategy output — shows teams with postponed fixtures and likely DGW gameweeks
- `community_intel` section in chip strategy output — shows scraped DGW/BGW predictions with sources
- 43 new tests for DGW prediction and community intel scraping

### Fixed
- Chip strategy no longer recommends Triple Captain in non-DGW weeks when upcoming DGWs are likely
- Triple Captain scoring now boosts players on teams with predicted DGWs (1.6x multiplier)
- Bench Boost scoring factors in predicted DGWs for bench players

## [0.4.0] - 2026-03-16

### Added
- MCP server instructions for better Claude tool routing
- "USE THIS WHEN" guidance in all 11 tool descriptions
- MCP resources: `fpl://status` (gameweek/deadline info), `fpl://teams` (all 20 PL teams)
- `isError` flag on all tool failures (MCP best practice — lets Claude self-correct)
- Input validation at MCP boundary (team_id, gameweek, position, player names)
- GitHub Actions CI (pytest on Python 3.12 + 3.13, ruff lint + format)
- GitHub Actions publish workflow (auto-publish to PyPI on release)
- Issue templates, PR template, CONTRIBUTING.md, SECURITY.md, CHANGELOG.md
- Dependabot for automated dependency updates
- ruff linter + formatter configuration

### Fixed
- Transaction status verification — reject reverted on-chain transactions (status != 1)
- Transaction hash format validation (0x + 64 hex chars)
- SQLite WAL mode for better async concurrency
- Payment error messages no longer leak internal amounts
- CORS now configurable via `CORS_ORIGINS` env var (was hardcoded wildcard)
- CORS allowed headers restricted to `X-Payment` only
- FPL API retry logic (2 retries with exponential backoff)
- Web3 RPC provider timeout (15s, was unlimited)
- TEST_MODE startup guard — refuses to start with mainnet RPC
- MCP error responses no longer leak exception details
- HTTP API gameweek validation (1-38) and max_ownership validation (0.1-100)
- All Python files formatted consistently with ruff

### Changed
- README rewritten with Quick Start flow, example prompts, How It Works section

## [0.3.0] - 2026-03-16

### Added
- `squad_scout` tool — deep analysis using FPL's hidden data fields (ep_next, set piece duties, suspension risks)
- `is_hit_worth_it` tool — projects whether a -4 point hit is worth it over N gameweeks
- `chip_strategy` tool — recommends optimal gameweek for each unused chip
- `player_comparison` tool — head-to-head compare 2-4 players with fuzzy name matching
- MCP prompt templates (5 prompts for Claude Desktop's prompt selector)
- MCP resources (`fpl://status`, `fpl://teams`) for context without tool calls
- Server instructions for better Claude routing
- Input validation on all MCP tools with `isError` flag
- FPL API retry logic (2 retries with exponential backoff)
- GitHub Actions CI (pytest on Python 3.12 + 3.13)
- GitHub Actions publish workflow (auto-publish on release)
- Issue templates, PR template, CONTRIBUTING.md
- Dependabot configuration

### Fixed
- Half-season chip reset — FPL resets all chips after GW19, now correctly detected
- Captain scoring weights v2.1 — backtest-tuned (PPG x3.0, form x2.5, FDR x2.0)
- CORS configuration — now configurable via `CORS_ORIGINS` env var
- Transaction status verification — reject reverted on-chain transactions
- Payment error messages no longer leak internal amounts

## [0.2.1] - 2026-03-15

### Fixed
- Chip detection bug — all chips showing as used in second half of season

## [0.2.0] - 2026-03-15

### Added
- `fpl_manager_hub` tool — full team analysis with auto-detected bank/transfers/chips
- `live_points` tool — live scores during active gameweeks
- Backtest script for captain pick accuracy measurement
- MIT License

## [0.1.0] - 2026-03-14

### Added
- Initial release
- `captain_pick`, `differential_finder`, `fixture_outlook`, `price_predictions`, `transfer_suggestions` tools
- x402 payment protocol with USDC on Base
- FPL API client with in-memory caching
- SQLite replay protection for payment verification
