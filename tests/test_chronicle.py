"""Offline regression tests for public activity, calendar math and safe publication."""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import activity as a
import chronicle as c

NOW = datetime.fromisoformat("2026-01-10T12:00:00+05:30")
START, END = a.window(NOW)
USER = "dev"
REPO = {"id": 5, "private": False, "full_name": "team/app", "pushed_at": NOW.isoformat()}
ACTOR = {"login": USER, "type": "User"}


def raw(n, when=NOW, subject="docs: update the setup guide"):
    return {
        "sha": f"{n:040x}",
        "repository": REPO,
        "parents": [{}],
        "author": ACTOR,
        "committer": ACTOR,
        "commit": {"author": {"date": when.isoformat()}, "message": subject},
    }


def page(items):
    return {"total_count": len(items), "items": items, "incomplete_results": False}


def api(items, listing=None, current=REPO):
    def request(path, **params):
        if path == "users/dev":
            return {"login": "dev", "public_repos": 0}
        if path == "users/dev/repos":
            return []
        if path == "search/commits":
            return page(items)
        if path == "repositories/5":
            return current
        if path == "repos/" + current["full_name"] + "/commits":
            return items if listing is None else listing
        raise AssertionError(path)

    return request


def event(n, when=NOW, project="team/app"):
    return a.Commit(f"{n:040x}", project, when, "feat: release")


class ActivityTests(unittest.TestCase):
    def test_exact_interval_and_week_boundaries(self):
        self.assertEqual(a.utc(START), "2025-10-12T18:30:00Z")
        offsets = [0, 0, 6, 7, 13, 14, 83, 84, 89]
        items = [event(i, START + timedelta(days=d)) for i, d in enumerate(offsets)]
        items += [items[0], event(40, START - a.SECOND), event(41, NOW + a.SECOND)]
        report = c.summarize(items, NOW)
        self.assertEqual((report.commits, report.active, report.projects), (9, 8, 1))
        self.assertEqual(report.lanes[0].weeks, (3, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2))
        self.assertEqual(report.lanes[0].total, 9)
        self.assertIn("13 Oct 2025 – 10 Jan 2026", c.render(report))
        self.assertEqual(a.window(datetime.fromisoformat("2024-02-29T18:30:00Z"))[1].day, 1)

    def test_authored_calendar_not_committer_calendar(self):
        item = raw(1, datetime.fromisoformat("2026-01-09T18:30:00+00:00"))
        item["commit"]["committer"] = {"date": "2026-01-08T12:00:00Z"}
        self.assertEqual(a.collect(USER, NOW, api([item]))[0].authored.day, 10)

    def test_owned_team_automation_privacy_and_attribution(self):
        legit = [
            raw(i, subject=s)
            for i, s in enumerate(
                [
                    "docs: update README",
                    "fix(ci): checks",
                    "test: verify stats",
                    "chore: upgrade dependencies",
                    "feat: update animation renderer",
                ]
            )
        ]
        bot = {"login": "robot[bot]", "type": "Bot"}
        rejects = [
            raw(10) | {"author": None},
            raw(11) | {"author": bot},
            raw(12) | {"committer": bot},
            raw(13) | {"parents": [{}, {}]},
            raw(14, subject="chore: refresh cards"),
            raw(15, subject="update GitHub stats"),
            raw(16, subject="Update contribution animation"),
            raw(17) | {"author": ACTOR | {"login": "other"}},
        ]
        excluded = [
            raw(18) | {"repository": REPO | {"private": True, "id": 3}},
            raw(19) | {"repository": REPO | {"full_name": "dev/DEV", "id": 4}},
        ]
        result = a.collect(USER, NOW, api(legit + rejects + excluded, legit + rejects))
        self.assertEqual({e.sha for e in result}, {r["sha"] for r in legit})

    def test_rename_and_unavailable(self):
        self.assertEqual(
            a.collect(USER, NOW, api([raw(0)], current=REPO | {"full_name": "team/new"}))[0].repo,
            "team/new",
        )
        with self.assertRaises(ValueError):
            a.collect(USER, NOW, api([raw(0)], current=REPO | {"private": True}))
        with self.assertRaises(ValueError):
            a.collect(USER, NOW, api([raw(0)], listing=[]))
        self.assertEqual(a.collect(USER, NOW, api([])), [])

    def test_reject_incomplete_and_overlapping_pages(self):
        for reply in [
            page([]) | {"incomplete_results": True},
            page([]) | {"total_count": 1},
            page([raw(1), raw(1)]),
        ]:
            with self.assertRaises(ValueError):
                list(a.search(lambda *args, result=reply, **kw: result, USER, START, END))
        with self.assertRaises(ValueError):
            a.collect(
                USER,
                NOW,
                lambda p, **q: {
                    "search/commits": page([]),
                    "users/dev/repos": [],
                    "users/dev": {"login": "dev", "public_repos": 1},
                }[p],
            )

    def test_search_splits_and_paginates(self):
        left = START
        right = START + a.SECOND

        def request(path, q, page, **opts):
            if f"{a.utc(left)}..{a.utc(right)}" in q:
                return {"total_count": 1100, "incomplete_results": False}
            start = 0 if f"{a.utc(left)}..{a.utc(left)}" in q else 550
            return {
                "total_count": 550,
                "incomplete_results": False,
                "items": [raw(i + start) for i in range((page - 1) * 100, min(page * 100, 550))],
            }

        records = list(a.search(request, USER, left, right))
        self.assertEqual(len({i["sha"] for i in records}), 1100)

        def batches(p, page, **k):
            return [{"id": n} for n in range(230)][(page - 1) * 100 : page * 100]

        self.assertEqual(len(list(a.pages(batches, "test"))), 230)

    def test_partial_intervals_and_repeating_pages(self):
        def partial(path, q, **options):
            if f"{a.utc(START)}..{a.utc(END)}" in q:
                return {"total_count": 1001, "incomplete_results": False}
            return page([])

        with self.assertRaisesRegex(ValueError, "count changed"):
            list(a.search(partial, USER, START, END))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            list(a.pages(lambda *args, **kw: [raw(n) for n in range(100)], "test"))

    def test_empty_repository_and_unrelated_conflict(self):
        path = "repos/team/new/commits"
        empty = HTTPError(
            "test", 409, "conflict", {}, io.BytesIO(b'{"message":"Git Repository is empty."}')
        )
        with patch.object(a, "urlopen", side_effect=empty):
            self.assertEqual(a.github(path), [])
        conflict = HTTPError("test", 409, "conflict", {}, io.BytesIO(b'{"message":"Conflict"}'))
        with patch.object(a, "urlopen", side_effect=conflict), self.assertRaises(ValueError):
            a.github(path)

    def test_rate_limit(self):
        limit = HTTPError("test", 429, "rate", {"Retry-After": "40"}, None)
        with (
            patch.object(a, "urlopen", side_effect=limit),
            self.assertRaisesRegex(ValueError, "retry-after=40"),
        ):
            a.github("search/commits")

    def test_high_volume_and_recent_six(self):
        items = [event(i, NOW - timedelta(seconds=i), "team/long-" + "W" * 72) for i in range(3100)]
        items += [event(5000 + i, NOW - timedelta(days=i), f"org/p{i}") for i in range(1, 10)]
        r = c.summarize(items, NOW)
        self.assertEqual((r.commits, r.projects, r.active), (3109, 10, 10))
        self.assertEqual(len(r.lanes), 6)
        self.assertEqual(r.lanes[-1].repo, "org/p5")
        self.assertEqual(r.lanes[0].total, 3100)
        self.assertEqual(len({lane.colour for lane in r.lanes}), 6)
        self.assertEqual(c.summarize(reversed(items), NOW), r)
        for m in (False, True):
            s = c.render(r, m)
            c.validate(s, r, m)
            self.assertIn("…", s)
            self.assertEqual(c.render(r, m), s)

    def test_empty_escaped_and_sparse(self):
        for events in ([], [event(0, project="team/a&b<q>")]):
            report = c.summarize(events, NOW)
            for m in (False, True):
                svg = c.render(report, m)
                c.validate(svg, report, m)
                self.assertNotIn("<q>", svg)
                self.assertIn("prefers-reduced-motion", svg)
                self.assertEqual(svg.count('class="week"'), len(events))
                self.assertEqual("No authored" in svg, not events)

    def test_previous_pair_survives_failures_and_same_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = c.summarize([event(1)], NOW)
            c.publish(report, root)

            def state():
                return [
                    (p.name, p.stat().st_mtime_ns, p.read_bytes()) for p in sorted(root.iterdir())
                ]

            baseline = state()
            c.publish(report, root)
            self.assertEqual(state(), baseline)
            with (
                patch.object(c, "collect", side_effect=OSError("offline")),
                redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(c.main(["--user", USER, "--out", directory]), 1)
            self.assertEqual(state(), baseline)
            with (
                patch.object(c, "render", side_effect=[c.render(report), "<bad"]),
                self.assertRaises(c.ET.ParseError),
            ):
                c.publish(report, root)
            self.assertEqual(state(), baseline)


if __name__ == "__main__":
    unittest.main()
