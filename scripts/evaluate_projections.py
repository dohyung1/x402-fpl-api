"""Score predeadline snapshots offline. Use --refresh to cache checked FPL results first.

Bias = prediction minus actual. Every snapshot player counts, including DNPs.
Baseline comparisons pair only players with a finite snapshot baseline.
Cache: data/results/<season>/gw_NN.json. Report: JSON on stdout.
"""

import argparse
import asyncio
import json
import math
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean
from tempfile import NamedTemporaryFile

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import replay  # noqa: E402
from app.algorithms import projections  # noqa: E402

RESULTS = ROOT / "data" / "results"
INVALID_DATA = (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError)


def metrics(pairs):
    errors = [predicted - actual for predicted, actual in pairs]
    return {
        "n": len(errors),
        "mae": fmean(map(abs, errors)) if errors else None,
        "bias": fmean(errors) if errors else None,
    }


def summarize(rows):
    pairs = [(r["model"], r["actual"]) for r in rows]
    bins = []
    for low, high in ((None, 2), (2, 4), (4, 6), (6, 8), (8, None)):
        group = [(p, a) for p, a in pairs if (low is None or p >= low) and (high is None or p < high)]
        bins.append(
            {
                "lower_inclusive": low,
                "upper_exclusive": high,
                "n": len(group),
                "mean_prediction": fmean(p for p, _ in group) if group else None,
                "mean_actual": fmean(a for _, a in group) if group else None,
            }
        )
    baselines = {}
    for name in ("ppg", "ep_next"):
        matched = [r for r in rows if r[name] is not None]
        baselines[name] = {
            **metrics([(r[name], r["actual"]) for r in matched]),
            "paired_model": metrics([(r["model"], r["actual"]) for r in matched]),
        }
    return {"model": metrics(pairs), "calibration": bins, "baselines": baselines}


def _snapshot(season, gw, deadline):
    snapshot = replay.load_snapshot(season, gw, deadline)
    if snapshot is None:
        return None
    target = replay._index(snapshot["events"])[gw]
    if (
        target.get("data_checked")
        or target.get("is_next") is False
        or any(
            f.get("team_h_score") is not None or f.get("team_a_score") is not None
            for f in snapshot["fixtures"]
            if f["event"] == gw
        )
    ):
        return None
    return snapshot


def _validate(points, snapshot):
    for player in snapshot["elements"]:
        if type(points[str(player["id"])]) is not int:
            raise ValueError("Invalid actual points")


def _save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as tmp:
        json.dump(data, tmp, separators=(",", ":"), sort_keys=True)
    Path(tmp.name).replace(path)


async def refresh(results_root=RESULTS):
    async with httpx.AsyncClient(base_url="https://fantasy.premierleague.com/api/", timeout=20) as client:

        async def fetch(path):
            response = await client.get(path)
            response.raise_for_status()
            return response.json()

        events = replay._index((await fetch("bootstrap-static/"))["events"])
        deadlines = {gw: replay._timestamp(e["deadline_time"]) for gw, e in events.items()}
        season = str(min(deadlines.values()).year)
        now = datetime.now(UTC)
        for gw, deadline in sorted(deadlines.items()):
            event = events[gw]
            if type(event["finished"]) is not bool or type(event["data_checked"]) is not bool:
                raise ValueError("Invalid event status")
            if deadline >= now or not event["finished"] or not event["data_checked"]:
                continue
            filename = f"gw_{gw:02d}.json"
            if not (replay.SNAPSHOT_DIR / season / filename).is_file():
                continue
            snapshot = _snapshot(season, gw, deadline)
            if snapshot is None:
                continue
            path = results_root / season / filename
            try:
                saved = json.loads(path.read_text())
                if (
                    saved["season"] == season
                    and type(saved["gameweek"]) is int
                    and saved["gameweek"] == gw
                    and saved["finished"] is True
                    and saved["data_checked"] is True
                    and replay._timestamp(saved["deadline_time"]) == deadline
                ):
                    _validate(saved["points"], snapshot)
                    continue
            except INVALID_DATA:
                pass
            live = replay._index((await fetch(f"event/{gw}/live/"))["elements"])
            points = {str(p["id"]): live[p["id"]]["stats"]["total_points"] for p in snapshot["elements"]}
            _validate(points, snapshot)
            _save(
                results_root / season / filename,
                {
                    "season": season,
                    "gameweek": gw,
                    "deadline_time": deadline.isoformat(),
                    "finished": True,
                    "data_checked": True,
                    "points": points,
                },
            )


def _baseline(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _score(snapshot, actuals):
    gw = snapshot["gameweek"]
    bootstrap = {key: snapshot[key] for key in ("elements", "teams", "events")}
    context = projections.build_context(bootstrap, snapshot["fixtures"], gw)
    rows = []
    for player in bootstrap["elements"]:
        result = projections.project(player, context, history=None)
        points = result.get("points") if isinstance(result, dict) else None
        if type(points) not in (int, float) or not math.isfinite(points):
            raise ValueError(f"Invalid projection for GW{gw} player {player['id']}")
        if "components" in result and not math.isclose(sum(result["components"].values()), points, abs_tol=1e-8):
            raise ValueError("Projection components do not sum to points")
        if "fixtures" in result:
            expected = Counter(
                (
                    f.get("id"),
                    f["team_a"] if player["team"] == f["team_h"] else f["team_h"],
                    player["team"] == f["team_h"],
                )
                for f in snapshot["fixtures"]
                if f["event"] == gw and player["team"] in (f["team_h"], f["team_a"])
            )
            reported = Counter((f["fixture"], f["opponent"], f["is_home"]) for f in result["fixtures"])
            if reported != expected or not math.isclose(
                sum(f["points"] for f in result["fixtures"]), points, abs_tol=1e-8
            ):
                raise ValueError("Projection inconsistent with snapshot fixtures")
        rows.append(
            {
                "model": points,
                "actual": actuals[str(player["id"])],
                "ppg": _baseline(player.get("points_per_game")),
                "ep_next": _baseline(player.get("ep_next")),
            }
        )
    return rows


def frozen_rows(snapshot, scored):
    """A historic release is evaluated only with its complete recorded predictions."""
    forecast = snapshot.get("forecast")
    if not isinstance(forecast, dict) or not isinstance(forecast.get("version"), str) or not forecast["version"]:
        return None
    points = forecast.get("points")
    ids = [str(p["id"]) for p in snapshot["elements"]]
    if not isinstance(points, dict) or set(points) != set(ids):
        return None
    if any(type(p) not in (float, int) or not math.isfinite(p) for p in points.values()):
        return None
    return [dict(row, model=points[key]) for row, key in zip(scored, ids, strict=True)]


def weekly_comparison(weeks, name):
    """Equal weight per gameweek, comparing identical player pools within a week."""
    gaps = []
    for week in weeks:
        baseline = week["baselines"][name]
        if baseline["n"]:
            gaps.append(baseline["mae"] - baseline["paired_model"]["mae"])
    return {
        "weeks": len(gaps),
        "weeks_better": sum(g > 1e-9 for g in gaps),
        "weeks_worse": sum(g < -1e-9 for g in gaps),
        "mean_mae_improvement": fmean(gaps) if gaps else None,
    }


def evaluate(results_root=RESULTS):
    paths = sorted(replay.SNAPSHOT_DIR.glob("[0-9][0-9][0-9][0-9]/gw_[0-9][0-9].json"))
    skipped = Counter()
    weeks, rows = [], []
    original_weeks, originals = [], []
    eligible_players = 0
    now = datetime.now(UTC)
    for path in paths:
        season, gw = path.parent.name, int(path.stem[-2:])
        try:
            result = json.loads((results_root / season / path.name).read_text())
            deadline = replay._timestamp(result["deadline_time"])
            if (
                result["season"] != season
                or type(result["gameweek"]) is not int
                or result["gameweek"] != gw
                or result["finished"] is not True
                or result["data_checked"] is not True
                or deadline >= now
            ):
                raise ValueError("Unverified results")
        except INVALID_DATA:
            skipped["missing_or_invalid_results"] += 1
            continue
        try:
            snapshot = _snapshot(season, gw, deadline)
        except INVALID_DATA:
            snapshot = None
        if snapshot is None:
            skipped["invalid_snapshot"] += 1
            continue
        eligible_players += len(snapshot["elements"])
        try:
            _validate(result["points"], snapshot)
        except INVALID_DATA:
            skipped["incomplete_results"] += 1
            continue
        scored = _score(snapshot, result["points"])
        weeks.append({"season": season, "gameweek": gw, **summarize(scored)})
        rows.extend(scored)
        saved = frozen_rows(snapshot, scored)
        if saved is not None:
            original_weeks.append(
                {
                    "season": season,
                    "gameweek": gw,
                    "version": snapshot["forecast"]["version"],
                    **summarize(saved),
                }
            )
            originals.extend(saved)
    return {
        "frozen": {
            "weeks_scored": len(original_weeks),
            "missing_or_invalid_forecasts": len(weeks) - len(original_weeks),
            "gameweeks": original_weeks,
            "vs_baselines": {name: weekly_comparison(original_weeks, name) for name in ("ppg", "ep_next")},
            **summarize(originals),
        },
        "coverage": {
            "snapshots": len(paths),
            "weeks_scored": len(weeks),
            "skipped": dict(skipped),
            "eligible_player_weeks": eligible_players,
            "scored_player_weeks": len(rows),
        },
        "gameweeks": weeks,
        **summarize(rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--refresh", action="store_true", help="Fetch checked outcomes before scoring")
    args = parser.parse_args()
    if args.refresh:
        try:
            asyncio.run(refresh())
        except (httpx.HTTPError, *INVALID_DATA):
            parser.exit(1, "Failed to refresh official FPL results.\n")
    print(json.dumps(evaluate(), indent=2, allow_nan=False))


if __name__ == "__main__":
    # Replay warnings can include local paths and raw invalid fields.
    replay.logger.disabled = True
    main()
