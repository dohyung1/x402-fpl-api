"""Experimental Monte Carlo estimates for classic league points standings."""

import asyncio
import math
import random
from statistics import mean, stdev

from app.algorithms import INJURY_STATUSES
from app.algorithms.captain import _build_fixture_map
from app.fpl_client import (
    get_bootstrap,
    get_chips_remaining,
    get_current_gameweek,
    get_fixtures,
    get_league_standings,
    get_next_gameweek,
    get_team_history,
    get_team_picks,
)

MAX_ANALYZED = 10
MAX_SIMULATIONS = 20_000
DEFAULT_SIMULATIONS = 5_000
# Illustrative incremental points, not fitted estimates. Only one chip per deadline.
CHIP_POINTS = {"bboost": 10, "3xc": 5, "freehit": 6, "wildcard": 4}


def _history_stats(history, events):
    """Shrink net scores relative to each week's average toward an average manager."""
    scores = []
    recent = []
    finished = [gw for gw, event in events.items() if event.get("finished")]
    last = max(finished, default=0)
    for row in history.get("current") or []:
        gw = row.get("event")
        if gw not in finished or row.get("points") is None:
            continue
        net = row["points"] - (row.get("event_transfers_cost") or 0)
        scores.append(net - (events[gw].get("average_entry_score") or 50))
        if gw > last - 5:
            recent.append(net)
    # Ten prior weeks of zero advantage and 12 points of weekly variation.
    n = len(scores)
    spread = stdev(scores) if n > 1 else 12
    return {
        "history_weeks": n,
        "momentum_last_5gw": round(mean(recent), 1) if recent else None,
        "weekly_edge": round(max(-8, min(8, sum(scores) / (n + 10))), 2),
        "weekly_sd": round(max(7, min(22, (n * spread + 120) / (n + 10))), 2),
    }


def _squad_stats(data, players, fixture_map):
    picks = data.get("picks") or []
    starters = [p for p in picks if 1 <= (p.get("position") or 0) <= 11 and p.get("element") in players]
    quality = 0.0
    injured = 0
    for pick in starters:
        player = players[pick["element"]]
        ppg = float(player.get("points_per_game") or player.get("form") or 0)
        form = float(player.get("form") or 0)
        games = fixture_map.get(player.get("team"), [])
        ease = sum(1 + (3 - game["fdr"]) * 0.1 for game in games) if fixture_map else 1
        available = 1.0
        if player.get("status") in INJURY_STATUSES:
            injured += 1
            chance = player.get("chance_of_playing_next_round")
            available = chance / 100 if chance is not None else 0.5
        quality += (ppg + form) / 2 * ease * available * (2 if pick.get("is_captain") else 1)
    bank = (data.get("entry_history") or {}).get("bank")
    return {
        "squad_quality": round(quality, 1) if len(starters) == 11 else None,
        "injured_starters": injured if starters else None,
        "bank": bank / 10 if bank is not None else None,
        "team_value": sum(players[p["element"]].get("now_cost", 0) for p in picks) / 10
        if picks and all(p.get("element") in players for p in picks)
        else None,
    }


def _simulate(managers, weeks, deadlines, simulations, seed):
    """Sample summed independent weekly residuals in one draw per manager and trial.

    A common league-wide scoring baseline cancels from ranks. Squad strength
    affects only the next deadline as future transfers are unknown.
    """
    rng = random.Random(seed)
    qualities = [m["squad_quality"] for m in managers if m["squad_quality"] is not None]
    baseline = mean(qualities) if qualities else 0
    boosts = []
    for m in managers:
        chips = m["chips_remaining"]
        if chips is not None:
            values = sorted((CHIP_POINTS.get(c, 0) for c in chips), reverse=True)
            boosts.append(sum(values[:deadlines]))
        else:
            boosts.append(None)
    known = [v for v in boosts if v is not None]
    neutral = mean(known) if known else 0
    forecasts = []
    for m, boost in zip(managers, boosts):
        quality = m["squad_quality"]
        adjustment = 0
        if deadlines and quality is not None:
            adjustment = max(-12, min(12, (quality - baseline) / 2))
        expected = m["total_points"] + weeks * m["weekly_edge"] + adjustment
        expected += neutral if boost is None else boost
        forecasts.append((expected, math.sqrt(weeks) * m["weekly_sd"]))

    shares = [0.0] * len(managers)
    outright = [0] * len(managers)
    tied = [0] * len(managers)
    ties = 0
    trials = simulations if weeks and len(managers) > 1 else 1
    for _ in range(trials):
        scores = [round(rng.gauss(mu, sigma)) if sigma else mu for mu, sigma in forecasts]
        best = max(scores)
        winners = [i for i, score in enumerate(scores) if score == best]
        if len(winners) > 1:
            ties += 1
        for i in winners:
            shares[i] += 1 / len(winners)
            if len(winners) > 1:
                tied[i] += 1
            else:
                outright[i] += 1
    for i, manager in enumerate(managers):
        manager.update(
            win_probability=round(100 * shares[i] / trials, 2),
            outright_win_probability=round(100 * outright[i] / trials, 2),
            tied_first_probability=round(100 * tied[i] / trials, 2),
        )
    return {
        "method": "monte_carlo",
        "experimental": True,
        "seed": seed,
        "iterations": trials if weeks and len(managers) > 1 else 0,
        "tie_probability": round(100 * ties / trials, 2),
        "tie_policy": "Equal shares for joint highest points. Transfer tiebreaks are not modeled.",
        "assumptions": "Uncalibrated percentages among modeled managers only. Independent normal weekly "
        "scores based on completed net history, next XI and estimated chip gains. "
        "Transfers and shared player outcomes are not simulated.",
    }


async def analyze_league(league_id: int, *, simulations: int = DEFAULT_SIMULATIONS, seed: int = 27) -> dict:
    """Estimate title shares for the top entries on the first standings page."""
    if type(simulations) is not int or not 1 <= simulations <= MAX_SIMULATIONS:
        raise ValueError(f"simulations must be between 1 and {MAX_SIMULATIONS}")
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    bootstrap, data = await asyncio.gather(get_bootstrap(), get_league_standings(league_id))
    page = data.get("standings", {})
    standings = page.get("results", [])
    if not standings:
        return {"league_id": league_id, "error": "League not found or has no standings."}

    events = {e["id"]: e for e in bootstrap["events"]}
    current = get_current_gameweek(bootstrap)
    next_gw = get_next_gameweek(bootstrap)
    remaining = sum(not e.get("finished") for e in events.values())
    deadlines = sum(not e.get("finished") and gw >= next_gw and not e.get("is_current") for gw, e in events.items())
    top = standings[:MAX_ANALYZED]
    players = {p["id"]: p for p in bootstrap.get("elements", [])}
    warnings = []
    fixture_map = {}
    details = [({}, {}) for _ in top]
    fixtures = []
    if remaining:
        limit = asyncio.Semaphore(4)

        async def fetch(fn, *args):
            async with limit:
                return await fn(*args)

        tasks = [
            fetch(fn, m["entry"], *args)
            for m in top
            for fn, args in [(get_team_picks, (current,)), (get_team_history, ())]
        ]
        fixtures, *results = await asyncio.gather(fetch(get_fixtures), *tasks, return_exceptions=True)
        details = list(zip(results[::2], results[1::2]))
        if deadlines and isinstance(fixtures, list):
            teams = {t["id"]: t for t in bootstrap.get("teams", [])}
            try:
                fixture_map = _build_fixture_map(fixtures, next_gw, teams_by_id=teams)
            except (KeyError, TypeError):
                # Missing difficulty data must not turn a team into a blank.
                fixture_map = {}
        if deadlines and not fixture_map:
            warnings.append("Next fixtures unavailable. Using neutral difficulty.")
    # Standings may already include live points. Approximate only unplayed minutes.
    weeks = float(deadlines)
    if remaining > deadlines:
        games = [f for f in fixtures if f.get("event") == current] if isinstance(fixtures, list) else []
        weeks += (
            mean(0 if f.get("finished") else 1 - min(90, f.get("minutes") or 0) / 90 for f in games) if games else 0.5
        )
        warnings.append("Live standings are provisional. Remaining play is approximated.")

    managers = []
    for row, (picks, history) in zip(top, details):
        picks = picks if isinstance(picks, dict) else {}
        history = history if isinstance(history, dict) else {}
        raw_history_chips = history.get("chips")
        chips = (
            get_chips_remaining(bootstrap, raw_history_chips, next_gw)
            if isinstance(raw_history_chips, list)
            and all(isinstance(c, dict) and "name" in c and isinstance(c.get("event"), int) for c in raw_history_chips)
            else None
        )
        manager = {
            "manager_name": row.get("player_name"),
            "team_name": row.get("entry_name"),
            "team_id": row["entry"],
            "rank": row.get("rank"),
            "total_points": row["total"],
            "gw_points": row.get("event_total"),
            "points_from_leader": row["total"] - top[0]["total"],
            "chips_remaining": chips if deadlines else [],
            **_history_stats(history, events),
            **_squad_stats(picks, players, fixture_map),
        }
        issues = []
        if remaining:
            if manager["history_weeks"] < 5:
                issues.append("Limited completed history")
            if deadlines and manager["squad_quality"] is None:
                issues.append("Incomplete starting XI")
            if deadlines and chips is None:
                issues.append("Unknown chips")
        manager["data_issues"] = issues
        managers.append(manager)

    partial = bool(page.get("has_next") or len(top) < len(standings) or page.get("page", 1) != 1)
    if partial:
        warnings.append("Partial league coverage. Shares are conditional on the analyzed entries only.")
    limited = sum(bool(m["data_issues"]) for m in managers)
    if limited:
        warnings.append(f"Limited data for {limited} managers. Missing inputs use neutral estimates.")
    simulation = await asyncio.to_thread(_simulate, managers, weeks, deadlines, simulations, seed)
    simulation["reliability"] = "limited" if warnings else "experimental" if remaining else "final_points"
    best = max(m["win_probability"] for m in managers)
    names = ", ".join(m["manager_name"] or str(m["team_id"]) for m in managers if m["win_probability"] == best)
    insights = [
        f"Experimental first-place share among {len(top)} analyzed managers — {names} ({best}% each)."
        if remaining
        else f"Highest final points among analyzed managers — {names}."
    ]
    return {
        "league_id": league_id,
        "league_name": data.get("league", {}).get("name", "Unknown"),
        "total_managers": len(standings),
        "gameweek": next_gw if events[current].get("finished") else current,
        "gameweeks_remaining": remaining,
        "analyzed_top": len(top),
        "coverage": {
            "complete": not partial,
            "has_next": bool(page.get("has_next")),
            "standings_returned": len(standings),
            "modeled": len(top),
            "limited_data": limited,
            "cutoff_tied": standings[len(top)]["total"] == top[-1]["total"]
            if len(standings) > len(top)
            else None
            if page.get("has_next")
            else False,
            "league_size": None if page.get("has_next") or page.get("page", 1) != 1 else len(standings),
        },
        "simulation": simulation,
        "managers": managers,
        "insights": insights + warnings,
    }
