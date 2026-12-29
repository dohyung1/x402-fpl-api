"""Pre-deadline FPL projections. Supply bootstrap data as of the forecast date.

All priors and shrinkage weights are heuristics, not fitted parameters.
"""

from collections import defaultdict
from math import ceil, exp, isfinite


def _num(value, default=0.0):
    try:
        n = float(value)
    except (ValueError, TypeError):
        return default
    return n if isfinite(n) else default


def _clip(x, low=0.0, high=1.0):
    return min(high, max(low, x))


def build_context(bootstrap, fixtures, gameweek):
    """Precompute fixture multipliers once for the whole player pool."""
    teams = {t["id"]: t for t in bootstrap.get("teams", [])}
    results = defaultdict(list)
    played = defaultdict(int)
    schedule = defaultdict(list)
    ordered = sorted(fixtures, key=lambda f: (f.get("kickoff_time") or "", f.get("event") or 0, f.get("id") or 0))
    for f in ordered:
        if not 0 < (f.get("event") or 0) < gameweek or not f.get("finished"):
            continue
        for side, other in (("h", "a"), ("a", "h")):
            team = f["team_" + side]
            played[team] += 1
            gf, ga = f.get(f"team_{side}_score"), f.get(f"team_{other}_score")
            if gf is not None and ga is not None:
                results[team, side].append((gf, ga))

    def strength(team, side, metric):
        venue = "home" if side == "h" else "away"
        rating = teams.get(team, {}).get(f"strength_{metric}_{venue}")
        if not isinstance(rating, (int, float)) or not 1000 <= rating <= 1400:
            return 0.0
        return _clip((rating - 1100) / 1000, -0.2, 0.2)

    def form(team, side, column):
        # Six same-venue matches, shrunk toward six league-average matches.
        sample = results[team, side][-6:]
        baseline = 1.6 if (side == "h") == (column == 0) else 1.3
        return sum(_clip(row[column], 0, 5) - baseline for row in sample) / (6 + len(sample))

    for f in ordered:
        if f.get("event") != gameweek:
            continue
        for side, other in (("h", "a"), ("a", "h")):
            team, opp = f["team_" + side], f["team_" + other]
            edge = (0.08 if side == "h" else -0.08) + 0.09 * (3 - _num(f.get(f"team_{side}_difficulty"), 3))
            attack = edge + strength(team, side, "attack") - strength(opp, other, "defence")
            attack += 0.24 * (form(team, side, 0) + form(opp, other, 1))
            risk = -edge + strength(opp, other, "attack") - strength(team, side, "defence")
            risk += 0.24 * (form(opp, other, 0) + form(team, side, 1))
            schedule[team].append(
                {
                    "fixture": f.get("id"),
                    "opponent": opp,
                    "is_home": side == "h",
                    "attack": _clip(1 + attack, 0.55, 1.65),
                    "risk": _clip(1 + risk, 0.55, 1.65),
                }
            )
    elapsed = sum(bool(e.get("finished")) and e["id"] < gameweek for e in bootstrap.get("events", []))
    return {"gameweek": gameweek, "fixtures": dict(schedule), "played": dict(played), "elapsed": elapsed}


def _minutes(player, games, recent):
    """Estimate mean minutes, appearance probability and probability of 60+."""
    minutes = max(0, _num(player.get("minutes")))
    starts = _num(player.get("starts"), minutes / 90)
    games = max(games, ceil(minutes / 90), starts, 1)
    if not minutes:
        starts = 0
    mean = minutes / games
    # Infer substitute appearances from minutes beyond typical starts.
    start = _clip(starts / games)
    appearance = _clip(start + max(0, mean - 82 * start) / 22, mean / 90)
    long = _clip(min(start, mean / 75), max(0, (mean - 59 * appearance) / 31), appearance)
    if recent:
        # Retain season evidence even after a short run of starts or absences.
        n = 3 + len(recent)
        mean = (3 * mean + sum(recent)) / n
        appearance = (3 * appearance + sum(m > 0 for m in recent)) / n
        long = (3 * long + sum(m >= 60 for m in recent)) / n
    chance = _num(
        player.get("chance_of_playing_next_round"),
        {"d": 50, "i": 0, "s": 0, "u": 0, "n": 0}.get(player.get("status"), 100),
    )
    available = _clip(chance / 100)
    return mean * available, appearance * available, long * available


def _tail(mean, threshold):
    """Poisson probability of reaching an integer scoring threshold."""
    term = total = exp(-mean)
    for k in range(1, threshold):
        term *= mean / k
        total += term
    return _clip(1 - total)


def project(player, context, history=None):
    """Return additive expected points and a 0–1 evidence/rotation risk index.

    History accepts an element-summary response or its history rows. Undated
    rows inform minutes only. Underlying stats require a prior round.
    """
    pos = player["element_type"]
    team = player["team"]
    gw = context["gameweek"]
    rows = history.get("history", []) if isinstance(history, dict) else history
    prior = [r for r in rows or [] if r.get("minutes") is not None and _num(r.get("round"), gw - 1) < gw]
    prior.sort(key=lambda r: (r.get("kickoff_time") or "", _num(r.get("round")), r.get("fixture") or 0))
    recent = [_clip(_num(r["minutes"]), 0, 90) for r in prior[-6:]]
    games = context["played"].get(team, context["elapsed"] or gw - 1)
    mins, play, long = _minutes(player, games, recent)
    exposure = mins / 90
    sample = max(0, _num(player.get("minutes")) / 90)
    weight = sample / (sample + 6)

    def rate(key, baseline, cap):
        value = _num(player.get(key + "_per_90"), -1)
        if value < 0:
            total = _num(player.get(key), -1)
            if total < 0 or not sample:
                return baseline
            value = total / sample
        return weight * min(value, cap) + (1 - weight) * baseline

    def recent_rate(key, baseline, cap):
        # Pool match totals by exposure. Shrink toward the season estimate
        # with ten full matches of prior weight (at most 1/3 recent data).
        season = rate(key, baseline, cap)
        minutes = total = matches = 0
        for row in reversed(prior):
            round_id = _num(row.get("round"))
            played = _num(row["minutes"])
            value = _num(row.get(key), -1)
            if not (0 < round_id < gw and round_id.is_integer() and 0 < played <= 90 and value >= 0):
                continue
            minutes += played
            total += value
            matches += 1
            if matches == 5:
                break
        if not minutes:
            return season, 1.0
        retained = 900 / (900 + minutes)
        return retained * season + (1 - retained) * min(cap, 90 * total / minutes), retained

    # Penalty xG already lives in observed xG. Split only the prior into
    # open play and spot kicks, with a separate expected miss deduction.
    taker = _num(player.get("penalties_order")) == 1
    goal_value = {1: 10, 2: 6, 3: 5, 4: 4}[pos]
    xg, retained = recent_rate("expected_goals", {1: 0, 2: 0.06, 3: 0.16, 4: 0.32}[pos], 1.5)
    xa, _ = recent_rate("expected_assists", {1: 0, 2: 0.07, 3: 0.14, 4: 0.12}[pos], 1)
    has_xg = any(_num(player.get(key), -1) >= 0 for key in ("expected_goals", "expected_goals_per_90"))
    prior_share = retained * (1 - weight if has_xg else 1.0)
    penalty = 0.1 * (0.79 * prior_share * goal_value - 2 * 0.21) if taker else 0.0
    xgc, _ = recent_rate("expected_goals_conceded", 1.45, 4)
    bonus = rate("bonus", 0.12, 3)
    saves = rate("saves", 3, 9)
    dc = rate("defensive_contribution", {1: 0, 2: 7, 3: 5, 4: 3}[pos], 24)
    # Approximate nonlinear thresholds conditional on appearing.
    duration = exposure / play if play else 0
    defensive = 2 * play * _tail(dc * duration, 10 if pos == 2 else 12) if pos != 1 else 0.0
    parts = dict.fromkeys(
        (
            "appearance",
            "goals",
            "assists",
            "penalties",
            "clean_sheet",
            "goals_conceded",
            "saves",
            "bonus",
            "defensive_contribution",
        ),
        0.0,
    )
    details = []
    for fixture in context["fixtures"].get(team, []):
        attack = fixture["attack"]
        conceded = xgc * fixture["risk"]
        mu = conceded * duration
        # E[floor(N/2)] = (E[N] - P(N odd))/2 for Poisson N.
        loss = -play * (mu / 2 - (1 - exp(-2 * mu)) / 4) if pos <= 2 else 0.0
        save_points = 0.0
        if pos == 1:
            workload = saves * duration * fixture["risk"] ** 0.5
            save_points = play * sum(_tail(workload, k) for k in range(3, 37, 3))
        scores = {
            "appearance": play + long,
            "goals": exposure * attack * goal_value * xg,
            "assists": exposure * attack * 3 * xa,
            "penalties": exposure * attack * penalty,
            "clean_sheet": long * {1: 4, 2: 4, 3: 1, 4: 0}[pos] * exp(-conceded),
            "goals_conceded": loss,
            "saves": save_points,
            "bonus": exposure * bonus,
            "defensive_contribution": defensive,
        }
        for name, value in scores.items():
            parts[name] += value
        details.append({**fixture, "points": sum(scores.values()), "components": scores})
    count = len(details)
    return {
        "points": sum(parts.values()),
        "components": parts,
        "fixtures": details,
        "expected_minutes": mins * count,
        "uncertainty": 1 - (weight + long) / 2 if count else 0.0,
    }
