#!/usr/bin/env python3
"""Generate dark and light GitHub contribution activity graph SVGs.

Uses only the Python standard library and GitHub's GraphQL API (via GITHUB_TOKEN).
"""

from __future__ import annotations

import json
import math
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

GRAPHQL_URL = "https://api.github.com/graphql"
QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""

THEMES = {
    "dark": {
        "bg": "#0d1117",
        "title": "#7dd3fc",
        "subtitle": "#8b949e",
        "axis": "#8b949e",
        "grid": "#21262d",
        "line": "#7dd3fc",
        "area_top": "#38bdf8",
        "area_top_opacity": "0.35",
        "area_bottom_opacity": "0.02",
        "point_fill": "#ffffff",
        "point_stroke": "#7dd3fc",
    },
    "light": {
        "bg": "#ffffff",
        "title": "#0369a1",
        "subtitle": "#57606a",
        "axis": "#57606a",
        "grid": "#d8dee4",
        "line": "#0284c7",
        "area_top": "#38bdf8",
        "area_top_opacity": "0.30",
        "area_bottom_opacity": "0.03",
        "point_fill": "#ffffff",
        "point_stroke": "#0284c7",
    },
}


def fetch_contributions(username: str, token: str, days: int = 31) -> list[tuple[str, int]]:
    payload = json.dumps({"query": QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "github-activity-graph-generator",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL API error {exc.code}: {body}") from exc

    if "errors" in data:
        raise RuntimeError(f"GraphQL errors: {data['errors']}")

    user = data.get("data", {}).get("user")
    if not user:
        raise RuntimeError(f"GitHub user '{username}' not found")

    all_days: list[tuple[str, int]] = []
    for week in user["contributionsCollection"]["contributionCalendar"]["weeks"]:
        for day in week["contributionDays"]:
            all_days.append((day["date"], int(day["contributionCount"])))

    return all_days[-days:]


def nice_y_max(max_val: int) -> tuple[int, int]:
    """Return (y_max, tick_step) with clean integer ticks."""
    if max_val <= 4:
        return 4, 1
    if max_val <= 10:
        return 10, 2
    target_ticks = 5
    raw_step = max_val / target_ticks
    magnitude = 10 ** math.floor(math.log10(raw_step))
    residual = raw_step / magnitude
    if residual <= 1:
        step = 1 * magnitude
    elif residual <= 2:
        step = 2 * magnitude
    elif residual <= 5:
        step = 5 * magnitude
    else:
        step = 10 * magnitude
    y_max = int(math.ceil(max_val / step) * step)
    return y_max, int(step)


def smooth_path(points: list[tuple[float, float]]) -> str:
    """Build a smooth Catmull-Rom-to-Cubic-Bezier SVG path clamped to chart bounds."""
    if not points:
        return ""
    if len(points) == 1:
        return f"M {points[0][0]:.2f} {points[0][1]:.2f}"

    y_values = [p[1] for p in points]
    min_y, max_y = min(y_values), max(y_values)

    cmds = [f"M {points[0][0]:.2f} {points[0][1]:.2f}"]
    for i in range(len(points) - 1):
        p0 = points[i - 1] if i > 0 else points[i]
        p1 = points[i]
        p2 = points[i + 1]
        p3 = points[i + 2] if i + 2 < len(points) else points[i + 1]

        c1x = p1[0] + (p2[0] - p0[0]) / 6.0
        c1y = p1[1] + (p2[1] - p0[1]) / 6.0
        c2x = p2[0] - (p3[0] - p1[0]) / 6.0
        c2y = p2[1] - (p3[1] - p1[1]) / 6.0

        # Prevent curve overshoot beyond local min/max (especially below y=0 baseline)
        seg_min_y = min(p1[1], p2[1])
        seg_max_y = max(p1[1], p2[1])
        c1y = max(min_y, min(max_y, max(seg_min_y, min(seg_max_y, c1y))))
        c2y = max(min_y, min(max_y, max(seg_min_y, min(seg_max_y, c2y))))

        cmds.append(
            f"C {c1x:.2f} {c1y:.2f}, {c2x:.2f} {c2y:.2f}, {p2[0]:.2f} {p2[1]:.2f}"
        )
    return " ".join(cmds)


def render_svg(
    username: str,
    series: list[tuple[str, int]],
    theme_name: str,
    title: str | None = None,
) -> str:
    theme = THEMES[theme_name]
    width = 1000
    height = 360
    pad_left = 72
    pad_right = 36
    pad_top = 82
    pad_bottom = 64

    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom
    baseline_y = pad_top + plot_h

    counts = [c for _, c in series]
    total = sum(counts)
    max_count = max(counts) if counts else 0
    y_max, y_step = nice_y_max(max_count)

    n = len(series)
    points: list[tuple[float, float]] = []
    for idx, (_, count) in enumerate(series):
        x = pad_left + (plot_w * idx / max(1, n - 1))
        y = baseline_y - (plot_h * count / y_max)
        points.append((x, y))

    line_d = smooth_path(points)
    area_d = (
        f"{line_d} L {points[-1][0]:.2f} {baseline_y:.2f} "
        f"L {points[0][0]:.2f} {baseline_y:.2f} Z"
        if points
        else ""
    )

    # Grid lines & Y-axis labels
    y_elements: list[str] = []
    tick = 0
    while tick <= y_max:
        y = baseline_y - (plot_h * tick / y_max)
        y_elements.append(
            f'  <line x1="{pad_left}" y1="{y:.2f}" x2="{width - pad_right}" y2="{y:.2f}" '
            f'stroke="{theme["grid"]}" stroke-width="1" stroke-dasharray="4 4" />'
        )
        y_elements.append(
            f'  <text x="{pad_left - 14}" y="{y + 4:.2f}" text-anchor="end" '
            f'fill="{theme["axis"]}" font-size="12" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">{tick}</text>'
        )
        tick += y_step

    # X-axis labels (every 3 days + always include last day)
    x_elements: list[str] = []
    label_indices = set(range(0, n, 3))
    if n > 0:
        label_indices.add(n - 1)
    for idx in sorted(label_indices):
        date_str = series[idx][0]
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        label = dt.strftime("%m/%d")
        x = points[idx][0]
        x_elements.append(
            f'  <text x="{x:.2f}" y="{baseline_y + 24}" text-anchor="middle" '
            f'fill="{theme["axis"]}" font-size="11.5" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">{label}</text>'
        )

    # Data points
    point_elements: list[str] = []
    for (date_str, count), (x, y) in zip(series, points):
        point_elements.append(
            f'  <circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="{theme["point_fill"]}" '
            f'stroke="{theme["point_stroke"]}" stroke-width="2">'
            f"<title>{escape(date_str)}: {count} contributions</title></circle>"
        )

    heading = escape(title or f"{username}'s Contribution Graph")
    start_date = series[0][0] if series else ""
    end_date = series[-1][0] if series else ""
    subtitle = escape(f"Last {n} days ({start_date} – {end_date}) · {total} contributions")

    grad_id = f"areaGrad-{theme_name}"
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{heading}">',
            "  <defs>",
            f'    <linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">',
            f'      <stop offset="0%" stop-color="{theme["area_top"]}" stop-opacity="{theme["area_top_opacity"]}" />',
            f'      <stop offset="100%" stop-color="{theme["area_top"]}" stop-opacity="{theme["area_bottom_opacity"]}" />',
            "    </linearGradient>",
            "  </defs>",
            f'  <rect x="0" y="0" width="{width}" height="{height}" rx="8" ry="8" fill="{theme["bg"]}" />',
            f'  <text x="{width / 2:.1f}" y="36" text-anchor="middle" fill="{theme["title"]}" '
            'font-size="20" font-weight="600" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">'
            f"{heading}</text>",
            f'  <text x="{width / 2:.1f}" y="58" text-anchor="middle" fill="{theme["subtitle"]}" '
            'font-size="12.5" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">'
            f"{subtitle}</text>",
            f'  <text x="20" y="{pad_top + plot_h / 2:.1f}" text-anchor="middle" fill="{theme["axis"]}" '
            f'font-size="12" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" '
            f'transform="rotate(-90 20 {pad_top + plot_h / 2:.1f})">Contributions</text>',
            *y_elements,
            *x_elements,
            f'  <path d="{area_d}" fill="url(#{grad_id})" />',
            f'  <path d="{line_d}" fill="none" stroke="{theme["line"]}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" />',
            *point_elements,
            "</svg>",
            "",
        ]
    )


def main() -> int:
    username = os.environ.get("GITHUB_USERNAME") or os.environ.get("GITHUB_REPOSITORY_OWNER")
    token = os.environ.get("GITHUB_TOKEN")
    out_dir = Path(os.environ.get("OUTPUT_DIR", "dist"))
    days = int(os.environ.get("DAYS", "31"))

    if not username:
        print("Error: GITHUB_USERNAME or GITHUB_REPOSITORY_OWNER is required.", file=sys.stderr)
        return 1
    if not token:
        print("Error: GITHUB_TOKEN is required.", file=sys.stderr)
        return 1

    series = fetch_contributions(username, token, days=days)
    out_dir.mkdir(parents=True, exist_ok=True)

    for theme_name in ("dark", "light"):
        svg = render_svg(username, series, theme_name)
        out_path = out_dir / f"github-activity-graph-{theme_name}.svg"
        out_path.write_text(svg, encoding="utf-8")
        print(f"Wrote {out_path} ({len(series)} days)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
