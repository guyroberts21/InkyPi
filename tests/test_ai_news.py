import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from plugins.ai_news.ai_news import (  # noqa: E402
    MAX_ENTRIES_PER_FEED, clean_title, day_label, parse_count, parse_feed, pick_headlines,
)

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)


def item(title, hours_ago, source="A", link=None):
    return {"title": title, "source": source, "link": link or f"https://x/{title}",
            "published": NOW - timedelta(hours=hours_ago)}


def titles(items):
    return [i["title"] for i in items]


def test_one_busy_source_does_not_crowd_out_others():
    busy = [item("a1", 1), item("a2", 2), item("a3", 3)]
    quiet = [item("b1", 50, "B")]
    assert titles(pick_headlines([busy, quiet], 2, NOW, set())) == ["a1", "b1"]


def test_fills_from_same_source_when_others_are_empty():
    assert titles(pick_headlines([[item("a1", 1), item("a2", 2)], []], 2, NOW, set())) == ["a1", "a2"]


def test_skips_old_future_and_already_seen_stories():
    seen = set()
    pick_headlines([[item("dup", 1, link="https://x/same")]], 1, NOW, seen)
    items = [item("other title", 1, link="https://x/same"), item("old", 24 * 8), item("future", -5), item("ok", 9)]
    assert titles(pick_headlines([items], 3, NOW, seen)) == ["ok"]


def test_parse_feed_trims_long_feeds():
    entry = "<item><title>T{}</title><link>https://x/{}</link><pubDate>Fri, 09 Jan 2026 10:00:00 GMT</pubDate></item>"
    rss = "<rss version='2.0'><channel>" + "".join(entry.format(i, i) for i in range(50)) + "</channel></rss>"
    items = parse_feed("A", rss.encode())
    assert len(items) == MAX_ENTRIES_PER_FEED
    assert items[0]["published"] == datetime(2026, 1, 9, 10, tzinfo=timezone.utc)


def test_clean_title():
    assert clean_title("Show HN: <b>Tom &amp; Co</b>\n tool") == "Tom & Co tool"


def test_parse_count():
    assert [parse_count(v) for v in ("0", "3", "99", None, "x")] == [0, 3, 3, 2, 2]


def test_day_label_uses_device_timezone():
    published = datetime(2026, 1, 10, 2, 0, tzinfo=timezone.utc)
    assert day_label(published, NOW, pytz.utc) == "Today"
    assert day_label(published, NOW, pytz.timezone("America/New_York")) == "Yesterday"
