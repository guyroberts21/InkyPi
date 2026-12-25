from plugins.base_plugin.base_plugin import BasePlugin
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
import calendar
import html
import logging
import re

import feedparser
import pytz
import requests

logger = logging.getLogger(__name__)

# Edit this to change where headlines come from. None of these need an API key.
SECTIONS = [
    {
        "id": "ai",
        "label": "AI",
        "feeds": [
            ("The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
            ("Ars Technica", "https://arstechnica.com/ai/feed/"),
            ("Hacker News", "https://hnrss.org/newest?q=AI&points=150"),
        ],
    },
    {
        "id": "security",
        "label": "Security",
        "feeds": [
            ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews"),
            ("The Record", "https://therecord.media/feed"),
            ("Krebs on Security", "https://krebsonsecurity.com/feed/"),
        ],
    },
    {
        "id": "releases",
        "label": "New & cool",
        "feeds": [
            ("OpenAI", "https://openai.com/news/rss.xml"),
            ("Google DeepMind", "https://deepmind.google/blog/rss.xml"),
            ("Show HN", "https://hnrss.org/show?points=100"),
            ("Hugging Face", "https://huggingface.co/blog/feed.xml"),
        ],
    },
]

DEFAULT_COUNT = 2
MAX_COUNT = 3
MAX_AGE_DAYS = 7
MAX_ENTRIES_PER_FEED = 15
FONT_SIZES = {"small": 0.88, "normal": 1, "large": 1.12}


class AiNews(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        counts = {s["id"]: parse_count(settings.get(f"{s['id']}Count")) for s in SECTIONS}
        active = [s for s in SECTIONS if counts[s["id"]] > 0]
        if not active:
            raise RuntimeError("Choose at least one section to show.")

        now = datetime.now(timezone.utc)
        tz = pytz.timezone(device_config.get_config("timezone", default="America/New_York"))
        feeds = self.fetch_feeds([feed for s in active for feed in s["feeds"]])
        if all(items is None for items in feeds.values()):
            raise RuntimeError("Could not reach any news feeds. Check the network connection.")

        seen = set()
        sections = []
        for section in active:
            by_source = [feeds[url] or [] for _, url in section["feeds"]]
            items = pick_headlines(by_source, counts[section["id"]], now, seen)
            sections.append({
                "id": section["id"],
                "label": section["label"],
                "items": [{**i, "day": day_label(i["published"], now, tz)} for i in items],
            })

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        local_now = now.astimezone(tz)
        image = self.render_image(dimensions, "ai_news.html", "ai_news.css", {
            "title": settings.get("title") or "AI & Security",
            # No clock time here: an unchanged image lets InkyPi skip the e-ink refresh.
            "date": f"{local_now:%A} {local_now.day} {local_now:%B}",
            "sections": sections,
            "rows": sum(max(len(s["items"]), 1) for s in sections),
            "vertical": dimensions[1] > dimensions[0],
            "font_scale": FONT_SIZES.get(settings.get("fontSize"), 1),
            "plugin_settings": settings,
        })
        if image is None:
            raise RuntimeError("Failed to render the news page, please check the logs.")
        return image

    def fetch_feeds(self, feeds):
        """Return {url: items}, with None for feeds that failed."""
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = pool.map(lambda feed: fetch_feed(*feed), feeds)
            return {url: items for (_, url), items in zip(feeds, results)}


def parse_count(value):
    try:
        return min(max(int(value), 0), MAX_COUNT)
    except (TypeError, ValueError):
        return DEFAULT_COUNT


def fetch_feed(source, url):
    # One broken feed should never take the whole page down.
    try:
        resp = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        return parse_feed(source, resp.content)
    except Exception as e:
        logger.warning(f"Skipping {source} feed: {e}")
        return None


def parse_feed(source, content):
    items = []
    for entry in feedparser.parse(trim_feed(content)).entries:
        published = entry.get("published_parsed") or entry.get("updated_parsed")
        title = clean_title(entry.get("title", ""))
        if not published or not title:
            continue
        items.append({
            "source": source,
            "title": title,
            "link": entry.get("link", ""),
            "published": datetime.fromtimestamp(calendar.timegm(published), timezone.utc),
        })
    return items


def trim_feed(content):
    """Keep only the first entries: some feeds hold years of posts, slow to parse on a Pi Zero."""
    ends = [m for _, m in zip(range(MAX_ENTRIES_PER_FEED), re.finditer(rb"</(item|entry)>", content))]
    if len(ends) < MAX_ENTRIES_PER_FEED:
        return content
    closing = b"</feed>" if ends[-1].group(1) == b"entry" else b"</channel></rss>"
    return content[:ends[-1].end()] + closing


def clean_title(title):
    title = re.sub(r"<[^>]+>", "", html.unescape(title))
    title = re.sub(r"^(Show|Launch) HN:\s*", "", title.strip())
    return re.sub(r"\s+", " ", title)


def pick_headlines(by_source, count, now, seen):
    """Pick recent headlines, taking one per source before any source gets a second.

    `seen` is shared between sections so that a story only appears once.
    """
    oldest = now - timedelta(days=MAX_AGE_DAYS)
    recent = [
        sorted((i for i in items if oldest <= i["published"] <= now),
               key=lambda i: i["published"], reverse=True)
        for items in by_source
    ]
    picked = []
    for tier in zip_longest(*recent):
        for item in sorted(filter(None, tier), key=lambda i: i["published"], reverse=True):
            keys = {item["title"].lower(), item["link"] or item["title"].lower()}
            if len(picked) < count and not keys & seen:
                seen |= keys
                picked.append(item)
    return sorted(picked, key=lambda i: i["published"], reverse=True)


def day_label(published, now, tz):
    local = published.astimezone(tz)
    days = (now.astimezone(tz).date() - local.date()).days
    if days <= 0:
        return "Today"
    return "Yesterday" if days == 1 else f"{local:%a} {local.day} {local:%b}"
