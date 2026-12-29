"""Capture deadline snapshots by default. Use --post-gw for checked results."""

import argparse
import asyncio
import json
import subprocess
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.algorithms import projections  # noqa: E402
from app.fpl_client import get_bootstrap, get_fixtures  # noqa: E402
from app.replay import load_snapshot  # noqa: E402

SNAPSHOT_DIR = PROJECT_ROOT / "data" / "snapshots"
REPORT_DIR = PROJECT_ROOT / "data" / "backtests"


def deadline(event: dict) -> datetime:
    return datetime.fromisoformat(event["deadline_time"]).astimezone(UTC)


def season_start(events: list[dict]) -> str:
    return str(min(map(deadline, events)).year)


def snapshot_path(season: str, gw: int) -> Path:
    return SNAPSHOT_DIR / season / f"gw_{gw:02d}.json"


def in_window(event: dict, now: datetime) -> bool:
    return not event.get("finished") and now < deadline(event) <= now + timedelta(days=1)


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as tmp:
        json.dump(data, tmp, separators=(",", ":"))
    Path(tmp.name).replace(path)


def freeze(bootstrap: dict, fixtures: list, gw: int) -> dict:
    """Record the actual component forecast before outcomes exist. No user or manager data."""
    from math import isfinite

    context = projections.build_context(bootstrap, fixtures, gw)
    points = {}
    for player in bootstrap["elements"]:
        value = projections.project(player, context, history=None)["points"]
        key = str(player["id"])
        if key in points or type(value) not in (float, int) or not isfinite(value):
            raise ValueError("Invalid or duplicate player projection")
        points[key] = value
    if not points:
        raise ValueError("Empty forecast")
    version = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    return {"version": version, "points": points}


async def take_snapshot(gw: int | None = None, backfill: bool = False) -> Path | None:
    bootstrap = await get_bootstrap()
    events = bootstrap["events"]
    now = datetime.now(UTC)
    candidates = [e for e in events if gw is None or e["id"] == gw]
    if gw is not None and not candidates:
        raise ValueError(f"Unknown gameweek {gw}")
    if backfill:
        target = max((e for e in candidates if e.get("finished")), key=deadline, default=None)
    else:
        target = min((e for e in candidates if in_window(e, now)), key=deadline, default=None)
    if target is None:
        print("No eligible gameweek for capture.")
        return None

    season = season_start(events)
    path = snapshot_path(season, target["id"])
    if backfill and path.exists():
        print(f"Preserving existing snapshot {path}")
        return path

    fixtures = await get_fixtures()
    forecast = {}
    if not backfill and in_window(target, datetime.now(UTC)):
        forecast["forecast"] = freeze(bootstrap, fixtures, target["id"])
    elif not backfill:
        print("Deadline passed during fetch.")
        return None
    captured = datetime.now(UTC)
    if not backfill and not in_window(target, captured):
        print("Deadline passed during capture.")
        return None
    if path.exists():
        previous = json.loads(path.read_text())
        if not previous["backfill"] and datetime.fromisoformat(previous["captured_at"]) >= captured:
            return path

    save_json(
        path,
        {
            "season": season,
            "gameweek": target["id"],
            "deadline_time": target["deadline_time"],
            "captured_at": captured.isoformat(),
            "backfill": backfill,
            "elements": bootstrap["elements"],
            "teams": bootstrap["teams"],
            "events": events,
            "fixtures": fixtures,
            **forecast,
        },
    )
    print(f"Saved {path}")
    return path


async def process_finished(gw: int | None = None) -> None:
    """A validated, season-specific report doubles as the completion marker."""
    events = (await get_bootstrap())["events"]
    if not events:
        return
    season = season_start(events)
    for event in events:
        number = event["id"]
        if gw is not None and gw != number:
            continue
        if not (event.get("finished") and event.get("data_checked")):
            continue
        report = REPORT_DIR / season / f"gw_{number:02d}.json"
        if report.exists():
            continue
        if not snapshot_path(season, number).exists() or load_snapshot(season, number, deadline(event)) is None:
            continue
        output = PROJECT_ROOT / "data" / "backtest_full.json"
        previous = output.stat().st_mtime_ns if output.exists() else None
        subprocess.run(
            ["uv", "run", "python", "scripts/backtest_full.py", "--gameweeks", str(number)],
            cwd=PROJECT_ROOT,
            check=True,
        )
        # The backtest CLI can exit zero without producing a new report.
        if not output.exists() or output.stat().st_mtime_ns == previous:
            raise RuntimeError(f"Missing fresh report for GW{number}")
        result = json.loads(output.read_text())
        if result.get("gw_range") != f"GW{number}--GW{number}" or result.get("gameweeks_tested") != 1:
            raise RuntimeError(f"Unexpected report for GW{number}")
        save_json(report, result)
        print(f"Saved {report}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gw", type=int, help="Limit to one gameweek without bypassing eligibility")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--backfill", action="store_true", help="Label current data as a finished GW backfill")
    mode.add_argument("--post-gw", action="store_true", help="Backtest unprocessed finished and checked weeks")
    args = parser.parse_args()
    if args.post_gw:
        asyncio.run(process_finished(args.gw))
    else:
        asyncio.run(take_snapshot(args.gw, args.backfill))


if __name__ == "__main__":
    main()
