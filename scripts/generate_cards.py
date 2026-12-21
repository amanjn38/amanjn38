#!/usr/bin/env python3
"""Generate the profile's stats card and contribution heatmap as static SVGs.

Reads public contribution data from the GitHub GraphQL/REST APIs and writes
light and dark variants into assets/. No third-party services, no
dependencies beyond the Python standard library.

Usage:  GITHUB_TOKEN=... python3 scripts/generate_cards.py [username]
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path

API = "https://api.github.com"
ASSETS = Path(__file__).resolve().parent.parent / "assets"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"


@dataclass(frozen=True)
class Theme:
    name: str
    bg: str
    border: str
    title: str
    text: str
    muted: str
    accent: str
    levels: tuple  # heatmap colours, empty -> busiest


THEMES = (
    Theme("light", "#ffffff", "#d0d7de", "#0b1f33", "#1f2937", "#57606a", "#0f9d68",
          ("#ebedf0", "#b7ebd3", "#6fd2a6", "#21a96f", "#0b7a4b")),
    Theme("dark", "#0d1117", "#30363d", "#e6edf3", "#c9d1d9", "#8b949e", "#3ddc84",
          ("#161b22", "#0e4429", "#006d32", "#26a641", "#39d353")),
)


@dataclass(frozen=True)
class Stats:
    contributions: int
    current_streak: int
    longest_streak: int
    merged_prs: int
    projects: int
    days: tuple  # ((date_str, count), ...) oldest first


def _request(url, token, body=None):
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "profile-cards",
               "Accept": "application/vnd.github+json"}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as err:
        raise SystemExit(f"GitHub API error {err.code} for {url}: {err.read()[:300]!r}")


def fetch_stats(user, token):
    query = """query($login:String!){user(login:$login){contributionsCollection{
      contributionCalendar{totalContributions weeks{contributionDays{date contributionCount}}}}}}"""
    result = _request(f"{API}/graphql", token, {"query": query, "variables": {"login": user}})
    if result.get("errors") or not (result.get("data") or {}).get("user"):
        raise SystemExit(f"GraphQL error: {result.get('errors')}")
    calendar = result["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    days = tuple((d["date"], d["contributionCount"])
                 for w in calendar["weeks"] for d in w["contributionDays"])

    q = urllib.parse.quote(f"author:{user} type:pr is:merged -user:{user}")
    merged = _request(f"{API}/search/issues?q={q}&per_page=100", token)
    projects = {item["repository_url"] for item in merged.get("items", [])}

    current, longest = _streaks(days)
    return Stats(calendar["totalContributions"], current, longest,
                 merged.get("total_count", 0), len(projects), days)


def _streaks(days):
    longest = run = 0
    for _, count in days:
        run = run + 1 if count else 0
        longest = max(longest, run)
    current = 0
    for i, (day, count) in enumerate(reversed(days)):
        if count:
            current += 1
        elif i == 0 and day == date.today().isoformat():
            continue  # today not over yet; don't break the streak on it
        else:
            break
    return current, longest


def _quartiles(counts):
    """Three cut points splitting non-zero days into four equal groups."""
    if not counts:
        return (0, 0, 0)
    ordered = sorted(counts)
    return tuple(ordered[len(ordered) * q // 4] for q in (1, 2, 3))


def _card(width, height, theme, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" font-family="{FONT}">'
            f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" '
            f'fill="{theme.bg}" stroke="{theme.border}"/>{body}</svg>\n')


def stats_svg(stats, theme):
    items = (
        (f"{stats.contributions:,}", "contributions, past year"),
        (f"{stats.current_streak} days", "current streak"),
        (f"{stats.longest_streak} days", "longest streak"),
        (f"{stats.merged_prs}", "PRs merged elsewhere"),
        (f"{stats.projects}", "projects contributed to"),
    )
    col = 180
    cells = "".join(
        f'<text x="{24 + i * col}" y="70" font-size="28" font-weight="700" fill="{theme.accent}">{value}</text>'
        f'<text x="{24 + i * col}" y="94" font-size="12" fill="{theme.muted}">{label}</text>'
        for i, (value, label) in enumerate(items))
    title = (f'<text x="24" y="34" font-size="15" font-weight="600" fill="{theme.title}">'
             f'GitHub at a glance</text>')
    return _card(24 * 2 + col * len(items) - 24, 120, theme, title + cells)


def heatmap_svg(stats, theme):
    cell, gap, left, top = 11, 3, 24, 52
    thresholds = _quartiles([c for _, c in stats.days if c])
    rects, months, last_month, last_label_week = [], [], None, -3
    first_weekday = (date.fromisoformat(stats.days[0][0]).weekday() + 1) % 7  # Sunday = 0
    for i, (day, count) in enumerate(stats.days):
        week, weekday = divmod(i + first_weekday, 7)
        x, y = left + week * (cell + gap), top + weekday * (cell + gap)
        level = 0 if count == 0 else 1 + sum(count > t for t in thresholds)
        rects.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2" '
                     f'fill="{theme.levels[level]}"><title>{day}: {count}</title></rect>')
        month = day[:7]
        if weekday == 0 and month != last_month:
            label = date.fromisoformat(day).strftime("%b")
            if week - last_label_week >= 3:
                months.append(f'<text x="{x}" y="{top - 8}" font-size="10" fill="{theme.muted}">{label}</text>')
                last_label_week = week
            last_month = month
    weeks = (len(stats.days) + first_weekday + 6) // 7
    width = left * 2 + weeks * (cell + gap) - gap
    height = top + 7 * (cell + gap) + 34
    legend_y = height - 22
    legend = "".join(
        f'<rect x="{width - left - (5 - i) * (cell + gap)}" y="{legend_y}" width="{cell}" '
        f'height="{cell}" rx="2" fill="{c}"/>' for i, c in enumerate(theme.levels))
    title = (f'<text x="{left}" y="26" font-size="15" font-weight="600" fill="{theme.title}">'
             f'Contribution activity</text>'
             f'<text x="{left}" y="{legend_y + 9}" font-size="10" fill="{theme.muted}">'
             f'{stats.contributions:,} contributions in the last year</text>')
    return _card(width, height, theme, title + "".join(months) + "".join(rects) + legend)


def main():
    user = sys.argv[1] if len(sys.argv) > 1 else "amanjn38"
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("Set GITHUB_TOKEN (any token that can read public data).")
    stats = fetch_stats(user, token)
    ASSETS.mkdir(exist_ok=True)
    for theme in THEMES:
        (ASSETS / f"stats-{theme.name}.svg").write_text(stats_svg(stats, theme))
        (ASSETS / f"contributions-{theme.name}.svg").write_text(heatmap_svg(stats, theme))
    print(f"{user}: {stats.contributions} contributions, streak {stats.current_streak}/"
          f"{stats.longest_streak}, {stats.merged_prs} merged PRs in {stats.projects} projects")


if __name__ == "__main__":
    main()
