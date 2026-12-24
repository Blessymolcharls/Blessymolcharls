#!/usr/bin/env python3
"""Generate profile cards with the standard library.

python scripts/cards.py --user Blessymolcharls --out assets

Project cards come entirely from projects.json. GITHUB_TOKEN (or GH_TOKEN)
enables one GraphQL request for the rolling contribution calendar. Offline
runs leave both statistics cards intact.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from html import escape as esc
from http.client import HTTPException
from pathlib import Path

THEMES = {
    "dark": dict(bg="#0B1220", wash="#183153", border="#8F7755",
                 title="#FFF3D9", text="#CFDDF0", gold="#E8BD79", blue="#8FB6DF"),
    "light": dict(bg="#FFFBF4", wash="#F1E5D0", border="#B08D57",
                  title="#142C4C", text="#344D6B", gold="#795018", blue="#315D87"),
}
FONT = "Segoe UI,Helvetica,Arial,sans-serif"
SERIF = "Georgia,Times New Roman,serif"

# Engravings centred at the origin of a 48-unit seal.
ICONS = {
    "search": (
        '<circle cx="-5" cy="-5" r="13"/><circle cx="-5" cy="-5" r="10"/>'
        '<path d="M4 4l4 4m2-2 11 11-4 4L6 10zM-8-9l-4 4 4 4m6-8 4 4-4 4"/>'
    ),
    "vault": (
        '<rect x="-19" y="-18" width="38" height="36" rx="4"/>'
        '<circle r="13"/><circle r="4"/>'
        '<path d="M0-4v-6M3.5 2l5 3m-12-3-5 3M-21-12v6m0 12v6M-14 18v3m28-3v3"/>'
    ),
    "wand": (
        '<path d="M-20 17 5-8l3 3-25 25zM-14 11l3 3M-2-1l3 3M13-23q0 10 10 10'
        'Q13-13 13-3q0-10-10-10 10 0 10-10ZM-12-16v10m-5-5h10M12 5v12m-6-6h12"/>'
        '<circle cx="-3" cy="-20" r="1"/><circle cx="1" cy="18" r="1"/>'
    ),
    "pillbox": (
        '<rect x="-20" y="-6" width="40" height="23" rx="3"/>'
        '<path d="M-20-3v-12q0-3 3-3h34q3 0 3 3v12M-10-6v23M0-6v23M10-6v23'
        'M-20 5h40M-3-12h6m-3-3v6"/><circle cx="5" r="2.5" fill="currentColor"/>'
    ),
    "shop": (
        '<path d="M-17-4v22h34V-4M-21-7l6-10h30l6 10zM-21-7a5.25 5.25 0 0 0 10.5 0'
        'a5.25 5.25 0 0 0 10.5 0a5.25 5.25 0 0 0 10.5 0a5.25 5.25 0 0 0 10.5 0'
        'M-10.5-7l3-10M0-7v-10M10.5-7l-3-10M-11 18V5h9v13M4 5h8v7H4z"/>'
    ),
    "rook": (
        '<path d="M-15-20h7v6h5v-6h6v6h5v-6h7v12l-6 5 2 14 4 4v5h-30v-5l4-4'
        ' 2-14-6-5zM-15-8h30M-9-3H9M-11 11h22M-15 15h30M-5 1l-1 7"/>'
    ),
    "book": (
        '<path d="M0-12q-10-7-20-3v29q10-4 20 3 10-7 20-3v-29q-10-4-20 3v29'
        'M-15-8l9 2m-9 5 9 2m-9 5 9 2M15-8 6-6m9 5L6 1m9 5L6 8"/>'
    ),
}

CONTRIB_QUERY = """
query($login:String!) {
  user(login:$login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def fetch_contributions(user, token):
    body = json.dumps({"query": CONTRIB_QUERY, "variables": {"login": user}}).encode()
    req = urllib.request.Request("https://api.github.com/graphql", data=body, headers={
        "User-Agent": "profile-cards", "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    })
    with urllib.request.urlopen(req, timeout=30) as response:
        data = json.load(response)
    if data.get("errors") or not data.get("data", {}).get("user"):
        raise ValueError("GitHub returned no usable calendar. Check token access and quota.")
    return data["data"]["user"]["contributionsCollection"]["contributionCalendar"]


def summarize(calendar):
    days = sorted((dt.date.fromisoformat(d["date"]), d["contributionCount"])
                  for week in calendar["weeks"] for d in week["contributionDays"])
    if not 365 <= len(days) <= 371 or any(
        type(n) is not int or n < 0 or (i and date - days[i - 1][0] != dt.timedelta(days=1))
        for i, (date, n) in enumerate(days)
    ):
        raise ValueError("Incomplete or invalid daily contribution data")
    total = sum(n for _, n in days)
    if total != calendar["totalContributions"]:
        raise ValueError("GitHub calendar total does not match daily counts")

    longest = current = 0
    weekly = []
    for date, count in days:
        if not weekly or date.weekday() == 6:
            weekly.append(0)
        weekly[-1] += count
        # Today is still in progress. Yesterday's streak can still continue.
        if count:
            current += 1
        elif date != days[-1][0]:
            current = 0
        longest = max(longest, current)
    return total, sum(n > 0 for _, n in days), current, longest, weekly


def frame(w, h, c, body, label):
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{esc(label)}" font-family="{FONT}">
<title>{esc(label)}</title>
<defs>
  <linearGradient id="paper"><stop stop-color="{c['bg']}"/><stop offset="1" stop-color="{c['wash']}"/></linearGradient>
  <path id="star" d="M0-5Q0 0 4 0Q0 0 0 5Q0 0-4 0Q0 0 0-5Z"/>
</defs>
<rect x=".5" y=".5" width="{w-1}" height="{h-1}" rx="10" fill="url(#paper)" stroke="{c['border']}"/>
{body}
</svg>
"""


def render_repo(repo, theme):
    c = THEMES[theme]
    name, focus, stack = (repo[k] for k in ("name", "focus", "stack"))
    icon = ICONS[repo["icon"]]
    body = f"""<g transform="translate(299 53)" fill="none" stroke="{c['gold']}">
  <circle r="39" opacity=".55" stroke-dasharray="1 4.1"/>
  <circle r="34" opacity=".7"/><circle r="31" opacity=".35"/>
  <path d="M-61-26l13 13-7 19 14 17M38-16l9-5M36 20l9 11" opacity=".42"/>
  <g fill="{c['gold']}" stroke="none">
    <use href="#star" x="-48" y="-13"/><use href="#star" x="24" y="-24"/>
    <use href="#star" x="-24" y="24"/><circle cx="-61" cy="-26" r="1.8"/>
    <circle cx="-55" cy="6" r="1.6"/><circle cx="-41" cy="23" r="1.3"/>
  </g>
  <g stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" color="{c['gold']}">{icon}</g>
</g>
<text x="19" y="26" fill="{c['gold']}" font-size="13" font-weight="700" letter-spacing="1.65">{esc(focus.upper())}</text>
<text x="18" y="61" fill="{c['title']}" font-family="{SERIF}" font-size="30" font-weight="bold">{esc(name)}</text>
<text x="19" y="89" fill="{c['text']}" font-size="15">{esc(stack)}</text>"""
    return frame(350, 108, c, body, f"{name} · {focus} · {stack}")


def render_stats(user, stats, theme):
    total, active, current, best, weeks = stats
    c = THEMES[theme]
    label = (f"{user} over the past year, {total} contributions on {active} days, "
             f"current streak {current} days, longest streak {best} days")
    out = [
        f'<text x="20" y="29" font-family="{SERIF}" font-size="21" font-weight="bold" '
        f'fill="{c["title"]}">Weekly contributions</text>',
        f'<text x="380" y="28" text-anchor="end" font-size="14" fill="{c["gold"]}">Past year</text>',
    ]
    step = 360 / len(weeks)
    peak = max(max(weeks), 1)
    for i, count in enumerate(weeks):
        height = 1 if not count else max(2, 42 * count / peak)
        color = c["blue"] if count < peak else c["gold"]
        out.append(f'<rect x="{20 + i * step:.2f}" y="{82 - height:.2f}" rx="1" '
                   f'width="{step - 1.5:.2f}" height="{height:.2f}" fill="{color}"/>')
    for x, name, value in [(57, "Total", f"{total:,}"), (151, "Active days", active),
                           (247, "Streak", f"{current}d"), (343, "Longest", f"{best}d")]:
        out.append(f'<text x="{x}" y="118" text-anchor="middle" font-size="26" '
                   f'font-weight="700" fill="{c["title"]}">{value}</text>')
        out.append(f'<text x="{x}" y="140" text-anchor="middle" font-size="15" '
                   f'fill="{c["text"]}">{name}</text>')
    return frame(400, 158, c, "\n".join(out), label)


def write_pair(out, slug, render):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", slug):
        raise ValueError(f"Invalid card slug {slug!r}")
    pair = {}
    for theme in THEMES:
        svg = render(theme)
        ET.fromstring(svg)
        pair[out / f"card-{slug}-{theme}.svg"] = svg.encode("utf-8")
    # Validate both variants before replacing either file.
    for path, content in pair.items():
        if path.is_file() and path.read_bytes() == content:
            continue
        tmp = path.with_suffix(".svg.tmp")
        tmp.write_bytes(content)
        tmp.replace(path)
        print(f"Wrote {path}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--user", required=True)
    p.add_argument("--out", type=Path, default=Path("assets"))
    p.add_argument("--projects", type=Path, default=Path("assets/projects.json"))
    p.add_argument("--offline", action="store_true", help="render only curated project cards")
    args = p.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    projects = json.loads(args.projects.read_text(encoding="utf-8"))["projects"]
    for project in projects:
        slug = project.get("slug") or project["repo"].split("/")[-1]
        write_pair(args.out, slug, lambda theme: render_repo(project, theme))

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if args.offline or not token:
        print("Offline or no token. Existing activity cards retained.")
        return
    try:
        stats = summarize(fetch_contributions(args.user, token))
    except (OSError, HTTPException, KeyError, TypeError, ValueError, AttributeError) as exc:
        print(f"::warning::Keeping previous activity cards. GitHub calendar unavailable ({exc}).",
              file=sys.stderr)
        if not all((args.out / f"card-stats-{t}.svg").is_file() for t in THEMES):
            raise SystemExit("No cached activity cards available.") from exc
        return
    write_pair(args.out, "stats", lambda theme: render_stats(args.user, stats, theme))


if __name__ == "__main__":
    main()
