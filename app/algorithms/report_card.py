"""Retrospective decisions from checked FPL results and public manager records."""

import asyncio

from app.fpl_client import get_bootstrap, get_live_points, get_team_history, get_team_picks

MAX_GAMEWEEKS = 10


def _captaincy(public, live, names, notes):
    picks = public.get("picks") or []
    if not picks or not live.get("elements"):
        notes.append("Captaincy unavailable without public picks and live scores.")
        return {}
    stats = {e["id"]: e.get("stats") or {} for e in live["elements"] if isinstance(e, dict) and "id" in e}
    if any(not isinstance(p, dict) or type(p.get("element")) is not int for p in picks):
        notes.append("Incomplete player identifiers in public picks.")
        return {}
    boosted = [p for p in picks if p.get("multiplier") in (2, 3)]
    if len(boosted) != 1:
        notes.append("No unique published captain multiplier. No return or comparison inferred.")
        return {}

    captain = boosted[0]
    pid = captain["element"]
    multiplier = captain["multiplier"]
    score = stats.get(pid, {}).get("total_points")
    if type(score) is not int:
        notes.append("Captain score unavailable.")
        return {}

    def player(element):
        return {"player_id": element, "name": names.get(element), "points": stats[element]["total_points"]}

    result = {
        "captain": {
            **player(pid),
            "multiplier": multiplier,
            "vice_captain": bool(captain.get("is_vice_captain")),
            "return_points": score * multiplier,
            "extra_points": score * (multiplier - 1),
        }
    }
    if captain.get("is_vice_captain") or [p for p in picks if p.get("is_captain")] != [captain]:
        notes.append("Vice-captain takeover or unclear captain designation. Hindsight comparison omitted.")
        return result

    # Final picks may reflect automatic substitutions. Undo them for the deadline XI.
    squad = {p["element"] for p in picks}
    positions = [p.get("position") for p in picks]
    if (
        any(type(pos) is not int for pos in positions)
        or len(set(positions)) != len(picks)
        or len(squad) != len(picks)
        or not set(range(1, 12)).issubset(positions)
    ):
        notes.append("Incomplete or duplicate lineup positions or players. Hindsight comparison omitted.")
        return result
    starters = {p["element"] for p in picks if 1 <= p["position"] <= 11}
    for sub in public.get("automatic_subs") or []:
        if not isinstance(sub, dict) or sub.get("element_in") not in squad or sub.get("element_out") not in squad:
            notes.append("Incomplete automatic substitution record. Hindsight comparison omitted.")
            return result
        starters.discard(sub["element_in"])
        starters.add(sub["element_out"])
    if len(starters) != 11 or pid not in starters:
        notes.append("Could not verify the original starting XI.")
        return result
    if any(type(stats.get(i, {}).get("minutes")) is not int for i in starters):
        notes.append("Incomplete starter appearance data. Hindsight comparison omitted.")
        return result
    if stats[pid]["minutes"] <= 0:
        notes.append("Captain recorded no minutes. Hindsight comparison omitted.")
        return result
    alternatives = [i for i in starters if i != pid and stats[i]["minutes"] > 0]
    if not alternatives or any(type(stats[i].get("total_points")) is not int for i in alternatives):
        notes.append("No complete scores for alternative starting captains.")
        return result
    best = max(alternatives, key=lambda i: (stats[i]["total_points"], -i))
    result["best_alternative"] = player(best)
    result["hindsight_gap"] = max(0, stats[best]["total_points"] - score) * (multiplier - 1)
    return result


def _week(gw, history, chips, public, live, names):
    notes = []
    if not isinstance(public, dict):
        notes.append("Public picks unavailable.")
        public = {}
    if not isinstance(live, dict):
        notes.append("Live scores unavailable.")
        live = {}
    entry = public.get("entry_history") or {}
    if entry.get("event", gw) != gw:
        notes.append("Public picks belong to another gameweek and were excluded.")
        public = {}
        entry = {}
    if "event" not in entry:
        entry = {}
    record = history.get(gw, {})

    def recorded(field):
        value = record.get(field)
        if type(value) is not int:
            value = entry.get(field)
        if type(value) is int:
            return value
        notes.append(f"Missing manager record for {field}.")
        return None

    used = [c["name"] for c in chips or [] if c["event"] == gw]
    if public.get("active_chip") and public["active_chip"] not in used:
        used.append(public["active_chip"])
    if chips is None and "active_chip" not in public:
        notes.append("Chip record unavailable.")
        used = None
    return {
        "gameweek": gw,
        "transfer_cost": recorded("event_transfers_cost"),
        "bench_points": recorded("points_on_bench"),
        "chips": used,
        "captain": None,
        "best_alternative": None,
        "hindsight_gap": None,
        **_captaincy(public, live, names, notes),
        "notes": notes,
    }


async def get_decision_report(team_id: int, gameweeks: int = 5) -> dict:
    """Review the latest checked weeks with at most four concurrent weekly requests."""
    if type(team_id) is not int or team_id <= 0:
        raise ValueError("team_id must be a positive integer")
    if type(gameweeks) is not int or gameweeks < 1:
        raise ValueError("gameweeks must be a positive integer")
    bootstrap = await get_bootstrap()
    checked = sorted(
        {e["id"] for e in bootstrap["events"] if e.get("finished") is True and e.get("data_checked") is True}
    )
    selected = checked[-min(gameweeks, MAX_GAMEWEEKS) :]
    names = {p["id"]: p.get("web_name") for p in bootstrap.get("elements", [])}
    notes = []
    if gameweeks > MAX_GAMEWEEKS:
        notes.append(f"Request capped at {MAX_GAMEWEEKS} gameweeks.")
    if len(selected) < min(gameweeks, MAX_GAMEWEEKS):
        notes.append(f"Only {len(selected)} finished and checked gameweeks available.")

    history = {}
    if selected:
        try:
            history = await get_team_history(team_id)
        except Exception:
            notes.append("Manager history unavailable. Using public weekly records where available.")
    records = {r["event"]: r for r in history.get("current", [])}
    gate = asyncio.Semaphore(4)

    async def fetch(fn, *args):
        async with gate:
            return await fn(*args)

    async def review(gw):
        public, live = await asyncio.gather(
            fetch(get_team_picks, team_id, gw), fetch(get_live_points, gw), return_exceptions=True
        )
        return _week(gw, records, history.get("chips"), public, live, names)

    weeks = await asyncio.gather(*(review(gw) for gw in selected))

    def aggregate(values):
        known = [v for v in values if v is not None]
        return {"total": sum(known) if known else None, "weeks": len(known)}

    return {
        "team_id": team_id,
        "weeks": weeks,
        "summary": {
            "captain_returns": aggregate(w["captain"]["return_points"] for w in weeks if w["captain"]),
            "captain_extra_points": aggregate(w["captain"]["extra_points"] for w in weeks if w["captain"]),
            **{key: aggregate(w[key] for w in weeks) for key in ("hindsight_gap", "transfer_cost", "bench_points")},
        },
        "chips": [{"gameweek": w["gameweek"], "name": chip} for w in weeks for chip in w["chips"] or []],
        "notes": notes,
        "limitations": [
            "Captain returns include base points. Extra points count only the published multiplier bonus.",
            "Hindsight gap compares extra points with the best other original starter who played. "
            "It is descriptive only and does not represent achievable points.",
            "Bench points and transfer costs are recorded FPL values. Bench points can count under Bench Boost.",
            "Totals include only weeks with evidence for that metric. Null means unavailable.",
        ],
    }


def decision_recap(report: dict, language: str) -> str:
    """Format only numeric evidence. Never interpolate free text from the report."""
    if language not in ("en", "ko"):
        raise ValueError("Unsupported recap language")
    ko = language == "ko"
    weeks = report["weeks"]
    if not weeks:
        return "아직 결과가 확정된 게임위크가 없어요." if ko else "No finished and checked gameweeks yet."
    numbers = [w["gameweek"] for w in weeks]
    if any(type(gw) is not int or not 1 <= gw <= 38 for gw in numbers):
        raise ValueError("Invalid gameweek")
    span = ", ".join(f"GW{gw}" for gw in numbers)
    if len(numbers) > 1 and numbers == list(range(numbers[0], numbers[-1] + 1)):
        span = f"GW{numbers[0]}–{numbers[-1]}"
    lines = [f"FPL Intelligence · {span}"]
    for key, en, kr in [
        ("captain_extra_points", "Extra points from captaincy", "주장 배수 추가분"),
        ("transfer_cost", "Transfer cost", "이적 차감"),
        ("bench_points", "Bench points recorded by FPL", "FPL 기록상 벤치 점수"),
    ]:
        metric = report["summary"][key]
        total, count = metric["total"], metric["weeks"]
        label = kr if ko else en
        if type(total) is not int or type(count) is not int or not 1 <= count <= len(weeks):
            lines.append(f"{label} · " + ("확인 불가" if ko else "unavailable"))
            continue
        size = f"{count}/{len(weeks)}"
        lines.append(f"{label} {total}점 ({size}주)" if ko else f"{label} · {total} pts ({size} weeks)")

    gaps = [w["hindsight_gap"] for w in weeks if type(w["hindsight_gap"]) is int]
    if gaps:
        best = gaps.count(0)
        lines.append(
            f"주장이 출전한 선발 중 최고점(공동 포함)을 기록한 주차 {best}/{len(gaps)}주"
            if ko
            else f"Captain tied or beat every other starter who played · {best}/{len(gaps)} comparable weeks"
        )
    lines.append(
        "벤치 부스트를 쓴 주에는 벤치 점수도 반영돼요."
        if ko
        else "Coverage is shown per metric. Bench points can count under Bench Boost."
    )
    return "\n".join(lines)
