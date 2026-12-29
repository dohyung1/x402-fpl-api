"""Expose experimental point forecasts separately from recommendation ranks."""

from app.algorithms.projections import build_context, project


def preview(player, context, history=None, *, detail=False):
    result = project(player, context, history)
    item = {
        "model": "experimental_components_v1",
        "gameweek": context["gameweek"],
        "points": round(result["points"], 2),
        "minutes": round(result["expected_minutes"], 1),
        "fixtures": len(result["fixtures"]),
        "risk_index": round(result["uncertainty"], 2),
    }
    if detail:
        item["components"] = {name: round(value, 3) for name, value in result["components"].items()}
    return item


def hit_preview(bootstrap, fixtures, start, length, sold, bought):
    contexts = [build_context(bootstrap, fixtures, g) for g in range(start, min(39, start + length))]
    outgoing, incoming = [round(sum(project(player, c)["points"] for c in contexts), 2) for player in (sold, bought)]
    return {
        "model": "experimental_components_v1",
        "gameweeks": [c["gameweek"] for c in contexts],
        "player_out_points": outgoing,
        "player_in_points": incoming,
        "net_after_hit": round(incoming - outgoing - 4, 2),
    }
