"""Verified public project activity for The Commit Chronicle. Standard library only."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    # Windows can lack the IANA database. Modern Kolkata has no DST.
    IST = timezone(timedelta(hours=5, minutes=30), "IST")

SECOND = timedelta(seconds=1)
PAGE = 100
AUTOMATED = re.compile(
    r"^(?:chore(?:\((?:deps|bot|automation)\))?:\s*)?"
    r"(?:(?:auto[- ]?)?(?:refresh|update|generate|regenerate) "
    r"(?:profile cards|github stats|profile statistics|contribution (?:snake|animation)|"
    r"pac-?man (?:animation|contributions)|commit chronicle)|"
    r"automatic (?:stats|statistics|profile) update|refresh cards)(?:\s*\[skip ci\])?\.?$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Commit:
    sha: str
    repo: str
    authored: datetime
    subject: str
    repo_id: int = 0


def window(now):
    if now.tzinfo is None:
        raise ValueError("An aware timestamp is required")
    end = now.astimezone(IST).replace(microsecond=0)
    start = end.replace(hour=0, minute=0, second=0) - timedelta(days=89)
    return start, end


def utc(when):
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def github(path, **params):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "commit-chronicle"}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(f"https://api.github.com/{path}?{urlencode(params)}", headers=headers)
    for attempt in range(3):
        try:
            with urlopen(request, timeout=25) as response:
                return json.load(response)
        except HTTPError as exc:
            # GitHub returns a conflict for a new repository with no initial
            # commit. Other conflicts are failures, never an empty history.
            if (
                exc.code == 409
                and path.startswith("repos/")
                and path.endswith("/commits")
                and json.load(exc).get("message", "").rstrip(".").lower()
                == "git repository is empty"
            ):
                return []
            if exc.code in (403, 429):
                reset = exc.headers.get("X-RateLimit-Reset", "unknown")
                delay = exc.headers.get("Retry-After", "unknown")
                raise ValueError(
                    f"API access/rate limit HTTP {exc.code}, reset={reset}, "
                    f"retry-after={delay}. No partial results used."
                ) from exc
            if exc.code < 500 or attempt == 2:
                raise ValueError(
                    f"GitHub HTTP {exc.code} while reading {path.split('/')[0]}"
                ) from exc
        except OSError:
            if attempt == 2:
                raise
        time.sleep(2**attempt)


def pages(api, path, **params):
    page = 1
    previous = set()
    while True:
        batch = api(path, **params, per_page=PAGE, page=page)
        if not isinstance(batch, list) or len(batch) > PAGE:
            raise ValueError("Invalid GitHub listing")
        keys = {item.get("sha", item.get("id")) for item in batch}
        if None in keys or previous.intersection(keys):
            raise ValueError("Missing identities or overlapping GitHub listing pages")
        previous.update(keys)
        yield from batch
        if len(batch) < PAGE:
            return
        page += 1


def search(api, user, start, end):
    """Split inclusive, second-precision ranges before hitting GitHub's 1,000-hit cap."""
    q = f"author:{user} author-date:{utc(start)}..{utc(end)} is:public merge:false"
    found = set()
    page = 1
    while True:
        result = api(
            "search/commits", q=q, sort="author-date", order="desc", per_page=PAGE, page=page
        )
        if result["incomplete_results"] is not False:
            raise ValueError("GitHub reported incomplete search results")
        if page == 1:
            total = result["total_count"]
            if type(total) is not int or total < 0:
                raise ValueError("Invalid search count")
            if total > 1000:
                if start == end:
                    raise ValueError("Search limit exceeded in a single second")
                mid = start + SECOND * ((end - start) // SECOND // 2)
                for lo, hi in ((start, mid), (mid + SECOND, end)):
                    for item in search(api, user, lo, hi):
                        key = item["repository"]["id"], item["sha"]
                        if key in found:
                            raise ValueError("Overlapping GitHub search intervals")
                        found.add(key)
                        yield item
                if len(found) != total:
                    raise ValueError("Search count changed across time intervals")
                return
        batch = result["items"]
        if (
            result["total_count"] != total
            or not isinstance(batch, list)
            or len(batch) != min(PAGE, total - len(found))
        ):
            raise ValueError("Search results changed or a page was truncated")
        for item in batch:
            key = item["repository"]["id"], item["sha"]
            if key in found:
                raise ValueError("Overlapping GitHub search pages")
            found.add(key)
            yield item
        if len(found) == total:
            return
        page += 1


def public(repo):
    return repo["private"] is False and repo.get("visibility", "public") == "public"


def eligible(item, user, repo, start, end, repo_id=0):
    # Require GitHub account attribution. Never infer identity from name or email.
    author, committer = item["author"], item["committer"]
    if not author or author["type"] != "User" or author["login"].casefold() != user.casefold():
        return None
    if committer and (committer["type"] == "Bot" or committer["login"].lower().endswith("[bot]")):
        return None
    if len(item["parents"]) > 1:
        return None
    raw = item["commit"]
    stamp = datetime.fromisoformat(raw["author"]["date"])
    if stamp.tzinfo is None or not re.fullmatch("[0-9a-f]{40}", item["sha"]):
        raise ValueError("Missing commit identity or time zone")
    subject = raw["message"].partition("\n")[0].strip()
    if not start <= stamp <= end or AUTOMATED.fullmatch(subject):
        return None
    return Commit(item["sha"], repo, stamp.astimezone(IST), subject, repo_id)


def collect(user, now, api=github):
    if not re.fullmatch("[a-zA-Z0-9-]+", user):
        raise ValueError("Invalid GitHub username")
    start, end = window(now)
    profile = f"{user}/{user}".casefold()
    hits = {}
    projects = {}
    for item in search(api, user, start, end):
        repo = item["repository"]
        if public(repo) and repo["full_name"].casefold() != profile:
            projects[repo["id"]] = repo
            hits.setdefault(repo["id"], []).append(item)

    # Confirm owned projects independently, including projects not yet in the search index.
    owned = {}
    for repo in pages(api, f"users/{user}/repos", type="owner", sort="full_name"):
        if public(repo):
            owned[repo["id"]] = repo
            if repo["pushed_at"] and datetime.fromisoformat(repo["pushed_at"]) >= start:
                projects[repo["id"]] = repo
    account = api(f"users/{user}")
    if account["login"].casefold() != user.casefold() or len(owned) != account["public_repos"]:
        raise ValueError("Public repository enumeration is incomplete")
    verified = {}
    for repo_id in sorted(projects):
        # Numeric IDs survive renames. Never traverse a private or unverifiable project.
        repo = owned.get(repo_id) or api(f"repositories/{repo_id}")
        if repo["id"] != repo_id or not public(repo):
            raise ValueError("Project unavailable or visibility changed during collection")
        name = repo["full_name"]
        if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", name) or name.split("/")[1] in {
            ".",
            "..",
        }:
            raise ValueError("Malformed repository name")
        if name.casefold() == profile:
            continue
        expected = {}
        for item in hits.get(repo_id, []):
            event = eligible(item, user, name, start, end)
            if event:
                expected[event.sha] = event.authored
        # The list endpoint filters by committer time. Pad its lower boundary, then
        # enforce the exact authored interval locally and require both sources to agree.
        actual = {}
        for item in pages(
            api, f"repos/{name}/commits", author=user, since=utc(start - timedelta(days=1))
        ):
            event = eligible(item, user, name, start, end, repo_id)
            if event:
                actual[event.sha] = event.authored
                verified.setdefault(event.sha, event)
        if actual != expected:
            raise ValueError(
                f"Default-branch history differs from search for {name} "
                f"({len(actual)} vs {len(expected)}). Retry after indexing."
            )
    return sorted(verified.values(), key=lambda c: (c.authored, c.sha), reverse=True)
