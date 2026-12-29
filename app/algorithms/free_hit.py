"""Single-gameweek Free Hit search. Prices are tenths, internal scores hundredths."""

from collections import Counter, defaultdict
from itertools import chain

from app.algorithms import selectable
from app.algorithms.captain import _blend_fdr
from app.algorithms.hit_analyzer import _project_expected_points
from app.algorithms.projections import build_context, project

QUOTA = {1: 2, 2: 5, 3: 5, 4: 3}
MANDATORY = (4, 3, 3, 2, 2, 2, 1)


def _schedule(bootstrap, fixtures, gameweek):
    """Use earlier results for opponent strength when bootstrap ratings are zero."""
    teams = {t["id"]: t for t in bootstrap.get("teams", [])}
    played, goals, conceded = Counter(), Counter(), Counter()
    for f in fixtures:
        if not f.get("finished") or not f.get("event") or f["event"] >= gameweek:
            continue
        h, a = f["team_h"], f["team_a"]
        played.update((h, a))
        if f.get("team_h_score") is None or f.get("team_a_score") is None:
            continue
        goals[h] += f["team_h_score"]
        goals[a] += f["team_a_score"]
        conceded[h] += f["team_a_score"]
        conceded[a] += f["team_h_score"]

    schedule = defaultdict(list)
    for f in fixtures:
        if f.get("event") != gameweek:
            continue
        for side, other in (("h", "a"), ("a", "h")):
            team, opp = f["team_" + side], f["team_" + other]
            venue = "away" if side == "h" else "home"
            raw = f.get(f"team_{side}_difficulty") or 3
            rating = teams.get(opp, {}).get("strength_defence_" + venue)
            if not rating and played[opp]:
                # Shrink goal difference per game towards league average early on.
                rating = 1200 + 100 * (goals[opp] - conceded[opp]) / (played[opp] + 3)
            difficulty = _blend_fdr(raw, rating) if (rating or 0) > 5 else raw
            schedule[team].append({"is_home": side == "h", "fdr": round(difficulty)})
    return schedule, played


def _points(player, schedule, played):
    team = player["team"]
    if not selectable(player) or not schedule.get(team):
        return 0
    # Use the same per-match model for both squads, including every leg of a double.
    # The shared helper applies chance only to flagged statuses, excluded above.
    points = _project_expected_points(player, schedule[team])
    chance = player.get("chance_of_playing_next_round")
    if chance is not None:
        points *= float(chance) / 100
    if "minutes" in player:
        minutes = int(player["minutes"] or 0)
        points *= min(1, minutes / (60 * max(1, played[team])))
    return max(0, round(points * 100))


def _best_lineup(ids, players, scores):
    ranked = sorted(ids, key=lambda i: (-scores[i], i))
    groups = {p: [i for i in ranked if players[i]["element_type"] == p] for p in QUOTA}
    best = -1
    for defenders in range(3, 6):
        for mids in range(2, 6):
            forwards = 10 - defenders - mids
            if 1 <= forwards <= 3:
                xi = groups[1][:1] + groups[2][:defenders] + groups[3][:mids] + groups[4][:forwards]
                captain = max(xi, key=scores.get)
                total = sum(scores[i] for i in xi) + scores[captain]
                if total > best:
                    best = total
                    lineup = xi, [i for i in ranked if i not in xi], captain
    return best, *lineup


def _shortlist(pool, scores, costs):
    """Keep scoring leaders, cheap players and efficient intermediate prices."""
    ordered = sorted(pool, key=lambda i: (-scores[i], costs[i], i))
    cheap = sorted(ordered, key=costs.get)
    picks = ordered[:12] + cheap[:8]
    for penalty in (4, 8, 16):
        picks.extend(sorted(ordered, key=lambda i: penalty * costs[i] - scores[i])[:6])
    return list(dict.fromkeys(picks))


def _search(pool, scores, costs, positions, clubs, budget):
    """Bounded beam across all formations, retaining alternatives at different costs."""
    starters, reserves, minimum = {}, {}, {}
    required = defaultdict(Counter)
    for p in QUOTA:
        group = [i for i in pool if positions[i] == p]
        if len(group) < QUOTA[p]:
            return []
        # If too few alternatives exist outside a club, reserve its slots
        # until these positional requirements have actually been filled.
        for club, count in Counter(clubs[i] for i in group).items():
            needed = QUOTA[p] - (len(group) - count)
            if needed > 0:
                required[club][p] = needed
        reserves[p] = sorted(group, key=lambda i: (costs[i], -scores[i], i))[:16]
        starters[p] = _shortlist([i for i in group if scores[i]], scores, costs)
        minimum[p] = costs[reserves[p][0]]

    if any(needs.total() > 3 for needs in required.values()):
        return []
    floor = sum(QUOTA[p] * minimum[p] for p in QUOTA)
    # State contains objective, captain bonus, spend above floor and selected IDs.
    beam = [(0, 0, 0, ())]
    for slot in range(15):
        buckets = defaultdict(list)
        seen = set()
        for total, captain, spend, ids in beam:
            counts = Counter(positions[i] for i in ids)
            teams = Counter(clubs[i] for i in ids)
            outstanding = {club: needs.copy() for club, needs in required.items()}
            for pid in ids:
                if clubs[pid] in outstanding:
                    outstanding[clubs[pid]][positions[pid]] -= 1
            for club, needs in outstanding.items():
                teams[club] += sum(max(0, n) for n in needs.values())
            if slot < len(MANDATORY):
                options = starters[MANDATORY[slot]]
            elif slot < 11:
                options = chain.from_iterable(starters[p] for p in (2, 3, 4) if counts[p] < QUOTA[p])
            else:
                options = reserves[next(p for p in QUOTA if counts[p] < QUOTA[p])]
            for i in options:
                extra = spend + costs[i] - minimum[positions[i]]
                if floor + extra > budget or i in ids:
                    continue
                club = clubs[i]
                if teams[club] >= 3 and (club not in outstanding or outstanding[club][positions[i]] <= 0):
                    continue
                selected = tuple(sorted((*ids, i)))
                if selected in seen:
                    continue
                seen.add(selected)
                points = scores[i] if slot < 11 else 0
                bonus = max(captain, points)
                value = total + points + bonus - captain
                buckets[extra // 5].append((value, bonus, extra, selected))

        # Keep several alternatives per £0.5m band. Sample across the cost frontier
        # so premium picks cannot crowd out squads with room for later upgrades.
        beam = []
        width = max(2, 96 // max(1, len(buckets)))
        for band in sorted(buckets):
            beam.extend(sorted(buckets[band], key=lambda s: (-s[0], s[2]))[:width])
        if len(beam) > 96:
            leaders = sorted(beam, key=lambda s: (-s[0], s[2]))[:32]
            beam = list(dict.fromkeys(leaders + [beam[j * len(beam) // 64] for j in range(64)]))
    return [state[3] for state in beam]


def optimize_free_hit(bootstrap, fixtures, squad_ids, gameweek, budget_tenths, *, components=False) -> dict:
    """Return player IDs and captain-inclusive projections, or an error message."""
    players = {p["id"]: p for p in bootstrap["elements"]}
    if len(players) != len(bootstrap["elements"]):
        return {"error": "Duplicate player identity in FPL data"}
    positions = {i: p["element_type"] for i, p in players.items()}
    clubs = {i: p["team"] for i, p in players.items()}
    costs = {i: p.get("now_cost") or 0 for i, p in players.items()}
    squad = set(squad_ids)
    if len(squad) != 15 or len(squad_ids) != 15 or Counter(positions.get(i) for i in squad) != QUOTA:
        return {"error": "Expected 15 distinct known players in a 2/5/5/3 squad"}
    if type(budget_tenths) is not int or budget_tenths <= 0:
        return {"error": "Missing or invalid Free Hit budget"}

    scores, pool = _week_pool(bootstrap, fixtures, gameweek, players, clubs, costs, positions, components)
    baseline = _best_lineup(squad, players, scores)[0]
    candidates = _search(pool, scores, costs, positions, clubs, budget_tenths)
    if squad <= pool and max(Counter(clubs[i] for i in squad).values()) <= 3:
        candidates.append(tuple(sorted(squad)))

    best = None
    for ids in candidates:
        cost = sum(costs[i] for i in ids)
        total, xi, bench, captain = _best_lineup(ids, players, scores)
        if cost > budget_tenths or not all(scores[i] for i in xi):
            continue
        if best is None or (total, -cost) > best:
            best = total, -cost
            result = {
                "gain": (total - baseline) / 100,
                "baseline_points": baseline / 100,
                "free_hit_points": total / 100,
                "starting_xi": xi,
                "bench": bench,
                "captain_id": captain,
                "cost_tenths": cost,
            }
    if best:
        # Validate the final lineup independently of the search implementation.
        xi, bench = result["starting_xi"], result["bench"]
        selected = set(xi) | set(bench)
        if not (
            len(xi) == 11
            and len(bench) == 4
            and len(selected) == 15
            and selected <= pool
            and result["captain_id"] in xi
            and Counter(positions[i] for i in selected) == QUOTA
            and max(Counter(clubs[i] for i in selected).values()) <= 3
            and sum(costs[i] for i in selected) == result["cost_tenths"] <= budget_tenths
            and Counter(positions[i] for i in xi)[1] == 1
            and sum(positions[i] == 2 for i in xi) >= 3
            and sum(positions[i] == 3 for i in xi) >= 2
            and any(positions[i] == 4 for i in xi)
        ):
            return {"error": "Free Hit draft failed lineup validation"}
    return result if best else {"error": "No affordable legal Free Hit squad with 11 projected starters found"}


def _week_pool(bootstrap, fixtures, gameweek, players, clubs, costs, positions, components):
    schedule, played = _schedule(bootstrap, fixtures, gameweek)
    valid_clubs = {team["id"] for team in bootstrap.get("teams", [])} or set(schedule)
    scores = {i: _points(p, schedule, played) if clubs[i] in valid_clubs else 0 for i, p in players.items()}
    pool = {
        i
        for i, p in players.items()
        if type(i) is int
        and i > 0
        and selectable(p)
        and type(costs[i]) is int
        and costs[i] > 0
        and positions[i] in QUOTA
        and type(clubs[i]) is int
        and clubs[i] > 0
        and clubs[i] in valid_clubs
        and schedule.get(clubs[i])
        and ("minutes" not in p or int(p["minutes"] or 0) > 0)
    }
    if components:
        context = build_context(bootstrap, fixtures, gameweek)
        scores = {i: max(0, round(100 * project(p, context)["points"])) if i in pool else 0 for i, p in players.items()}
    return scores, pool


def normal_week(bootstrap, fixtures, ids, week, bank, sales, free_transfers, *, components=False):
    """Best unchanged XI or legal free moves. One move is exact, larger batches use a beam."""
    players = {p["id"]: p for p in bootstrap["elements"]}
    clubs = {i: p["team"] for i, p in players.items()}
    costs = {i: p.get("now_cost") or 0 for i, p in players.items()}
    roles = {i: p["element_type"] for i, p in players.items()}
    scores, pool = _week_pool(bootstrap, fixtures, week, players, clubs, costs, roles, components)
    original = frozenset(ids)
    by_role = {}
    for role in QUOTA:
        group = [j for j in pool - original if roles[j] == role]
        by_role[role] = sorted(group, key=lambda j: (-scores[j], costs[j], j))

    total, xi, bench, captain = _best_lineup(original, players, scores)
    result = dict(points=total / 100, starting_xi=xi, bench=bench, captain_id=captain, moves=[], bank_tenths=bank)
    if not free_transfers or type(bank) is not int or bank < 0:
        return result
    best = (total, 0, bank)
    beam = [(original, bank, ())]
    for depth in range(free_transfers):
        states = {}
        remaining = free_transfers - depth - 1
        for squad, cash, moves in beam:
            counts = Counter(clubs[i] for i in squad)
            for out in sorted(squad & sales.keys()):
                available = cash + sales[out]
                role = roles[out]
                options = [
                    j
                    for j in by_role[role]
                    if j not in squad
                    and scores[j]
                    and costs[j] <= available
                    and counts[clubs[j]] - (clubs[out] == clubs[j]) < 3
                ]
                # With no further moves, a higher projection at the same position
                # dominates every lower one. Earlier moves can also free funds.
                shortlist = options[:1]
                if remaining:
                    shortlist = sorted(set(options[:4] + sorted(options, key=lambda j: (costs[j], -scores[j], j))[:3]))
                for incoming in shortlist:
                    next_ids = (squad - {out}) | {incoming}
                    if next_ids in states:
                        continue
                    if any(
                        count - (club == clubs[out]) + (club == clubs[incoming]) > 3 for club, count in counts.items()
                    ):
                        continue
                    leftover = available - costs[incoming]
                    changes = moves + ((out, incoming),)
                    value, xi, bench, captain = _best_lineup(next_ids, players, scores)
                    states[next_ids] = (value, leftover, changes)
                    key = (value, -len(changes), leftover)
                    if key > best:
                        best = key
                        result = dict(
                            points=value / 100,
                            starting_xi=xi,
                            bench=bench,
                            captain_id=captain,
                            moves=list(changes),
                            bank_tenths=leftover,
                        )
        if not states:
            break
        # Preserve budget-releasing moves as well as immediate points leaders.
        beam = []
        for weight in (0, 8, 25):
            ranked = sorted(states, key=lambda ids: -(states[ids][0] + weight * states[ids][1]))
            for group in ranked[:8]:
                state = (group, *states[group][1:])
                if state not in beam:
                    beam.append(state)
    return result
