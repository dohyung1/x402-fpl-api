"""Run the real prices tool using only pre-deadline records."""

import json
import sys

import pytest

from app import fpl_client
from scripts import accuracy_audit as audit


@pytest.fixture
def archived(tmp_path, monkeypatch):
    monkeypatch.setattr(fpl_client.httpx, "AsyncClient", lambda *a, **kw: pytest.fail("network request"))
    deadline = "2024-08-01T12:00:00Z"
    data = {
        "gameweek": 1,
        "captured_at": "2024-08-01T10:00:00Z",
        "season": "2024",
        "backfill": False,
        "deadline_time": deadline,
        "events": [{"id": 1, "deadline_time": deadline, "is_next": True}],
        "fixtures": [{"event": 1, "team_h": 1, "team_a": 2, "team_h_difficulty": 3, "team_a_difficulty": 2}],
        "teams": [{"id": i, "short_name": f"T{i}"} for i in range(1, 21)],
        "elements": [
            dict(
                id=i,
                team=i % 20 + 1,
                now_cost=45,
                element_type=3,
                web_name=f"P{i}",
                status="a",
                form="3.2",
                points_per_game="3",
                selected_by_percent="6.4",
                transfers_in_event=3,
            )
            for i in range(1, 501)
        ],
    }
    path = tmp_path / "archived.json"
    path.write_text(json.dumps(data))
    return path


def test_offline_prices_leave_live_metrics_untouched(archived, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit", "--snapshot", str(archived), "--tool", "prices"])
    for fn in ("save_json", "append_csv"):
        monkeypatch.setattr(audit, fn, lambda *a: pytest.fail("wrote live audit report"))
    with pytest.raises(SystemExit) as result:
        audit.main()
    assert result.value.code == 0
    out = capsys.readouterr().out
    assert "Offline" in out and "prices" in out and "GW1" in out


async def test_offline_manager_tool_refuses_to_fetch(archived):
    gw, checks = await audit.audit_snapshot(archived, "scout")
    assert gw == 1 and checks[0].check == "unknown_tool" and not checks[0].passed


@pytest.mark.parametrize("problem", ["result", "backfill", "wrong_event", "late", "score", "no_teams"])
async def test_invalid_archive_is_rejected(archived, problem):
    data = json.loads(archived.read_text())
    if problem == "result":
        data["events"][0]["data_checked"] = True
    elif problem == "backfill":
        data["backfill"] = True
    elif problem == "wrong_event":
        data["events"][0]["is_next"] = False
    elif problem == "late":
        data["captured_at"] = data["deadline_time"]
    elif problem == "score":
        data["fixtures"][0]["team_h_score"] = 0
    else:
        data["teams"] = []
    archived.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        await audit.audit_snapshot(archived)
