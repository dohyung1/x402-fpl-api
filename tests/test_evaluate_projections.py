import json
import sys

import httpx
import pytest

from scripts import evaluate_projections as ev


@pytest.fixture
def archive(tmp_path, monkeypatch):
    root = tmp_path / "snapshots"
    monkeypatch.setattr(ev.replay, "SNAPSHOT_DIR", root)
    (root / "2023").mkdir(parents=True)
    results = tmp_path / "results"
    events = []
    calls = []
    live = {
        "elements": [
            {"id": i, "stats": {"total_points": points, "minutes": 0}, "private": "secret"}
            for i, points in ((2, 0), (1, 5), (3, 88))
        ]
    }

    def save(gw, **changes):
        deadline = f"2023-08-{gw:02d}T12:00:00Z"
        event = dict(id=gw, deadline_time=deadline, finished=True, data_checked=True)
        events.append(event)
        data = dict(
            season="2023",
            gameweek=gw,
            deadline_time=deadline,
            captured_at=deadline.replace("12:", "11:"),
            backfill=False,
            events=[dict(event, finished=False, data_checked=False)],
            teams=[{"id": 1}, {"id": 2}],
            fixtures=[dict(id=gw, event=gw, team_h=1, team_a=2, team_h_difficulty=2, team_a_difficulty=4)],
            elements=[
                dict(
                    id=i,
                    team=i,
                    web_name="secret",
                    status="a",
                    element_type=3,
                    minutes=270,
                    form="2",
                    selected_by_percent="1",
                    points_per_game="3",
                    ep_next="4" if i == 1 else None,
                )
                for i in (1, 2)
            ],
        )
        data.update(changes)
        (root / "2023" / f"gw_{gw:02d}.json").write_text(json.dumps(data))
        return event

    async def get(client, path):
        calls.append(path)
        data = {"events": events, "elements": [{"id": 1, "form": "999"}]} if path == "bootstrap-static/" else live
        return httpx.Response(200, json=data, request=httpx.Request("GET", client.base_url.join(path)))

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return results, save, calls, live


async def test_walk_forward(archive, monkeypatch):
    results, save, calls, _ = archive
    save(2)
    save(1)
    await ev.refresh(results)
    assert calls == ["bootstrap-static/", "event/1/live/", "event/2/live/"]
    cache = (results / "2023/gw_01.json").read_text()
    assert json.loads(cache)["points"] == {"1": 5, "2": 0}
    assert "secret" not in cache and "minutes" not in cache
    seen = []

    def project(player, context, history):
        assert history is None and player["form"] == "2"
        seen.append(context["gameweek"])
        return {"points": 2 if player["id"] == 1 else 1}

    monkeypatch.setattr(ev.projections, "project", project)
    report = ev.evaluate(results)
    assert seen == [1, 1, 2, 2]
    assert len(calls) == 3
    assert report["model"] == dict(n=4, mae=2, bias=-1)
    assert report["calibration"][1] == dict(lower_inclusive=2, upper_exclusive=4, n=2, mean_prediction=2, mean_actual=5)
    assert report["baselines"]["ppg"]["mae"] == 2.5
    assert report["baselines"]["ep_next"] == dict(n=2, mae=1, bias=-1, paired_model=dict(n=2, mae=3, bias=-3))
    assert report["coverage"]["scored_player_weeks"] == 4
    assert "secret" not in json.dumps(report, allow_nan=False)


async def test_eligibility(archive):
    results, save, calls, _ = archive
    save(1, backfill=True)
    save(2, captured_at="2023-08-02T12:00:00Z")
    save(3)["finished"] = False
    save(4)["data_checked"] = False
    save(5)["deadline_time"] = "2023-08-05T13:00:00Z"
    save(6, season="2022")
    save(7, captured_at="2023-08-07T13:00:00Z")
    await ev.refresh(results)
    assert calls == ["bootstrap-static/"]
    assert not results.exists()
    report = ev.evaluate(results)
    assert report["coverage"]["snapshots"] == 7
    assert report["model"] == dict(n=0, mae=None, bias=None)


@pytest.mark.parametrize("bad", [True, "5", None, 1.5])
async def test_invalid_live_fails_before_write(archive, bad):
    results, save, _, live = archive
    save(1)
    live["elements"][0]["stats"]["total_points"] = bad
    with pytest.raises(ValueError):
        await ev.refresh(results)
    assert not results.exists()


@pytest.mark.parametrize(
    "changes",
    [
        dict(season="2022"),
        dict(gameweek=2),
        dict(data_checked=False),
        dict(points={"1": 5}),
        dict(deadline_time="2023-08-01T14:00:00Z"),
    ],
)
async def test_recheck_offline(archive, changes):
    results, save, _, _ = archive
    save(1)
    await ev.refresh(results)
    file = results / "2023/gw_01.json"
    file.write_text(json.dumps(json.loads(file.read_text()) | changes))
    assert ev.evaluate(results)["model"]["n"] == 0


async def test_real_model_and_invariants(archive, monkeypatch):
    results, save, _, _ = archive
    save(1)
    await ev.refresh(results)
    assert ev.evaluate(results)["model"]["n"] == 2
    for output in (
        {"points": 0, "fixtures": []},
        {},
        {"points": float("nan")},
        {"points": True},
        {"points": 3, "components": {"goals": 5}},
    ):
        monkeypatch.setattr(ev.projections, "project", lambda *args, **kwargs: output)
        with pytest.raises(ValueError):
            ev.evaluate(results)


def test_refresh_error_is_private(monkeypatch, capsys):
    async def fail(*args):
        raise httpx.ConnectError("secret")

    monkeypatch.setattr(httpx.AsyncClient, "get", fail)
    monkeypatch.setattr(sys, "argv", ["evaluate_projections.py", "--refresh"])
    with pytest.raises(SystemExit) as exc:
        ev.main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert not captured.out and "secret" not in captured.err


async def test_refresh_reuses_only_valid_outcomes(archive):
    results, save, calls, _ = archive
    save(1)
    await ev.refresh(results)
    await ev.refresh(results)
    assert calls.count("event/1/live/") == 1
    (results / "2023/gw_01.json").write_text("{}")
    await ev.refresh(results)
    assert calls.count("event/1/live/") == 2
    assert ev.evaluate(results)["model"]["n"] == 2


async def test_frozen_scores_do_not_change_when_model_changes(archive, monkeypatch):
    results, save, _, _ = archive
    save(1, forecast={"version": "0.30.0", "points": {"2": 0.0, "1": 5.0}})
    save(2)
    await ev.refresh(results)
    monkeypatch.setattr(ev.projections, "project", lambda *a, **k: {"points": 10})
    report = ev.evaluate(results)
    assert report["model"]["mae"] == 7.5
    frozen = report["frozen"]
    assert frozen["model"] == {"n": 2, "mae": 0, "bias": 0}
    assert frozen["weeks_scored"] == frozen["missing_or_invalid_forecasts"] == 1
    assert frozen["gameweeks"][0]["version"] == "0.30.0"
    assert frozen["vs_baselines"]["ep_next"] == {
        "weeks": 1,
        "weeks_better": 1,
        "weeks_worse": 0,
        "mean_mae_improvement": 1,
    }
    assert "secret" not in json.dumps(report)


@pytest.mark.parametrize("points", [{"1": 1}, {"1": 1, "2": True}, {"1": 1, "2": None}, {"1": 1, "3": 2}])
async def test_bad_record_never_becomes_frozen_result(archive, points):
    results, save, _, _ = archive
    save(1, forecast={"version": "0.30.0", "points": points})
    await ev.refresh(results)
    frozen = ev.evaluate(results)["frozen"]
    assert frozen["weeks_scored"] == 0
    assert frozen["vs_baselines"]["ppg"]["mean_mae_improvement"] is None


async def test_freeze_uses_only_snapshot_data(archive):
    from scripts import snapshot_gw

    _, save, _, _ = archive
    save(1)
    data = json.loads((ev.replay.SNAPSHOT_DIR / "2023/gw_01.json").read_text())
    frozen = snapshot_gw.freeze(data, data["fixtures"], 1)
    assert frozen["version"]
    assert set(frozen["points"]) == {"1", "2"}
    assert "secret" not in json.dumps(frozen)
