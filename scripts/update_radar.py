#!/usr/bin/env python3
"""
AI Agent Radar — Daily tracker of fast-rising AI open-source projects.
Zero third-party dependencies (Python 3 stdlib only).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ARCHIVE_DIR = ROOT / "archive"
LATEST_JSON = DATA_DIR / "latest.json"
README_MD = ROOT / "README.md"

CST = timezone(timedelta(hours=8))

TRACKS = [
    {
        "id": "agent-harness",
        "title": "AI Agents & Multi-Agent Harnesses",
        "subtitle": "Fast-rising autonomous agents, coding agents, and multi-agent orchestration frameworks",
        "query": '"ai agent" OR "coding agent" OR "multi-agent" OR "agent harness"',
        "window_days": 90,
        "limit": 10,
    },
    {
        "id": "skills-mcp",
        "title": "Agent Skills, MCP & Tooling",
        "subtitle": "Fast-rising agent skills, Model Context Protocol servers, and developer tooling",
        "query": '"agent-skills" OR "claude skill" OR "mcp server" OR "agent skill"',
        "window_days": 120,
        "limit": 10,
    },
    {
        "id": "workflow-infra",
        "title": "Durable Workflows & AI Systems Infra",
        "subtitle": "Fast-rising AI engines, durable agent workflows, and autonomous runtime infra",
        "query": '"ai workflow" OR "agent runtime" OR "llm engine" OR "ai engine"',
        "window_days": 120,
        "limit": 8,
    },
]


def github_get(url: str) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ai-agent-radar-bot",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_previous_stars() -> dict[str, int]:
    if not LATEST_JSON.exists():
        return {}
    try:
        prev = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
        stars_map: dict[str, int] = {}
        for track in prev.get("tracks", []):
            for item in track.get("items", []):
                stars_map[item["full_name"]] = int(item.get("stars", 0))
        return stars_map
    except Exception:
        return {}


def fetch_track(track: dict, now_utc: datetime, prev_stars: dict[str, int]) -> dict:
    since = (now_utc - timedelta(days=track["window_days"])).strftime("%Y-%m-%d")
    full_query = f'{track["query"]} created:>{since} stars:>50'
    params = urllib.parse.urlencode(
        {
            "q": full_query,
            "sort": "stars",
            "order": "desc",
            "per_page": 25,
        }
    )
    url = f"https://api.github.com/search/repositories?{params}"

    items = []
    error_msg = None
    try:
        payload = github_get(url)
        for repo in payload.get("items", []):
            if repo.get("fork") or repo.get("archived"):
                continue
            created_at = datetime.strptime(repo["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
            age_days = max((now_utc - created_at).total_seconds() / 86400.0, 1.0)
            stars = int(repo.get("stargazers_count", 0))
            velocity = round(stars / age_days, 1)
            full_name = repo["full_name"]
            prev = prev_stars.get(full_name)
            delta = (stars - prev) if prev is not None else None

            desc = (repo.get("description") or "").replace("\n", " ").replace("|", "\\|").strip()
            if len(desc) > 120:
                desc = desc[:117].rstrip() + "..."

            items.append(
                {
                    "full_name": full_name,
                    "html_url": repo["html_url"],
                    "description": desc,
                    "language": repo.get("language") or "-",
                    "stars": stars,
                    "forks": int(repo.get("forks_count", 0)),
                    "created_at": repo["created_at"][:10],
                    "age_days": int(round(age_days)),
                    "stars_per_day": velocity,
                    "delta_stars": delta,
                }
            )
        # Rank by star velocity (fast-rising!) with total stars as tie-breaker
        items.sort(key=lambda x: (x["stars_per_day"], x["stars"]), reverse=True)
        items = items[: track["limit"]]
    except urllib.error.HTTPError as exc:
        error_msg = f"HTTP {exc.code}: {exc.reason}"
    except Exception as exc:
        error_msg = str(exc)

    return {
        "id": track["id"],
        "title": track["title"],
        "subtitle": track["subtitle"],
        "window_days": track["window_days"],
        "error": error_msg,
        "items": items,
    }


def fmt_delta(delta: int | None) -> str:
    if delta is None:
        return "NEW"
    if delta > 0:
        return f"+{delta:,}"
    if delta < 0:
        return f"{delta:,}"
    return "0"


def render_track_table(track: dict) -> str:
    lines = [
        f"## {track['title']}",
        "",
        f"_{track['subtitle']} (created within last {track['window_days']} days, ranked by stars/day)_",
        "",
    ]
    if track.get("error"):
        lines.append(f"> Warning: GitHub API fetch encountered an error (`{track['error']}`).")
        lines.append("")
    if not track["items"]:
        lines.append("_No repositories fetched in this run._")
        lines.append("")
        return "\n".join(lines)

    lines.extend(
        [
            "| # | Repository | Stars | Velocity | Δ | Lang | Created | Description |",
            "|---:|---|---:|---:|---:|---|---|---|",
        ]
    )
    for idx, item in enumerate(track["items"], start=1):
        lines.append(
            f"| {idx} | [{item['full_name']}]({item['html_url']}) "
            f"| {item['stars']:,} "
            f"| {item['stars_per_day']}/d "
            f"| {fmt_delta(item['delta_stars'])} "
            f"| {item['language']} "
            f"| {item['created_at']} "
            f"| {item['description']} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_archive_list() -> str:
    files = sorted(ARCHIVE_DIR.glob("*/*.md"), reverse=True)[:14]
    if not files:
        return "_No archives yet._"
    return "\n".join(
        f"- [{f.stem}](archive/{f.parent.name}/{f.name})" for f in files
    )


def main() -> None:
    now_utc = datetime.now(timezone.utc)
    now_cst = now_utc.astimezone(CST)
    date_str = now_cst.strftime("%Y-%m-%d")
    month_str = now_cst.strftime("%Y-%m")
    ts_str = now_cst.strftime("%Y-%m-%d %H:%M:%S CST")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    month_dir = ARCHIVE_DIR / month_str
    month_dir.mkdir(parents=True, exist_ok=True)

    prev_stars = load_previous_stars()
    tracks_data = [fetch_track(t, now_utc, prev_stars) for t in TRACKS]

    snapshot = {
        "updated_at_cst": ts_str,
        "updated_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date": date_str,
        "tracks": tracks_data,
    }
    LATEST_JSON.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    body_sections = "\n".join(render_track_table(t) for t in tracks_data)

    archive_md = (
        f"# AI Agent Radar — {date_str}\n\n"
        f"- **Updated**: `{ts_str}`\n"
        f"- **Tracked Categories**: {len(tracks_data)}\n\n"
        f"{body_sections}"
    )
    (month_dir / f"{date_str}.md").write_text(archive_md, encoding="utf-8")

    readme_md = (
        "# AI Agent Radar\n\n"
        "Daily automated radar tracking fast-rising open-source projects in **AI Agents**, "
        "**Agent Skills / MCP**, and **Durable AI Workflows & Systems**.\n\n"
        f"- **Last Updated**: `{ts_str}`\n"
        f"- **Latest Snapshot**: [`data/latest.json`](data/latest.json)\n"
        f"- **Today's Archive**: [`archive/{month_str}/{date_str}.md`](archive/{month_str}/{date_str}.md)\n\n"
        "---\n\n"
        f"{body_sections}"
        "---\n\n"
        "## Recent Daily Archives\n\n"
        f"{render_archive_list()}\n"
    )
    README_MD.write_text(readme_md, encoding="utf-8")
    print(f"Updated AI Agent Radar for {date_str} ({ts_str})")


if __name__ == "__main__":
    main()
