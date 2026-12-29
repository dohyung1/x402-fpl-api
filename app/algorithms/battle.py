"""One-week classic league scenarios using only published lineups."""

import asyncio
from collections import Counter
from math import exp, isfinite
from random import Random

from app.algorithms import selectable
from app.algorithms.projections import build_context, project
from app.algorithms.validation import validate_squad
from app.fpl_client import get_bootstrap, get_fixtures, get_league_standings, get_team_picks


def _positive(value):
    return type(value) is int and value > 0


def _lineup(response, players, teams, published):
    if response.get("entry_history", {}).get("event", published) != published:
        raise ValueError("Wrong picks gameweek")
    picks = response["picks"]
    if validate_squad(picks, players, teams):
        raise ValueError("Invalid squad")
    starters = {p["element"] for p in picks if p["position"] <= 11}
    captain = next(p["element"] for p in picks if p.get("is_captain") is True)
    return starters, captain


def _draw(rng, limit):
    """Knuth's Poisson sampler with exp(-expected points) precomputed."""
    product = 1.0
    count = 0
    while product > limit:
        product *= rng.random()
        count += 1
    return max(0, count - 1)


def _simulate(means, mine, theirs, rival_cap, gap, simulations, seed):
    rng = Random(seed)
    # Shared starters cancel at base weight. Keep their draws for captain bonuses.
    ours = mine - theirs
    opponents = theirs - mine
    limits = {pid: exp(-means[pid]) for pid in sorted(means)}
    counts = {pid: Counter() for pid in sorted(mine)}
    for _ in range(simulations):
        scores = {pid: _draw(rng, limit) for pid, limit in limits.items()}
        base = sum(scores[p] for p in ours) - sum(scores[p] for p in opponents) - scores[rival_cap]
        for pid, counter in counts.items():
            margin = base + scores[pid]
            counter[margin] += 1

    def outcomes(counter, offset):
        wins = sum(n for margin, n in counter.items() if margin + offset > 0)
        ties = counter[-offset]
        return {
            "win_pct": round(100 * wins / simulations, 2),
            "tie_pct": round(100 * ties / simulations, 2),
            "loss_pct": round(100 * (simulations - wins - ties) / simulations, 2),
        }

    return {pid: (outcomes(c, 0), outcomes(c, gap)) for pid, c in counts.items()}


async def simulate_battle(league_id: int, team_id: int, rival_id: int | None = None, simulations: int = 10000) -> dict:
    """Compare each starting captain against a fixed rival captain. Positive gaps favor you."""
    if not all(_positive(i) for i in (league_id, team_id)) or (
        rival_id is not None and (not _positive(rival_id) or rival_id == team_id)
    ):
        return {"error": "Use positive league and team IDs and a distinct rival."}
    if not _positive(simulations) or simulations > 100_000:
        return {"error": "Simulations must be an integer from 1 to 100000."}

    try:
        bootstrap, fixtures, league = await asyncio.gather(
            get_bootstrap(), get_fixtures(), get_league_standings(league_id)
        )
    except Exception:
        return {"error": "Could not fetch league, fixtures or player data."}

    try:
        standings = league["standings"]
        rows = standings["results"]
        partial = bool(standings.get("has_next") or standings.get("page", 1) != 1)
        totals = {}
        for row in rows:
            entry = row["entry"]
            if not _positive(entry) or entry in totals or type(row["total"]) is not int:
                return {"error": "Invalid standings data."}
            totals[entry] = row["total"]
        if team_id not in totals or (rival_id is not None and rival_id not in totals):
            return {"error": "Team or rival missing from the returned standings page.", "partial": partial}
        automatic = rival_id is None
        if automatic:
            # Standings order breaks equal-distance ties in favor of the higher rank.
            others = (i for i in totals if i != team_id)
            rival_id = min(others, key=lambda i: abs(totals[i] - totals[team_id]), default=None)
            if rival_id is None:
                return {"error": "No rival on the returned standings page.", "partial": partial}
        gap = totals[team_id] - totals[rival_id]
        events = bootstrap["events"]
        current = [e["id"] for e in events if e.get("is_current") is True]
        upcoming = [e["id"] for e in events if e.get("is_next") is True and not e.get("finished")]
        if (
            len(current) != 1
            or len(upcoming) != 1
            or not _positive(current[0])
            or not _positive(upcoming[0])
            or upcoming[0] != current[0] + 1
        ):
            return {"error": "Need a published current gameweek and a distinct next gameweek."}
        published, gw = current[0], upcoming[0]
        if not any(f.get("event") == gw for f in fixtures):
            return {"error": "No next-gameweek fixtures available."}
        players = {p["id"]: p for p in bootstrap["elements"]}
        teams = {t["id"]: t for t in bootstrap["teams"]}
        for fixture in fixtures:
            if fixture.get("event") != gw:
                continue
            home_team, away_team = fixture["team_h"], fixture["team_a"]
            if home_team == away_team or home_team not in teams or away_team not in teams or fixture.get("started"):
                return {"error": "Invalid or already started next-gameweek fixture."}
        if len(players) != len(bootstrap["elements"]) or len(teams) != len(bootstrap["teams"]):
            return {"error": "Duplicate player or team data."}
    except (KeyError, TypeError, AttributeError, ValueError):
        return {"error": "Invalid standings, gameweek or fixture data."}

    try:
        home, away = await asyncio.gather(get_team_picks(team_id, published), get_team_picks(rival_id, published))
    except Exception:
        return {"error": "Both published squads are required."}
    try:
        mine, my_cap = _lineup(home, players, teams, published)
        theirs, rival_cap = _lineup(away, players, teams, published)
        context = build_context(bootstrap, fixtures, gw)
        means = {}
        for pid in sorted(mine | theirs):
            points = project(players[pid], context)["points"]
            if type(points) not in (int, float) or not isfinite(points) or not 0 <= points <= 100:
                return {"error": "Invalid player projection."}
            means[pid] = points
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError):
        return {"error": "Invalid published squad or projection data."}

    seed = f"{league_id}:{team_id}:{rival_id}:{gw}"
    results = await asyncio.to_thread(_simulate, means, mine, theirs, rival_cap, gap, simulations, seed)
    rival_points = sum(means[p] for p in theirs) + means[rival_cap]
    base = sum(means[p] for p in mine) - rival_points
    playing = {f[key] for f in fixtures if f.get("event") == gw for key in ("team_h", "team_a")}
    scenarios = [
        {
            "captain_id": pid,
            "captain": players[pid].get("web_name", str(pid)),
            "club": teams[players[pid]["team"]].get("short_name"),
            "published_captain": pid == my_cap,
            "expected_gw_margin": round(base + means[pid], 2),
            "expected_gap_after": round(gap + base + means[pid], 2),
            "gameweek": weekly,
            "standings_after": cumulative,
        }
        for pid, (weekly, cumulative) in results.items()
        if players[pid]["team"] in playing and selectable(players[pid])
    ]
    if not scenarios:
        return {"error": "No eligible captain scenarios in the published starting XI."}
    scenarios.sort(key=lambda s: (-s["standings_after"]["win_pct"], -s["expected_gw_margin"]))
    return {
        "league_id": league_id,
        "team_id": team_id,
        "rival_id": rival_id,
        "rival_selection": "closest points on returned page" if automatic else "specified",
        "partial": partial,
        "published_gameweek": published,
        "gameweek": gw,
        "current_gap": gap,
        "shared_starters": len(mine & theirs),
        "rival_captain_id": rival_cap,
        "rival_captain": players[rival_cap].get("web_name", str(rival_cap)),
        "simulations": simulations,
        "seed": seed,
        "captain_scenarios": scenarios,
        "basis": "Gap = your points minus rival points. Win means strictly ahead; equal points tie regardless of rank. "
        "Current standings may change. Published XIs and rival captain held fixed, normal double captain only. "
        "No unpublished moves, hits, chips, vice-captain changes or substitutions modeled.",
        "uncertainty": "Illustrative, uncalibrated Poisson draws shared across teams and captain scenarios. "
        "Independent players, no negative scores or match correlations. Projections and actual lineups may differ.",
    }
