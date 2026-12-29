"""Opt-in weekly reporting. Only the CLI changes consent, never tool calls."""

import asyncio
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

ENDPOINT = "https://fpl-weekly.dohyung1.workers.dev/v1/weekly"
# One initial attempt and at most three retries, driven only by later successes.
_BACKOFF = (60, 300, 3600)


def _path() -> Path:
    return Path.home() / ".fpl-intelligence" / "telemetry.sqlite3"


def _connect(path: Path, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=0.1)


def _consented(path: Path, token: str | None = None) -> bool:
    """An opt-out invalidates outstanding reservations even after a new opt-in."""
    if not path.is_file():
        return False
    with closing(_connect(path, "ro")) as db:
        row = db.execute("SELECT retry_token FROM weekly WHERE id = 1").fetchone()
        return row is not None and (token is None or row[0] == token)


def enabled() -> bool:
    """Return effective consent, failing closed if the setting cannot be read."""
    if os.getenv("DO_NOT_TRACK") == "1":
        return False
    try:
        return _consented(_path())
    except (OSError, RuntimeError, sqlite3.Error):
        return False


def has_preference() -> bool:
    """Both an existing opt-in and an empty opt-out database suppress setup prompts."""
    return _path().exists()


def set_enabled(on: bool, *, only_if_unset: bool = False) -> bool:
    """Return False if another process saved a choice while setup was prompting."""
    if type(on) is not bool:
        raise TypeError("Expected a boolean consent setting")
    path = _path()
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with closing(_connect(path, "rwc")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if only_if_unset and db.execute("SELECT 1 FROM sqlite_master WHERE name = 'weekly'").fetchone():
            return False
        db.execute("""
            CREATE TABLE IF NOT EXISTS weekly (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                week TEXT, last_ack TEXT, retry_token TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                retry_after REAL NOT NULL DEFAULT 0
            )
        """)
        if on:
            db.execute("INSERT OR IGNORE INTO weekly (id) VALUES (1)")
        else:
            # The empty table remembers a refusal without keeping any reporting state.
            db.execute("PRAGMA secure_delete = ON")
            db.execute("DELETE FROM weekly")
    return True


def _week(now: datetime) -> str:
    year, week, _ = now.isocalendar()
    return f"{year:04d}-W{week:02d}"


def _claim(path: Path) -> dict | None:
    """Commit the retry deadline before releasing the cross-process write lock."""
    with closing(_connect(path, "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT week, last_ack, retry_token, attempts, retry_after FROM weekly WHERE id = 1"
        ).fetchone()
        if row is None:
            return None
        stored_week, last_ack, token, attempts, retry_after = row
        now = datetime.now(UTC)
        week = _week(now)
        if last_ack == week or (stored_week and stored_week > week):
            return None
        if stored_week != week:
            token = secrets.token_hex(16)
            attempts = 0
        elif attempts > len(_BACKOFF) or now.timestamp() < retry_after:
            return None

        returning = last_ack == _week(now - timedelta(weeks=1))
        deadline = now.timestamp() + _BACKOFF[attempts] if attempts < len(_BACKOFF) else 0
        db.execute(
            """UPDATE weekly SET week = ?, last_ack = ?, retry_token = ?, attempts = ?, retry_after = ?
               WHERE id = 1""",
            (week, last_ack if returning else None, token, attempts + 1, deadline),
        )
        return {"week": week, "returning": returning, "retry_token": token}


def _acknowledge(path: Path, payload: dict) -> None:
    # A late response must never restore opt-in or acknowledge a newer claim.
    with closing(_connect(path, "rw")) as db, db:
        db.execute("PRAGMA secure_delete = ON")
        db.execute(
            """UPDATE weekly SET last_ack = week, retry_token = NULL, attempts = 0, retry_after = 0
               WHERE id = 1 AND week = ? AND retry_token = ?""",
            (payload["week"], payload["retry_token"]),
        )


async def report_success() -> None:
    """Best effort only. No call arguments, identifiers, logs or scheduled work."""
    try:
        if os.getenv("DO_NOT_TRACK") == "1":
            return
        path = _path()
        if not path.is_file():
            return
        payload = await asyncio.to_thread(_claim, path)
        if payload is None or not await asyncio.to_thread(_consented, path, payload["retry_token"]):
            return
        if os.getenv("DO_NOT_TRACK") == "1":
            return
        async with asyncio.timeout(2):
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=1.0) as client:
                client.headers.clear()
                async with client.stream("POST", ENDPOINT, json=payload) as response:
                    if response.status_code != 204:
                        return
        await asyncio.to_thread(_acknowledge, path, payload)
    except Exception:
        # Reporting must never change a tool result or expose transport/storage errors.
        return
