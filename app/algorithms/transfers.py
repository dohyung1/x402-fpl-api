"""
Transfer Suggestions algorithm.

Given a team's current squad, suggest transfers in/out based on:
  - Fixture swings (bringing in players with easy upcoming runs)
  - Form (sell poor-form players, buy high-form ones)
  - Price change predictions (buy before a rise)
  - Squad gaps by position
  - Budget constraints

DGW support: scores players against all their fixtures in the gameweek.
Uses NEXT gameweek by default (what managers are prepping for).
"""

import asyncio
from collections import Counter
from decimal import Decimal

from app.algorithms import POSITION_MAP, selectable
from app.algorithms.captain import _build_fixture_map, _score_player
from app.algorithms.forecast import preview
from app.algorithms.news import format_news_for_reasoning, has_negative_news, news_penalty_score
from app.algorithms.projections import build_context
from app.fpl_client import (
    get_bootstrap,
    get_current_gameweek,
    get_fixtures,
    get_manager_transfers,
    get_next_gameweek,
    get_team_history,
    get_team_picks,
)


def _player_value_score(
    player: dict, fixtures: list[dict] | None, future_fixtures: list[list[dict]] | None = None
) -> float:
    """Score a player's transfer value: form + PPG - FDR over next 3 GWs."""
    form = float(player.get("form") or 0)
    ppg = float(player.get("points_per_game") or 0)

    if fixtures:
        # Sum fixture contributions across all fixtures (DGW support)
        fixture_score = 0.0
        for fix in fixtures:
            fdr = fix["fdr"]
            is_home = fix.get("is_home", False)
            fixture_score += -fdr * 1.0 + (0.5 if is_home else 0)
        # DGW bonus: more fixtures = more points potential
        fixture_score += max(0, len(fixtures) - 1) * 2.0
    else:
        fixture_score = -3.0

    # Factor in GW+1 and GW+2 fixtures (weighted 0.5 and 0.3)
    # Transfers are medium-term decisions — avoid short-term traps
    if future_fixtures:
        for i, gw_fixtures in enumerate(future_fixtures):
            weight = 0.5 if i == 0 else 0.3
            for fix in gw_fixtures:
                fdr = fix["fdr"]
                is_home = fix.get("is_home", False)
                fixture_score += (-fdr * 1.0 + (0.5 if is_home else 0)) * weight

    score = form * 2.0 + ppg * 1.0 + fixture_score

    # Defensive contribution bonus for DEF (element_type 2)
    if player.get("element_type") == 2:
        def_contrib_per_90 = float(player.get("defensive_contribution_per_90") or 0)
        score += def_contrib_per_90 * 0.5  # modest boost for defenders who earn defensive points

    if player.get("status") in {"i", "d", "s", "u"}:
        score -= 5

    # News-based penalty (catches injuries before chance_of_playing updates)
    score += news_penalty_score(player)

    return round(score, 2)


def _first_fixture(fixtures: list[dict] | None) -> dict | None:
    """Return the first fixture dict for backward-compat, or None."""
    if fixtures and len(fixtures) > 0:
        return fixtures[0]
    return None


def _positive_int(value: object) -> bool:
    return type(value) is int and value > 0


def _purchase_prices(transfers: list, free_hits: set[int], picks_gw: int) -> dict[int, int]:
    """Use only unambiguous latest permanent acquisitions through the picks deadline."""
    latest = {}
    prices = {}
    for move in transfers:
        event = move["event"]
        if not _positive_int(event):
            return {}
        if event in free_hits or event > picks_gw:
            continue
        incoming, outgoing = move["element_in"], move["element_out"]
        if not _positive_int(incoming) or not _positive_int(outgoing) or incoming == outgoing:
            return {}
        for player in (incoming, outgoing):
            previous = latest.get(player, 0)
            if event < previous:
                continue
            # Multiple moves involving this player in one GW can obscure the final basis.
            latest[player] = event
            prices.pop(player, None)
            cost = move.get("element_in_cost")
            if player == incoming and event > previous and _positive_int(cost):
                prices[player] = cost
    return prices


async def _budget_history(team_id: int, picks_gw: int, *, squad: dict | None = None) -> tuple[set[int], dict[int, int]]:
    """Optional enrichment. Missing chip data makes even plausible purchases unsafe."""
    history, transfers = await asyncio.gather(
        get_team_history(team_id), get_manager_transfers(team_id), return_exceptions=True
    )
    if not isinstance(history, dict) or not isinstance(history.get("chips"), list):
        return set(), {}
    free_hits = set()
    for chip in history["chips"]:
        if not isinstance(chip, dict) or not _positive_int(chip.get("event")):
            return set(), {}
        if chip.get("name") == "freehit":
            free_hits.add(chip["event"])
        elif chip.get("name") not in ("wildcard", "3xc", "bboost", "manager"):
            return free_hits, {}
    if not isinstance(transfers, list):
        return free_hits, {}
    try:
        prices = _purchase_prices(transfers, free_hits, picks_gw)
        if squad and squad.keys() - prices.keys():
            touched = {
                move[field]
                for move in transfers
                if move["event"] <= picks_gw and move["event"] not in free_hits
                for field in ("element_in", "element_out")
            }
            (initial,) = await asyncio.gather(get_team_picks(team_id, 1), return_exceptions=True)
            if isinstance(initial, dict):
                owned = {pick.get("element") for pick in initial.get("picks", []) if isinstance(pick, dict)}
                for pid in owned.intersection(squad) - touched:
                    change = squad[pid].get("cost_change_start")
                    market = squad[pid].get("now_cost")
                    if type(change) is int and _positive_int(market) and market > change:
                        prices[pid] = market - change
        return free_hits, prices
    except (KeyError, TypeError):
        return free_hits, {}


async def get_transfer_suggestions(
    team_id: int,
    free_transfers: int = 1,
    bank_m: float = 0.0,
) -> dict:
    """
    Return transfer suggestions for the given FPL team.

    team_id: FPL manager's team ID
    free_transfers: how many free transfers available (1 to 5)
    bank_m: bank balance in millions (e.g. 1.5)

    Uses NEXT gameweek by default (what managers are prepping for).
    """
    bootstrap, fixtures = await asyncio.gather(get_bootstrap(), get_fixtures())
    next_gw = get_next_gameweek(bootstrap)

    # Public picks are published at the deadline. Only fixtures look ahead.
    picks_gw = get_current_gameweek(bootstrap)
    try:
        picks_data = await get_team_picks(team_id, picks_gw)
    except Exception:
        return {"error": f"Could not fetch picks for team {team_id}. Check the team ID is correct."}

    free_hits, purchases = await _budget_history(team_id, picks_gw)
    # The temporary Free Hit squad cannot be used to plan permanent transfers.
    if picks_data.get("active_chip") == "freehit" or picks_gw in free_hits:
        try:
            picks_data = await get_team_picks(team_id, picks_gw - 1)
            if not picks_data.get("picks") or picks_data.get("active_chip") == "freehit":
                return {"error": "Permanent squad unavailable after Free Hit."}
        except Exception:
            return {"error": "Permanent squad unavailable after Free Hit."}
        if picks_gw not in free_hits:
            purchases = {}
        picks_gw -= 1

    players_by_id = {p["id"]: p for p in bootstrap["elements"]}
    teams = {t["id"]: t for t in bootstrap["teams"]}
    fixture_map = _build_fixture_map(fixtures, next_gw, teams_by_id=teams)

    # Build fixture maps for GW+1 and GW+2 (multi-GW transfer evaluation)
    future_fixture_maps = []
    for future_gw in [next_gw + 1, next_gw + 2]:
        if future_gw <= 38:
            future_fixture_maps.append(_build_fixture_map(fixtures, future_gw, teams_by_id=teams))

    context = build_context(bootstrap, fixtures, next_gw)
    # Current squad
    squad = []
    for pick in picks_data.get("picks", []):
        p = players_by_id.get(pick["element"])
        if not p or p.get("team") not in teams:
            return {"error": "Cannot verify club limits for incomplete squad data."}
        player_fixtures = fixture_map.get(p["team"])
        future_fixtures = [fm.get(p["team"], []) for fm in future_fixture_maps]
        score = _player_value_score(p, player_fixtures, future_fixtures)
        first_fix = _first_fixture(player_fixtures)
        squad.append(
            {
                "id": p["id"],
                "name": p["web_name"],
                "team": teams.get(p["team"], {}).get("short_name", "?"),
                "position_type": p["element_type"],
                "position": POSITION_MAP.get(p["element_type"], "?"),
                "cost": p["now_cost"] / 10,
                "form": float(p.get("form") or 0),
                "ppg": float(p.get("points_per_game") or 0),
                "status": p.get("status", "a"),
                "value_score": score,
                "fixture": first_fix,
                "fixtures": player_fixtures,
                "_raw": p,
            }
        )

    # Sort squad by value score ascending -- worst candidates to sell first
    squad.sort(key=lambda x: x["value_score"])
    transfer_out_candidates = squad[: min(free_transfers, len(squad))]

    squad_ids = {s["id"] for s in squad}
    club_counts = Counter(s["_raw"]["team"] for s in squad)
    # All price arithmetic is in tenths. Never round a fractional balance up.
    bank = int(Decimal(str(bank_m)) * 10)
    suggestions = []
    for sell in transfer_out_candidates:
        current = sell["_raw"]["now_cost"]
        purchase = purchases.get(sell["id"])
        proceeds = current
        if purchase is not None and current > purchase:
            proceeds = purchase + (current - purchase) // 2
        budget = proceeds + bank
        remaining = club_counts.copy()
        remaining[sell["_raw"]["team"]] -= 1
        clubs_valid = max(remaining.values()) <= 3
        pos_type = sell["position_type"]

        # Find best replacements: same position, affordable, better value
        replacements = []
        for p in bootstrap["elements"]:
            if p["id"] in squad_ids:
                continue
            if p["element_type"] != pos_type:
                continue
            if not clubs_valid or p.get("team") not in teams or remaining[p["team"]] >= 3:
                continue
            headroom = budget - p["now_cost"]
            if headroom < 0:
                continue
            if not selectable(p):
                continue
            player_fixtures = fixture_map.get(p["team"])
            if not player_fixtures:
                continue  # skip players with no fixture this GW (blank gameweek)
            future_fixes = [fm.get(p["team"], []) for fm in future_fixture_maps]
            score = _player_value_score(p, player_fixtures, future_fixes)
            if score > sell["value_score"]:
                affordable_after_rise = headroom >= 1
                if purchase is None and affordable_after_rise:
                    affordable_after_rise = None
                first_fix = _first_fixture(player_fixtures)
                # Captain score gives Claude context on captaincy potential
                cap_score = round(_score_player(p, player_fixtures), 1)
                replacements.append(
                    {
                        "id": p["id"],
                        "name": p["web_name"],
                        "team": teams.get(p["team"], {}).get("short_name", "?"),
                        "team_full_name": teams.get(p["team"], {}).get("name", "?"),
                        "position": POSITION_MAP.get(p["element_type"], "?"),
                        "cost": p["now_cost"] / 10,
                        "headroom_m": headroom / 10,
                        "headroom_is_upper_bound": purchase is None,
                        "affordable_now": True if purchase is not None else None,
                        "affordable_after_0_1_rise": affordable_after_rise,
                        "form": float(p.get("form") or 0),
                        "ppg": float(p.get("points_per_game") or 0),
                        "value_score": score,
                        "captain_score": cap_score,
                        "fixture": first_fix,
                    }
                )

        replacements.sort(key=lambda x: x["value_score"], reverse=True)

        for option in replacements[:5]:
            option["experimental_projection"] = preview(players_by_id[option["id"]], context)
        suggestions.append(
            {
                "transfer_out": {
                    "id": sell["id"],
                    "experimental_projection": preview(players_by_id[sell["id"]], context),
                    "name": sell["name"],
                    "team": sell["team"],
                    "position": sell["position"],
                    "cost": sell["cost"],
                    "form": sell["form"],
                    "value_score": sell["value_score"],
                    "reasoning": _sell_reason(sell, sell.get("_raw")),
                },
                "transfer_in_options": replacements[:5],
                "budget_available": budget / 10,
                "budget_basis": "transfer_history" if purchase is not None else "current_price_upper_bound",
                "budget_is_upper_bound": purchase is None,
                "purchase_price_m": purchase / 10 if purchase is not None else None,
                "selling_price_m": proceeds / 10 if purchase is not None else None,
            }
        )

    squad_overview = [
        {
            "id": s["id"],
            "name": s["name"],
            "team": s["team"],
            "position": s["position"],
            "form": s["form"],
            "value_score": s["value_score"],
        }
        for s in squad
    ]

    return {
        "team_id": team_id,
        "gameweek": next_gw,
        "free_transfers": free_transfers,
        "bank_balance_m": bank_m,
        "picks_gameweek": picks_gw,
        "budget_note": (
            "Each move is assessed independently using the supplied bank and current prices. "
            "Without a verified purchase, budget and headroom are upper bounds. "
            "Null affordability means unknown. The rise scenario adds £0.1m to the incoming price only. "
            "Check selling prices and funds in FPL before transferring."
        ),
        "num_suggestions": len(suggestions),
        "transfer_suggestions": suggestions,
        "squad_size": len(squad_overview),
        "squad_overview": squad_overview,
    }


def _sell_reason(player: dict, raw_player: dict | None = None) -> str:
    reasons = []
    if player["form"] <= 2.0:
        reasons.append("poor form")
    if player["status"] in {"d", "i", "s"}:
        reasons.append("injury/suspension concern")
    fixture = player.get("fixture")
    fdr = fixture["fdr"] if fixture else 3
    if fdr >= 4:
        reasons.append(f"tough upcoming fixture (FDR {fdr:g})")
    # Add news context if available
    if raw_player:
        news_text = format_news_for_reasoning(raw_player)
        if news_text and has_negative_news(raw_player):
            reasons.append(f"news: {news_text}")
    if not reasons:
        reasons.append("lowest squad value score")
    return ", ".join(reasons).capitalize()
