import csv
import io
import json
from urllib.error import HTTPError

import pytest

from scripts import stats_snapshot as stats

PYPI = f"https://pypistats.org/api/packages/{stats.PACKAGE}/recent"
REPO = f"https://api.github.com/repos/{stats.REPO}"
VIEWS = f"{REPO}/traffic/views"
CLONES = f"{REPO}/traffic/clones"
LEGACY = (
    "date,pypi_downloads,github_stars,github_forks,github_open_issues,github_watchers\r\n"
    "2026-03-17 04:12 UTC,320,3,1,0,0\r\n"
    "2026-03-18 04:02 UTC,-1,4,1,0,0\r\n"
)


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(stats, "STATS_FILE", tmp_path / "data" / "stats.csv")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    responses = {
        PYPI: {"data": {"last_day": 0, "last_week": 25, "last_month": 76}},
        REPO: {"stargazers_count": 4, "forks_count": 1, "open_issues_count": 2, "subscribers_count": 0},
    }
    calls = {}

    def urlopen(req, timeout):
        url = req.full_url
        if url not in responses:
            pytest.fail(f"Unexpected request to {url}")
        calls[url] = req.get_header("Authorization")
        response = responses[url]
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(response if isinstance(response, bytes) else json.dumps(response).encode())

    monkeypatch.setattr(stats.urllib.request, "urlopen", urlopen)
    return responses, calls


def read_rows():
    with stats.STATS_FILE.open(newline="") as source:
        return list(csv.DictReader(source))


def test_public_snapshot_preserves_legacy_rows_across_runs(api, capsys):
    _, calls = api
    stats.STATS_FILE.parent.mkdir()
    stats.STATS_FILE.write_bytes(LEGACY.encode())
    assert stats.main([]) == 0
    assert stats.main([]) == 0
    assert calls == {PYPI: None, REPO: None}
    first, second, new, latest = read_rows()
    assert list(first.values())[:6] == ["2026-03-17 04:12 UTC", "320", "3", "1", "0", "0"]
    assert second["pypi_downloads_legacy_rolling_sum"] == "-1"
    assert not any(list(first.values())[6:])
    assert latest["pypi_downloads_legacy_rolling_sum"] == ""
    assert new["pypi_downloads_last_day"] == "0"
    assert new["pypi_downloads_last_week"] == "25"
    assert new["pypi_downloads_last_month"] == "76"
    assert new["github_stars"] == "4"
    assert new["github_forks"] == "1"
    assert new["github_open_issues"] == "2"
    assert new["github_watchers"] == "0"
    assert new["github_views_14d"] == ""
    output = capsys.readouterr().out
    assert "PyPI downloads last week: 25" in output
    assert "visitors" not in output
    assert "lifetime" not in output.lower()


@pytest.mark.parametrize("env", ["GITHUB_TOKEN", "GH_TOKEN"])
def test_traffic_uses_period_aggregates_and_auth_only_on_github(api, monkeypatch, capsys, env):
    responses, calls = api
    monkeypatch.setenv(env, "test-token")
    responses[VIEWS] = {"count": 42, "uniques": 12, "views": [{"uniques": 10}, {"uniques": 9}]}
    responses[CLONES] = {"count": 6, "uniques": 3, "clones": [{"count": 5}]}
    assert stats.main([]) == 0
    assert calls.pop(PYPI) is None
    assert calls == dict.fromkeys([REPO, VIEWS, CLONES], "Bearer test-token")
    (row,) = read_rows()
    assert row["github_views_14d"] == "42"
    assert row["github_unique_visitors_14d"] == "12"
    assert row["github_clones_14d"] == "6"
    assert row["github_unique_cloners_14d"] == "3"
    assert "test-token" not in capsys.readouterr().out + stats.STATS_FILE.read_text()


def test_partial_failures_keep_available_counts(api, monkeypatch, capsys):
    responses, _ = api
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    responses[PYPI] = {"data": {"last_day": -1, "last_week": None, "last_month": "76"}}
    responses[REPO] = {"stargazers_count": 0, "forks_count": False}
    responses[VIEWS] = HTTPError(VIEWS, 403, "test-token", {}, None)
    responses[CLONES] = {"count": 8}
    assert stats.main([]) == 0
    (row,) = read_rows()
    assert {key: value for key, value in row.items() if value and key != "date"} == {
        "github_stars": "0",
        "github_clones_14d": "8",
    }
    assert "test-token" not in capsys.readouterr().out


@pytest.mark.parametrize("failure", [TimeoutError(), b"invalid json", {"data": []}])
def test_no_metrics_leaves_history_untouched(api, failure):
    responses, _ = api
    responses[PYPI] = failure
    responses[REPO] = OSError()
    stats.STATS_FILE.parent.mkdir()
    stats.STATS_FILE.write_bytes(LEGACY.encode())
    assert stats.main([]) == 1
    assert stats.STATS_FILE.read_bytes() == LEGACY.encode()


@pytest.mark.parametrize("history", ["date,unknown\nold,7\n", LEGACY + "truncated,1\n"])
def test_refuses_to_overwrite_unexpected_csv(api, history):
    stats.STATS_FILE.parent.mkdir()
    stats.STATS_FILE.write_bytes(history.encode())
    with pytest.raises(ValueError, match="Unexpected"):
        stats.main([])
    assert stats.STATS_FILE.read_bytes() == history.encode()


def test_dry_run_displays_metrics_without_writing(api, capsys):
    assert stats.main(["--dry-run"]) == 0
    assert "PyPI downloads last day: 0" in capsys.readouterr().out
    assert not stats.STATS_FILE.exists()
