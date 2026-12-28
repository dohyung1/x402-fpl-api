"""Unconfirmed fixture predictions. Only FPL API fixtures can confirm a schedule."""

import asyncio
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser

import httpx

INTEL_CACHE_TTL = 3600
MAX_ARTICLE_AGE = timedelta(days=7)

# Only use reviewed article URLs for their specific season (starting year).
SOURCES = [
    {
        "name": "premierleague.com",
        "url": "https://www.premierleague.com/en/news/4611210/what-we-know-so-far-about-blank-and-double-gameweeks-this-season",
        "season": 2025,
    },
    {
        "name": "allaboutfpl.com",
        "url": "https://allaboutfpl.com/2026/01/upcoming-fpl-double-blank-gameweeks-25-26-fpl-season/",
        "season": 2025,
    },
]

# PL team names → FPL API short_names (for matching scraped text to team IDs)
TEAM_ALIASES: dict[str, list[str]] = {
    "ARS": ["arsenal", "ars"],
    "AVL": ["aston villa", "villa", "avl"],
    "BOU": ["bournemouth", "bou"],
    "BRE": ["brentford", "bre"],
    "BHA": ["brighton", "bha", "brighton and hove"],
    "CHE": ["chelsea", "che"],
    "CRY": ["crystal palace", "palace", "cry"],
    "EVE": ["everton", "eve"],
    "FUL": ["fulham", "ful"],
    "IPS": ["ipswich", "ips"],
    "LEI": ["leicester", "lei"],
    "LIV": ["liverpool", "liv"],
    "MCI": ["manchester city", "man city", "mci"],
    "MUN": ["manchester united", "man united", "man utd", "mun"],
    "NEW": ["newcastle", "new", "newcastle united"],
    "NFO": ["nottingham forest", "nfo", "forest", "nott'm forest"],
    "SOU": ["southampton", "sou"],
    "SUN": ["sunderland", "sun"],
    "TOT": ["tottenham", "spurs", "tot"],
    "WHU": ["west ham", "whu", "west ham united"],
    "WOL": ["wolves", "wol", "wolverhampton"],
    "LEE": ["leeds", "lee", "leeds united"],
}

_ALIAS_TO_SHORT = {alias: short for short, aliases in TEAM_ALIASES.items() for alias in aliases}
_TEAM = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(_ALIAS_TO_SHORT, key=len, reverse=True))) + r")\b", re.I)
_MARKER = re.compile(r"\b(double\s*(?:game\s*week|gw)|dgw|blank\s*(?:game\s*week|gw)|bgw)\s*([1-9]\d?)\b", re.I)
_SEASON = re.compile(r"(?<![\d/-])(?:20)?(\d{2})\s*[/–-]\s*(?:20)?(\d{2})(?![\d/-])")
_APPROVED = {(s["name"], s["url"], s["season"]) for s in SOURCES}


def _match_team_name(text: str) -> str | None:
    return _ALIAS_TO_SHORT.get(text.strip().lower())


def _extract_dgw_bgw_from_text(text: str) -> dict:
    """Keep teams local to a single unambiguous gameweek mention."""
    result = {"dgws": {}, "bgws": {}}
    for sentence in re.split(r"[.!?;\n]", text):
        markers = {("dgws" if kind.lower().startswith("d") else "bgws", gw) for kind, gw in _MARKER.findall(sentence)}
        if len(markers) != 1:
            continue
        kind, gw = markers.pop()
        if int(gw) > 38:
            continue
        teams = {_ALIAS_TO_SHORT[name.lower()] for name in _TEAM.findall(sentence) if len(name) > 3 or name.isupper()}
        info = result[kind].setdefault(gw, {"teams": [], "status": "predicted"})
        info["teams"] = sorted(teams.union(info["teams"]))
    return result


class _Article(HTMLParser):
    """Require identifiable article content and publisher-supplied dates."""

    def __init__(self):
        super().__init__()
        self.title = []
        self.body = []
        self.dates = {}
        self.in_title = self.in_article = False
        self.articles = 0

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            meta = dict(attrs)
            key = meta.get("property")
            if key in ("article:published_time", "article:modified_time"):
                if key in self.dates:
                    raise ValueError("ambiguous article date")
                self.dates[key] = _timestamp(meta.get("content"))
        elif tag == "title":
            self.in_title = True
        elif tag == "article":
            self.articles += 1
            self.in_article = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "article":
            self.in_article = False
        elif tag in ("p", "li", "br", "div", "h2", "h3"):
            self.body.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif self.in_article and self.lasttag not in ("script", "style"):
            self.body.append(" ".join(data.split()))


def _timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("missing timezone")
    return stamp.astimezone(UTC)


def _season(date: datetime) -> int:
    return date.year if date.month >= 7 else date.year - 1


def _context(bootstrap: dict, next_gw: int, now: datetime):
    if type(next_gw) is not int or not 1 <= next_gw <= 38:
        raise ValueError
    teams = bootstrap["teams"]
    active = {team["short_name"] for team in teams}
    if not active or len(active) != len(teams) or not all(re.fullmatch("[A-Z]{3}", name) for name in active):
        raise ValueError
    weeks = set()
    seen = set()
    for event in bootstrap["events"]:
        gw = event["id"]
        deadline = _timestamp(event["deadline_time"])
        if type(gw) is not int or not 1 <= gw <= 38 or gw in seen or _season(deadline) != _season(now):
            raise ValueError
        seen.add(gw)
        if event.get("is_next") and gw != next_gw:
            raise ValueError
        if deadline > now and not event.get("finished") and not event.get("is_current"):
            weeks.add(gw)
    if not weeks or min(weeks) != next_gw:
        raise ValueError
    return active, weeks


@dataclass(frozen=True)
class _Evidence:
    url: str
    html: str
    fetched: float


# Cache only source evidence. Never reuse parsed predictions or caller-owned lists.
_intel_cache: dict[str, _Evidence] = {}


async def _fetch_article(url: str) -> _Evidence:
    cached = _intel_cache.get(url)
    if isinstance(cached, _Evidence) and cached.url == url and 0 <= time.monotonic() - cached.fetched < INTEL_CACHE_TTL:
        return cached
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        response = await client.get(url)
        if response.status_code != 200 or str(response.url) != url:
            raise ValueError("unverified response")
        return _Evidence(url, response.text, time.monotonic())


def _verified_predictions(evidence: _Evidence, now: datetime) -> dict:
    article = _Article()
    article.feed(evidence.html)
    article.close()
    published = article.dates["article:published_time"]
    modified = article.dates.get("article:modified_time", published)
    if not now - MAX_ARTICLE_AGE <= published <= modified <= now or _season(published) != _season(now):
        raise ValueError("stale or inconsistent article dates")
    expected = {(_season(now) % 100, (_season(now) + 1) % 100)}
    title = " ".join(article.title)
    body = " ".join(article.body)

    def seasons(text):
        return {(int(a), int(b)) for a, b in _SEASON.findall(text)}

    if article.articles != 1 or article.in_article or seasons(title) != expected or seasons(body) - expected:
        raise ValueError("unverified article season")
    return _extract_dgw_bgw_from_text(body)


async def fetch_community_dgw_intel(bootstrap: dict, next_gw: int) -> dict:
    """Validate fresh and cached articles against raw bootstrap data."""
    output = {
        "dgws": {},
        "bgws": {},
        "sources_checked": [],
        "errors": [],
        "uncertainty": "No verified community predictions available.",
    }
    now = datetime.now(UTC)
    try:
        active, weeks = _context(bootstrap, next_gw, now)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        output["errors"].append("Missing or inconsistent bootstrap season, teams or gameweeks")
        return output

    sources = []
    for src in SOURCES:
        if (src.get("name"), src.get("url"), src.get("season")) not in _APPROVED or src["season"] != _season(now):
            output["errors"].append("Unverified or out-of-season source")
            continue
        sources.append(src)
        output["sources_checked"].append(src["name"])

    results = await asyncio.gather(*(_fetch_article(src["url"]) for src in sources), return_exceptions=True)
    for src, evidence in zip(sources, results):
        if not isinstance(evidence, _Evidence) or evidence.url != src["url"]:
            output["errors"].append(f"{src['name']}: source unavailable or unverified")
            continue
        try:
            parsed = _verified_predictions(evidence, now)
        except (KeyError, TypeError, ValueError, OverflowError, AssertionError):
            output["errors"].append(f"{src['name']}: article date, content or season unverified")
            continue
        _intel_cache[src["url"]] = evidence
        for kind, predictions in parsed.items():
            for gw, prediction in predictions.items():
                teams = active.intersection(prediction["teams"])
                if not teams or int(gw) not in weeks:
                    continue
                info = output[kind].setdefault(gw, {"teams": [], "status": "predicted", "sources": []})
                info["teams"] = sorted(teams.union(info["teams"]))
                info["sources"].append(src["name"])
    for gw in output["dgws"].keys() & output["bgws"].keys():
        conflict = set(output["dgws"][gw]["teams"]).intersection(output["bgws"][gw]["teams"])
        if conflict:
            output["errors"].append(f"Conflicting community predictions omitted for GW{gw}")
            for kind in ("dgws", "bgws"):
                info = output[kind][gw]
                info["teams"] = sorted(set(info["teams"]) - conflict)
                if not info["teams"]:
                    del output[kind][gw]
    if output["dgws"] or output["bgws"]:
        output["uncertainty"] = "Community predictions are unconfirmed. Check FPL API fixtures."
    return output


def merge_intel_with_api_predictions(
    api_predictions: dict[int, list[int]],
    community_intel: dict,
    teams_by_id: dict[int, dict],
) -> dict[int, list[int]]:
    """Combine predictions only. Keep confirmed API fixtures separate."""
    short_to_id = {team.get("short_name"): tid for tid, team in teams_by_id.items()}
    merged = {gw: list(ids) for gw, ids in api_predictions.items()}
    predictions = community_intel.get("dgws") if isinstance(community_intel, dict) else None
    if not isinstance(predictions, dict):
        return merged
    for key, info in predictions.items():
        if not re.fullmatch(r"[1-9]\d?", str(key)) or int(key) > 38 or not isinstance(info, dict):
            continue
        teams = info.get("teams")
        if not isinstance(teams, list) or info.get("status", "predicted") != "predicted":
            continue
        ids = {short_to_id[name] for name in teams if isinstance(name, str) and name in short_to_id}
        if ids:
            gw = int(key)
            merged[gw] = sorted(ids.union(merged.get(gw, [])))
    return merged
