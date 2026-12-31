"""Pair predeadline FPL inputs with uncached official outcomes for the same season."""

import json
import logging
import math
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app import fpl_client

SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "data" / "snapshots"
logger = logging.getLogger(__name__)


def played_ranks(live: dict) -> dict[int, int]:
    """Rank appearances by points (1, 2, 2, 4). Non-appearances cannot earn hits.

    For averages, callers assign unplayed picks one place below the field.
    """
    played = [row for row in live["elements"] if row["stats"]["minutes"] > 0]
    played.sort(key=lambda row: row["stats"]["total_points"], reverse=True)
    by_points = {}
    ranks = {}
    for place, row in enumerate(played, 1):
        ranks[row["id"]] = by_points.setdefault(row["stats"]["total_points"], place)
    return ranks


def _timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("missing timezone")
    return stamp.astimezone(UTC)


def _index(rows: list) -> dict[int, dict]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("missing records")
    result = {row["id"]: row for row in rows}
    if len(result) != len(rows) or any(type(key) is not int or key <= 0 for key in result):
        raise ValueError("invalid or duplicate IDs")
    return result


def validate_snapshot(data: dict, season: str, gw: int, deadline: datetime) -> None:
    """Require consistent pre-deadline inputs before replaying any algorithm."""
    event = _index(data["events"])[gw]
    if (
        data["season"] != season
        or type(data["gameweek"]) is not int
        or data["gameweek"] != gw
        or data["backfill"] is not False
        or _timestamp(data["deadline_time"]) != deadline
        or _timestamp(event["deadline_time"]) != deadline
        or event.get("finished")
        or _timestamp(data["captured_at"]) >= deadline
    ):
        raise ValueError("invalid snapshot provenance")
    teams = _index(data["teams"])
    for player in _index(data["elements"]).values():
        if (
            player["team"] not in teams
            or not isinstance(player["web_name"], str)
            or not player["web_name"]
            or type(player["element_type"]) is not int
            or not isinstance(player["status"], str)
        ):
            raise ValueError("invalid player")
        for key in ("form", "points_per_game", "selected_by_percent"):
            if not math.isfinite(float(player[key])):
                raise ValueError(f"invalid {key}")
        for key in ("minutes", "bonus", "starts", "dreamteam_count"):
            if type(player.get(key, 0)) is not int:
                raise ValueError(f"invalid {key}")
    fixtures = data["fixtures"]
    if not isinstance(fixtures, list) or not any(f["event"] == gw for f in fixtures):
        raise ValueError("missing gameweek fixtures")
    for fixture in fixtures:
        if fixture["event"] != gw:
            continue
        if fixture.get("started") or fixture.get("finished"):
            raise ValueError("fixture already started")
        for side in ("team_h", "team_a"):
            if fixture[side] not in teams or not 1 <= fixture[side + "_difficulty"] <= 5:
                raise ValueError("invalid fixture")


def load_snapshot(season: str, gw: int, deadline: datetime) -> dict | None:
    """Use the official deadline to select and independently verify the snapshot."""
    path = SNAPSHOT_DIR / season / f"gw_{gw:02d}.json"
    try:
        data = json.loads(path.read_text())
        validate_snapshot(data, season, gw, deadline)
        return data
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        logger.warning("Skipping GW%d snapshot %s: %s", gw, path, exc)
        return None


async def load_replays(
    start: int | None = None, end: int | None = None, *, latest: bool = False, limit: int | None = None
) -> dict[int, tuple[dict, dict]]:
    """Current bootstrap supplies only event status and deadlines, never scoring inputs."""
    try:
        schedule = await fpl_client._fetch("/bootstrap-static/", ttl=0)
        events = _index(schedule["events"])
        season = str(min(_timestamp(e["deadline_time"]) for e in events.values()).year)
        finished = sorted(
            gw
            for gw, event in events.items()
            if event.get("finished") is True
            and event.get("data_checked") is True
            and (start is None or gw >= start)
            and (end is None or gw <= end)
        )
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError) as exc:
        logger.warning("Cannot verify finished gameweeks: %s", exc)
        return {}

    replays = {}
    for gw in reversed(finished[-1:] if latest else finished):
        if limit is not None and len(replays) >= limit:
            break
        try:
            deadline = _timestamp(events[gw]["deadline_time"])
            if deadline >= datetime.now(UTC):
                raise ValueError("deadline has not passed")
            snapshot = load_snapshot(season, gw, deadline)
            if snapshot is None:
                continue
            live = await fpl_client._fetch(f"/event/{gw}/live/", ttl=0)
            outcomes = _index(live["elements"])
            if any(p["id"] not in outcomes for p in snapshot["elements"]):
                raise ValueError("incomplete outcomes")
            for entry in outcomes.values():
                if any(type(entry["stats"][key]) is not int for key in ("total_points", "minutes")):
                    raise ValueError("invalid outcome")
            replays[gw] = snapshot, live
        except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError) as exc:
            logger.warning("Skipping GW%d: %s", gw, exc)
    return dict(sorted(replays.items()))
