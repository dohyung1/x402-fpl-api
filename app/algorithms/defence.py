"""Club defence and opponent scoring form from completed FPL fixtures."""

import asyncio
from datetime import datetime

from app.fpl_client import get_bootstrap, get_fixtures, get_next_gameweek


def _defence(matches: list[dict]) -> dict:
    played = len(matches)
    conceded = sum(m["goals_conceded"] for m in matches)
    clean_sheets = sum(m["goals_conceded"] == 0 for m in matches)
    return {
        "played": played,
        "goals_conceded": conceded,
        "goals_conceded_per_game": round(conceded / played, 2) if played else None,
        "clean_sheets": clean_sheets,
        "clean_sheet_rate": round(clean_sheets / played, 3) if played else None,
    }


def _recent_attack(matches: list[dict]) -> dict:
    recent = matches[-5:]
    goals = sum(m["goals_scored"] for m in recent)
    return {
        "played": len(recent),
        "goals_scored": goals,
        "goals_per_game": round(goals / len(recent), 2) if recent else None,
    }


def defensive_table(bootstrap: dict, fixtures: list[dict], gameweek: int) -> dict:
    """Build a pre-gameweek table without using target-week scores or live team ratings."""
    if not 1 <= gameweek <= 38:
        raise ValueError("gameweek must be between 1 and 38")

    teams = {t["id"]: t for t in bootstrap["teams"]}
    history = {team: [] for team in teams}
    upcoming = {team: [] for team in teams}
    target = next((e for e in bootstrap.get("events", []) if e["id"] == gameweek), {})
    deadline = target.get("deadline_time")

    for fixture in fixtures:
        event = fixture.get("event")
        if not event or event > gameweek:
            continue
        home, away = fixture["team_h"], fixture["team_a"]
        if home not in teams or away not in teams:
            continue
        if event < gameweek:
            if not fixture.get("finished"):
                continue
            if fixture.get("team_h_score") is None or fixture.get("team_a_score") is None:
                continue
            kickoff = fixture.get("kickoff_time")
            if deadline and kickoff and datetime.fromisoformat(kickoff) >= datetime.fromisoformat(deadline):
                continue

        for team, opponent, venue in ((home, away, "H"), (away, home, "A")):
            match = {
                "gameweek": event,
                "fixture_id": fixture.get("id"),
                "kickoff_time": fixture.get("kickoff_time"),
                "opponent_id": opponent,
                "opponent": teams[opponent]["short_name"],
                "venue": venue,
            }
            if event == gameweek:
                upcoming[team].append(match)
            else:
                match["goals_scored"] = fixture["team_h_score" if venue == "H" else "team_a_score"]
                match["goals_conceded"] = fixture["team_a_score" if venue == "H" else "team_h_score"]
                history[team].append(match)

    # Keep missing timestamps from pushing recent matches out of the window.
    for matches in [*history.values(), *upcoming.values()]:
        if all(m["kickoff_time"] for m in matches):
            matches.sort(key=lambda m: m["kickoff_time"])
        else:
            matches.sort(key=lambda m: (m["gameweek"], m["fixture_id"] or 0))

    rows = []
    for team_id, team in teams.items():
        matches = history[team_id]
        opponents = upcoming[team_id]
        for match in opponents:
            match["recent_attack"] = _recent_attack(history[match["opponent_id"]])
        rows.append(
            {
                "team_id": team_id,
                "team": team["short_name"],
                "team_name": team.get("name", team["short_name"]),
                "season": _defence(matches),
                "last_five": {**_defence(matches[-5:]), "results": matches[-5:]},
                "home": _defence([m for m in matches if m["venue"] == "H"]),
                "away": _defence([m for m in matches if m["venue"] == "A"]),
                "fixture_count": len(opponents),
                "is_blank": not opponents,
                "is_double": len(opponents) >= 2,
                "next_opponents": opponents,
            }
        )

    return {
        "gameweek": gameweek,
        "teams": rows,
        "limitations": [
            "Actual scores only. No xGC or predicted clean-sheet probabilities.",
            "Recent form uses up to five completed matches, oldest first. Missing kickoff times use gameweek and fixture ID order. Small samples can be misleading.",
            "Clean-sheet rates are fractions. Rates are null for empty samples.",
            "Only earlier gameweeks count. Deadline checks need kickoff and deadline times. "
            "Final whistle times and historical schedule changes are unavailable.",
        ],
    }


async def get_defensive_analysis(gameweek: int | None = None) -> dict:
    """Analyse every club for the requested gameweek, defaulting to FPL's next event."""
    bootstrap, fixtures = await asyncio.gather(get_bootstrap(), get_fixtures())
    if gameweek is None:
        gameweek = get_next_gameweek(bootstrap)
    return defensive_table(bootstrap, fixtures, gameweek)
