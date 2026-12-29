"""Record adoption proxies in data/stats.csv.

Run with .venv/bin/python scripts/stats_snapshot.py [--dry-run].
Set GITHUB_TOKEN or GH_TOKEN with repository traffic access for 14-day aggregates.
Download and traffic windows overlap across snapshots. They cannot be added to
estimate lifetime downloads or active users. The legacy column preserves the old
rolling /overall sum without mirrors, including -1 for failed requests.
"""

import argparse
import csv
import json
import os
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

REPO = "dohyung1/x402-fpl-api"
PACKAGE = "fpl-intelligence"
STATS_FILE = Path(__file__).parent.parent / "data" / "stats.csv"

REPO_FIELDS = {
    "stargazers_count": "github_stars",
    "forks_count": "github_forks",
    "open_issues_count": "github_open_issues",
    "subscribers_count": "github_watchers",
}
DOWNLOAD_FIELDS = {period: f"pypi_downloads_{period}" for period in ("last_day", "last_week", "last_month")}
TRAFFIC_FIELDS = {
    "views": {"count": "github_views_14d", "uniques": "github_unique_visitors_14d"},
    "clones": {"count": "github_clones_14d", "uniques": "github_unique_cloners_14d"},
}
OLD_HEADER = ["date", "pypi_downloads", *REPO_FIELDS.values()]
HEADER = [
    "date",
    "pypi_downloads_legacy_rolling_sum",
    *REPO_FIELDS.values(),
    *DOWNLOAD_FIELDS.values(),
    *TRAFFIC_FIELDS["views"].values(),
    *TRAFFIC_FIELDS["clones"].values(),
]


def fetch_json(url: str, headers: dict | None = None) -> dict:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def fetch_counts(url: str, fields: dict[str, str], headers: dict | None = None, *, nested=False) -> dict[str, int]:
    """Keep only reported nonnegative counts, including genuine zeros."""
    try:
        data = fetch_json(url, headers)
        if nested and isinstance(data, dict):
            data = data.get("data")
        if not isinstance(data, dict):
            raise ValueError("Invalid response")
    except Exception as exc:
        # Avoid logging credentials or response bodies from failed requests.
        print(f"  Unavailable {url} ({type(exc).__name__})")
        return {}

    counts = {}
    for key, column in fields.items():
        value = data.get(key)
        if type(value) is int and value >= 0:
            counts[column] = value
    return counts


def get_pypi_downloads() -> dict[str, int]:
    return fetch_counts(f"https://pypistats.org/api/packages/{PACKAGE}/recent", DOWNLOAD_FIELDS, nested=True)


def get_github_stats() -> dict[str, int]:
    url = f"https://api.github.com/repos/{REPO}"
    headers = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN", "").strip() or os.getenv("GH_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    counts = fetch_counts(url, REPO_FIELDS, headers)
    if token:
        # Use period totals directly. Daily unique counts can include repeat visitors.
        for endpoint, fields in TRAFFIC_FIELDS.items():
            counts.update(fetch_counts(f"{url}/traffic/{endpoint}", fields, headers))
    return counts


def save_snapshot(row: dict) -> None:
    """Upgrade the original six columns in place and replace the file atomically."""
    path = STATS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, newline="", encoding="utf-8", delete_on_close=False) as tmp:
        writer = csv.writer(tmp)
        writer.writerow(HEADER)
        if path.exists() and path.stat().st_size:
            with path.open(newline="", encoding="utf-8") as source:
                reader = csv.reader(source, strict=True)
                header = next(reader)
                if header not in (OLD_HEADER, HEADER):
                    raise ValueError(f"Unexpected header in {path}")
                for values in reader:
                    if len(values) != len(header):
                        raise ValueError(f"Unexpected column count in {path} at line {reader.line_num}")
                    writer.writerow(values + [""] * (len(HEADER) - len(header)))
        csv.DictWriter(tmp, fieldnames=HEADER).writerow(row)
        tmp.close()
        Path(tmp.name).replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Fetch and display metrics without writing the CSV")
    args = parser.parse_args(argv)

    print(f"Fetching stats for {PACKAGE} / {REPO}...")
    metrics = {**get_pypi_downloads(), **get_github_stats()}
    if not metrics:
        print("No metrics available. Snapshot skipped.")
        return 1

    row = {"date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"), **metrics}
    for column, value in row.items():
        print(f"  {column.replace('_', ' ').replace('pypi', 'PyPI').replace('github', 'GitHub')}: {value}")
    if not args.dry_run:
        save_snapshot(row)
        print(f"  Saved to: {STATS_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
