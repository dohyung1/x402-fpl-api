"""Chip capacity before the next reset. All timestamps come from FPL."""

import asyncio
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.fpl_client import get_bootstrap, get_chip_deadlines, get_team_history


def chip_capacity(bootstrap: dict, history: dict, now: datetime) -> dict:
    if not isinstance(history.get("chips"), list) or not bootstrap.get("chips"):
        return {"error": "Chip history or season rules unavailable."}
    events = {e["id"]: datetime.fromisoformat(e["deadline_time"]) for e in bootstrap["events"]}
    remaining = sorted(g for g, deadline in events.items() if deadline > now)
    if not remaining:
        return {"status": "season_closed", "deadlines": []}
    gw = remaining[0]
    if not any(e["id"] == gw and e.get("is_next") for e in bootstrap["events"]):
        return {"error": "FPL is updating the gameweek. Retry after the deadline refresh."}
    used = history["chips"]
    active = [w for w in bootstrap["chips"] if w["start_event"] <= gw <= w["stop_event"]]
    if not active:
        return {"error": "No active chip windows reported by FPL."}
    stop = min(w["stop_event"] for w in active)
    weeks = [g for g in remaining if g <= stop]
    if weeks != list(range(gw, stop + 1)):
        return {"error": "FPL deadline schedule is incomplete."}
    slots = []
    for g in weeks:
        available = get_chip_deadlines(bootstrap, used, g)
        slots.append(
            {
                "gameweek": g,
                "deadline_utc": events[g].astimezone(UTC).isoformat(),
                "deadline_uk": events[g].astimezone(ZoneInfo("Europe/London")).isoformat(),
                "eligible_if_unused": sorted(k for k, v in available.items() if v == stop),
            }
        )
    expiring = sorted({c for slot in slots for c in slot["eligible_if_unused"]})

    # Each slot accepts one chip. Bound the state space by the available chip subsets.
    def capacity(schedule):
        states = {frozenset()}
        for slot in schedule:
            states = states | {s | {chip} for s in states for chip in slot["eligible_if_unused"] if chip not in s}
        return max(map(len, states))

    possible = capacity(slots)
    following_freehit = any(w["name"] == "freehit" and w["start_event"] == stop + 1 for w in bootstrap["chips"])
    return {
        "gameweek": gw,
        "expires_gw": stop,
        "expiring_unused": expiring,
        "deadlines": slots,
        "max_playable": possible,
        "unavoidable_expirations": len(expiring) - possible,
        "expirations_if_skipping_next": len(expiring) - capacity(slots[1:]),
        "must_play_now_to_minimize_expiry": possible > capacity(slots[1:]),
        "free_hit_warning": f"Free Hit in GW{stop} blocks Free Hit in GW{stop + 1}."
        if following_freehit and "freehit" in expiring
        else None,
        "basis": "One chip per week. Based on published history; pending activations are private. This checks capacity, not expected points.",
    }


async def get_deadline_check(team_id: int) -> dict:
    bootstrap, history = await asyncio.gather(get_bootstrap(), get_team_history(team_id))
    return chip_capacity(bootstrap, history, datetime.now(UTC))
