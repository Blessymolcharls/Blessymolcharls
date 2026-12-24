"""Render Design A from verified GitHub activity. No network requests during rendering."""

from __future__ import annotations

import argparse
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape as esc
from http.client import HTTPException
from pathlib import Path

from activity import IST, collect, window

# Original GitFlow palette. Reserve the prototype's colours for those projects,
# even if a new project moves into first place. Selection is purely chronological.
PALETTE = ["#7abaff", "#eab477", "#95d6dc", "#c1b7ec", "#c7dbec", "#d7b58c"]
PREFERRED = {
    1413469901: 0,  # codesage
    1437242030: 1,  # dayweaver
    1491370592: 2,  # -Soteria
    1413353348: 3,  # splitmate
    1162984600: 4,  # MedAlert
    1444553775: 5,  # mindsprint
}
TITLE = "The Commit Chronicle"
FILES = ("commit-chronicle.svg", "commit-chronicle-mobile.svg")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def label(dt):
    return f"{dt.day} {MONTHS[dt.month - 1]}"


@dataclass(frozen=True)
class Lane:
    repo: str
    latest: date
    weeks: tuple[int, ...]
    colour: str

    @property
    def total(self):
        return sum(self.weeks)


@dataclass(frozen=True)
class Report:
    first: date
    last: date
    commits: int
    active: int
    projects: int
    lanes: tuple[Lane, ...]


def summarize(records, now):
    start, end = window(now)
    grouped = defaultdict(Counter)
    seen = set()
    days = set()
    latest = {}
    for item in sorted(records, key=lambda c: (c.authored, c.sha, c.repo), reverse=True):
        if item.sha in seen or not start <= item.authored <= end:
            continue
        seen.add(item.sha)
        day = item.authored.astimezone(IST).date()
        days.add(day)
        latest.setdefault(item.repo, item)
        grouped[item.repo][(day - start.date()).days // 7] += 1

    # Twelve full seven-day bins and one six-day bin ending today.
    selection = list(latest)[:6]
    used = {
        repo: PREFERRED[latest[repo].repo_id]
        for repo in selection
        if latest[repo].repo_id in PREFERRED
    }
    free = sorted(set(range(6)) - set(used.values()))
    for repo in sorted(set(selection) - used.keys(), key=lambda r: (latest[r].repo_id, r)):
        used[repo] = free.pop(0)
    lanes = tuple(
        Lane(
            repo,
            latest[repo].authored.astimezone(IST).date(),
            tuple(grouped[repo][i] for i in range(13)),
            PALETTE[used[repo]],
        )
        for repo in selection
    )
    return Report(start.date(), end.date(), len(seen), len(days), len(grouped), lanes)


def fit_name(name, limit):
    # Bound the label, retaining the full owner/name and last date in its title.
    def width(c):
        if c in "MWmw@":
            return 1
        if c in "ilI.-_1":
            return 0.43
        return 0.75 if c.isupper() else 0.62

    units = sum(map(width, name))
    if units <= limit:
        return name
    prefix = ""
    for c in name:
        if sum(map(width, prefix + c)) + 1 > limit:
            break
        prefix += c
    return prefix + "…"


def render(report, mobile=False):
    first, last = report.first, report.last
    span = f"{label(first)}{' ' + str(first.year) if first.year != last.year else ''} – {label(last)} {last.year}"
    n, active, nrepo = report.commits, report.active, report.projects
    stats = [
        (n, "commits" if n != 1 else "commit"),
        (active, "active days" if active != 1 else "active day"),
        (nrepo, "repositories" if nrepo != 1 else "repository"),
    ]
    brief = " · ".join(f"{v} {s}" for v, s in stats)
    names = [lane.repo.split("/")[-1] for lane in report.lanes]
    counts = [lane.total for lane in report.lanes]
    weeks = [{j: v for j, v in enumerate(lane.weeks) if v} for lane in report.lanes]
    w, h = (360, 432) if mobile else (800, 444)
    fg, mute, gold, bg, edge = "#f3f5fd", "#a6bdd8", "#f0c786", "#0b1629", "#314864"
    colors = PALETTE
    parts = []
    emit = parts.append

    def num(x):
        return f"{x:.2f}".rstrip("0").rstrip(".") or "0"

    sans = "Segoe UI,Helvetica,Arial,sans-serif"
    mono = "Consolas,Menlo,monospace"

    def text(
        x,
        y,
        value,
        size=14,
        color=None,
        wt=400,
        align="start",
        font=None,
        space=0,
        extra="",
    ):
        emit(
            f'<text x="{num(x)}" y="{num(y)}" font-size="{num(size)}" fill="{color or fg}" font-family="{font or sans}" font-weight="{wt}" text-anchor="{align}" letter-spacing="{space}"'
            + f" {extra}>{esc(str(value))}</text>"
        )

    def line(x1, y1, x2, y2, c, sw=1, a=1, dash=""):
        path(
            f"M{num(x1)} {num(y1)}L{num(x2)} {num(y2)}",
            c,
            sw,
            a,
            extra=(f'stroke-dasharray="{dash}"' if dash else ""),
        )

    def path(d, c, sw=1, a=1, fill="none", extra=""):
        emit(
            f'<path d="{d}" stroke="{c}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round" fill="{fill}" opacity="{a}" {extra}/>'
        )

    def circle(x, y, r, c, st="none", sw=1, a=1, extra=""):
        emit(
            f'<circle cx="{num(x)}" cy="{num(y)}" r="{num(r)}" fill="{c}" stroke="{st}" stroke-width="{sw}" opacity="{a}" {extra}/>'
        )

    def rect(x, y, w, h, c, r=0, st="none", sw=1, a=1):
        emit(
            f'<rect x="{num(x)}" y="{num(y)}" width="{num(w)}" height="{num(h)}" rx="{r}" fill="{c}" stroke="{st}" stroke-width="{sw}" opacity="{a}"/>'
        )

    def glow(x, y, r, c):
        circle(x, y, r, c, a=0.075)
        circle(x, y, r * 0.67, c, a=0.1)

    def light(d, c, period=9, delay=1, w=3):
        path(
            d,
            c,
            w,
            0.88,
            extra=f'pathLength="100" stroke-dasharray="2 100" class="travel" style="animation-duration:{period}s;animation-delay:-{delay}s"',
        )
        emit('<g opacity=".23">')
        path(
            d,
            c,
            w * 2.2,
            0.18,
            extra=f'pathLength="100" stroke-dasharray="2 100" class="travel" style="animation-duration:{period}s;animation-delay:-{delay}s"',
        )
        emit("</g>")

    def gitlogo(x, y):
        path(
            f"M{x} {y - 10}v21 M{x + 16} {y - 9} C{x + 16} {y + 6} {x} {y - 3} {x} {y + 10}",
            colors[0],
            2,
        )
        for xx, yy, col in [(x, y - 10, colors[0]), (x, y + 10, colors[0]), (x + 16, y - 9, gold)]:
            circle(xx, yy, 3.5, bg, col, 2)

    desc = (
        brief
        + " across all qualifying public projects. Weekly totals in IST for the six most recently active repositories. "
        "A hollow circle means one commit. Curves group activity within each project independently of Git ancestry. "
        + ", ".join(f"{r.repo}: {r.total}, latest {r.latest}" for r in report.lanes)
    )
    emit(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="t d"><title id="t">{TITLE} · {span}</title><desc id="d">{esc(desc)}</desc>'
    )
    emit("""<style>
    .travel{animation:flow 9s linear infinite}
    .soft{animation:shine 4s ease-in-out infinite}
    @keyframes flow{0%{stroke-dashoffset:0;opacity:0}8%{opacity:.86}86%{opacity:.86}100%{stroke-dashoffset:-100;opacity:0}}
    @keyframes shine{0%,100%{opacity:.28}50%{opacity:.88}}
    @media (prefers-reduced-motion:reduce){.travel,.soft{animation:none!important}.travel{display:none}}
    </style>""")
    emit(
        f'<defs><radialGradient id="base" cx="68%" cy="5%" r="91%"><stop stop-color="#112746"/><stop offset="1" stop-color="{bg}"/></radialGradient></defs>'
    )
    rect(0.75, 0.75, w - 1.5, h - 1.5, "url(#base)", 12, "#8f7755", 1.1)

    def fit_count(value, size, available):
        if len(str(value)) * size * 0.64 <= available:
            return ""
        return f'textLength="{available}" lengthAdjust="spacingAndGlyphs"'

    if mobile:
        gitlogo(21, 28)
        text(52, 34, TITLE, 19, fg, 650)
        text(342, 32, "90 DAYS", 11, gold, 650, "end", mono, 1)
        text(18, 58, span, 13, mute)
        text(
            18,
            87,
            brief,
            13.6,
            fg,
            600,
            extra=fit_count(brief, 13.6, 323) if len(brief) > 46 else "",
        )
        line(18, 102, 342, 102, edge)
    else:
        gitlogo(33, 42)
        text(68, 48, TITLE, 26, fg, 620)
        text(30, 79, span + "   /   90 DAYS", 14, mute, 400, font=mono)
        for i, (v, s) in enumerate(stats):
            px = 440 + 130 * i
            text(px, 49, v, 29, gold if i == 0 else fg, 650, "middle", extra=fit_count(v, 29, 108))
            text(px, 72, s, 14, mute, 400, "middle")
            if i:
                line(px - 65, 27, px - 65, 74, edge)
        line(30, 98, 770, 98, edge)
    l, r = (107, 317) if mobile else (189, 718)
    step = (r - l) / 13
    Y = 157 if mobile else 160
    dh = 39 if mobile else 40
    text(
        17 if mobile else 31,
        Y - 30,
        ("LATEST SIX" if len(names) >= 6 else "PROJECTS") if mobile else "LATEST PROJECTS",
        10.8 if mobile else 12,
        mute,
        600,
        font=mono,
        space=1.05,
    )
    text(
        w - (14 if mobile else 28),
        Y - 30,
        "Σ" if mobile else "TOTAL",
        12,
        mute,
        600,
        "end",
        mono,
        1,
    )
    for j in range(14):
        x = l + step * j
        line(x, Y - 17, x, Y + 5 * dh + 17, edge, 0.85, 0.55, "1 5")
    for k in [0, 6, 12] if mobile else [0, 3, 6, 9, 12]:
        text(
            l + (k + 0.5) * step,
            Y - 30,
            label(first + timedelta(days=k * 7)),
            11.4 if mobile else 13,
            mute,
            400,
            "middle",
            mono,
        )
    for i, name in enumerate(names):
        y = Y + i * dh
        lane = report.lanes[i]
        color = lane.colour
        emit(
            f'<g class="lane"><title>{esc(lane.repo)} · {lane.total} commits · {lane.latest}</title>'
        )
        xtext = 16 if mobile else 46
        if not mobile:
            rect(31, y - 6, 4, 13, color, 2)
        if names.count(name) > 1:
            name = lane.repo
        text(
            xtext, y + 5, fit_name(name, 6.5 if mobile else 8.2), 13.2 if mobile else 16, color, 600
        )
        text(
            w - (14 if mobile else 31),
            y + 5,
            counts[i],
            14 if mobile else 17,
            fg,
            600,
            "end",
            mono,
            extra=fit_count(counts[i], 14 if mobile else 17, 26 if mobile else 45),
        )
        line(l, y + 5, r, y + 5, color, 0.95, 0.26)
        weekly = weeks[i]
        j = 0
        while j < 13:
            if j not in weekly:
                j += 1
                continue
            end = j
            while end + 1 in weekly:
                end += 1
            x1 = l + (j + 0.5) * step
            x2 = l + (end + 0.5) * step
            lift = 8 if mobile else 12
            a = max(l, x1 - (step * 0.97 if mobile else step * 0.86))
            b = min(r, x2 + (step * 0.97 if mobile else step * 0.86))
            yy = y + 5 - lift
            d = f"M{num(a)} {y + 5} C{num((x1 + a) / 2)} {y + 5} {num((x1 + a) / 2)} {yy} {num(x1)} {yy} H{num(x2)} C{num((x2 + b) / 2)} {yy} {num((x2 + b) / 2)} {y + 5} {num(b)} {y + 5}"
            path(d, color, 1.8 if mobile else 2.1)
            j = end + 1
        if i in [0, 1, 3, 4]:
            light(f"M{l} {y + 5}H{r}", color, 8 + i, i * 1.3 + 1, 1.6)
        for k, v in sorted(weekly.items()):
            x = l + step * (k + 0.5)
            yy = y + 5 - (8 if mobile else 12)
            radius = (7.15 if mobile else 10) if v > 1 else (3.8 if mobile else 5)
            week_start = first + timedelta(days=k * 7)
            week_end = min(last, week_start + timedelta(days=6))
            emit(
                f'<g class="week"><title>{week_start} – {week_end}: {v} commit{"s" if v != 1 else ""}</title>'
            )
            if k >= 11:
                glow(x, yy, radius + 7, color)
                circle(x, yy, radius + 3, "none", color, 0.9, 0.55, 'class="soft"')
            circle(x, yy, radius, color if v > 1 else bg, color, 1 if v > 1 else 2.4)
            if v > 1:
                text(
                    x,
                    yy + (3.5 if mobile else 4.3),
                    v,
                    10.2 if mobile else 13,
                    bg,
                    700,
                    "middle",
                    sans,
                    -0.5 if v > 9 else 0,
                    extra=fit_count(v, 10.2 if mobile else 13, 12 if mobile else 17)
                    if v > 99
                    else "",
                )
            emit("</g>")
        emit("</g>")
    if not counts:
        text(
            w / 2,
            242,
            "No authored project commits in this period",
            13 if mobile else 17,
            mute,
            500,
            "middle",
        )
    base = h - (46 if mobile else 43)
    line(17 if mobile else 31, base, w - (17 if mobile else 31), base, edge)
    circle(22 if mobile else 37, base + 22, 3.7, bg, colors[0], 1.8)
    text(33 if mobile else 51, base + 26, "1 commit", 12 if mobile else 14, mute)
    px = 116 if mobile else 155
    circle(px, base + 22, 7 if mobile else 8, colors[0])
    text(px, base + 26, 3, 11, bg, 700, "middle")
    text(
        px + 14,
        base + 26,
        "3 in a week" if mobile else "3 commits in a week",
        12 if mobile else 14,
        mute,
    )
    text(
        w - (17 if mobile else 30),
        base + 26,
        "By week · IST" if mobile else "Week starting  /  IST",
        11 if mobile else 13,
        mute,
        400,
        "end",
        mono,
    )
    emit("</svg>")
    return "\n".join(parts) + "\n"


def validate(svg, report, mobile):
    root = ET.fromstring(svg)
    expected = "0 0 360 432" if mobile else "0 0 800 444"
    if (
        root.tag != "{http://www.w3.org/2000/svg}svg"
        or root.get("viewBox") != expected
        or not root.findtext("{*}title")
        or not root.findtext("{*}desc")
        or "<script" in svg
        or "href=" in svg
    ):
        raise ValueError("Invalid Chronicle SVG envelope")
    lanes = root.findall("{*}g[@class='lane']")
    if len(lanes) != len(report.lanes):
        raise ValueError("Missing repository lane")
    for group, lane in zip(lanes, report.lanes):
        nodes = group.findall("{*}g[@class='week']")
        if len(nodes) != sum(bool(v) for v in lane.weeks):
            raise ValueError("Missing weekly data")
        for node, count in zip(nodes, filter(bool, lane.weeks)):
            if node.find("{*}circle") is None or int(node.findtext("{*}text", "1")) != count:
                raise ValueError("Incorrect weekly node")


def publish(report, out):
    """Do not touch either previous file until both renderings pass validation."""
    generated = {}
    for mobile, name in enumerate(FILES):
        svg = render(report, bool(mobile))
        validate(svg, report, bool(mobile))
        generated[out / name] = svg.encode("utf-8")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        pending = []
        for dest, content in generated.items():
            if dest.is_file() and dest.read_bytes() == content:
                continue
            draft = Path(tmp) / dest.name
            draft.write_bytes(content)
            pending.append((draft, dest))
        for draft, dest in pending:
            draft.replace(dest)
            print(f"Wrote {dest}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", required=True)
    parser.add_argument("--out", type=Path, default=Path("assets"))
    args = parser.parse_args(argv)
    try:
        now = datetime.now(IST)
        report = summarize(collect(args.user, now), now)
        print(
            f"{report.first} through {report.last} IST: {report.commits} verified commits, "
            f"{report.active} active days, {report.projects} projects"
        )
        publish(report, args.out)
    except (
        OSError,
        HTTPException,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        ET.ParseError,
    ) as exc:
        print(f"::error::Chronicle refresh failed. Do not publish this run. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
