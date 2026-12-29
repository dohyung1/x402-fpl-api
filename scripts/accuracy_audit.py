"""
Accuracy audit — validates selected tool outputs against live FPL API data.

Catches hallucination patterns:
  - Wrong team assignments (player at old club after transfer)
  - Blank-GW players in recommendations
  - Injured/doubtful/suspended players recommended
  - Ghost players (IDs that don't exist)
  - Position mismatches
  - Data integrity violations

Runs against the live FPL API. Not a predictive backtest — this checks
structural correctness and data truthfulness.

Usage:
    python scripts/accuracy_audit.py --snapshot data/snapshots/2026/gw_18.json  # offline
    python scripts/accuracy_audit.py                     # run all checks
    python scripts/accuracy_audit.py --team-id 5293026   # specific team
    python scripts/accuracy_audit.py --tool captain       # single tool
    python scripts/accuracy_audit.py --json-only          # suppress stdout
"""

import argparse
import asyncio
import csv
import json
import math
import sys
import traceback
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.algorithms import INJURY_STATUSES, POSITION_MAP, selectable  # noqa: E402
from app.fpl_client import (  # noqa: E402
    get_bootstrap,
    get_fixtures,
    get_next_gameweek,
)

AUDIT_JSON = PROJECT_ROOT / "data" / "accuracy_audit.json"
AUDIT_CSV = PROJECT_ROOT / "data" / "accuracy_audit.csv"
DEFAULT_TEAM_ID = 5293026

CSV_COLUMNS = [
    "timestamp",
    "gameweek",
    "total_checks",
    "passed",
    "errors",
    "warnings",
    "pass_rate",
]


@dataclass
class AuditCheck:
    tool: str
    check: str
    passed: bool
    severity: str  # "error" | "warning" | "info"
    detail: str


# ---------------------------------------------------------------------------
# Reference data helpers
# ---------------------------------------------------------------------------


def build_blanking_teams(fixtures: list, gameweek: int, team_ids=None) -> set[int]:
    """Use bootstrap clubs when available, including clubs absent from the feed."""
    if team_ids is None:
        team_ids = {f[key] for f in fixtures for key in ("team_h", "team_a")}
    playing = {f[key] for f in fixtures if f.get("event") == gameweek for key in ("team_h", "team_a")}
    return set(team_ids) - playing


def failure(tool, check, detail):
    return AuditCheck(tool, check, False, "error", detail)


def validate_output(tool, result, *fields):
    if not isinstance(result, dict):
        return failure(tool, "invalid_output", "Expected an object")
    if "error" in result:
        return failure(tool, "tool_error", str(result["error"]))
    for key in fields:
        rows = result.get(key)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return failure(tool, "invalid_output", f"Expected a list of objects in {key}")
    if not any(result[key] for key in fields):
        return failure(tool, "empty_output", f"No results in {', '.join(fields)}")
    return None


def verify_player(checks, tool, player, players, teams, *, id_key="id", position=True):
    """Resolve by the schema's ID. Never fall back to matching a plausible name."""
    pid = player.get(id_key) if isinstance(player, dict) else None
    ref = players.get(pid) if type(pid) is int and pid > 0 else None
    if ref is None:
        checks.append(failure(tool, "ghost_player", f"Missing or unknown {id_key}: {pid}"))
        return None
    name = ref["web_name"]
    club = teams.get(ref["team"], {})
    if player.get("name") != name:
        checks.append(failure(tool, "name_mismatch", f"ID {pid}: expected {name}, got {player.get('name')}"))
    if not club.get("short_name") or player.get("team") != club["short_name"]:
        checks.append(
            failure(tool, "team_assignment", f"{name}: expected {club.get('short_name')}, got {player.get('team')}")
        )
    if "team_full_name" in player and club.get("name") and player["team_full_name"] != club["name"]:
        checks.append(
            failure(tool, "team_assignment", f"{name}: expected club {club['name']}, got {player['team_full_name']}")
        )
    expected = POSITION_MAP.get(ref["element_type"])
    if position and (not expected or player.get("position") != expected):
        checks.append(failure(tool, "position_mismatch", f"{name}: expected {expected}, got {player.get('position')}"))
    return ref


def check_recommendation(checks, tool, ref, blanking_teams, gw):
    if ref["team"] in blanking_teams:
        checks.append(failure(tool, "blank_gw_leak", f"{ref['web_name']} has no fixture in GW{gw}"))
    if not selectable(ref):
        checks.append(
            failure(tool, "injured_recommended", f"{ref['web_name']} is not selectable (status {ref.get('status')})")
        )


def audit_picks(tool, picks, players, teams, blanks, gw, max_own=None):
    checks = [AuditCheck(tool, "returns_results", True, "info", f"{len(picks)} picks returned")]
    seen = set()
    clubs = Counter()
    for pick in picks:
        ref = verify_player(checks, tool, pick.get("player"), players, teams)
        if ref is None:
            continue
        if ref["id"] in seen:
            checks.append(failure(tool, "duplicate_player", f"Repeated player ID {ref['id']}"))
        seen.add(ref["id"])
        check_recommendation(checks, tool, ref, blanks, gw)
        if max_own is not None:
            ownership = float(ref.get("selected_by_percent") or 0)
            if ownership > max_own + 0.5:
                checks.append(failure(tool, "ownership_exceeded", f"{ref['web_name']} has {ownership}% ownership"))
        else:
            clubs[ref["team"]] += 1
            score = pick.get("score")
            if type(score) not in (int, float) or not math.isfinite(score):
                checks.append(failure(tool, "invalid_score", f"{ref['web_name']} has invalid score: {score}"))
    for club, count in clubs.items():
        if count >= 4:
            checks.append(AuditCheck(tool, "team_diversity", False, "warning", f"{count} picks from club {club}"))
    if all(c.passed for c in checks):
        checks.append(AuditCheck(tool, "all_checks", True, "info", f"All {tool} checks passed"))
    return checks


async def audit_captain(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw) -> list[AuditCheck]:
    from app.algorithms.captain import get_captain_picks

    checks = []
    try:
        result = await get_captain_picks(top_n=10)
    except Exception as e:
        checks.append(AuditCheck("captain", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("captain", result, "picks"):
        return [error]
    return audit_picks("captain", result["picks"], players_by_id, teams_by_id, blanking_teams, next_gw)


async def audit_differentials(
    bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw
) -> list[AuditCheck]:
    from app.algorithms.differentials import get_differentials

    checks = []
    max_own = 10.0
    try:
        result = await get_differentials(max_ownership_pct=max_own, top_n=10)
    except Exception as e:
        checks.append(AuditCheck("differentials", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("differentials", result, "differentials"):
        return [error]
    return audit_picks(
        "differentials", result["differentials"], players_by_id, teams_by_id, blanking_teams, next_gw, max_own
    )


async def audit_fixtures(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw) -> list[AuditCheck]:
    from app.algorithms.fixtures import get_fixture_outlook

    checks = []
    try:
        result = await get_fixture_outlook(gameweeks_ahead=5)
    except Exception as e:
        checks.append(AuditCheck("fixtures", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("fixtures", result, "teams_by_difficulty", "players_to_target"):
        return [error]
    teams = result["teams_by_difficulty"]
    ids = [t.get("team_id") for t in teams]
    if any(type(tid) is not int for tid in ids) or Counter(ids) != Counter(teams_by_id.keys()):
        checks.append(failure("fixtures", "team_count", "Expected each bootstrap club exactly once"))
    for team in teams:
        club = teams_by_id.get(team.get("team_id"))
        if (
            not club
            or team.get("team") != club["short_name"]
            or team.get("team_name", club.get("name")) != club.get("name")
        ):
            checks.append(failure("fixtures", "invalid_team_name", f"Wrong club for team ID {team.get('team_id')}"))

    targets = result["players_to_target"]
    if not targets:
        easiest = ids[:5]
        if any(
            p["team"] in easiest and p["team"] not in blanking_teams and selectable(p) for p in players_by_id.values()
        ):
            checks.append(failure("fixtures", "empty_output", "No targets despite eligible players"))
        else:
            checks.append(AuditCheck("fixtures", "no_targets", False, "warning", "No eligible fixture targets"))
    for player in targets:
        ref = verify_player(checks, "fixtures", player, players_by_id, teams_by_id, id_key="player_id")
        if ref:
            check_recommendation(checks, "fixtures", ref, blanking_teams, next_gw)

    if all(c.passed for c in checks):
        checks.append(AuditCheck("fixtures", "all_checks", True, "info", "All fixture checks passed"))

    return checks


async def audit_compare(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw) -> list[AuditCheck]:
    from app.algorithms.compare import compare_players

    checks = []
    # The matcher prefers the highest-scoring exact web name. Avoid querying the same name twice.
    top_players = []
    seen = set()
    for player in sorted(bootstrap["elements"], key=lambda p: p.get("total_points", 0), reverse=True):
        key = player["web_name"].strip().lower()
        if key and key not in seen:
            top_players.append(player)
            seen.add(key)
        if len(top_players) == 2:
            break
    if len(top_players) != 2:
        return [failure("compare", "empty_output", "Need two distinct player names")]
    names = [p["web_name"] for p in top_players]

    try:
        result = await compare_players(names, gameweeks_ahead=5)
    except Exception as e:
        checks.append(AuditCheck("compare", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("compare", result, "players"):
        return [error]
    profiles = result["players"]
    if len(profiles) != 2:
        return [failure("compare", "wrong_count", f"Expected 2 profiles, got {len(profiles)}")]
    matched = []
    for prof in profiles:
        ref = verify_player(checks, "compare", prof, players_by_id, teams_by_id)
        if not ref:
            continue
        matched.append(ref["id"])

        # Cost should match
        expected_cost = ref["now_cost"] / 10
        cost = prof.get("cost")
        if type(cost) not in (int, float) or not math.isfinite(cost) or abs(cost - expected_cost) > 0.100001:
            checks.append(
                AuditCheck(
                    "compare",
                    "cost_mismatch",
                    False,
                    "error",
                    f"{prof.get('name')}: cost {prof.get('cost')} != FPL API {expected_cost}",
                )
            )

        # Blank GW flagging
        blank_gws = prof.get("blank_gameweeks", [])
        if not isinstance(blank_gws, list):
            checks.append(failure("compare", "invalid_output", "Expected a list of blank gameweeks"))
        elif ref["team"] in blanking_teams and next_gw not in blank_gws:
            checks.append(
                AuditCheck(
                    "compare",
                    "blank_gw_not_flagged",
                    False,
                    "error",
                    f"{prof.get('name')} blanks GW{next_gw} but blank_gameweeks={blank_gws}",
                )
            )

    if sorted(matched) != sorted(p["id"] for p in top_players):
        checks.append(failure("compare", "wrong_players", f"Expected {names}, got IDs {matched}"))
    if all(c.passed for c in checks):
        checks.append(AuditCheck("compare", "all_checks", True, "info", "All compare checks passed"))

    return checks


async def audit_prices(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw) -> list[AuditCheck]:
    from app.algorithms.prices import get_price_predictions

    checks = []
    try:
        result = await get_price_predictions()
    except Exception as e:
        checks.append(AuditCheck("prices", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("prices", result, "likely_risers", "likely_fallers"):
        if error.check == "empty_output" and not any(
            p.get("status") not in INJURY_STATUSES and p.get("transfers_in_event", 0) != p.get("transfers_out_event", 0)
            for p in players_by_id.values()
        ):
            return [AuditCheck("prices", "empty_output", False, "warning", "No net transfers to audit")]
        return [error]
    for entry in result["likely_risers"] + result["likely_fallers"]:
        verify_player(checks, "prices", entry.get("player"), players_by_id, teams_by_id)

    if all(c.passed for c in checks):
        checks.append(AuditCheck("prices", "all_checks", True, "info", "All price checks passed"))

    return checks


def matching_players(row, players, teams):
    """Match ID-less squad rows on all published identity fields."""
    return [
        ref
        for ref in players.values()
        if ref["web_name"] == row.get("name")
        and ref["team"] in teams
        and teams[ref["team"]]["short_name"] == row.get("team")
        and POSITION_MAP.get(ref["element_type"]) == row.get("position")
        and ("id" not in row or (type(row["id"]) is int and row["id"] == ref["id"]))
    ]


async def audit_transfers(
    bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw, team_id
) -> list[AuditCheck]:
    from app.algorithms.transfers import get_transfer_suggestions

    checks = []
    try:
        result = await get_transfer_suggestions(team_id=team_id)
    except Exception as e:
        checks.append(AuditCheck("transfers", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("transfers", result, "transfer_suggestions"):
        return [error]
    suggestions = result["transfer_suggestions"]
    if result.get("num_suggestions", len(suggestions)) != len(suggestions):
        checks.append(failure("transfers", "wrong_count", "Incorrect suggestion count"))
    overview = result.get("squad_overview")
    if result.get("squad_size", 15) != 15 or (
        "squad_overview" in result and (not isinstance(overview, list) or len(overview) != 15)
    ):
        checks.append(failure("transfers", "squad_size", "Expected 15 squad players"))
    if isinstance(overview, list):
        for row in overview:
            if not isinstance(row, dict) or not matching_players(row, players_by_id, teams_by_id):
                checks.append(failure("transfers", "ghost_player", f"Unknown squad player: {row}"))
    for suggestion in suggestions:
        sell = verify_player(checks, "transfers", suggestion.get("transfer_out"), players_by_id, teams_by_id)
        options = suggestion.get("transfer_in_options")
        if not isinstance(options, list):
            checks.append(failure("transfers", "invalid_output", "Missing transfer_in_options list"))
            continue
        # A valid sale may have no affordable upgrades. Only incoming players must be playable.
        for option in options:
            ref = verify_player(checks, "transfers", option, players_by_id, teams_by_id)
            if not ref:
                continue
            check_recommendation(checks, "transfers", ref, blanking_teams, next_gw)
            if sell and ref["element_type"] != sell["element_type"]:
                checks.append(
                    failure("transfers", "position_mismatch", f"{ref['web_name']} cannot replace {sell['web_name']}")
                )
            if sell and ref["id"] == sell["id"]:
                checks.append(failure("transfers", "duplicate_player", "Cannot buy the outgoing player"))

    if all(c.passed for c in checks):
        checks.append(AuditCheck("transfers", "all_checks", True, "info", "All transfer checks passed"))

    return checks


async def audit_scout(
    bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw, team_id
) -> list[AuditCheck]:
    from app.algorithms.scout import get_squad_scout

    checks = []
    try:
        result = await get_squad_scout(team_id=team_id)
    except Exception as e:
        checks.append(AuditCheck("scout", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("scout", result, "squad_report"):
        return [error]
    squad = result["squad_report"]
    starters = sum(p.get("starter") is True for p in squad)
    bench = sum(p.get("starter") is False for p in squad)
    if result.get("squad_size", len(squad)) != 15 or len(squad) != 15 or starters != 11 or bench != 4:
        checks.append(
            failure(
                "scout",
                "lineup_count",
                f"Expected 11 starters and 4 bench, got {starters} and {bench} in {len(squad)} rows",
            )
        )
    slots = [p.get("slot") for p in squad]
    if (
        any(type(slot) is not int for slot in slots)
        or sorted(slots) != list(range(1, 16))
        or any(p.get("starter") != (p["slot"] <= 11) for p in squad)
    ):
        checks.append(failure("scout", "invalid_slots", "Expected starter slots 1–11 and bench slots 12–15"))

    # Older versions omitted IDs. Namesakes can even share a club and position.
    seen = Counter()
    for player in squad:
        matches = matching_players(player, players_by_id, teams_by_id)
        if not matches:
            checks.append(
                failure(
                    "scout",
                    "ghost_player",
                    f"No match for {player.get('name')} ({player.get('team')}, {player.get('position')})",
                )
            )
            continue
        key = tuple(p["id"] for p in matches)
        seen[key] += 1
        if seen[key] > len(matches):
            checks.append(failure("scout", "duplicate_player", f"Repeated player {player['name']}"))
        ep = float(player.get("ep_next") or 0)
        if not any(abs(ep - float(ref.get("ep_next") or 0)) <= 0.5 for ref in matches):
            checks.append(
                AuditCheck("scout", "ep_next_mismatch", False, "warning", f"{player['name']}: unexpected ep_next {ep}")
            )

    insights = result.get("insights", {})
    for target in insights.get("set_piece_targets_outside_squad", []):
        matches = matching_players(target, players_by_id, teams_by_id)
        if not matches:
            checks.append(failure("scout", "ghost_player", f"Unknown set piece target {target.get('name')}"))
        elif matches[0]["team"] in blanking_teams:
            checks.append(failure("scout", "blank_gw_leak", f"{target['name']} blanks GW{next_gw}"))
    suggestion = insights.get("ep_captain_suggestion")
    if suggestion:
        name = suggestion.get("suggested_captain")
        candidates = [
            ref for row in squad if row.get("name") == name for ref in matching_players(row, players_by_id, teams_by_id)
        ]
        if not candidates:
            checks.append(failure("scout", "ghost_player", f"Suggested captain {name} absent from squad"))
        elif all(ref["team"] in blanking_teams for ref in candidates):
            checks.append(failure("scout", "blank_gw_leak", f"{name} blanks GW{next_gw}"))

    if all(c.passed for c in checks):
        checks.append(AuditCheck("scout", "all_checks", True, "info", "All scout checks passed"))

    return checks


async def audit_chips(
    bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw, team_id
) -> list[AuditCheck]:
    from app.algorithms.chips import get_chip_strategy

    checks = []
    try:
        result = await get_chip_strategy(team_id=team_id)
    except Exception as e:
        checks.append(AuditCheck("chips", "tool_crash", False, "error", str(e)))
        return checks

    if error := validate_output("chips", result, "recommendations"):
        if error.check == "empty_output" and result.get("chips_remaining") == []:
            return [AuditCheck("chips", "no_chips", True, "info", "No chips available")]
        return [error]
    recommendations = result["recommendations"]
    valid_chips = {"wildcard", "bboost", "freehit", "3xc", "Wildcard", "Bench Boost", "Free Hit", "Triple Captain"}

    for rec in recommendations:
        chip = rec.get("chip", "")
        best_gw = rec.get("recommended_gameweek")

        if chip not in valid_chips:
            checks.append(AuditCheck("chips", "invalid_chip", False, "error", f"Unknown chip: {chip}"))

        if type(best_gw) is not int or not 1 <= best_gw <= 38:
            checks.append(failure("chips", "invalid_gw", f"Invalid gameweek for {chip}: {best_gw}"))
            continue
        if best_gw < next_gw:
            checks.append(failure("chips", "past_gw_recommended", f"{chip} recommended before GW{next_gw}"))
        if "suggested_captain" in rec:
            ref = verify_player(checks, "chips", rec["suggested_captain"], players_by_id, teams_by_id, position=False)
            blanks = build_blanking_teams(fixtures, best_gw, teams_by_id)
            if ref and ref["team"] in blanks:
                checks.append(failure("chips", "blank_gw_leak", f"{ref['web_name']} has no fixture in GW{best_gw}"))

    checks.append(AuditCheck("chips", "returns_results", True, "info", f"{len(recommendations)} chip recommendations"))

    if all(c.passed for c in checks):
        checks.append(AuditCheck("chips", "all_checks", True, "info", "All chip checks passed"))

    return checks


# ---------------------------------------------------------------------------
# Cross-cutting checks
# ---------------------------------------------------------------------------


def check_stale_data(bootstrap) -> list[AuditCheck]:
    """Check if FPL API data looks stale."""
    checks = []

    # If ALL players have 0 transfers_in_event, data might be stale
    total_transfers = sum(p.get("transfers_in_event", 0) for p in bootstrap["elements"])
    if total_transfers == 0:
        checks.append(
            AuditCheck(
                "data_quality",
                "stale_transfers",
                False,
                "warning",
                "All players have 0 transfers_in_event — API data may be stale",
            )
        )
    else:
        checks.append(
            AuditCheck(
                "data_quality", "transfers_active", True, "info", f"Total transfers_in_event: {total_transfers:,}"
            )
        )

    # Check player count
    count = len(bootstrap["elements"])
    if count < 500:
        checks.append(
            AuditCheck(
                "data_quality",
                "low_player_count",
                False,
                "warning",
                f"Only {count} players in bootstrap (expected ~700+)",
            )
        )

    # Check team count
    team_count = len(bootstrap["teams"])
    if team_count != 20:
        checks.append(
            AuditCheck("data_quality", "wrong_team_count", False, "error", f"Expected 20 teams, got {team_count}")
        )

    return checks


# ---------------------------------------------------------------------------
# Report output
# ---------------------------------------------------------------------------


def print_report(checks: list[AuditCheck], gameweek: int) -> dict:
    """Print human-readable report and return summary dict."""
    errors = [c for c in checks if not c.passed and c.severity == "error"]
    warnings = [c for c in checks if not c.passed and c.severity == "warning"]
    passed = [c for c in checks if c.passed]

    total = len(checks)
    pass_rate = round(len(passed) / total * 100, 1) if total else 0

    print()
    print("=" * 60)
    print(f"  FPL INTELLIGENCE — ACCURACY AUDIT (GW{gameweek})")
    print("=" * 60)
    print()
    print(f"  Total checks:  {total}")
    print(f"  Passed:        {len(passed)}")
    print(f"  Errors:        {len(errors)}")
    print(f"  Warnings:      {len(warnings)}")
    print(f"  Pass rate:     {pass_rate}%")
    print()

    if errors:
        print("-" * 60)
        print("  ERRORS")
        print("-" * 60)
        for c in errors:
            print(f"  [{c.tool}] {c.check}: {c.detail}")
        print()

    if warnings:
        print("-" * 60)
        print("  WARNINGS")
        print("-" * 60)
        for c in warnings:
            print(f"  [{c.tool}] {c.check}: {c.detail}")
        print()

    # Per-tool summary
    tools = {}
    for c in checks:
        if c.tool not in tools:
            tools[c.tool] = {"checks": 0, "passed": 0, "errors": 0, "warnings": 0}
        tools[c.tool]["checks"] += 1
        if c.passed:
            tools[c.tool]["passed"] += 1
        elif c.severity == "error":
            tools[c.tool]["errors"] += 1
        elif c.severity == "warning":
            tools[c.tool]["warnings"] += 1

    print("-" * 60)
    print(f"  {'Tool':<20} {'Checks':>7} {'Pass':>6} {'Err':>5} {'Warn':>5}")
    print("-" * 60)
    for tool, stats in sorted(tools.items()):
        status = "FAIL" if stats["errors"] else "WARN" if stats["warnings"] else "OK"
        print(
            f"  {tool:<20} {stats['checks']:>7} {stats['passed']:>6} "
            f"{stats['errors']:>5} {stats['warnings']:>5}  {status}"
        )
    print("=" * 60)
    print()

    summary = {
        "total_checks": total,
        "passed": len(passed),
        "errors": len(errors),
        "warnings": len(warnings),
        "pass_rate_pct": pass_rate,
    }
    return summary


def save_json(checks: list[AuditCheck], summary: dict, gameweek: int):
    """Save full audit report as JSON."""
    AUDIT_JSON.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "gameweek": gameweek,
        "summary": summary,
        "checks": [asdict(c) for c in checks],
        "failures": [asdict(c) for c in checks if not c.passed],
    }
    AUDIT_JSON.write_text(json.dumps(report, indent=2))
    print(f"  Report saved to {AUDIT_JSON}")


def append_csv(summary: dict, gameweek: int):
    """Append summary row to CSV for trend tracking."""
    AUDIT_CSV.parent.mkdir(parents=True, exist_ok=True)
    file_exists = AUDIT_CSV.exists()
    with open(AUDIT_CSV, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if not file_exists:
            writer.writeheader()
        writer.writerow(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "gameweek": gameweek,
                "total_checks": summary["total_checks"],
                "passed": summary["passed"],
                "errors": summary["errors"],
                "warnings": summary["warnings"],
                "pass_rate": summary["pass_rate_pct"],
            }
        )
    print(f"  CSV appended to {AUDIT_CSV}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def run_audit(team_id: int | None, tool_filter: str | None = None) -> list[AuditCheck]:
    bootstrap, fixtures = await asyncio.gather(get_bootstrap(), get_fixtures())
    if (
        not isinstance(bootstrap, dict)
        or "error" in bootstrap
        or not all(isinstance(bootstrap.get(key), list) and bootstrap[key] for key in ("elements", "teams", "events"))
    ):
        return [failure("data_quality", "empty_bootstrap", "Missing players, teams or gameweeks")]
    next_gw = get_next_gameweek(bootstrap)
    if not isinstance(fixtures, list) or not any(isinstance(f, dict) and f.get("event") == next_gw for f in fixtures):
        return [failure("data_quality", "empty_fixtures", f"No fixtures for GW{next_gw}")]

    players_by_id = {p["id"]: p for p in bootstrap["elements"]}
    teams_by_id = {t["id"]: t for t in bootstrap["teams"]}
    if len(players_by_id) != len(bootstrap["elements"]) or len(teams_by_id) != len(bootstrap["teams"]):
        return [failure("data_quality", "duplicate_id", "Duplicate player or club ID in bootstrap")]
    for fixture in fixtures:
        if not isinstance(fixture, dict) or any(
            type(fixture.get(key)) is not int or fixture[key] not in teams_by_id for key in ("team_h", "team_a")
        ):
            return [failure("data_quality", "invalid_fixture", "Missing or unknown club in fixture data")]
    blanking_teams = build_blanking_teams(fixtures, next_gw, teams_by_id)

    if blanking_teams:
        blanking_names = [teams_by_id.get(t, {}).get("short_name", "?") for t in blanking_teams]
        print(f"\n  Blank teams in GW{next_gw}: {', '.join(sorted(blanking_names))}")
    else:
        print(f"\n  No blank teams in GW{next_gw}")

    all_checks: list[AuditCheck] = []

    # Define all audit tasks
    audit_tasks = {
        "captain": lambda: audit_captain(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw),
        "differentials": lambda: audit_differentials(
            bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw
        ),
        "fixtures": lambda: audit_fixtures(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw),
        "compare": lambda: audit_compare(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw),
        "prices": lambda: audit_prices(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw),
        "transfers": lambda: audit_transfers(
            bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw, team_id
        ),
        "scout": lambda: audit_scout(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw, team_id),
        "chips": lambda: audit_chips(bootstrap, fixtures, players_by_id, teams_by_id, blanking_teams, next_gw, team_id),
    }

    if team_id is None:
        # Only these algorithms use the two feeds present in a deadline snapshot.
        audit_tasks = {name: audit_tasks[name] for name in ("captain", "differentials", "fixtures", "prices")}

    # Filter if requested
    if tool_filter:
        if tool_filter not in audit_tasks:
            print(f"  Unknown tool: {tool_filter}")
            print(f"  Available: {', '.join(audit_tasks.keys())}")
            return [failure("audit", "unknown_tool", tool_filter)]
        audit_tasks = {tool_filter: audit_tasks[tool_filter]}

    # Run all audit tasks concurrently
    task_names = list(audit_tasks.keys())
    results = await asyncio.gather(
        *(fn() for fn in audit_tasks.values()),
        return_exceptions=True,
    )

    for name, result in zip(task_names, results):
        if isinstance(result, Exception):
            all_checks.append(AuditCheck(name, "audit_crash", False, "error", f"Audit function crashed: {result}"))
            traceback.print_exception(type(result), result, result.__traceback__)
        elif not result:
            all_checks.append(failure(name, "empty_audit", "No checks ran"))
        else:
            all_checks.extend(result)

    # Cross-cutting checks
    all_checks.extend(check_stale_data(bootstrap))

    return all_checks


async def audit_snapshot(path: Path, tool: str | None = None) -> tuple[int, list[AuditCheck]]:
    """Replay tool integrity checks offline. Never fill missing data from live endpoints."""
    from app import fpl_client, replay

    data = json.loads(path.read_text(encoding="utf-8"))
    gw = data["gameweek"]
    events = data["events"]
    season = str(min(replay._timestamp(e["deadline_time"]) for e in events).year)
    replay.validate_snapshot(data, season, gw, replay._timestamp(data["deadline_time"]))
    if [e["id"] for e in events if e.get("is_next")] != [gw]:
        raise ValueError("Snapshot must contain exactly one matching next gameweek")
    if any(e.get("data_checked") for e in events if e["id"] == gw) or any(
        f.get("team_h_score") is not None or f.get("team_a_score") is not None
        for f in data["fixtures"]
        if f.get("event") == gw
    ):
        raise ValueError("Snapshot already contains results")

    feeds = {
        "/bootstrap-static/": {k: data[k] for k in ("events", "teams", "elements")},
        "/fixtures/": data["fixtures"],
    }

    async def fetch(path, ttl=None):
        if path not in feeds:
            raise ValueError("Feed unavailable offline")
        return feeds[path]

    with fpl_client.use_provider(fetch, as_of=replay._timestamp(data["captured_at"])):
        return gw, await run_audit(None, tool)


def main():
    parser = argparse.ArgumentParser(description="FPL Intelligence accuracy audit")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--team-id", type=int, help="FPL team ID for team-dependent tools")
    source.add_argument("--snapshot", type=Path, help="Offline checks only. Never writes to live audit history.")
    parser.add_argument("--tool", type=str, default=None, help="Run checks for a single tool only")
    parser.add_argument("--json-only", action="store_true", help="Suppress stdout, just write JSON")
    args = parser.parse_args()

    if args.snapshot:
        if args.json_only:
            parser.error("--snapshot prints a separate report and cannot be combined with --json-only")
        try:
            gw, checks = asyncio.run(audit_snapshot(args.snapshot, args.tool))
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            parser.error(f"Cannot audit snapshot: {exc}")
        print("Offline snapshot replay. Excludes manager data and player histories.")
        summary = print_report(checks, gw)
        sys.exit(1 if summary["errors"] else 0)
    team_id = DEFAULT_TEAM_ID if args.team_id is None else args.team_id
    checks = asyncio.run(run_audit(team_id=team_id, tool_filter=args.tool))

    bootstrap = asyncio.run(get_bootstrap())
    gw = get_next_gameweek(bootstrap) if isinstance(bootstrap, dict) and bootstrap.get("events") else 0

    if not args.json_only:
        summary = print_report(checks, gw)
    else:
        errors = [c for c in checks if not c.passed and c.severity == "error"]
        warnings = [c for c in checks if not c.passed and c.severity == "warning"]
        passed = [c for c in checks if c.passed]
        total = len(checks)
        summary = {
            "total_checks": total,
            "passed": len(passed),
            "errors": len(errors),
            "warnings": len(warnings),
            "pass_rate_pct": round(len(passed) / total * 100, 1) if total else 0,
        }

    save_json(checks, summary, gw)
    append_csv(summary, gw)

    # Exit with error code if any errors found
    if summary["errors"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
