"""Synthetic clocks, isolated homes and in-memory transports only."""

import asyncio
import json
import multiprocessing
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

import httpx
import pytest
from httpx import AsyncClient

from app import telemetry

SUNDAY = datetime(2027, 1, 3, 23, 59, 59, tzinfo=UTC)  # 2026-W53


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    return tmp_path / ".fpl-intelligence"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    mock = Mock()
    mock.now.return_value = SUNDAY - timedelta(days=1)
    monkeypatch.setattr(telemetry, "datetime", mock)
    return mock.now


@pytest.fixture(autouse=True)
def requests(monkeypatch):
    sent = []

    def respond(request):
        sent.append(request)
        return httpx.Response(204)

    monkeypatch.setattr(httpx, "AsyncClient", Mock(side_effect=mock_client(respond)))
    return sent


def bodies(requests):
    return [json.loads(request.content) for request in requests]


async def test_default_off_independent_of_local_usage(home, monkeypatch, requests):
    monkeypatch.setenv("FPL_USAGE_STATS", "1")
    monkeypatch.setenv("FPL_TELEMETRY", "1")
    assert telemetry.enabled() is False
    telemetry.set_enabled(False)
    assert await telemetry.report_success() is None
    assert not home.exists()
    assert not requests
    httpx.AsyncClient.assert_not_called()
    with pytest.raises(TypeError):
        telemetry.set_enabled("yes")


async def test_wire_privacy_and_duplicate_suppression(home, requests, clock, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@proxy.invalid")
    monkeypatch.setenv("FPL_TEAM_ID", "123456789")
    monkeypatch.setenv("FPL_USAGE_STATS", "0")
    telemetry.set_enabled(True)
    assert telemetry.enabled() is True
    await telemetry.report_success()
    telemetry.set_enabled(True)
    await telemetry.report_success()
    clock.assert_called_with(UTC)
    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == telemetry.ENDPOINT
    assert set(request.headers) == {"host", "content-length", "content-type"}
    assert request.headers["content-type"] == "application/json"
    options = httpx.AsyncClient.call_args.kwargs
    assert not options["trust_env"] and not options["follow_redirects"]
    assert 0 < options["timeout"] <= 2
    (payload,) = bodies(requests)
    assert payload == {"week": "2026-W53", "returning": False, "retry_token": payload["retry_token"]}
    assert re.fullmatch("[0-9a-f]{32}", payload["retry_token"])
    assert not (home / "usage.sqlite3").exists()
    assert payload["retry_token"].encode() not in telemetry._path().read_bytes()


async def test_iso_rollover_gap_and_token_rotation(clock, requests):
    telemetry.set_enabled(True)
    for instant in (SUNDAY, SUNDAY + timedelta(seconds=1), SUNDAY + timedelta(weeks=3)):
        clock.return_value = instant
        await telemetry.report_success()
    payloads = bodies(requests)
    assert [(p["week"], p["returning"]) for p in payloads] == [
        ("2026-W53", False),
        ("2027-W01", True),
        ("2027-W03", False),
    ]
    assert len({p["retry_token"] for p in payloads}) == 3


@pytest.mark.parametrize("status", [200, 301, 307, 400, 429, 500])
async def test_only_204_counts_and_no_redirects(clock, requests, status):
    def fail(request):
        requests.append(request)
        return httpx.Response(status, headers={"location": "https://other.invalid/"})

    httpx.AsyncClient.side_effect = mock_client(fail)
    telemetry.set_enabled(True)
    clock.return_value = SUNDAY
    await telemetry.report_success()
    clock.return_value += timedelta(seconds=1)
    await telemetry.report_success()
    previous, current = bodies(requests)
    assert previous["retry_token"] != current["retry_token"]
    assert current["returning"] is False
    assert all(str(request.url) == telemetry.ENDPOINT for request in requests)


def mock_client(handler):
    # Keep the real HTTPX request builder, replacing only the network.
    return lambda **kwargs: AsyncClient(transport=httpx.MockTransport(handler), **kwargs)


async def test_timeout_backoff_retry_cap_and_silence(clock, requests, caplog, capsys):
    def timeout(request):
        requests.append(request)
        raise httpx.ReadTimeout("private error " + request.content.decode())

    httpx.AsyncClient.side_effect = mock_client(timeout)
    telemetry.set_enabled(True)
    await telemetry.report_success()
    for count, delay in enumerate(telemetry._BACKOFF, start=1):
        clock.return_value += timedelta(seconds=delay - 1)
        await telemetry.report_success()
        assert len(requests) == count
        clock.return_value += timedelta(seconds=1)
        await telemetry.report_success()
    clock.return_value += timedelta(hours=1)
    await telemetry.report_success()
    assert len(requests) == 4
    assert len({r.content for r in requests}) == 1
    assert not caplog.records
    assert capsys.readouterr() == ("", "")


async def test_retry_success_preserves_token_and_returning(clock, requests):
    telemetry.set_enabled(True)
    await telemetry.report_success()
    clock.return_value += timedelta(weeks=1)
    httpx.AsyncClient.side_effect = mock_client(lambda req: requests.append(req) or httpx.Response(503))
    await telemetry.report_success()
    clock.return_value += timedelta(minutes=2)
    httpx.AsyncClient.side_effect = mock_client(lambda req: requests.append(req) or httpx.Response(204))
    await telemetry.report_success()
    clock.return_value += timedelta(hours=2)
    await telemetry.report_success()
    first, retry, success = bodies(requests)
    assert first["retry_token"] != retry["retry_token"]
    assert retry == success and success["returning"] is True


async def test_dnt_overrides_consent_and_off_erases_state(home, requests, monkeypatch, clock):
    telemetry.set_enabled(True)
    local = home / "usage.sqlite3"
    local.write_bytes(b"unrelated")
    await telemetry.report_success()
    clock.return_value += timedelta(weeks=1)
    before = telemetry._path().read_bytes()
    monkeypatch.setenv("DO_NOT_TRACK", "1")
    assert not telemetry.enabled()
    await telemetry.report_success()
    assert len(requests) == 1 and telemetry._path().read_bytes() == before
    telemetry.set_enabled(False)
    monkeypatch.delenv("DO_NOT_TRACK")
    assert not telemetry.enabled()
    await telemetry.report_success()
    assert len(requests) == 1
    with closing(sqlite3.connect(telemetry._path())) as db:
        assert db.execute("SELECT * FROM weekly").fetchall() == []
    assert local.read_bytes() == b"unrelated"
    telemetry.set_enabled(True)
    await telemetry.report_success()
    assert bodies(requests)[-1]["returning"] is False


async def test_off_during_request_cannot_restore_state(requests):
    def disable(request):
        requests.append(request)
        telemetry.set_enabled(False)
        return httpx.Response(204)

    httpx.AsyncClient.side_effect = mock_client(disable)
    telemetry.set_enabled(True)
    await telemetry.report_success()
    assert not telemetry.enabled()
    token = bodies(requests)[0]["retry_token"]
    assert token.encode() not in telemetry._path().read_bytes()


async def test_concurrent_calls(requests):
    telemetry.set_enabled(True)
    await asyncio.gather(*(telemetry.report_success() for _ in range(20)))
    assert len(requests) == 1


def _competing_claim(path):
    # Spawned processes only exercise the SQLite reservation, never HTTP.
    with patch.object(telemetry, "datetime") as clock:
        clock.now.return_value = SUNDAY
        return telemetry._claim(path)


def test_cross_process_reservation():
    telemetry.set_enabled(True)
    with multiprocessing.get_context("spawn").Pool(3) as pool:
        claims = pool.map(_competing_claim, [telemetry._path()] * 9)
    assert sum(claim is not None for claim in claims) == 1


async def test_storage_failures_are_silent(requests, caplog, capsys):
    telemetry.set_enabled(True)
    with closing(sqlite3.connect(telemetry._path())) as db:
        db.execute("BEGIN EXCLUSIVE")
        await telemetry.report_success()
    telemetry._path().write_bytes(b"corrupt")
    assert not telemetry.enabled()
    assert await telemetry.report_success() is None
    assert not requests and not caplog.records
    assert capsys.readouterr() == ("", "")


async def test_consent_reset_invalidates_reserved_send(requests, monkeypatch):
    original = telemetry._claim

    def reset_after_claim(path):
        payload = original(path)
        telemetry.set_enabled(False)
        telemetry.set_enabled(True)
        return payload

    telemetry.set_enabled(True)
    monkeypatch.setattr(telemetry, "_claim", reset_after_claim)
    await telemetry.report_success()
    assert telemetry.enabled() and not requests
    httpx.AsyncClient.assert_not_called()


async def test_late_ack_cannot_suppress_new_week(requests, clock):
    telemetry.set_enabled(True)
    path = telemetry._path()
    old = telemetry._claim(path)
    clock.return_value += timedelta(weeks=1)
    current = telemetry._claim(path)
    telemetry._acknowledge(path, old)
    clock.return_value += timedelta(minutes=2)
    await telemetry.report_success()
    assert bodies(requests) == [current]
    assert current["returning"] is False
