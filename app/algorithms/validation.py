"""Validation of raw FPL picks against bootstrap indexes."""

from collections import Counter

from app.algorithms import POSITION_MAP


def validate_squad(picks: list[dict], players_by_id: dict[int, dict], teams_by_id: dict[int, dict]) -> list[str]:
    """Return all squad violations, using lineup slots even when a chip changes multipliers."""
    if not isinstance(picks, list) or any(not isinstance(p, dict) for p in picks):
        return ["Expected a list of 15 player picks."]

    errors = []
    slots = [p.get("position") for p in picks]
    if any(type(slot) is not int for slot in slots) or sorted(slots) != list(range(1, 16)):
        errors.append("Pick positions must cover 1 through 15 exactly once.")
    starters = [p for p in picks if type(p.get("position")) is int and 1 <= p["position"] <= 11]
    bench = [p for p in picks if type(p.get("position")) is int and 12 <= p["position"] <= 15]
    if len(starters) != 11 or len(bench) != 4 or len(picks) != 15:
        errors.append("Expected 11 starters and 4 bench players.")

    ids = [p.get("element") for p in picks]
    if any(type(pid) is not int or pid <= 0 for pid in ids) or len(set(ids)) != 15:
        errors.append("Expected 15 unique positive player IDs.")

    squad = Counter()
    lineup = Counter()
    for pick in picks:
        pid = pick.get("element")
        player = players_by_id.get(pid) if type(pid) is int else None
        if not player:
            errors.append(f"Unknown player ID {pid}.")
            continue
        team = player.get("team")
        if type(team) is not int or team <= 0 or team not in teams_by_id:
            errors.append(f"Invalid team ID {team} for player {pid}.")
        role = player.get("element_type")
        if type(role) is not int or role not in POSITION_MAP:
            errors.append(f"Invalid player position for player {pid}.")
            continue
        squad[role] += 1
        if pick in starters:
            lineup[role] += 1

    if squad != {1: 2, 2: 5, 3: 5, 4: 3}:
        errors.append("Squad must contain 2 GKP, 5 DEF, 5 MID and 3 FWD.")
    if not (lineup[1] == 1 and 3 <= lineup[2] <= 5 and 2 <= lineup[3] <= 5 and 1 <= lineup[4] <= 3):
        errors.append("Invalid starting formation. Expected 1 GKP, 3–5 DEF, 2–5 MID and 1–3 FWD.")

    for flag, label in (("is_captain", "captain"), ("is_vice_captain", "vice-captain")):
        selected = [p for p in picks if p.get(flag) is True]
        if len(selected) != 1 or selected[0] not in starters:
            errors.append(f"Exactly one {label} must be selected from the starters.")
    if any(p.get("is_captain") and p.get("is_vice_captain") for p in picks):
        errors.append("Captain and vice-captain must be different players.")
    return errors
