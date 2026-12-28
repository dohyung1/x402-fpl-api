"""
Tests for DGW/BGW community intelligence scraper.

Covers:
- _match_team_name() — team alias resolution
- _extract_dgw_bgw_from_text() — regex extraction from article text
- merge_intel_with_api_predictions() — merging community + API data
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

from app.algorithms import dgw_intel as intel
from app.algorithms.dgw_intel import (
    _extract_dgw_bgw_from_text,
    _match_team_name,
    merge_intel_with_api_predictions,
)


class TestMatchTeamName:
    def test_exact_match(self):
        assert _match_team_name("arsenal") == "ARS"
        assert _match_team_name("chelsea") == "CHE"

    def test_case_insensitive(self):
        assert _match_team_name("Arsenal") == "ARS"
        assert _match_team_name("CHELSEA") == "CHE"

    def test_alias_match(self):
        assert _match_team_name("man city") == "MCI"
        assert _match_team_name("man utd") == "MUN"
        assert _match_team_name("spurs") == "TOT"
        assert _match_team_name("wolves") == "WOL"
        assert _match_team_name("palace") == "CRY"

    def test_full_name(self):
        assert _match_team_name("manchester city") == "MCI"
        assert _match_team_name("manchester united") == "MUN"
        assert _match_team_name("crystal palace") == "CRY"
        assert _match_team_name("west ham") == "WHU"
        assert _match_team_name("nottingham forest") == "NFO"

    def test_no_match(self):
        assert _match_team_name("barcelona") is None
        assert _match_team_name("xyz") is None

    def test_whitespace_handling(self):
        assert _match_team_name("  arsenal  ") == "ARS"


class TestExtractDgwBgwFromText:
    def test_dgw_with_number(self):
        text = "The biggest Double Gameweek 33 of the season features Arsenal and Chelsea."
        result = _extract_dgw_bgw_from_text(text)
        assert "33" in result["dgws"]
        assert "ARS" in result["dgws"]["33"]["teams"]
        assert "CHE" in result["dgws"]["33"]["teams"]

    def test_dgw_shorthand(self):
        text = "DGW33 is expected to include Liverpool and Man City."
        result = _extract_dgw_bgw_from_text(text)
        assert "33" in result["dgws"]
        assert "LIV" in result["dgws"]["33"]["teams"]
        assert "MCI" in result["dgws"]["33"]["teams"]

    def test_dgw_with_space(self):
        text = "DGW 36 could see Man City play twice."
        result = _extract_dgw_bgw_from_text(text)
        assert "36" in result["dgws"]
        assert "MCI" in result["dgws"]["36"]["teams"]

    def test_bgw_extraction(self):
        text = "Blank Gameweek 34 will see Arsenal and Liverpool miss out due to FA Cup."
        result = _extract_dgw_bgw_from_text(text)
        assert "34" in result["bgws"]
        assert "ARS" in result["bgws"]["34"]["teams"]
        assert "LIV" in result["bgws"]["34"]["teams"]

    def test_bgw_shorthand(self):
        text = "BGW31 affects Arsenal and Wolves who have no fixture."
        result = _extract_dgw_bgw_from_text(text)
        assert "31" in result["bgws"]
        assert "ARS" in result["bgws"]["31"]["teams"]
        assert "WOL" in result["bgws"]["31"]["teams"]

    def test_confirmation_language_is_only_predicted(self):
        text = "Double Gameweek 26 has been confirmed with Arsenal playing twice."
        result = _extract_dgw_bgw_from_text(text)
        assert result["dgws"]["26"]["status"] == "predicted"

    def test_predicted_status_default(self):
        text = "DGW33 is expected to be the biggest double."
        result = _extract_dgw_bgw_from_text(text)
        assert result["dgws"]["33"]["status"] == "predicted"

    def test_multiple_dgws_in_text(self):
        text = (
            "DGW33 will feature Chelsea and Arsenal playing twice. "
            "Later, DGW36 could include Man City with their rescheduled match."
        )
        result = _extract_dgw_bgw_from_text(text)
        assert "33" in result["dgws"]
        assert "36" in result["dgws"]
        assert "MCI" in result["dgws"]["36"]["teams"]

    def test_mixed_dgw_bgw(self):
        text = "BGW34 will see Arsenal and Chelsea blank. Their fixtures move to DGW33 instead."
        result = _extract_dgw_bgw_from_text(text)
        assert "34" in result["bgws"]
        assert "33" in result["dgws"]

    def test_no_matches(self):
        text = "This is a regular article about football with no gameweek predictions."
        result = _extract_dgw_bgw_from_text(text)
        assert result["dgws"] == {}
        assert result["bgws"] == {}

    def test_invalid_gameweek_ignored(self):
        text = "DGW0 and DGW39 and DGW99 should all be ignored."
        result = _extract_dgw_bgw_from_text(text)
        assert result["dgws"] == {}

    def test_real_article_snippet(self):
        """Simulate content from a real Premier League article."""
        text = (
            "Blank Gameweek 31 (BGW31), which takes place on the same weekend as the "
            "EFL Cup final. Arsenal and Manchester City are the finalists, so Arsenal vs "
            "Wolverhampton Wanderers and Manchester City vs Crystal Palace will be postponed. "
            "These fixtures are likely to be rescheduled into Double Gameweek 33."
        )
        result = _extract_dgw_bgw_from_text(text)
        assert "31" in result["bgws"]
        assert result["bgws"]["31"]["teams"] == []  # Separate sentence
        assert "33" in result["dgws"]


class TestMergeIntelWithApiPredictions:
    def _make_teams_by_id(self):
        return {
            1: {"short_name": "ARS"},
            2: {"short_name": "CHE"},
            3: {"short_name": "MCI"},
            4: {"short_name": "LIV"},
        }

    def test_empty_intel(self):
        api = {33: [1]}
        intel = {}
        result = merge_intel_with_api_predictions(api, intel, self._make_teams_by_id())
        assert result == {33: [1]}

    def test_adds_new_teams(self):
        api = {33: [1]}  # Arsenal
        intel = {"dgws": {"33": {"teams": ["CHE", "MCI"]}}}
        result = merge_intel_with_api_predictions(api, intel, self._make_teams_by_id())
        assert 1 in result[33]  # Arsenal still there
        assert 2 in result[33]  # Chelsea added
        assert 3 in result[33]  # Man City added

    def test_adds_new_gameweek(self):
        api = {33: [1]}
        intel = {"dgws": {"36": {"teams": ["MCI"]}}}
        result = merge_intel_with_api_predictions(api, intel, self._make_teams_by_id())
        assert 33 in result
        assert 36 in result
        assert 3 in result[36]

    def test_no_duplicates(self):
        api = {33: [1]}  # Arsenal already predicted
        intel = {"dgws": {"33": {"teams": ["ARS"]}}}  # Arsenal from community too
        result = merge_intel_with_api_predictions(api, intel, self._make_teams_by_id())
        assert result[33].count(1) == 1  # No duplicate

    def test_unknown_team_ignored(self):
        api = {}
        intel = {"dgws": {"33": {"teams": ["XYZ"]}}}
        result = merge_intel_with_api_predictions(api, intel, self._make_teams_by_id())
        assert 33 not in result  # XYZ didn't resolve to any team ID


class Clock(datetime):
    current = datetime(2026, 4, 1, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        return cls.current


def article(
    body="Official DGW33 Arsenal and Ipswich. BGW34 Chelsea confirmed.",
    season="2025/26",
    published="2026-03-31T12:00:00Z",
):
    return (
        f'<title>Fixtures {season}</title><meta property="article:published_time" content="{published}">'
        f"<article>{body}</article>"
    )


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setattr(intel, "datetime", Clock)
    monkeypatch.setattr(intel, "_intel_cache", {})
    monkeypatch.setattr(intel, "SOURCES", intel.SOURCES[:1])
    url = intel.SOURCES[0]["url"]
    get = AsyncMock(return_value=httpx.Response(200, request=httpx.Request("GET", url), text=article()))
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    bootstrap = {
        "teams": [{"short_name": "ARS"}, {"short_name": "CHE"}],
        "events": [
            {"id": gw, "deadline_time": f"2026-04-{day:02}T12:00:00Z"} for gw, day in [(32, 2), (33, 9), (34, 16)]
        ],
    }
    return bootstrap, get


async def test_cache_rechecks_teams_weeks_and_status(context):
    bootstrap, get = context
    first = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert first["dgws"] == {"33": {"teams": ["ARS"], "status": "predicted", "sources": ["premierleague.com"]}}
    assert first["bgws"]["34"]["teams"] == ["CHE"]
    assert first["bgws"]["34"]["status"] == "predicted"
    assert "unconfirmed" in first["uncertainty"]
    first["dgws"]["33"]["status"] = "confirmed"
    bootstrap["teams"].pop()
    second = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert second["bgws"] == {}
    assert second["dgws"]["33"]["status"] == "predicted"
    bootstrap["events"] = bootstrap["events"][2:]
    third = await intel.fetch_community_dgw_intel(bootstrap, 34)
    assert third["dgws"] == third["bgws"] == {}
    get.assert_awaited_once()


@pytest.mark.parametrize(
    "html",
    [
        article(season="2024/25"),
        article(season=""),
        article(body="DGW33 Arsenal in 24/25"),
        article(published=""),
        article(published="2026-03-01T12:00:00Z"),
        article(published="2026-04-02T12:00:00Z"),
        article(published="2026-03-31T12:00:00"),
        "<article>Confirmed DGW33 Arsenal</article>",
    ],
)
async def test_unverified_articles_fail_closed(context, html):
    bootstrap, get = context
    get.return_value = httpx.Response(200, request=get.return_value.request, text=html)
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert result["dgws"] == result["bgws"] == {}
    assert result["errors"] and result["uncertainty"]
    assert not intel._intel_cache


async def test_article_expires_inside_cache_ttl(context, monkeypatch):
    bootstrap, get = context
    get.return_value = httpx.Response(
        200, request=get.return_value.request, text=article(published="2026-03-25T00:01:00Z")
    )
    assert (await intel.fetch_community_dgw_intel(bootstrap, 32))["dgws"]
    monkeypatch.setattr(Clock, "current", Clock.current + timedelta(minutes=2))
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert result["dgws"] == result["bgws"] == {}
    get.assert_awaited_once()


async def test_source_reverified_before_cache(context, monkeypatch):
    bootstrap, get = context
    assert (await intel.fetch_community_dgw_intel(bootstrap, 32))["dgws"]
    monkeypatch.setitem(intel.SOURCES[0], "url", "https://example.org/")
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert result["dgws"] == result["bgws"] == {}
    assert result["errors"]
    get.assert_awaited_once()


async def test_wrong_response_url(context):
    bootstrap, get = context
    get.return_value = httpx.Response(200, request=httpx.Request("GET", "https://example.org"), text=article())
    assert not (await intel.fetch_community_dgw_intel(bootstrap, 32))["dgws"]


async def test_no_old_season_sources(context, monkeypatch):
    bootstrap, get = context
    monkeypatch.setattr(Clock, "current", Clock.current.replace(year=2027))
    for event in bootstrap["events"]:
        event["deadline_time"] = event["deadline_time"].replace("2026", "2027")
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert result["errors"] and not result["dgws"]
    get.assert_not_awaited()


@pytest.mark.parametrize("next_gw", [None, 0, 33, 39, "32", True])
async def test_invalid_next_gw(context, next_gw):
    bootstrap, get = context
    assert (await intel.fetch_community_dgw_intel(bootstrap, next_gw))["errors"]
    get.assert_not_awaited()


async def test_week_and_alias_boundaries(context):
    bootstrap, get = context
    html = article("DGW31 Arsenal. DGW35 Chelsea. DGW330 Chelsea. BGW33 City and United. DGW34 Arsenal.")
    get.return_value = httpx.Response(200, request=get.return_value.request, text=html)
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert list(result["dgws"]) == ["34"]
    assert not result["bgws"]


async def test_expired_cache_never_used_on_fetch_failure(context, monkeypatch):
    bootstrap, get = context
    assert (await intel.fetch_community_dgw_intel(bootstrap, 32))["dgws"]
    monkeypatch.setattr(intel, "INTEL_CACHE_TTL", 0)
    get.side_effect = httpx.ReadTimeout("timeout")
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert result["errors"] and not result["dgws"] and not result["bgws"]
    assert get.await_count == 2


async def test_conflicting_predictions_omitted(context):
    bootstrap, get = context
    html = article("DGW33 Arsenal and Chelsea. BGW33 Arsenal.")
    get.return_value = httpx.Response(200, request=get.return_value.request, text=html)
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert result["dgws"]["33"]["teams"] == ["CHE"]
    assert result["errors"] and not result["bgws"]


async def test_inconsistent_bootstrap_invalidates_cache(context):
    bootstrap, get = context
    assert (await intel.fetch_community_dgw_intel(bootstrap, 32))["dgws"]
    bootstrap["events"][0]["deadline_time"] = "2025-04-01T00:00:00Z"
    result = await intel.fetch_community_dgw_intel(bootstrap, 32)
    assert result["errors"] and not result["dgws"] and not result["bgws"]
    get.assert_awaited_once()


def test_merge_rejects_false_confirmation_and_invalid_weeks():
    api = {33: [1]}
    community = {
        "dgws": {
            "33": {"status": "confirmed", "teams": ["CHE"]},
            "unknown": {"teams": ["CHE"]},
            "39": {"teams": ["CHE"]},
        }
    }
    assert merge_intel_with_api_predictions(api, community, {2: {"short_name": "CHE"}}) == {33: [1]}
