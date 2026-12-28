"""Measure the points impact of published picks in a classic mini-league."""

import asyncio
from collections import Counter

from app.algorithms.validation import validate_squad
from app.fpl_client import get_bootstrap, get_fixtures, get_league_standings, get_team_picks


def exposure_report(bootstrap, fixtures, gw, entries, responses, team_id=None, has_next=False):
    players = {p["id"]: p for p in bootstrap["elements"]}
    teams = {t["id"]: t for t in bootstrap["teams"]}
    playing = {f[k] for f in fixtures if f.get("event") == gw for k in ("team_h", "team_a")}
    if not playing:
        return {"error": "No fixtures verified for the current gameweek."}
    owned, weights, captains = Counter(), Counter(), Counter()
    valid = 0
    personal = None
    for entry, result in zip(entries, responses, strict=True):
        if not isinstance(result, dict):
            continue
        picks = result.get("picks", [])
        if validate_squad(picks, players, teams) or any(
            type(p.get("multiplier")) is not int or not 0 <= p["multiplier"] <= 3 for p in picks
        ):
            continue
        multipliers = {p["element"]: p["multiplier"] for p in picks}
        if team_id == entry:
            personal = multipliers
        valid += 1
        owned.update(multipliers.keys())
        weights.update(multipliers)
        captains.update(pid for pid, m in multipliers.items() if m > 1)
    if not valid:
        return {"error": "No validated public squads for this gameweek."}
    rows = []
    for pid, count in owned.items():
        p = players[pid]
        if p["team"] not in playing or not weights[pid]:
            continue
        row = {
            "player_id": pid,
            "name": p["web_name"],
            "team": teams[p["team"]]["short_name"],
            "owned_by": count,
            "captained_by": captains[pid],
            "ownership_pct": round(100 * count / valid, 2),
            "effective_ownership_pct": round(100 * weights[pid] / valid, 2),
        }
        if personal is not None and valid > 1:
            mine = personal.get(pid, 0)
            row["your_multiplier"] = mine
            row["swing_per_point_vs_other_managers"] = round(mine - (weights[pid] - mine) / (valid - 1), 3)
        rows.append(row)
    rows.sort(key=lambda r: -r["effective_ownership_pct"])
    swings = sorted((r for r in rows if "your_multiplier" in r), key=lambda r: r["swing_per_point_vs_other_managers"])
    return {
        "gameweek": gw,
        "sampled": len(entries),
        "validated": valid,
        "skipped": len(entries) - valid,
        "partial": bool(has_next or valid != len(entries)),
        "team_in_sample": personal is not None if team_id else None,
        "highest_exposure": rows[:10],
        "personal_note": "Team not in the validated sample. Verify this season’s IDs or check the standings page."
        if team_id and personal is None
        else None,
        "your_upside": [r for r in reversed(swings) if r["swing_per_point_vs_other_managers"] > 0][:5],
        "your_threats": [r for r in swings if r["swing_per_point_vs_other_managers"] < 0][:5],
        "basis": "Top 50 standings at most. Published multipliers include captaincy and chips; auto-subs can change them. Swing is your gain per player point against the other sampled managers' average. No future picks inferred.",
    }


async def get_league_exposure(league_id: int, team_id: int | None = None) -> dict:
    bootstrap, fixtures, league = await asyncio.gather(get_bootstrap(), get_fixtures(), get_league_standings(league_id))
    gw = next((e["id"] for e in bootstrap["events"] if e.get("is_current")), None)
    if not gw:
        return {"error": "No current gameweek with published picks."}
    standings = league["standings"]
    ids = list(dict.fromkeys(s["entry"] for s in standings["results"]))
    entries = ids[:50]
    gate = asyncio.Semaphore(4)

    async def fetch(entry):
        async with gate:
            return await get_team_picks(entry, gw)

    results = await asyncio.gather(*(fetch(entry) for entry in entries), return_exceptions=True)
    return exposure_report(
        bootstrap, fixtures, gw, entries, results, team_id, standings.get("has_next") or len(ids) > 50
    )
