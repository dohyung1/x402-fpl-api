"""Integrate a single permanent squad snapshot with legal Free Hit windows."""

import asyncio

from app.algorithms.free_hit import optimize_free_hit
from app.algorithms.transfers import _budget_history
from app.algorithms.validation import validate_squad


def _budget(ids, players, purchases, bank):
    if type(bank) is not int or bank < 0:
        return None
    total = bank
    missing = 0
    for pid in ids:
        market = players[pid].get("now_cost")
        if type(market) is not int or market <= 0:
            return None
        bought = purchases.get(pid)
        if bought is None:
            missing += 1
            total += market
        else:
            total += min(market, bought + (market - bought) // 2)
    return total, missing


async def compare_weeks(team_id, gw, picks_data, bootstrap, fixtures, weeks, budget_m):
    players = {p["id"]: p for p in bootstrap["elements"]}
    teams = {t["id"]: t for t in bootstrap["teams"]}
    picks = picks_data.get("picks", [])
    if validate_squad(picks, players, teams) or picks_data.get("active_chip") == "freehit":
        return {"error": "No validated permanent squad available."}, {}
    ids = [pick["element"] for pick in picks]
    if budget_m is None:
        _, purchases = await _budget_history(team_id, gw)
        estimate = _budget(ids, players, purchases, picks_data.get("entry_history", {}).get("bank"))
        if estimate is None:
            return {"error": "Supply the total Free Hit budget including bank."}, {}
        budget, missing = estimate
        basis = "upper_bound" if missing else "estimated_sale_proceeds_plus_bank"
    else:
        budget = round(budget_m * 10)
        basis = "user_supplied"
    summary = {
        "squad_gameweek": gw,
        "budget_m": budget / 10,
        "budget_basis": basis,
        "assumptions": "Experimental estimates include captaincy on both sides. Fixed published squad, no future transfers. Draft priced at market. Check selling prices in FPL.",
    }
    if basis == "upper_bound":
        summary["unknown_purchase_prices"] = missing
    drafts = {}
    for week in weeks:
        draft = await asyncio.to_thread(optimize_free_hit, bootstrap, fixtures, ids, week, budget)
        if "error" in draft:
            return {**summary, "error": f"GW{week}: {draft['error']}"}, {}
        drafts[week] = draft
    summary["weeks"] = [
        {"gameweek": w, **{key: d[key] for key in ("baseline_points", "free_hit_points", "gain")}}
        for w, d in drafts.items()
    ]
    return summary, drafts


def format_draft(draft, players, teams):
    def profile(pid):
        player = players[pid]
        return {
            "player_id": pid,
            "name": player["web_name"],
            "team": teams[player["team"]]["short_name"],
            "position_type": player["element_type"],
            "price_m": player["now_cost"] / 10,
        }

    return {
        "cost_m": draft["cost_tenths"] / 10,
        "captain_id": draft["captain_id"],
        **{group: [profile(i) for i in draft[group]] for group in ("starting_xi", "bench")},
    }
