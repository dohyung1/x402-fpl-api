"""
FPL API client with in-memory caching.

Base URL: https://fantasy.premierleague.com/api/

Cache TTL defaults to 5 minutes (configurable via FPL_CACHE_TTL_SECONDS).
During live matches, callers that need fresh data should pass ttl=0.
"""

import asyncio
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from app.config import settings

MAX_RETRIES = 2
RETRY_DELAY = 1.0  # seconds

logger = logging.getLogger(__name__)

_cache: dict[str, tuple[Any, float]] = {}  # key → (data, expires_at)


class _Fetch(Protocol):
    async def __call__(self, path: str, /, *, ttl: int | None = None) -> Any: ...


_provider: ContextVar[tuple[_Fetch, datetime] | None] = ContextVar("fpl_provider", default=None)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}


@contextmanager
def use_provider(fetch: _Fetch, *, as_of: datetime) -> Iterator[None]:
    """Use an isolated data source and deadline clock in the current context."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    token = _provider.set((fetch, as_of))
    try:
        yield
    finally:
        _provider.reset(token)


async def _fetch(path: str, ttl: int | None = None) -> Any:
    """Fetch a FPL API path, returning parsed JSON. Uses cache unless ttl=0."""
    if (provider := _provider.get()) is not None:
        fetch, _ = provider
        return await fetch(path, ttl=ttl)

    if ttl is None:
        ttl = settings.fpl_cache_ttl_seconds

    url = f"{settings.fpl_base_url}{path}"
    now = time.monotonic()

    if ttl > 0 and url in _cache:
        data, expires_at = _cache[url]
        if now < expires_at:
            return data

    last_exc = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient(headers=HEADERS, timeout=10.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
                break
        except (httpx.HTTPStatusError, httpx.ConnectError, httpx.TimeoutException) as exc:
            if (
                isinstance(exc, httpx.HTTPStatusError)
                and 400 <= exc.response.status_code < 500
                and exc.response.status_code != 408
            ):
                raise
            last_exc = exc
            if attempt < MAX_RETRIES:
                logger.warning("FPL API attempt %d failed for %s: %s", attempt + 1, path, exc)
                await asyncio.sleep(RETRY_DELAY * (attempt + 1))
            else:
                raise
    else:
        raise last_exc  # type: ignore[misc]

    if ttl > 0:
        _cache[url] = (data, now + ttl)

    return data


async def get_bootstrap() -> dict:
    """
    GET /bootstrap-static/

    Returns all players, teams, gameweeks, scoring rules.
    This is the main data source — ~1 MB JSON, cache aggressively.
    """
    data = await _fetch("/bootstrap-static/")
    if _expired_deadline(data):
        # Fixtures and manager history may also predate the deadline.
        if _provider.get() is None:
            _cache.clear()
        data = await _fetch("/bootstrap-static/", ttl=0)
        if _expired_deadline(data):
            raise ValueError("FPL has not rolled over the elapsed deadline yet. Retry after the update.")
    return data


def _expired_deadline(data):
    for event in data.get("events", []):
        if event.get("is_next") and event.get("deadline_time"):
            provider = _provider.get()
            now = provider[1] if provider is not None else datetime.now(UTC)
            return datetime.fromisoformat(event["deadline_time"]) <= now
    return False


async def get_fixtures() -> list:
    """
    GET /fixtures/

    All 380 fixtures with FDR ratings, scores, gameweek numbers.
    """
    return await _fetch("/fixtures/")


async def get_live_points(gameweek: int) -> dict:
    """
    GET /event/{gw}/live/

    Real-time points during live matches. Short TTL (30s) for accuracy.
    """
    return await _fetch(f"/event/{gameweek}/live/", ttl=30)


async def get_player_summary(player_id: int) -> dict:
    """
    GET /element-summary/{player_id}/

    Per-player fixture history and upcoming fixtures.
    """
    return await _fetch(f"/element-summary/{player_id}/")


async def get_team_picks(team_id: int, gameweek: int) -> dict:
    """
    GET /entry/{team_id}/event/{gw}/picks/

    A specific FPL team's squad picks for a gameweek.
    """
    return await _fetch(f"/entry/{team_id}/event/{gameweek}/picks/", ttl=60)


async def get_team_history(team_id: int) -> dict:
    """
    GET /entry/{team_id}/history/

    Season history, past GW ranks, chips used.
    """
    return await _fetch(f"/entry/{team_id}/history/")


def get_current_gameweek(bootstrap: dict) -> int:
    """Extract the current (or next) gameweek number from bootstrap data."""
    for gw in bootstrap["events"]:
        if gw["is_current"]:
            return gw["id"]
    for gw in bootstrap["events"]:
        if gw["is_next"]:
            return gw["id"]
    # Fallback: last finished
    finished = [gw for gw in bootstrap["events"] if gw["finished"]]
    return finished[-1]["id"] if finished else 1


def get_next_gameweek(bootstrap: dict) -> int:
    """Extract the next gameweek number from bootstrap data."""
    for gw in bootstrap["events"]:
        if gw["is_next"]:
            return gw["id"]
    # If no next, current is the latest
    return get_current_gameweek(bootstrap)


async def get_event_status() -> dict:
    """
    GET /event-status/

    Bonus points processing status — whether points are confirmed or provisional.
    Returns status per day: [{bonus_added: true, date: "2026-03-18", ...}]
    """
    return await _fetch("/event-status/", ttl=60)


async def get_league_standings(league_id: int) -> dict:
    """
    GET /leagues-classic/{league_id}/standings/

    Classic league standings with manager names, ranks, and total points.
    """
    return await _fetch(f"/leagues-classic/{league_id}/standings/", ttl=120)


async def get_manager_transfers(team_id: int) -> list:
    """
    GET /entry/{team_id}/transfers/

    All transfers made this season, ordered by most recent first.
    """
    return await _fetch(f"/entry/{team_id}/transfers/", ttl=120)


async def get_manager_info(team_id: int) -> dict:
    """
    GET /entry/{team_id}/

    Manager profile: name, team name, overall rank, favourite team.
    """
    return await _fetch(f"/entry/{team_id}/", ttl=120)


CHIP_CODES = {"wildcard", "bboost", "freehit", "3xc"}


def get_chip_windows(bootstrap: dict, chips_used: list[dict], planning_gw: int) -> dict[str, tuple[int, int]]:
    """First and last playable weeks left in each allocation covering planning_gw."""
    # get_next_gameweek falls back to the last event after the final deadline.
    if any(
        event["id"] == planning_gw and (event.get("finished") or event.get("is_current"))
        for event in bootstrap.get("events", [])
    ):
        return {}

    windows = bootstrap.get("chips")
    if not windows:
        # Older bootstrap snapshots omit chip metadata.
        windows = [
            {"name": name, "start_event": start, "stop_event": stop}
            for name in CHIP_CODES
            for start, stop in [(2 if name in ("wildcard", "freehit") else 1, 19), (20, 38)]
        ]

    windows_left = {}
    freehit_cooldown = any(c["name"] == "freehit" and c["event"] == planning_gw - 1 for c in chips_used)
    for window in windows:
        name = window.get("name")
        start, stop = window.get("start_event"), window.get("stop_event")
        if name not in CHIP_CODES or not isinstance(start, int) or not isinstance(stop, int):
            continue
        if start <= planning_gw <= stop and not any(
            chip["name"] == name and start <= chip["event"] <= planning_gw for chip in chips_used
        ):
            first = planning_gw + 1 if name == "freehit" and freehit_cooldown else planning_gw
            if first <= stop:
                windows_left[name] = (first, stop)
    return windows_left


def get_chip_deadlines(bootstrap: dict, chips_used: list[dict], planning_gw: int) -> dict[str, int]:
    """Inclusive deadlines for chips playable in planning_gw."""
    windows = get_chip_windows(bootstrap, chips_used, planning_gw)
    return {name: stop for name, (first, stop) in windows.items() if first == planning_gw}


def get_chips_remaining(bootstrap: dict, chips_used: list[dict], planning_gw: int) -> list[str]:
    """Return sorted API chip codes using the raw history chips list."""
    return sorted(get_chip_deadlines(bootstrap, chips_used, planning_gw))


def _next_free_transfers(bootstrap: dict, history: dict, entry: dict, current_gw: int) -> int:
    """Replay weekly balances, preserving saved transfers during unlimited-transfer chips."""
    cap = 1 + bootstrap.get("game_settings", {}).get("max_extra_free_transfers", 4)
    unlimited = {c["event"] for c in history.get("chips", []) if c["name"] in ("wildcard", "freehit")}
    rows = {row["event"]: row for row in history.get("current", []) if row["event"] <= current_gw}
    rows[current_gw] = {**rows.get(current_gw, {}), **entry}
    balance = 1
    for gw, row in sorted(rows.items()):
        # Initial squad selection earns only the first transfer for GW2.
        if gw == 1 or gw in unlimited:
            continue
        if row.get("event_transfers_cost", 0) > 0:
            balance = 1
        else:
            balance = min(cap, max(0, balance - row.get("event_transfers", 0)) + 1)
    return balance


async def get_manager_status(team_id: int, bootstrap: dict) -> dict:
    """Return current manager stats and estimated resources for the next deadline."""
    current_gw = get_current_gameweek(bootstrap)
    picks_data = await get_team_picks(team_id, current_gw)
    history_data = await get_team_history(team_id)

    entry_history = picks_data.get("entry_history", {})
    bank = entry_history.get("bank", 0) / 10  # convert to millions
    event_transfers = entry_history.get("event_transfers", 0)
    overall_rank = entry_history.get("overall_rank", 0)
    total_points = entry_history.get("total_points", 0)

    # Calculate free transfers for next GW
    chips = history_data.get("chips", [])
    chip_this_gw = next((c["name"] for c in chips if c["event"] == current_gw), None)

    next_gw = get_next_gameweek(bootstrap)
    free_transfers = _next_free_transfers(bootstrap, history_data, entry_history, current_gw)
    chips_remaining = get_chips_remaining(bootstrap, chips, next_gw)

    return {
        "bank": round(bank, 1),
        "free_transfers": free_transfers,
        "overall_rank": overall_rank,
        "total_points": total_points,
        "current_gameweek": current_gw,
        "next_gameweek": next_gw,
        "chips_used": [{"name": c["name"], "gameweek": c["event"]} for c in chips],
        "chips_remaining": chips_remaining,
        "chip_active_this_gw": chip_this_gw,
        "transfers_made_this_gw": event_transfers,
        "points_on_bench_this_gw": entry_history.get("points_on_bench", 0),
    }
