#!/usr/bin/env python3
"""Post each new entry of the release-watch feed to the project's Bluesky account.

Purpose: the nightly run writes feed.xml (src/spantruth/watch.py). This script reads it and posts
         every entry that the account has not posted yet, through the AT Protocol XRPC API. It
         keeps no state: it reads the account's own recent posts and skips an entry whose link
         is already there. The link carries a key made from the entry's <id>.
Usage:   python3 scripts/post_feed_to_bluesky.py [--feed URL_OR_PATH] [--dry-run] \
           [--since 2026-12-09T00:00:00Z] [--max-posts 3] [--max-age-days 14]

The app password comes from the environment variable BLUESKY_APP_PASSWORD. A dry run needs no
credentials: it reads the public author feed and prints what it would post.

Exit: 0 done (also when there was nothing to post), 1 any failure.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

SITE = "https://plexito-de.github.io/spantruth"
FEED = f"{SITE}/feed.xml"
CHANGES = f"{SITE}/changes.html"
HANDLE = "spantruth.bsky.social"
SERVICE = "https://bsky.social"
APPVIEW = "https://public.api.bsky.app"
SINCE = "2026-12-09T00:00:00Z"
MAX_POSTS = 3
# An entry older than this is old news and is never posted. It also bounds the read of the
# account's posts: with no stored state, the script reads back to the oldest entry it may post.
MAX_AGE_DAYS = 14
# Bluesky allows 300 graphemes. A grapheme is one or more code points, so a text of at most 300
# code points is always within the limit, and the standard library can count it.
LIMIT = 300
ATOM = "{http://www.w3.org/2005/Atom}"
TIMEOUT = 30
AGENT = "spantruth-feed-poster"
# The author feed is read page by page until the posts are older than the cutoff. More pages than
# this means the account posted far more than this script does, so it stops instead of guessing.
MAX_PAGES = 20
ROW = re.compile(r"^(fixed|broken): (\S+) (\S+)(?: \((.+)\))?: was (.*), now (.*)$")
# Characters that can reorder or hide text: C0/C1 controls and the bidirectional overrides.
UNSAFE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
# A cut before one of these would split a grapheme: zero width joiner, text and emoji selectors.
JOINERS = "\u200d\ufe0e\ufe0f"
ELLIPSIS = "\u2026"

# An XRPC call: (url, JSON body or None for a GET, access token or None) to the parsed answer.
Http = Callable[[str, dict[str, Any] | None, str | None], Any]


class PostError(RuntimeError):
    """A failure the run reports and exits non-zero on."""


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    updated: datetime
    content: str

    @property
    def key(self) -> str:
        """The link that marks this entry as posted. It depends on the entry's <id> only."""
        return f"{CHANGES}#e-{hashlib.sha256(self.id.encode()).hexdigest()[:16]}"


@dataclass(frozen=True)
class Post:
    entry: Entry
    record: dict[str, Any]


def parse_time(value: str) -> datetime:
    """An ISO 8601 time with a zone. A time without one is an error, not a guess."""
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as e:
        raise PostError(f"not an ISO 8601 time: {value!r}") from e
    if parsed.tzinfo is None:
        raise PostError(f"time has no zone: {value!r}")
    return parsed


def parse_feed(xml: str) -> list[Entry]:
    """The entries of an Atom document. An entry without an id, title or time is an error.

    The standard parser is enough here: it resolves no external entity, and expat 2.4 and later
    refuse an entity expansion attack. The feed is the project's own, built from escaped data."""
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as e:
        raise PostError(f"the feed is not XML: {e}") from e
    if root.tag != f"{ATOM}feed":
        raise PostError(f"the feed is not Atom: root element {root.tag!r}")
    entries = []
    for node in root.iter(f"{ATOM}entry"):
        fields = {
            name: (node.findtext(f"{ATOM}{name}") or "").strip()
            for name in ("id", "title", "updated", "content")
        }
        missing = [name for name in ("id", "title", "updated") if not fields[name]]
        if missing:
            raise PostError(f"a feed entry has no {', '.join(missing)}")
        entries.append(
            Entry(fields["id"], fields["title"], parse_time(fields["updated"]), fields["content"])
        )
    return entries


def clean(text: str) -> str:
    """Feed text as plain data: no control or direction characters, spaces collapsed."""
    return " ".join(UNSAFE.sub(" ", unicodedata.normalize("NFC", text)).split())


def shorten(text: str, limit: int) -> str:
    """At most `limit` code points. A cut ends with an ellipsis and never splits a mark from
    its base character or a joined emoji sequence."""
    if len(text) <= limit:
        return text
    end = limit - 1
    while end > 0 and (
        unicodedata.combining(text[end]) or text[end] in JOINERS or text[end - 1] in JOINERS
    ):
        end -= 1
    return text[:end].rstrip() + ELLIPSIS


def summary(content: str) -> list[str]:
    """One line per kind of change, such as "Fixed ST07 False OK: anthropic/rate-limited,
    openai/rate-limited". Rows that do not have the feed's shape are left out."""
    groups: dict[tuple[str, str], list[str]] = {}
    for line in content.splitlines():
        match = ROW.match(line.strip())
        if not match:
            continue
        label, scenario, check, bug = match.group(1, 2, 3, 4)
        groups.setdefault((label, bug or check), []).append(scenario)
    return [
        f"{label.capitalize()} {clean(what)}: {', '.join(clean(s) for s in scenarios)}"
        for (label, what), scenarios in groups.items()
    ]


def compact(content: str) -> list[str]:
    """The summary with counts instead of scenario names, for a change too long to list."""
    lines = []
    for line in summary(content):
        head, _, names = line.rpartition(": ")
        count = len(names.split(", "))
        lines.append(f"{head}: {count} scenario{'s' if count != 1 else ''}")
    return lines


def utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def build_post(entry: Entry, now: datetime) -> Post:
    """The app.bsky.feed.post record for one entry: the title, what changed, and a link.

    The link is a facet over the last line, with byte offsets in UTF-8 as the lexicon requires,
    and the same address is an external card. The address is the entry's key."""
    link_text = CHANGES.removeprefix("https://")
    title = clean(entry.title)
    room = LIMIT - len(link_text) - 1  # the line break before the link
    body = ""
    for lines in (summary(entry.content), compact(entry.content), []):
        body = "\n".join([title, *lines])
        if len(body) <= room:
            break
    body = shorten(body, room)
    text = f"{body}\n{link_text}"
    start = utf8_len(f"{body}\n")
    record = {
        "$type": "app.bsky.feed.post",
        "text": text,
        "createdAt": now.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "langs": ["en"],
        "facets": [
            {
                "index": {"byteStart": start, "byteEnd": start + utf8_len(link_text)},
                "features": [{"$type": "app.bsky.richtext.facet#link", "uri": entry.key}],
            }
        ],
        "embed": {
            "$type": "app.bsky.embed.external",
            "external": {
                "uri": entry.key,
                "title": shorten(title, LIMIT),
                "description": "New releases of LLM instrumentation libraries that change what "
                "they report, measured every night.",
            },
        },
    }
    return Post(entry, record)


def links(record: dict[str, Any]) -> set[str]:
    """Every address a post record links to: its card and its link facets."""
    found = set()
    embed = record.get("embed") or {}
    external = embed.get("external") or (embed.get("media") or {}).get("external") or {}
    if isinstance(external.get("uri"), str):
        found.add(external["uri"])
    for facet in record.get("facets") or []:
        for feature in facet.get("features") or []:
            if isinstance(feature.get("uri"), str):
                found.add(feature["uri"])
    return found


def posted_keys(http: Http, handle: str, since: datetime) -> set[str]:
    """The links in the account's own posts, back to the cutoff. Reposts are not its posts."""
    keys: set[str] = set()
    cursor = None
    for _ in range(MAX_PAGES):
        query = {"actor": handle, "limit": "100", "filter": "posts_no_replies"}
        if cursor:
            query["cursor"] = cursor
        page = http(
            f"{APPVIEW}/xrpc/app.bsky.feed.getAuthorFeed?{urllib.parse.urlencode(query)}",
            None,
            None,
        )
        items = page.get("feed") or []
        oldest = None
        for item in items:
            if item.get("reason"):
                continue
            record = (item.get("post") or {}).get("record") or {}
            keys |= links(record)
            created = record.get("createdAt")
            if isinstance(created, str):
                try:
                    at = parse_time(created)
                except PostError:
                    continue
                oldest = at if oldest is None else min(oldest, at)
        cursor = page.get("cursor")
        # A post for an entry is made after the entry, so a post older than the cutoff ends it.
        if not items or not cursor or (oldest is not None and oldest < since):
            return keys
    raise PostError(f"the author feed has more than {MAX_PAGES} pages since the cutoff")


def due(entries: list[Entry], posted: set[str], since: datetime, limit: int) -> list[Entry]:
    """Entries after the cutoff that the account has not posted, oldest first, at most `limit`."""
    fresh = [e for e in entries if e.updated > since and e.key not in posted]
    return sorted(fresh, key=lambda e: (e.updated, e.id))[:limit]


def http_json(url: str, body: dict[str, Any] | None, token: str | None) -> Any:
    """One XRPC call. The error names the address and Bluesky's message, never the request body,
    which can hold the password."""
    headers = {"User-Agent": AGENT, "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers)
    endpoint = url.split("?", 1)[0]
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8"))
            message = f"{detail.get('error')}: {detail.get('message')}"
        except (ValueError, AttributeError):
            message = e.reason
        raise PostError(f"{endpoint} answered {e.code}: {message}") from None
    # OSError covers URLError and timeouts, ValueError a body that is not UTF-8 JSON.
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise PostError(f"{endpoint} failed: {e}") from None


def read_feed(source: str) -> str:
    if source.startswith(("https://", "http://")):
        request = urllib.request.Request(source, headers={"User-Agent": AGENT})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return response.read().decode("utf-8")
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise PostError(f"cannot read the feed {source}: {e}") from None
    try:
        return Path(source).read_text(encoding="utf-8")
    except (OSError, ValueError) as e:
        raise PostError(f"cannot read the feed {source}: {e}") from None


def describe(post: Post) -> str:
    facet = post.record["facets"][0]["index"]
    return (
        f"--- {post.entry.id}\n{post.record['text']}\n"
        f"(link {post.entry.key}, bytes {facet['byteStart']}..{facet['byteEnd']}, "
        f"{len(post.record['text'])} characters)"
    )


def run(
    feed_xml: str,
    *,
    http: Http,
    handle: str,
    password: str | None,
    since: datetime,
    limit: int,
    dry_run: bool,
    now: datetime,
    out: Callable[[str], None] = print,
) -> list[Post]:
    """Post the due entries and return them. A dry run builds the same posts and sends none."""
    entries = parse_feed(feed_xml)
    posts = [
        build_post(e, now) for e in due(entries, posted_keys(http, handle, since), since, limit)
    ]
    if not posts:
        out(f"Nothing to post: {len(entries)} entries, none new after {since.isoformat()}.")
        return []
    if dry_run:
        for post in posts:
            out(describe(post))
        out(f"Dry run: would post {len(posts)} of {len(entries)} entries.")
        return posts
    if not password:
        raise PostError("BLUESKY_APP_PASSWORD is not set")
    session = http(
        f"{SERVICE}/xrpc/com.atproto.server.createSession",
        {"identifier": handle, "password": password},
        None,
    )
    token, did = session.get("accessJwt"), session.get("did")
    if not token or not did:
        raise PostError("createSession returned no accessJwt or did")
    for post in posts:
        answer = http(
            f"{SERVICE}/xrpc/com.atproto.repo.createRecord",
            {"repo": did, "collection": "app.bsky.feed.post", "record": post.record},
            token,
        )
        out(f"{describe(post)}\nposted {answer.get('uri')}")
    return posts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--feed", default=FEED, help="feed.xml as a URL or a path")
    parser.add_argument("--handle", default=HANDLE)
    parser.add_argument(
        "--since", default=SINCE, help="post only entries updated after this time (ISO 8601)"
    )
    parser.add_argument("--max-posts", type=int, default=MAX_POSTS)
    parser.add_argument(
        "--max-age-days", type=int, default=MAX_AGE_DAYS, help="never post an older entry"
    )
    parser.add_argument("--dry-run", action="store_true", help="print the posts, send nothing")
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    try:
        # The arguments first, so a wrong one fails before any network call.
        if args.max_posts < 0 or args.max_age_days < 0:
            raise PostError("--max-posts and --max-age-days must be 0 or more")
        since = max(parse_time(args.since), now - timedelta(days=args.max_age_days))
        run(
            read_feed(args.feed),
            http=http_json,
            handle=args.handle,
            password=os.environ.get("BLUESKY_APP_PASSWORD"),
            since=since,
            limit=args.max_posts,
            dry_run=args.dry_run,
            now=now,
        )
    except PostError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
