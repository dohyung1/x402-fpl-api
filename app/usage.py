"""Opt-in daily MCP counters for one local instance. Run python -m app.usage summary or clear."""

import argparse
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

# Keep arbitrary input out of storage without importing the server during registration.
_TOOLS = frozenset(
    {
        "captain_pick",
        "chip_deadlines",
        "chip_strategy",
        "decision_report",
        "defensive_analysis",
        "differential_finder",
        "fixture_outlook",
        "fpl_dashboard",
        "fpl_manager_hub",
        "is_hit_worth_it",
        "league_analyzer",
        "league_exposure",
        "live_points",
        "player_comparison",
        "price_predictions",
        "rival_battle",
        "rival_tracker",
        "squad_scout",
        "transfer_suggestions",
    }
)


def _path() -> Path:
    return Path.home() / ".fpl-intelligence" / "usage.sqlite3"


def _today() -> date:
    return datetime.now(UTC).date()


def _window(today: date) -> tuple[str, str]:
    return (today - timedelta(days=27)).isoformat(), today.isoformat()


def record(tool: str, success: bool) -> None:
    """Count a known tool outcome, best effort only. Never accept tool arguments."""
    try:
        if os.getenv("FPL_USAGE_STATS") != "1":
            return
        if type(tool) is not str or tool not in _TOOLS or type(success) is not bool:
            return

        path = _path()
        path.parent.mkdir(mode=0o700, exist_ok=True)
        start, today = _window(_today())
        with closing(sqlite3.connect(path, timeout=0.1)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS daily (
                    day TEXT NOT NULL, tool TEXT NOT NULL,
                    calls INTEGER NOT NULL, successes INTEGER NOT NULL,
                    PRIMARY KEY (day, tool)
                ) WITHOUT ROWID
            """)
            db.execute("DELETE FROM daily WHERE day NOT BETWEEN ? AND ?", (start, today))
            db.execute(
                """
                INSERT INTO daily (day, tool, calls, successes) VALUES (?, ?, 1, ?)
                ON CONFLICT(day, tool) DO UPDATE SET
                    calls = calls + 1, successes = successes + excluded.successes
                """,
                (today, tool, int(success)),
            )
    except Exception:
        # Even a missing home directory, locked database or disk failure must be harmless to MCP.
        return


def summary() -> dict:
    """Report the last 28 UTC dates including today, even when recording is off."""
    today = _today()
    path = _path()
    rows = []
    if path.exists():
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            rows = db.execute(
                "SELECT day, tool, calls, successes FROM daily WHERE day BETWEEN ? AND ?", _window(today)
            ).fetchall()

    per_tool = {}
    days = set()
    recent = {"calls": 0, "successes": 0}
    prior = {"calls": 0, "successes": 0}
    recent_start = (today - timedelta(days=6)).isoformat()
    prior_start = (today - timedelta(days=13)).isoformat()
    for day, tool, calls, successes in rows:
        if tool not in _TOOLS:
            continue
        days.add(day)
        counts = per_tool.setdefault(tool, {"calls": 0, "successes": 0})
        counts["calls"] += calls
        counts["successes"] += successes
        if day >= prior_start:
            week = recent if day >= recent_start else prior
            week["calls"] += calls
            week["successes"] += successes

    return {
        "scope": "Single local instance, no user tracking",
        "window_days": 28,
        "total_calls": sum(t["calls"] for t in per_tool.values()),
        "successful_calls": sum(t["successes"] for t in per_tool.values()),
        "active_days": len(days),
        "per_tool": per_tool,
        "recent_7_days": recent,
        "prior_7_days": prior,
        "used_in_both": recent["calls"] > 0 and prior["calls"] > 0,
    }


def clear() -> None:
    """Erase all counters, including any outside the reporting window."""
    path = _path()
    if path.exists():
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True)) as db, db:
            db.execute("DELETE FROM daily")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("summary", "clear"))
    args = parser.parse_args()
    try:
        if args.command == "summary":
            print(json.dumps(summary(), indent=2, sort_keys=True))
        else:
            clear()
    except (OSError, sqlite3.Error, RuntimeError):
        parser.exit(1, "Could not access local usage counters.\n")


if __name__ == "__main__":
    main()
