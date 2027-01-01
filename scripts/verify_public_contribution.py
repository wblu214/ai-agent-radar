#!/usr/bin/env python3
"""
Verify that a GitHub user's public, unauthenticated contribution graph shows
a green square (data-level > 0) for today.
Zero third-party dependencies (Python 3 stdlib only).
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser


DEFAULT_USERNAME = "wblu214"
DEFAULT_TZ_OFFSET_HOURS = 8  # CST (Asia/Shanghai), matching update_radar.py


class ContributionGraphParser(HTMLParser):
    """Parse contribution day cells and optional tooltips from GitHub HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.cells: dict[str, dict[str, int | str | None]] = {}
        self.tooltips: dict[str, str] = {}
        self._active_tooltip_for: str | None = None
        self._tooltip_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "td":
            date_str = attr_map.get("data-date")
            level_str = attr_map.get("data-level")
            if date_str and level_str is not None:
                try:
                    level = int(level_str)
                except ValueError:
                    return
                self.cells[date_str] = {
                    "level": level,
                    "id": attr_map.get("id"),
                }
        elif tag == "tool-tip":
            target_id = attr_map.get("for")
            if target_id:
                self._active_tooltip_for = target_id
                self._tooltip_chunks = []

    def handle_data(self, data: str) -> None:
        if self._active_tooltip_for is not None:
            self._tooltip_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "tool-tip" and self._active_tooltip_for is not None:
            text = " ".join("".join(self._tooltip_chunks).split())
            if text:
                self.tooltips[self._active_tooltip_for] = text
            self._active_tooltip_for = None
            self._tooltip_chunks = []


def fetch_public_contributions_html(username: str, timeout: int = 20) -> str:
    """
    Fetch https://github.com/users/<username>/contributions with NO auth token
    and NO cookies (simulating an incognito/public visitor).
    """
    url = f"https://github.com/users/{username}/contributions"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ai-agent-radar-public-verifier",
            "Accept": "text/html,application/xhtml+xml",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
        method="GET",
    )
    # Build an opener with no HTTPCookieProcessor so cookies are never stored or sent.
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler())
    with opener.open(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise RuntimeError(f"Unexpected HTTP status {status} from {url}")
        return resp.read().decode("utf-8", errors="replace")


def resolve_target_date(
    cells: dict[str, dict[str, int | str | None]],
    explicit_date: str | None,
    tz_offset_hours: int,
) -> tuple[str, str | None]:
    """
    Resolve which date cell to verify in the public contribution graph.

    Returns (date_to_check, note).
    If --date is not explicitly given, prefers the workflow timezone date
    (CST / UTC+8). During hours when CST is ahead of UTC (00:00-07:59 CST),
    GitHub's unauthenticated public graph (which renders in UTC) may not yet
    contain the CST date cell; in that case, fall back to the UTC date cell.
    """
    if explicit_date:
        return explicit_date, None

    now_utc = datetime.now(timezone.utc)
    workflow_tz = timezone(timedelta(hours=tz_offset_hours))
    date_local = now_utc.astimezone(workflow_tz).strftime("%Y-%m-%d")
    date_utc = now_utc.strftime("%Y-%m-%d")

    if date_local in cells:
        return date_local, None

    max_date = max(cells.keys())
    if date_local > max_date and date_utc in cells:
        note = (
            f"workflow date {date_local} (UTC{tz_offset_hours:+d}) is ahead of "
            f"GitHub's unauthenticated UTC calendar (latest cell: {max_date}); "
            f"verifying UTC date {date_utc}"
        )
        return date_utc, note

    return date_local, None


def verify_contribution(
    username: str,
    explicit_date: str | None,
    tz_offset_hours: int,
    initial_delay: int,
    retries: int,
    retry_delay: int,
    timeout: int,
) -> int:
    url = f"https://github.com/users/{username}/contributions"
    if initial_delay > 0:
        print(
            f"Waiting {initial_delay}s for GitHub contribution graph propagation..."
        )
        time.sleep(initial_delay)

    total_attempts = max(1, retries)
    last_error = "unknown failure"

    for attempt in range(1, total_attempts + 1):
        try:
            html = fetch_public_contributions_html(username, timeout=timeout)
            parser = ContributionGraphParser()
            parser.feed(html)

            if not parser.cells:
                raise RuntimeError(
                    f"No contribution cells found in response from {url}"
                )

            target_date, note = resolve_target_date(
                parser.cells, explicit_date, tz_offset_hours
            )
            if note and attempt == 1:
                print(f"Note: {note}")

            cell = parser.cells.get(target_date)
            if cell is None:
                max_date = max(parser.cells.keys())
                min_date = min(parser.cells.keys())
                last_error = (
                    f"Date {target_date} not found in public graph "
                    f"(range: {min_date}..{max_date})"
                )
            else:
                level = int(cell["level"])
                cell_id = cell.get("id")
                tooltip = (
                    parser.tooltips.get(str(cell_id)) if cell_id else None
                )
                tooltip_suffix = f" ({tooltip})" if tooltip else ""

                if level > 0:
                    print(
                        f"PASS [attempt {attempt}/{total_attempts}]: "
                        f"Public graph for @{username} is green on {target_date} "
                        f"(data-level={level}){tooltip_suffix}"
                    )
                    return 0

                last_error = (
                    f"Public cell for @{username} on {target_date} has "
                    f"data-level={level}{tooltip_suffix}"
                )
        except (urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            last_error = f"Fetch/parse error: {exc}"

        print(f"Attempt {attempt}/{total_attempts} not green yet: {last_error}")
        if attempt < total_attempts:
            print(f"Retrying in {retry_delay}s...")
            time.sleep(retry_delay)

    print(
        f"FAIL: Public contribution verification failed for @{username} "
        f"after {total_attempts} attempt(s): {last_error}",
        file=sys.stderr,
    )
    return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Verify a GitHub user's public/unauthenticated contribution cell "
            "(data-level > 0) for today."
        )
    )
    parser.add_argument(
        "--username",
        default=DEFAULT_USERNAME,
        help=f"GitHub username to check (default: {DEFAULT_USERNAME})",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Explicit YYYY-MM-DD date to verify (overrides timezone calculation)",
    )
    parser.add_argument(
        "--tz-offset-hours",
        type=int,
        default=DEFAULT_TZ_OFFSET_HOURS,
        help=(
            "Workflow timezone offset from UTC in hours "
            f"(default: {DEFAULT_TZ_OFFSET_HOURS} for CST/Asia/Shanghai)"
        ),
    )
    parser.add_argument(
        "--initial-delay",
        type=int,
        default=0,
        help="Seconds to wait before the first check (default: 0)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=5,
        help="Maximum number of check attempts (default: 5)",
    )
    parser.add_argument(
        "--retry-delay",
        type=int,
        default=10,
        help="Seconds to wait between retries (default: 10)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=20,
        help="HTTP request timeout in seconds (default: 20)",
    )
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    sys.exit(
        verify_contribution(
            username=args.username,
            explicit_date=args.date,
            tz_offset_hours=args.tz_offset_hours,
            initial_delay=args.initial_delay,
            retries=args.retries,
            retry_delay=args.retry_delay,
            timeout=args.timeout,
        )
    )


if __name__ == "__main__":
    main()
