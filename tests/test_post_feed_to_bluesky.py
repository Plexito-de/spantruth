"""scripts/post_feed_to_bluesky.py posts each new feed entry once, within Bluesky's limits.

Every test is offline: the XRPC calls go to a fake that answers like the Bluesky API.
"""

import importlib.util
import io
import sys
import unicodedata
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import Message
from pathlib import Path

import pytest

from spantruth import watch

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "post_feed_to_bluesky", REPO / "scripts" / "post_feed_to_bluesky.py"
)
assert spec is not None and spec.loader is not None
poster = importlib.util.module_from_spec(spec)
sys.modules["post_feed_to_bluesky"] = poster  # the dataclasses in it look their module up
spec.loader.exec_module(poster)

SINCE = datetime(2026, 12, 9, tzinfo=UTC)
NOW = datetime(2026, 12, 10, 3, 40, tzinfo=UTC)
LINK_TEXT = "plexito-de.github.io/spantruth/changes.html"


def item(scenario, check="error.type", bug="ST07 False OK"):
    return {"scenario": scenario, "check": check, "bug": bug, "was": "missing", "now": "pass"}


def change(created, subject="logfire", title=None, fixed=None, broken=()):
    return {
        "id": f"tag:plexito-de.github.io,2026:spantruth/{created}/{subject}",
        "title": title or f"Pydantic Logfire: logfire 6.1.0 fixes 2 cells ({created})",
        "created": created,
        "fixed": list(fixed if fixed is not None else [item("anthropic/rate-limited")]),
        "broken": list(broken),
    }


def entries(*changes):
    return poster.parse_feed(watch.feed(list(changes)))


class FakeBluesky:
    """Answers getAuthorFeed from `pages`, and records every session and post."""

    def __init__(self, pages=None):
        self.pages = pages or [{"feed": []}]
        self.calls = []

    def __call__(self, url, body, token):
        self.calls.append((url, body, token))
        if "getAuthorFeed" in url:
            reads = len([c for c in self.calls if "getAuthorFeed" in c[0]])
            return self.pages[min(reads, len(self.pages)) - 1]
        if url.endswith("createSession"):
            return {"accessJwt": "jwt", "did": "did:plc:spantruth"}
        if url.endswith("createRecord"):
            return {"uri": f"at://did:plc:spantruth/app.bsky.feed.post/{len(self.calls)}"}
        raise AssertionError(url)

    def posted(self):
        return [body["record"] for url, body, _ in self.calls if url.endswith("createRecord")]


def own_post(uri, created="2026-12-09T05:00:00.000Z", where="embed"):
    record = {"$type": "app.bsky.feed.post", "text": "x", "createdAt": created}
    if where == "embed":
        record["embed"] = {"$type": "app.bsky.embed.external", "external": {"uri": uri}}
    else:
        record["facets"] = [{"features": [{"$type": "app.bsky.richtext.facet#link", "uri": uri}]}]
    return {"post": {"record": record}}


def run(feed_xml, fake, *, dry_run=False, limit=3, password="app-password"):
    out = []
    posts = poster.run(
        feed_xml,
        http=fake,
        handle="spantruth.bsky.social",
        password=password,
        since=SINCE,
        limit=limit,
        dry_run=dry_run,
        now=NOW,
        out=out.append,
    )
    return posts, "\n".join(out)


def test_the_live_feed_format_parses():
    [entry] = entries(change("2026-12-09T03:17:00+00:00"))
    assert entry.id == "tag:plexito-de.github.io,2026:spantruth/2026-12-09T03:17:00+00:00/logfire"
    assert entry.updated == datetime(2026, 12, 9, 3, 17, tzinfo=UTC)
    assert "fixed: anthropic/rate-limited error.type (ST07 False OK)" in entry.content


def test_the_post_names_the_title_and_what_changed():
    fixed = [item("anthropic/rate-limited"), item("openai/rate-limited")]
    [entry] = entries(change("2026-12-09T03:17:00+00:00", fixed=fixed))
    text = poster.build_post(entry, NOW).record["text"]
    assert text.splitlines() == [
        entry.title,
        "Fixed ST07 False OK: anthropic/rate-limited, openai/rate-limited",
        LINK_TEXT,
    ]
    assert "\u2014" not in text and "\u2013" not in text  # no dashes


def test_a_long_change_is_counted_and_a_long_title_is_cut_within_the_limit():
    many = [item(f"gemini/scenario-{n:02}", "span.recorded", "ST01 Ghost span") for n in range(40)]
    [entry] = entries(change("2026-12-09T03:17:00+00:00", fixed=many))
    assert "Fixed ST01 Ghost span: 40 scenarios" in poster.build_post(entry, NOW).record["text"]

    # A zero width joiner sequence and combining marks at the cut: graphemes of many code points.
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    # q has no precomposed form with the acute, so NFC keeps two code points per grapheme.
    title = ("q\u0301" * 50) + family * 60
    [entry] = entries(change("2026-12-09T03:17:00+00:00", title=title, fixed=many))
    text = poster.build_post(entry, NOW).record["text"]
    # Bluesky counts graphemes, and a grapheme has at least one code point.
    assert len(text) <= 300
    assert len(text.encode("utf-8")) <= 3000
    assert text.endswith(LINK_TEXT)
    cut = text.split("\n")[0]
    assert cut.endswith(poster.ELLIPSIS)
    before = cut[-2]
    assert before not in poster.JOINERS and not unicodedata.combining(before)
    assert cut[:-1].endswith("\U0001f467")  # the last family is whole


def test_the_link_facet_counts_utf8_bytes():
    title = "Ünïcødé Lïb 🧪: ünï 1.0 fïxes 1 cell"
    [entry] = entries(change("2026-12-09T03:17:00+00:00", title=title))
    record = poster.build_post(entry, NOW).record
    [facet] = record["facets"]
    start, end = facet["index"]["byteStart"], facet["index"]["byteEnd"]
    raw = record["text"].encode("utf-8")
    assert raw[start:end].decode("utf-8") == LINK_TEXT
    assert start > record["text"].index(LINK_TEXT)  # bytes, not code points
    assert facet["features"] == [{"$type": "app.bsky.richtext.facet#link", "uri": entry.key}]
    assert record["embed"]["external"]["uri"] == entry.key


def test_feed_text_is_data():
    title = "Evil\u202e lib <b>&amp;</b>\n\n@someone https://example.org"
    [entry] = entries(change("2026-12-09T03:17:00+00:00", title=title))
    record = poster.build_post(entry, NOW).record
    first = record["text"].split("\n")[0]
    assert first == "Evil lib <b>&amp;</b> @someone https://example.org"
    # Only the facet the script made is a link: a mention or address in the text stays text.
    assert len(record["facets"]) == 1
    # XML 1.0 cannot carry a C0 control, so the feed never has one, but the cleaner drops it.
    assert poster.clean("a\x07b\x1b[31mc\u2066d") == "a b [31mc d"


def test_the_key_depends_on_the_entry_id_only():
    a = change("2026-12-09T03:17:00+00:00")
    b = dict(a, title="Another title", fixed=[item("openai/basic")])
    [ea], [eb] = entries(a), entries(b)
    assert ea.key == eb.key
    assert ea.key.startswith("https://plexito-de.github.io/spantruth/changes.html#e-")
    [other] = entries(change("2026-12-09T03:17:00+00:00", subject="openinference"))
    assert other.key != ea.key


def test_an_entry_already_posted_is_skipped():
    first, second, third = (
        change("2026-12-09T03:17:00+00:00", subject="logfire"),
        change("2026-12-09T03:17:00+00:00", subject="openinference"),
        change("2026-12-09T03:17:00+00:00", subject="openllmetry"),
    )
    keys = {e.id: e.key for e in entries(first, second, third)}
    fake = FakeBluesky(
        [
            {
                "feed": [
                    own_post(keys[first["id"]]),
                    own_post(keys[second["id"]], where="facet"),
                    # A repost is somebody else's post, so it does not count.
                    {"post": own_post(keys[third["id"]])["post"], "reason": {"$type": "repost"}},
                ]
            }
        ]
    )
    posts, _ = run(watch.feed([first, second, third]), fake)
    assert [p.entry.id for p in posts] == [third["id"]]
    assert [r["embed"]["external"]["uri"] for r in fake.posted()] == [keys[third["id"]]]


def test_a_second_run_posts_nothing():
    xml = watch.feed([change("2026-12-09T03:17:00+00:00")])
    fake = FakeBluesky()
    run(xml, fake)
    [record] = fake.posted()
    again = FakeBluesky([{"feed": [{"post": {"record": record}}]}])
    posts, out = run(xml, again)
    assert posts == [] and again.posted() == []
    assert out.startswith("Nothing to post")


def test_the_cutoff_and_the_cap_post_the_oldest_new_entries():
    old = change("2026-12-08T23:59:59+00:00", subject="old")
    new = [change(f"2026-12-{d:02}T03:17:00+00:00", subject=f"s{d}") for d in (13, 10, 12, 11)]
    fake = FakeBluesky()
    posts, _ = run(watch.feed([old, *new]), fake, limit=3)
    assert [p.entry.updated.day for p in posts] == [10, 11, 12]
    assert len(fake.posted()) == 3
    assert all("old" not in p.entry.id for p in posts)


def test_an_entry_at_the_cutoff_is_not_new():
    fake = FakeBluesky()
    posts, _ = run(watch.feed([change("2026-12-09T00:00:00+00:00")]), fake)
    assert posts == []


def test_the_author_feed_is_read_back_to_the_cutoff():
    xml = watch.feed([change("2026-12-09T03:17:00+00:00")])
    [entry] = poster.parse_feed(xml)
    pages = [
        {"feed": [own_post("https://example.org/a", "2026-12-20T00:00:00Z")], "cursor": "p2"},
        {"feed": [own_post(entry.key, "2026-12-09T04:00:00Z")], "cursor": "p3"},
        {"feed": [own_post("https://example.org/b", "2026-12-01T00:00:00Z")], "cursor": "p4"},
    ]
    fake = FakeBluesky(pages)
    posts, _ = run(xml, fake)
    assert posts == []
    reads = [url for url, _, _ in fake.calls if "getAuthorFeed" in url]
    assert len(reads) == 3  # the third page is older than the cutoff, so there is no fourth read
    assert "cursor=p2" in reads[1]


def test_an_author_feed_that_never_reaches_the_cutoff_stops_the_run():
    page = {"feed": [own_post("https://example.org/a", "2026-12-20T00:00:00Z")], "cursor": "more"}
    fake = FakeBluesky([page] * (poster.MAX_PAGES + 1))
    with pytest.raises(poster.PostError, match="more than"):
        run(watch.feed([change("2026-12-09T03:17:00+00:00")]), fake)
    assert fake.posted() == []


def test_a_dry_run_posts_nothing_and_needs_no_credentials():
    fake = FakeBluesky()
    posts, out = run(
        watch.feed([change("2026-12-09T03:17:00+00:00")]), fake, dry_run=True, password=None
    )
    assert len(posts) == 1
    assert [url for url, _, _ in fake.calls if "getAuthorFeed" not in url] == []
    assert "Dry run: would post 1 of 1 entries." in out
    assert posts[0].entry.key in out


def test_a_live_run_logs_in_once_and_posts_as_the_account():
    fake = FakeBluesky()
    xml = watch.feed([change(f"2026-12-1{n}T03:17:00+00:00", subject=f"s{n}") for n in (0, 1)])
    _, out = run(xml, fake)
    sessions = [body for url, body, _ in fake.calls if url.endswith("createSession")]
    assert sessions == [{"identifier": "spantruth.bsky.social", "password": "app-password"}]
    creates = [(body, token) for url, body, token in fake.calls if url.endswith("createRecord")]
    assert [token for _, token in creates] == ["jwt", "jwt"]
    assert {body["repo"] for body, _ in creates} == {"did:plc:spantruth"}
    assert {body["collection"] for body, _ in creates} == {"app.bsky.feed.post"}
    assert fake.posted()[0]["createdAt"] == "2026-12-10T03:40:00.000Z"
    assert "app-password" not in out


def recent(hours):
    """An entry time relative to the real clock, which main() reads."""
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")


def test_main_fails_without_a_password(monkeypatch, capsys):
    monkeypatch.delenv("BLUESKY_APP_PASSWORD", raising=False)
    monkeypatch.setattr(poster, "read_feed", lambda source: watch.feed([change(recent(1))]))
    fake = FakeBluesky()
    monkeypatch.setattr(poster, "http_json", fake)
    since = ["--since", "2000-01-01T00:00:00Z"]
    assert poster.main(since) == 1
    assert "BLUESKY_APP_PASSWORD is not set" in capsys.readouterr().err
    assert fake.posted() == []
    assert poster.main(["--dry-run", *since]) == 0
    assert "Dry run: would post 1 of 1 entries." in capsys.readouterr().out


def test_main_never_posts_an_entry_older_than_the_age_limit(monkeypatch, capsys):
    feed = watch.feed([change(recent(15 * 24), subject="old"), change(recent(13 * 24))])
    monkeypatch.setattr(poster, "read_feed", lambda source: feed)
    fake = FakeBluesky()
    monkeypatch.setattr(poster, "http_json", fake)
    assert poster.main(["--dry-run", "--since", "2000-01-01T00:00:00Z"]) == 0
    out = capsys.readouterr().out
    assert "Dry run: would post 1 of 2 entries." in out
    assert "/old" not in out


def test_a_failed_login_posts_nothing():
    fake = FakeBluesky()

    def refuse(url, body, token):
        if url.endswith("createSession"):
            raise poster.PostError("createSession answered 401: AuthenticationRequired")
        return fake(url, body, token)

    with pytest.raises(poster.PostError, match="401"):
        run(watch.feed([change("2026-12-09T03:17:00+00:00")]), refuse)
    assert fake.posted() == []


def test_a_failure_mid_run_keeps_the_posts_before_it_and_the_next_run_skips_them():
    xml = watch.feed([change(f"2026-12-1{n}T03:17:00+00:00", subject=f"s{n}") for n in (0, 1)])
    fake = FakeBluesky()

    def second_fails(url, body, token):
        if url.endswith("createRecord") and fake.posted():
            raise poster.PostError("createRecord answered 502: UpstreamFailure")
        return fake(url, body, token)

    with pytest.raises(poster.PostError, match="502"):
        run(xml, second_fails)
    [first] = fake.posted()
    again = FakeBluesky([{"feed": [{"post": {"record": first}}]}])
    posts, _ = run(xml, again)
    assert [p.entry.id.rsplit("/", 1)[1] for p in posts] == ["s1"]


def test_a_card_with_media_counts_as_a_link():
    record = {
        "embed": {
            "$type": "app.bsky.embed.recordWithMedia",
            "media": {"$type": "app.bsky.embed.external", "external": {"uri": "https://a.example"}},
        }
    }
    assert poster.links(record) == {"https://a.example"}


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        ("not xml", "not XML"),
        ("<rss/>", "not Atom"),
        (
            '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>t</title></entry></feed>',
            "no id, updated",
        ),
    ],
)
def test_a_broken_feed_is_an_error(xml, message):
    with pytest.raises(poster.PostError, match=message):
        poster.parse_feed(xml)


def test_a_cutoff_without_a_zone_is_an_error(monkeypatch, capsys):
    def no_network(source):
        raise AssertionError("a wrong argument must fail before the feed is read")

    monkeypatch.setattr(poster, "read_feed", no_network)
    assert poster.main(["--dry-run", "--since", "2026-12-09T00:00:00"]) == 1
    assert "no zone" in capsys.readouterr().err


def test_an_http_error_names_the_endpoint_and_never_the_password(monkeypatch):
    def refuse(request, timeout):
        assert b"secret-password" in request.data
        raise urllib.error.HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            Message(),
            io.BytesIO(b'{"error":"AuthenticationRequired","message":"Invalid password"}'),
        )

    monkeypatch.setattr(poster.urllib.request, "urlopen", refuse)
    with pytest.raises(poster.PostError) as raised:
        poster.http_json(
            f"{poster.SERVICE}/xrpc/com.atproto.server.createSession",
            {"identifier": "spantruth.bsky.social", "password": "secret-password"},
            None,
        )
    message = str(raised.value)
    assert "createSession answered 401: AuthenticationRequired: Invalid password" in message
    assert "secret-password" not in message
