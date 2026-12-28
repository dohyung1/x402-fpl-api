"""Create private, once-per-deadline JSON briefs from the existing manager tools."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.fpl_client import get_bootstrap


async def save_briefing(team_id, get_hub, directory: Path, now=None):
    now = now or datetime.now(UTC)
    events = (await get_bootstrap())["events"]
    event = next((e for e in events if e.get("is_next")), None)
    if not event:
        return None
    deadline = datetime.fromisoformat(event["deadline_time"])
    if not now < deadline <= now + timedelta(hours=24):
        return None
    path = directory / f"{team_id}-{deadline:%Y%m%d%H%M}-GW{event['id']}.json"
    if path.exists():
        return None
    result = await get_hub(team_id)
    if not result.get("squad_valid") or result.get("prepping_for") != f"GW{event['id']}":
        raise RuntimeError("Could not verify squad or gameweek. Retry later.")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    keys = (
        "team_id",
        "published_squad_gw",
        "prepping_for",
        "bank",
        "budget_basis",
        "chip_deadlines",
        "squad_health",
        "captain_recommendation",
        "transfer_suggestions",
        "transfer_budget_note",
    )
    brief = {k: result.get(k) for k in keys}
    brief.update(deadline=deadline.isoformat(), generated_at=now.isoformat())
    with NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8") as tmp:
        json.dump(brief, tmp, indent=2, ensure_ascii=False)
        tmp.flush()
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            return None
    return path
