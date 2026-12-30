"""
x402 FPL Intelligence -- MCP Server

Exposes all FPL intelligence endpoints as MCP tools that Claude,
Cursor, Windsurf, and any MCP-compatible agent can call directly.

No payment required through MCP (free tier).
Agents get the same intelligence as the paid HTTP API.

Usage:
  # Run directly
  uv run mcp_server.py

  # Or add to Claude Desktop config:
  # {
  #   "mcpServers": {
  #     "fpl": {
  #       "command": "uv",
  #       "args": ["run", "--directory", "/path/to/x402-fpl-api", "mcp_server.py"]
  #     }
  #   }
  # }
"""

import argparse
import asyncio
import logging
import os
from typing import Literal

from mcp.server import MCPServer, MethodMiddleware

from app import telemetry
from app.dashboard import PUBLIC_FPL_READ, register_dashboard

logger = logging.getLogger("fpl-intelligence")


def _successful(result) -> bool:
    payload = getattr(result, "structured_content", None)
    if not isinstance(payload, dict):
        payload = {}
    return not (getattr(result, "is_error", False) or payload.get("isError") or payload.get("error"))


class WeeklyReport(MethodMiddleware):
    """Report a successful external call without passing the name, arguments or result."""

    async def on_call_tool(self, ctx, params, call_next):
        result = await call_next(ctx, params)
        if _successful(result):
            try:
                await telemetry.report_success()
            except Exception:
                # Do not log errors or let reporting interfere with MCP responses.
                pass
        return result


class LocalUsage(MethodMiddleware):
    """Count external tool calls only. Nested Python calls and discovery are not usage."""

    async def on_call_tool(self, ctx, params, call_next):
        from app import usage

        success = False
        try:
            result = await call_next(ctx, params)
            success = _successful(result)
            return result
        finally:
            try:
                await asyncio.to_thread(usage.record, params.name, success)
            except Exception:
                # Never change MCP results or echo tool parameters on a metrics failure.
                logger.debug("Local usage counters unavailable")


def _middleware():
    handlers = []
    if os.getenv("FPL_USAGE_STATS") == "1":
        handlers.append(LocalUsage())
    if telemetry.enabled():
        handlers.append(WeeklyReport())
    return handlers


mcp = MCPServer(
    "FPL Intelligence",
    middleware=_middleware(),
    instructions=(
        "You are an expert Fantasy Premier League analyst. "
        "Use these tools to answer FPL questions with data-backed recommendations. "
        "Start with fpl_manager_hub for a full team analysis, or use individual tools "
        "for specific questions. Always explain your reasoning in plain English.\n\n"
        "CRITICAL DATA RULES — follow these to avoid errors:\n\n"
        "1. PLAYER TEAMS: Player team assignments change every transfer window. "
        "ALWAYS use the 'team' and 'team_full_name' fields returned by these tools. "
        "NEVER rely on your training data for which team a player plays for. "
        "If data is missing, stale or contradictory, disclose the limitation. Never infer unpublished moves.\n\n"
        "2. COUNTING: Tool outputs include explicit count fields (num_picks, num_starters, "
        "squad_size, etc.). ALWAYS use these counts instead of counting list items yourself. "
        "A valid FPL squad has exactly 11 starters and 4 bench players (15 total). "
        "If squad_valid is false, warn the user about data issues.\n\n"
        "3. PLAYER IDENTITY: Use the player 'id' field (element_id) as the unique identifier, "
        "not the player name. Two players can share similar names. When referencing players, "
        "always include their team to disambiguate (e.g., 'Salah (LIV)' not just 'Salah').\n\n"
        "4. BLANK GAMEWEEKS: Some teams have no fixture in certain GWs. "
        "These players are excluded from recommendations. If a user asks about a player "
        "who blanks, clearly state they have no fixture.\n\n"
        "5. MATCH CONFIDENCE: Player comparison includes a 'match_confidence' field "
        "showing how the name was matched (exact, starts_with, contains, full_name). "
        "If confidence is not 'exact', mention this to the user.\n\n"
        "6. SHARING: When a user asks for a decision recap to share, use decision_report with "
        "recap_language and show only the returned recap. Do not append team IDs, names, or links."
    ),
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _error(message: str) -> dict:
    """Return a structured error dict that MCP clients can detect via isError."""
    return {"isError": True, "error": message}


def _validate_team_id(team_id: int) -> str | None:
    """Return an error message if team_id is invalid, else None."""
    if type(team_id) is not int or team_id < 1 or team_id > 20_000_000:
        return "Invalid team_id. Must be a positive integer (find it in your FPL URL: fantasy.premierleague.com/entry/YOUR_ID/event/...)."
    return None


def _validate_league_id(league_id: int) -> str | None:
    """Return an error message if league_id is invalid, else None."""
    if type(league_id) is not int or league_id < 1:
        return "Invalid league_id. Find it in your mini-league URL: fantasy.premierleague.com/leagues/LEAGUE_ID/standings/c"
    return None


def _validate_gameweek(gw: int | None) -> str | None:
    """Return an error message if gameweek is out of range, else None."""
    if gw is not None and (type(gw) is not int or gw < 1 or gw > 38):
        return "Invalid gameweek. Must be between 1 and 38."
    return None


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def captain_pick(gameweek: int | None = None) -> dict:
    """
    Get top 5 captain recommendations for a given FPL gameweek.

    USE THIS WHEN the user asks: "Who should I captain?", "Best captain this week?",
    "Captain Salah or Haaland?", or any captain-related question.

    Each pick is scored by xG/90, xA/90, form, points per game, home advantage,
    fixture difficulty, ICT index, bonus rate, penalty duties, and minutes certainty.
    Includes human-readable reasoning for each recommendation.

    Args:
        gameweek: Gameweek number (1-38). Defaults to next gameweek if not specified.
    """
    if err := _validate_gameweek(gameweek):
        return _error(err)
    try:
        from app.algorithms.captain import get_captain_picks

        return await get_captain_picks(gameweek=gameweek)
    except Exception:
        logger.exception("captain_pick failed")
        return _error("Failed to get captain picks. The FPL API may be temporarily unavailable — try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def differential_finder(
    max_ownership_pct: float = 10.0,
    gameweek: int | None = None,
) -> dict:
    """
    Find underowned FPL players who are outperforming their ownership percentage.

    USE THIS WHEN the user asks: "Find me a differential", "Who are the hidden gems?",
    "Low-owned players performing well?", or wants to climb the rankings with unique picks.

    Args:
        max_ownership_pct: Only include players owned by fewer than this percentage. Default 10%.
        gameweek: Gameweek number (1-38). Defaults to next gameweek if not specified.
    """
    if err := _validate_gameweek(gameweek):
        return _error(err)
    if max_ownership_pct < 0.1 or max_ownership_pct > 100:
        return _error("max_ownership_pct must be between 0.1 and 100.")
    try:
        from app.algorithms.differentials import get_differentials

        return await get_differentials(max_ownership_pct=max_ownership_pct, gameweek=gameweek)
    except Exception:
        logger.exception("differential_finder failed")
        return _error("Failed to find differentials. The FPL API may be temporarily unavailable — try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def fixture_outlook(
    gameweeks_ahead: int = 5,
    position: str | None = None,
) -> dict:
    """
    Rank all 20 Premier League teams by upcoming fixture difficulty.

    USE THIS WHEN the user asks: "Who has easy fixtures?", "Which teams to target?",
    "Best defenders to buy for the next 5 weeks?", or any fixture-planning question.

    Args:
        gameweeks_ahead: How many gameweeks to look ahead (1-10). Default 5.
        position: Filter players by position: GKP, DEF, MID, or FWD. Optional.
    """
    gameweeks_ahead = max(1, min(10, gameweeks_ahead))
    if position and position.upper() not in ("GKP", "DEF", "MID", "FWD"):
        return _error("Position must be one of: GKP, DEF, MID, FWD.")
    try:
        from app.algorithms.fixtures import get_fixture_outlook

        return await get_fixture_outlook(gameweeks_ahead=gameweeks_ahead, position=position)
    except Exception:
        logger.exception("fixture_outlook failed")
        return _error("Failed to get fixture outlook. The FPL API may be temporarily unavailable — try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def defensive_analysis(gameweek: int | None = None) -> dict:
    """Compare club defences for an FPL gameweek, defaulting to the next deadline.

    Return goals conceded, clean sheets, venue splits, recent results and opponent
    scoring with sample sizes. Historical clean-sheet rates are not forecasts.
    Show every opponent for doubles and exclude blanks from recommendations.
    """
    if err := _validate_gameweek(gameweek):
        return _error(err)
    try:
        from app.algorithms.defence import get_defensive_analysis

        return await get_defensive_analysis(gameweek)
    except Exception:
        logger.exception("Defensive analysis failed")
        return _error("Could not verify the fixture history for defensive analysis.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def price_predictions() -> dict:
    """
    Predict which FPL players are likely to rise or fall in price tonight.

    USE THIS WHEN the user asks: "Who's about to rise in price?", "Should I make my
    transfer now before prices change?", "Price change predictions?", or any price-related question.

    Buy before a rise to gain free team value. Sell before a fall to avoid losing value.
    """
    try:
        from app.algorithms.prices import get_price_predictions

        return await get_price_predictions()
    except Exception:
        logger.exception("price_predictions failed")
        return _error("Failed to get price predictions. The FPL API may be temporarily unavailable — try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def transfer_suggestions(
    team_id: int,
    free_transfers: int = 1,
    bank: float = 0.0,
) -> dict:
    """
    Get transfer recommendations for a specific FPL team.

    USE THIS WHEN the user asks: "Who should I transfer in/out?", "Best transfers this week?",
    "How to improve my team?". Prefer fpl_manager_hub for a full analysis instead.

    Args:
        team_id: FPL team ID (the number in your FPL URL).
        free_transfers: Number of free transfers available (1 to 5). Default 1.
        bank: Money in the bank in millions (e.g. 1.5 means 1.5m). Default 0.0.
    """
    if err := _validate_team_id(team_id):
        return _error(err)
    try:
        from app.algorithms.transfers import get_transfer_suggestions

        return await get_transfer_suggestions(
            team_id=team_id,
            free_transfers=max(1, min(5, free_transfers)),
            bank_m=max(0.0, bank),
        )
    except Exception:
        logger.exception("transfer_suggestions failed")
        return _error("Failed to get transfer suggestions. Check that the team ID is correct and try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def player_comparison(player_names: list[str], gameweeks_ahead: int = 5) -> dict:
    """
    Compare 2-4 FPL players head-to-head across all key metrics.

    USE THIS WHEN the user asks: "Salah vs Palmer?", "Compare Haaland and Watkins",
    "Which midfielder should I pick?", or any player comparison question.

    Names are fuzzy-matched — partial names like "Salah" or "Palmer" work fine.
    Returns form, xG/90, xA/90, ICT, PPG, cost, ownership, captain score,
    upcoming fixtures, transfer momentum, and a verdict.

    Args:
        player_names: List of 2-4 player names to compare (e.g., ["Salah", "Palmer", "Saka"]).
        gameweeks_ahead: How many gameweeks of fixtures to include (1-10). Default 5.
    """
    if not player_names or len(player_names) < 2:
        return _error("Provide at least 2 player names to compare (max 4).")
    if len(player_names) > 4:
        return _error("Can compare at most 4 players at once.")
    try:
        from app.algorithms.compare import compare_players

        return await compare_players(
            player_names=player_names,
            gameweeks_ahead=max(1, min(10, gameweeks_ahead)),
        )
    except Exception:
        logger.exception("player_comparison failed")
        return _error("Failed to compare players. Check the player names and try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def live_points(team_id: int) -> dict:
    """
    Get live points for a specific FPL team during an active gameweek.

    USE THIS WHEN the user asks: "How's my team doing?", "Live score?",
    "Am I getting any bonus points?", "Any auto-subs?". Only useful during
    an active gameweek when matches are being played or have just finished.

    Args:
        team_id: FPL team ID (the number in your FPL URL).
    """
    if err := _validate_team_id(team_id):
        return _error(err)
    try:
        from app.algorithms.live import get_live_points

        return await get_live_points(team_id=team_id)
    except Exception:
        logger.exception("live_points failed")
        return _error("Failed to get live points. Check that the team ID is correct and try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def fpl_manager_hub(
    team_id: int,
    gameweeks_ahead: int = 5,
) -> dict:
    """
    Complete FPL intelligence report for a manager's team. THIS IS THE BEST STARTING POINT.

    USE THIS FIRST when the user provides their team ID or asks for a full analysis.
    It auto-detects bank balance, free transfers, chips, and squad — then runs ALL
    analyses in parallel: captain pick, transfers, fixtures, differentials, price risks,
    and squad health.

    The user only needs to provide their team ID (the number in their FPL URL:
    fantasy.premierleague.com/entry/TEAM_ID/event/...).

    Args:
        team_id: FPL team ID from the manager's FPL URL.
        gameweeks_ahead: How many gameweeks to look ahead for fixture analysis (1-10). Default 5.
    """
    if err := _validate_team_id(team_id):
        return _error(err)
    gameweeks_ahead = max(1, min(10, gameweeks_ahead))

    try:
        return await _fpl_manager_hub_impl(team_id, gameweeks_ahead)
    except Exception:
        logger.exception("fpl_manager_hub failed for team %s", team_id)
        return _error(f"Failed to analyze team {team_id}. Check that the team ID is correct and try again.")


async def _fpl_manager_hub_impl(team_id: int, gameweeks_ahead: int) -> dict:
    from app.algorithms.captain import get_captain_picks
    from app.algorithms.differentials import get_differentials
    from app.algorithms.fixtures import get_fixture_outlook
    from app.algorithms.prices import get_price_predictions
    from app.algorithms.transfers import get_transfer_suggestions
    from app.fpl_client import (
        get_bootstrap,
        get_current_gameweek,
        get_fixtures,
        get_manager_status,
        get_next_gameweek,
        get_team_history,
        get_team_picks,
    )

    # Fetch base data to get manager status
    bootstrap, fixtures = await asyncio.gather(get_bootstrap(), get_fixtures())
    current_gw = get_current_gameweek(bootstrap)
    next_gw = get_next_gameweek(bootstrap)

    # Auto-detect manager status + fetch picks and history in parallel
    manager_status, picks_data, history_data = await asyncio.gather(
        get_manager_status(team_id, bootstrap),
        get_team_picks(team_id, current_gw),
        get_team_history(team_id),
    )

    from datetime import UTC, datetime

    from app.algorithms.deadline import chip_capacity
    from app.algorithms.validation import validate_squad

    players_by_id = {p["id"]: p for p in bootstrap["elements"]}
    teams_by_id = {t["id"]: t for t in bootstrap["teams"]}
    violations = validate_squad(picks_data.get("picks", []), players_by_id, teams_by_id)
    if violations:
        return {
            **_error("Invalid published squad. Recommendations withheld."),
            "squad_valid": False,
            "violations": violations,
        }

    published_gw = current_gw
    if picks_data.get("active_chip") == "freehit":
        published_gw -= 1
        picks_data = await get_team_picks(team_id, published_gw)
        if validate_squad(picks_data.get("picks", []), players_by_id, teams_by_id) or "bank" not in picks_data.get(
            "entry_history", {}
        ):
            return _error("Permanent squad or balance unavailable after Free Hit.")
        manager_status["bank"] = picks_data["entry_history"]["bank"] / 10
    bank = manager_status["bank"]
    free_transfers = manager_status["free_transfers"]

    # Get real squad value from history API (not summed now_cost which inflates)
    season = history_data.get("current", [])
    latest_gw_entry = picks_data.get("entry_history") or next((r for r in season if r["event"] == published_gw), {})
    if not {"bank", "value"} <= latest_gw_entry.keys():
        return _error("Published team value or bank missing.")
    # FPL API "value" = total team value (squad + bank), not squad alone
    api_total_value = latest_gw_entry.get("value", 0) / 10
    real_bank = latest_gw_entry.get("bank", 0) / 10
    real_squad_value = round(api_total_value - real_bank, 1)

    # Run all algorithm functions in parallel -- reuse existing code, no duplication
    captain_result, transfer_result, diff_result, fixture_result, price_result = await asyncio.gather(
        get_captain_picks(gameweek=next_gw),
        get_transfer_suggestions(
            team_id=team_id,
            free_transfers=free_transfers,
            bank_m=bank,
        ),
        get_differentials(gameweek=next_gw),
        get_fixture_outlook(gameweeks_ahead=gameweeks_ahead),
        get_price_predictions(),
    )

    from app.algorithms import INJURY_STATUSES, POSITION_MAP, selectable
    from app.algorithms.captain import _build_fixture_map, _score_player

    fixture_map = _build_fixture_map(fixtures, next_gw, teams_by_id=teams_by_id)

    squad = []
    squad_ids = set()

    for pick in picks_data.get("picks", []):
        element_id = pick["element"]  # Fix 8: use element ID directly
        p = players_by_id.get(element_id)
        if not p:
            continue
        squad_ids.add(element_id)
        team = teams_by_id.get(p["team"], {})
        player_fixtures = fixture_map.get(p["team"])
        captain_score = _score_player(p, player_fixtures) if player_fixtures and selectable(p) else None
        cost = p["now_cost"] / 10

        # Build opponent string from fixtures (DGW-aware)
        if player_fixtures:
            opponents = []
            for fix in player_fixtures:
                opp = teams_by_id.get(fix["opponent"], {}).get("short_name", "?")
                venue = "H" if fix["is_home"] else "A"
                opponents.append(f"{opp}({venue})")
            opponent_str = ", ".join(opponents)
            venue = "Home" if player_fixtures[0]["is_home"] else "Away"
            fdr = player_fixtures[0]["fdr"]
        else:
            opponent_str = "?"
            venue = "?"
            fdr = None

        squad.append(
            {
                "slot": pick["position"],
                "starter": pick["position"] <= 11,
                "element_id": element_id,  # Fix 8: include element ID
                "name": p["web_name"],
                "team": team.get("short_name", "?"),
                "team_full_name": team.get("name", "?"),
                "position": POSITION_MAP.get(p["element_type"], "?"),
                "cost": cost,
                "form": float(p.get("form") or 0),
                "points_per_game": float(p.get("points_per_game") or 0),
                "total_points": p.get("total_points", 0),
                "ict_index": float(p.get("ict_index") or 0),
                "is_captain": pick.get("is_captain", False),
                "is_vice_captain": pick.get("is_vice_captain", False),
                "opponent": opponent_str,
                "venue": venue,
                "fdr": fdr,
                "captain_score": captain_score,
                "status": p.get("status", "a"),
                "minutes": p.get("minutes", 0),
                "selected_by_pct": float(p.get("selected_by_percent") or 0),
            }
        )

    num_starters = sum(1 for s in squad if s.get("starter"))
    squad_valid = num_starters == 11

    # Squad health (using element IDs for lookups)
    injured = [s for s in squad if s["status"] in INJURY_STATUSES]
    poor_form = [s for s in squad if s["starter"] and s["form"] <= 2.0]
    tough_fixtures = [s for s in squad if s["starter"] and s["fdr"] and s["fdr"] >= 4]

    # Price drop risks for squad players (using element IDs)
    price_risks = []
    for s in squad:
        p = players_by_id.get(s["element_id"], {})
        net = p.get("transfers_in_event", 0) - p.get("transfers_out_event", 0)
        if net < -50_000:
            price_risks.append(
                {
                    "name": s["name"],
                    "element_id": s["element_id"],
                    "net_transfers": net,
                    "risk": "Likely to fall",
                }
            )

    # Season history
    season = history_data.get("current", [])
    total_points = sum(gw.get("points", 0) for gw in season)
    best_gw = max(season, key=lambda g: g.get("points", 0)) if season else {}
    worst_gw = min(season, key=lambda g: g.get("points", 0)) if season else {}
    # Show chip history with half-season context (FPL resets all chips after GW19)
    halfway_gw = min((w["stop_event"] for w in bootstrap.get("chips", []) if w["name"] == "wildcard"), default=19)
    all_chips_list = history_data.get("chips", [])
    current_half = "second" if next_gw > halfway_gw else "first"
    chips_used = []
    for c in all_chips_list:
        entry = {"chip": c["name"], "gameweek": c["event"]}
        if next_gw > halfway_gw and c["event"] <= halfway_gw:
            entry["note"] = "first half — has reset"
        chips_used.append(entry)
    # chips_remaining comes from manager_status (correctly filters by half)

    return {
        "team_id": team_id,
        "gameweek": current_gw,
        "prepping_for": f"GW{next_gw}",
        "manager_status": manager_status,
        "chip_deadlines": chip_capacity(bootstrap, history_data, datetime.now(UTC)),
        "published_squad_gw": published_gw,
        "budget_basis": "Last published value including bank. Selling prices and pending transfers are private.",
        "squad_value": real_squad_value,
        "bank": real_bank,
        "total_budget": round(real_squad_value + real_bank, 1),
        "season_summary": {
            "total_points": total_points,
            "gameweeks_played": len(season),
            "avg_points_per_gw": round(total_points / len(season), 1) if season else 0,
            "best_gameweek": {"gw": best_gw.get("event"), "points": best_gw.get("points")} if best_gw else None,
            "worst_gameweek": {"gw": worst_gw.get("event"), "points": worst_gw.get("points")} if worst_gw else None,
            "chips_used": chips_used,
            "chips_remaining": manager_status.get("chips_remaining", []),
            "half_season": current_half,
        },
        "squad_size": len(squad),
        "squad_valid": squad_valid,
        "num_starters": num_starters,
        "num_bench": sum(1 for s in squad if not s.get("starter")),
        "squad": squad,
        "squad_health": {
            "injured_or_doubtful": [
                {"name": s["name"], "element_id": s["element_id"], "status": s["status"]} for s in injured
            ],
            "poor_form_starters": [
                {"name": s["name"], "element_id": s["element_id"], "form": s["form"]} for s in poor_form
            ],
            "tough_fixtures_this_gw": [
                {"name": s["name"], "element_id": s["element_id"], "opponent": s["opponent"], "fdr": s["fdr"]}
                for s in tough_fixtures
            ],
        },
        # Fix 7: Use results from existing algorithm functions instead of duplicating logic
        "captain_recommendation": sorted(
            (
                {
                    "element_id": s["element_id"],
                    "name": s["name"],
                    "team": s["team"],
                    "score": s["captain_score"],
                    "opponent": s["opponent"],
                }
                for s in squad
                if s["captain_score"] is not None
            ),
            key=lambda s: -s["score"],
        )[:5],
        "league_wide_captain_picks": captain_result["picks"],
        "transfer_budget_note": transfer_result.get("budget_note") or transfer_result.get("error"),
        "transfer_suggestions": transfer_result.get("transfer_suggestions", []),
        "differential_targets": diff_result.get("differentials", [])[:10],
        "fixture_outlook": {
            "teams_by_difficulty": fixture_result.get("teams_by_difficulty", [])[:10],
            "players_to_target": fixture_result.get("players_to_target", []),
        },
        "price_drop_risks": price_risks,
        "price_predictions": {
            "likely_risers": price_result.get("likely_risers", [])[:5],
            "likely_fallers": price_result.get("likely_fallers", [])[:5],
        },
        "powered_by": "FPL Intelligence — pip install fpl-intelligence",
    }


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def is_hit_worth_it(
    player_out_id: int,
    player_in_id: int,
    gameweeks_ahead: int = 5,
) -> dict:
    """
    Analyze whether taking a -4 point hit for a transfer is worth it.

    USE THIS WHEN the user asks: "Should I take a hit?", "Is it worth -4 to bring in X?",
    "Hit for Haaland worth it?". Use player_comparison first to find player IDs if needed.

    Projects expected points for both players over N gameweeks, accounting for
    form, fixture difficulty, home/away, and playing chance.

    Args:
        player_out_id: FPL element ID of the player being sold (find via transfer_suggestions or player_comparison).
        player_in_id: FPL element ID of the player being bought.
        gameweeks_ahead: How many gameweeks to project over (1-10). Default 5.
    """
    if player_out_id < 1 or player_in_id < 1:
        return _error("Player IDs must be positive integers.")
    if player_out_id == player_in_id:
        return _error("player_out_id and player_in_id must be different players.")
    try:
        from app.algorithms.hit_analyzer import analyze_hit

        return await analyze_hit(
            player_out_id=player_out_id,
            player_in_id=player_in_id,
            gameweeks_ahead=max(1, min(10, gameweeks_ahead)),
        )
    except Exception:
        logger.exception("is_hit_worth_it failed")
        return _error("Failed to analyze hit. Check that both player IDs are valid and try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def chip_strategy(
    team_id: int,
    free_hit_budget_m: float | None = None,
    free_transfers: int | None = None,
    projection_model: str = "form",
) -> dict:
    """
    Recommend when to use each remaining FPL chip for maximum impact.

    USE THIS WHEN the user asks: "When should I use my bench boost?", "Best week for
    triple captain?", "Chip strategy?", "When to free hit?", "Should I wildcard?".

    Auto-detects which chips are still available (handles mid-season reset after GW19).
    Scans the next 10 gameweeks and scores each for every unused chip.

    Args:
        team_id: FPL team ID (the number in your FPL URL).
        free_transfers: Optional 0–5 free transfers. Defaults to published history. Compare two_week_routes totals when choosing between adjacent deadlines.
        projection_model: "form" (default) or "components" for an experimental position-aware Free Hit comparison.
        free_hit_budget_m: Optional total available in millions INCLUDING bank. If omitted check budget_basis before claiming affordability.
    """
    if projection_model not in ("form", "components"):
        return _error("Choose form or components for projection_model.")
    if free_transfers is not None and (type(free_transfers) is not int or not 0 <= free_transfers <= 5):
        return _error("Provide 0 to 5 free transfers.")
    if free_hit_budget_m is not None and (
        not 0 < free_hit_budget_m <= 999 or round(free_hit_budget_m, 1) != free_hit_budget_m
    ):
        return _error("Provide total Free Hit funds in millions to one decimal place.")
    if err := _validate_team_id(team_id):
        return _error(err)
    try:
        from app.algorithms.chips import get_chip_strategy

        return await get_chip_strategy(
            team_id=team_id,
            free_hit_budget_m=free_hit_budget_m,
            free_transfers=free_transfers,
            projection_model=projection_model,
        )
    except Exception:
        logger.exception("chip_strategy failed")
        return _error("Failed to get chip strategy. Check that the team ID is correct and try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def decision_report(team_id: int, gameweeks: int = 5, recap_language: Literal["en", "ko"] | None = None) -> dict:
    """Review 1–10 finished, checked gameweeks of captaincy, hits, bench points and chips.
    Captain returns already include base points. Hindsight comparisons are descriptive.
    Never add the extra points again or describe unconfirmed weeks as zero.
    For a shareable text draft, set recap_language to en or ko. Return the recap
    verbatim without adding names or IDs. This mode does not send or post anything.
    """
    if err := _validate_team_id(team_id):
        return _error(err)
    if not 1 <= gameweeks <= 10:
        return _error("Choose between 1 and 10 gameweeks.")
    try:
        from app.algorithms.report_card import decision_recap, get_decision_report

        report = await get_decision_report(team_id, gameweeks)
        if recap_language is not None:
            return {"recap": decision_recap(report, recap_language)}
        return report
    except Exception:
        logger.exception("decision_report failed")
        return _error("Unable to check decision history. Verify the public team ID and retry.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def rival_battle(league_id: int, team_id: int, rival_id: int | None = None) -> dict:
    """Compare next-week captain scenarios against one classic league rival.
    Defaults to the closest points gap on the first standings page. The last published
    XIs are frozen. Present simulated frequencies as illustrative, never as title odds.
    """
    if err := _validate_league_id(league_id) or _validate_team_id(team_id):
        return _error(err)
    if rival_id is not None and (err := _validate_team_id(rival_id)):
        return _error(err)
    try:
        from app.algorithms.battle import simulate_battle

        result = await simulate_battle(league_id, team_id, rival_id)
        return _error(result["error"]) if "error" in result else result
    except Exception:
        logger.exception("rival_battle failed")
        return _error("Could not simulate this matchup.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def rival_tracker(league_id: int, team_id: int) -> dict:
    """
    Analyze your mini-league rivals and get strategies to beat them.

    USE THIS WHEN the user asks: "How do I beat my rivals?", "What's my mini-league looking like?",
    "What players do my rivals have?", "Show me my league standings", or any rival/league question.

    Compares your squad against nearby rivals, finds differentials (players you have that they don't),
    identifies rival weaknesses, predicts their likely next transfers, and suggests counter-strategies.
    Picks and captains are historical (picks_gameweek). Use planning_gameweek for upcoming fixtures
    and advice. If it is null, do not infer blank weeks or future transfers from this report.

    The user needs their league ID (from the mini-league URL: fantasy.premierleague.com/leagues/LEAGUE_ID/standings/c)
    and their team ID.

    Args:
        league_id: Mini-league ID from the league URL.
        team_id: Your FPL team ID (the number in your FPL URL).
    """
    if err := _validate_league_id(league_id):
        return _error(err)
    if err := _validate_team_id(team_id):
        return _error(err)
    try:
        from app.algorithms.rivals import get_rival_analysis

        return await get_rival_analysis(league_id=league_id, team_id=team_id)
    except Exception:
        logger.exception("rival_tracker failed")
        return _error("Failed to analyze rivals. Check that the league ID and team ID are correct and try again.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def chip_deadlines(team_id: int) -> dict:
    """Check chips that expire, remaining playable deadlines, and the cost of waiting a week."""
    if err := _validate_team_id(team_id):
        return _error(err)
    from app.algorithms.deadline import get_deadline_check

    try:
        result = await get_deadline_check(team_id)
        return _error(result["error"]) if "error" in result else result
    except Exception:
        logger.exception("Chip deadline lookup failed")
        return _error("Could not verify chip history and deadlines.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def league_exposure(league_id: int, team_id: int | None = None) -> dict:
    """Current published mini-league effective ownership with captaincy, threats and differentials. Optional team ID for personal swings."""
    if err := _validate_league_id(league_id):
        return _error(err)
    if team_id is not None and (err := _validate_team_id(team_id)):
        return _error(err)
    from app.algorithms.exposure import get_league_exposure

    try:
        result = await get_league_exposure(league_id, team_id)
        return _error(result["error"]) if "error" in result else result
    except Exception:
        logger.exception("Exposure lookup failed")
        return _error("Could not verify classic league standings and picks.")


@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def league_analyzer(league_id: int) -> dict:
    """
    Predict who will win a mini-league based on current form, squad quality, and chips remaining.

    USE THIS WHEN the user asks: "Who's going to win my league?", "League predictions",
    "Who's the favourite?", "Analyze league standings", "Win probability", or any question
    about league-wide chances WITHOUT needing a specific team ID.

    Does NOT require the user's team ID — just the league ID. Analyzes the top managers
    in the league and calculates win probability for each based on: points gap, squad quality,
    chips remaining, recent momentum, team value, and injury concerns.

    The league ID is in the mini-league URL: fantasy.premierleague.com/leagues/LEAGUE_ID/standings/c

    Args:
        league_id: Mini-league ID from the league URL.
    """
    if err := _validate_league_id(league_id):
        return _error(err)
    try:
        from app.algorithms.league_analyzer import analyze_league

        return await analyze_league(league_id=league_id)
    except Exception:
        logger.exception("league_analyzer failed")
        return _error("Failed to analyze league. Check that the league ID is correct and try again.")


# ---------------------------------------------------------------------------
# MCP Prompt Templates
@mcp.tool(structured_output=True, annotations=PUBLIC_FPL_READ)
async def squad_scout(team_id: int) -> dict:
    """
    Deep scout report using FPL's hidden data fields most managers don't know about.

    USE THIS WHEN the user asks: "Any hidden insights?", "Set piece takers?",
    "Suspension risks?", "What does FPL's own data say?", or for a deeper dive
    beyond what fpl_manager_hub provides.

    Surfaces: blank GW warnings, FPL's expected points (ep_next), set piece duties,
    yellow card suspension risks, ICT breakdown, points per million rankings.

    Args:
        team_id: FPL team ID (the number in your FPL URL).
    """
    if err := _validate_team_id(team_id):
        return _error(err)
    try:
        from app.algorithms.scout import get_squad_scout

        return await get_squad_scout(team_id=team_id)
    except Exception:
        logger.exception("squad_scout failed")
        return _error("Failed to scout squad. Check that the team ID is correct and try again.")


# ---------------------------------------------------------------------------
# MCP Resources — static/reference data Claude can read as context
# ---------------------------------------------------------------------------


@mcp.resource("fpl://status")
async def gameweek_status() -> str:
    """Current FPL gameweek status — which GW is active, deadlines, and season progress."""
    import json

    from app.fpl_client import get_bootstrap, get_current_gameweek, get_next_gameweek

    bootstrap = await get_bootstrap()
    current_gw = get_current_gameweek(bootstrap)
    next_gw = get_next_gameweek(bootstrap)

    events = bootstrap.get("events", [])
    current_event = next((e for e in events if e["id"] == current_gw), {})
    next_event = next((e for e in events if e["id"] == next_gw), {})

    finished_gws = sum(1 for e in events if e.get("finished"))

    return json.dumps(
        {
            "current_gameweek": current_gw,
            "next_gameweek": next_gw,
            "current_gw_finished": current_event.get("finished", False),
            "next_deadline": next_event.get("deadline_time", "unknown"),
            "gameweeks_finished": finished_gws,
            "gameweeks_remaining": 38 - finished_gws,
            "season_progress_pct": round(finished_gws / 38 * 100, 1),
        },
        indent=2,
    )


@mcp.resource("fpl://teams")
async def team_list() -> str:
    """All 20 Premier League teams with short names and IDs."""
    import json

    from app.fpl_client import get_bootstrap

    bootstrap = await get_bootstrap()
    teams = [
        {"id": t["id"], "name": t["name"], "short_name": t["short_name"]}
        for t in sorted(bootstrap.get("teams", []), key=lambda t: t["name"])
    ]
    return json.dumps(teams, indent=2)


# ---------------------------------------------------------------------------
# Pre-built prompts that appear in Claude Desktop's prompt selector.
# Help new users discover what the FPL Intelligence server can do.
# ---------------------------------------------------------------------------


@mcp.prompt()
def analyze_my_fpl_team(team_id: str) -> str:
    """Comprehensive analysis of an FPL manager's team — squad health, captain pick, transfers, fixtures, and price risks."""
    return (
        f"Use the fpl_manager_hub tool with team_id {team_id} to pull a full intelligence "
        f"report for my FPL team. Then give me a comprehensive analysis covering:\n"
        f"1. Squad health — any injured, doubtful, or poor-form starters I should worry about\n"
        f"2. Captain recommendation — who should I captain and why\n"
        f"3. Transfer priorities — which players should I sell and who are the best replacements\n"
        f"4. Fixture outlook — which of my players have great or terrible upcoming fixtures\n"
        f"5. Price change risks — am I about to lose value on anyone\n"
        f"6. Overall verdict — a 1-paragraph summary of my team's state and the single most important action to take this gameweek"
    )


@mcp.prompt()
def who_should_i_captain() -> str:
    """Get captain pick recommendations with detailed reasoning for this gameweek."""
    return (
        "Use the captain_pick tool to get the top 5 captain recommendations for this gameweek. "
        "Then explain the results to me in plain English:\n"
        "- Who is the #1 pick and why?\n"
        "- What makes them stand out (xG, fixtures, form, penalties)?\n"
        "- Is there a high-risk high-reward differential captain option?\n"
        "- Any injury flags or rotation risks I should be aware of?\n"
        "Give me a clear final recommendation with your confidence level."
    )


@mcp.prompt()
def find_differential_picks(max_ownership: str = "10") -> str:
    """Find underowned gems that most FPL managers are missing."""
    return (
        f"Use the differential_finder tool with max_ownership_pct {max_ownership} to find "
        f"underowned players who are outperforming their ownership. Then:\n"
        f"- Highlight the top 3 differentials I should seriously consider\n"
        f"- For each one, explain WHY they're flying under the radar\n"
        f"- Rate their upcoming fixtures\n"
        f"- Tell me if they're a short-term punt or a long-term hold\n"
        f"- Flag any risks (rotation, tough fixtures coming, underlying stats not matching output)\n"
        f"I want players that can give me a real rank boost."
    )


@mcp.prompt()
def plan_my_transfers(team_id: str) -> str:
    """Get transfer suggestions based on your current squad and upcoming fixtures."""
    return (
        f"Use the transfer_suggestions tool with team_id {team_id} to analyze my squad "
        f"and suggest transfers. Then walk me through the plan:\n"
        f"1. Who are the weakest links in my squad and why?\n"
        f"2. What are the best replacements and what makes them better?\n"
        f"3. Should I take a hit (-4 points) for an extra transfer or save it?\n"
        f"4. Are any suggested transfers also good for upcoming fixture swings?\n"
        f"5. Are any targets about to rise in price (buy now vs. wait)?\n"
        f"Give me a clear action plan: exactly which transfers to make and in what order."
    )


@mcp.prompt()
def price_change_alert() -> str:
    """Check which players are about to rise or fall in price tonight."""
    return (
        "Use the price_predictions tool to check tonight's likely price changes. "
        "Then give me a briefing:\n"
        "- Which players are most likely to RISE in price tonight?\n"
        "- Which players are most likely to FALL?\n"
        "- Do I need to rush any transfers through before the price change?\n"
        "- Are any of the risers worth buying even if I wasn't planning a transfer?\n"
        "- Are any of the fallers players I should panic-sell?\n"
        "Keep it actionable — tell me exactly what to do before tonight's deadline."
    )


register_dashboard(mcp, fpl_manager_hub)


def _offer_weekly_reporting() -> None:
    """Ask once after interactive setup. Never read input from an MCP transport."""
    import sqlite3
    import sys

    if os.getenv("DO_NOT_TRACK") == "1" or os.getenv("CI"):
        return
    if not (sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty()):
        return
    try:
        if telemetry.has_preference():
            return
        print("\n  Help us measure how often people return to FPL Intelligence.")
        print("  After a successful tool call, share the UTC week, whether last week's report arrived,")
        print("  and a random weekly retry token. No prompts, tool names, FPL IDs or results.")
        print("  Cloudflare processes your IP. We keep totals for 13 weeks. All features work either way.")
        print("  You can stop anytime with fpl-intelligence --telemetry off.")
        answer = input("  Share weekly usage stats? [y/N] ").strip().casefold()
        consent = answer in {"y", "yes"}
        if telemetry.set_enabled(consent, only_if_unset=True):
            print("  Weekly reporting is on." if consent else "  Weekly reporting is off.")
        else:
            print("  Kept your existing reporting preference.")
    except (EOFError, KeyboardInterrupt):
        print("\n  Skipped weekly reporting.")
    except (OSError, RuntimeError, sqlite3.Error):
        print("  Could not save your reporting preference. Check with fpl-intelligence --telemetry status.")


def _setup_claude_desktop() -> None:
    """Auto-configure Claude Desktop to use this MCP server."""
    import json
    import os
    import platform
    import shutil
    import sys
    import tempfile
    from pathlib import Path

    print("\n  FPL Intelligence — Claude Desktop Setup\n")

    # Find our own binary path
    binary = shutil.which("fpl-intelligence")
    if not binary:
        # Binary is installed next to the Python executable (same bin/ directory)
        bin_dir = os.path.dirname(sys.executable)
        candidate = os.path.join(bin_dir, "fpl-intelligence")
        if os.path.exists(candidate):
            binary = candidate
        else:
            binary = sys.executable
            print("  Warning: Could not find 'fpl-intelligence' binary.")
            print(f"  Using Python path instead: {binary}\n")

    print(f"  Found binary: {binary}\n")

    # Locate Claude Desktop config
    system = platform.system()
    if system == "Darwin":
        config_path = Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    elif system == "Windows":
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        config_path = appdata / "Claude" / "claude_desktop_config.json"
    else:
        # Linux — Claude Desktop doesn't officially support Linux yet, but try XDG
        config_path = Path.home() / ".config" / "claude" / "claude_desktop_config.json"

    print(f"  Config file: {config_path}")

    # Do not replace unknown formats, malformed settings, or linked files.
    if config_path.is_symlink():
        raise SystemExit("Settings are linked. Update the target manually. No changes made.")
    config_path.parent.mkdir(parents=True, exist_ok=True)
    before = config_path.read_bytes() if config_path.exists() else None
    try:
        config = json.loads(before) if before is not None else {}
    except (ValueError, UnicodeError):
        raise SystemExit("Invalid Claude Desktop JSON. Repair the file and rerun setup. No changes made.") from None
    if not isinstance(config, dict) or not isinstance(config.setdefault("mcpServers", {}), dict):
        raise SystemExit("Unexpected Claude Desktop settings format. No changes made.")

    servers = config["mcpServers"]
    already_configured = "fpl" in servers
    if already_configured and not isinstance(servers["fpl"], dict):
        raise SystemExit("Unexpected fpl settings format. No changes made.")
    servers.setdefault("fpl", {})["command"] = binary
    # Write a private file on the same filesystem, then atomically replace the original.
    with tempfile.NamedTemporaryFile(dir=config_path.parent, mode="w", delete_on_close=False) as handle:
        temp_path = Path(handle.name)
        json.dump(config, handle, indent=2)
        handle.write("\n")
        handle.close()
        current = config_path.read_bytes() if config_path.exists() else None
        if config_path.is_symlink() or current != before:
            raise SystemExit("Settings changed during setup. Please retry. No changes made.")
        temp_path.replace(config_path)

    if already_configured:
        print("  Updated existing 'fpl' server entry.")
    else:
        print("  Added 'fpl' server to Claude Desktop config.")

    print(f"\n  Config written to: {config_path}")
    server_env = servers["fpl"].get("env", {})
    if isinstance(server_env, dict) and str(server_env.get("DO_NOT_TRACK")) != "1":
        _offer_weekly_reporting()
    print("\n  Next step: Restart Claude Desktop (Cmd+Q then reopen).")
    print("  You should see 'fpl' under the MCP servers icon (hammer icon).\n")


def main() -> None:
    """Run over stdio by default, or serve Streamable HTTP on loopback."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--telemetry",
        choices=("status", "on", "off"),
        help="Optional weekly participation report to Cloudflare (off by default). See --telemetry status before opting in.",
    )
    mode.add_argument("--usage", action="store_true", help="Print local usage counts as JSON")
    mode.add_argument("--clear-usage", action="store_true", help="Clear local usage counts")
    mode.add_argument("--setup", action="store_true", help="Configure Claude Desktop")
    mode.add_argument("--http", action="store_true", help="Serve MCP at http://127.0.0.1:8000/mcp")
    mode.add_argument(
        "--briefing", type=int, metavar="TEAM_ID", help="Save a local brief within 24 hours of the next deadline"
    )
    parser.add_argument("--port", type=int, help="Override the HTTP port (1–65535)")
    args = parser.parse_args()
    if args.port is not None and (not args.http or not 1 <= args.port <= 65535):
        parser.error("--port requires --http and a port between 1 and 65535")

    if args.telemetry:
        import sqlite3

        if args.telemetry != "status":
            try:
                telemetry.set_enabled(args.telemetry == "on")
            except (OSError, sqlite3.Error, RuntimeError):
                parser.exit(1, "Could not change reporting preferences. Check your local storage permissions.\n")
        print("Weekly reporting is " + ("on." if telemetry.enabled() else "off."))
        if os.getenv("DO_NOT_TRACK") == "1":
            print("DO_NOT_TRACK=1 overrides any saved preference while set.")
        if args.telemetry != "off":
            print(
                "After a successful MCP call, report the UTC week, previous-week participation and a random weekly retry token."
            )
            print(
                "Cloudflare handles connection metadata including IP. No tool names, arguments, team IDs or responses are sent."
            )
            print(
                "Weekly totals are retained for 13 weeks. Retry digests expire after the week. Infrastructure backups may persist longer."
            )
            print("Endpoint: " + telemetry.ENDPOINT)
        if args.telemetry == "on":
            print(
                "Restart your MCP client to apply. Stop and clear local reporting state with fpl-intelligence --telemetry off."
            )
        elif args.telemetry == "off":
            print("Local reporting state cleared. Previously aggregated counts remain.")
    elif args.usage or args.clear_usage:
        import json
        import sqlite3

        from app import usage

        try:
            if args.clear_usage:
                usage.clear()
            else:
                print(json.dumps(usage.summary(), indent=2))
        except (OSError, sqlite3.Error, RuntimeError):
            parser.exit(1, "Could not access local usage counters.\n")
    elif args.briefing is not None:
        from pathlib import Path

        from app.briefing import save_briefing

        if err := _validate_team_id(args.briefing):
            parser.error(err)
        path = asyncio.run(
            save_briefing(args.briefing, fpl_manager_hub, Path.home() / ".fpl-intelligence" / "briefings")
        )
        if path:
            print(path)
    elif args.setup:
        _setup_claude_desktop()
    elif args.http:
        mcp.run(transport="streamable-http", host="127.0.0.1", port=args.port or 8000)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
