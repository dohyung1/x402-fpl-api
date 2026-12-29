"""Integrate a single permanent squad snapshot with legal Free Hit windows."""

import asyncio

from app.algorithms.free_hit import normal_week, optimize_free_hit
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


async def compare_weeks(
    team_id, gw, picks_data, bootstrap, fixtures, weeks, budget_m, free_transfers, ft_source, projection_model="form"
):
    players = {p["id"]: p for p in bootstrap["elements"]}
    teams = {t["id"]: t for t in bootstrap["teams"]}
    picks = picks_data.get("picks", [])
    if validate_squad(picks, players, teams) or picks_data.get("active_chip") == "freehit":
        return {"error": "No validated permanent squad available."}, {}
    ids = [pick["element"] for pick in picks]
    bank = picks_data.get("entry_history", {}).get("bank")
    _, purchases = await _budget_history(team_id, gw, squad={i: players[i] for i in ids})
    estimate = _budget(ids, players, purchases, bank)
    if budget_m is None:
        if estimate is None:
            return {"error": "Supply the total Free Hit budget including bank."}, {}
        budget, missing = estimate
        basis = "upper_bound" if missing else "estimated_sale_proceeds_plus_bank"
    else:
        budget = round(budget_m * 10)
        basis = "user_supplied"
    sales = {
        i: min(players[i]["now_cost"], (players[i]["now_cost"] + purchases[i]) // 2) for i in ids if i in purchases
    }
    summary = {
        "squad_gameweek": gw,
        "projection_model": projection_model,
        "budget_m": budget / 10,
        "budget_basis": basis,
        "free_transfers": free_transfers,
        "transfer_source": ft_source,
        "unknown_purchase_prices": len(ids) - len(sales),
        "assumptions": "Experimental projections include captaincy. Free Hit restores the permanent squad and preserves free transfers. Fixed prices, no hits, no other chips or unpublished moves. Unknown sale prices excluded from normal transfers. Multiple transfers and drafts use bounded search.",
    }
    if type(bank) is not int or bank < 0:
        summary["warning"] = "Bank unavailable. No regular transfers modeled."
    normal = {}
    drafts = {}
    options = {"components": True} if projection_model == "components" else {}
    for week in weeks:
        draft = await asyncio.to_thread(optimize_free_hit, bootstrap, fixtures, ids, week, budget, **options)
        if "error" in draft:
            return {**summary, "error": f"GW{week}: {draft['error']}"}, {}
        plan = await asyncio.to_thread(
            normal_week, bootstrap, fixtures, ids, week, bank, sales, free_transfers, **options
        )

        def player_ref(i):
            return {"player_id": i, "name": players[i]["web_name"], "team": teams[players[i]["team"]]["short_name"]}

        normal[week] = {
            "gameweek": week,
            "points": plan["points"],
            "captain": player_ref(plan["captain_id"]),
            "transfers": [
                {
                    "out": player_ref(old),
                    "in": player_ref(new),
                    "sale_m": sales[old] / 10,
                    "cost_m": players[new]["now_cost"] / 10,
                }
                for old, new in plan["moves"]
            ],
            "bank_after_m": plan["bank_tenths"] / 10 if type(plan["bank_tenths"]) is int else None,
        }
        draft["unchanged_points"] = draft["baseline_points"]
        draft["baseline_points"] = plan["points"]
        # Each two-week route adds this gain to the same sum of single-week
        # ordinary optima. That sum is a ranking constant, not a no-chip strategy.
        draft["gain"] = round(draft["free_hit_points"] - plan["points"], 2)
        drafts[week] = draft
    summary["weeks"] = [
        {"gameweek": w, **{key: d[key] for key in ("unchanged_points", "baseline_points", "free_hit_points", "gain")}}
        for w, d in drafts.items()
    ]
    if len(weeks) >= 2 and weeks[1] == weeks[0] + 1:
        summary["two_week_routes"] = _routes(weeks[:2], drafts, normal, players, teams)
        summary["assumptions"] += (
            " Only the first two eligible weeks are paired. Later weeks are standalone comparisons."
        )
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


def _routes(weeks, drafts, normal, players, teams):
    routes = []
    for fh, ordinary in (weeks, weeks[::-1]):
        draft = drafts[fh]
        cap = players[draft["captain_id"]]
        routes.append(
            {
                "free_hit_week": fh,
                "free_hit_points": draft["free_hit_points"],
                "free_hit_captain": {
                    "player_id": cap["id"],
                    "name": cap["web_name"],
                    "team": teams[cap["team"]]["short_name"],
                },
                "normal_week": normal[ordinary],
                "total_points": round(draft["free_hit_points"] + normal[ordinary]["points"], 2),
            }
        )
    return sorted(routes, key=lambda r: -r["total_points"])
