import calendar
import html
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import feedparser
import requests
from dotenv import load_dotenv

from network import request_with_retries
from notion import get_existing_items_since, get_feed_urls_from_notion

load_dotenv()

logger = logging.getLogger(__name__)
RUN_FREQUENCY = int(os.getenv("RUN_FREQUENCY", "86400"))
_MAX_FETCH_WORKERS = 5
_RSS_TIMEOUT = 20
_RSS_RETRIES = 2
_RSS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": (
        "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
        "text/xml;q=0.8, */*;q=0.5"
    ),
}

_HN_HOSTS = ("news.ycombinator.com", "hnrss.org")
_HN_TITLE_RE = re.compile(r"\b(?:hacker\s*news|hn)\b", re.IGNORECASE)
_HN_PREFIX_TAGS = (
    (re.compile(r"^show\s+hn(?:\s*:|\s+)", re.IGNORECASE), "Show HN"),
    (re.compile(r"^ask\s+hn(?:\s*:|\s+)", re.IGNORECASE), "Ask HN"),
    (re.compile(r"^launch\s+hn(?:\s*:|\s+)", re.IGNORECASE), "Launch HN"),
    (re.compile(r"^tell\s+hn(?:\s*:|\s+)", re.IGNORECASE), "Tell HN"),
)


def _parse_struct_time_to_timestamp(st) -> float:
    """Convert feedparser's UTC struct_time to a UTC Unix timestamp."""
    if st:
        return float(calendar.timegm(st))
    return 0.0


def _extract_content(item) -> str:
    """Extract the richest available HTML/text content from a feed item."""
    candidates: list[tuple[int, int, str]] = []

    for entry in item.get("content", []) or []:
        value = (entry.get("value") or "").strip()
        if not value:
            continue
        content_type = (entry.get("type") or "").lower()
        is_html = int("html" in content_type)
        candidates.append((is_html, len(value), value))

    summary = (item.get("summary") or "").strip()
    if summary:
        summary_detail = item.get("summary_detail") or {}
        summary_type = (summary_detail.get("type") or "").lower()
        is_html = int("html" in summary_type or "<" in summary)
        candidates.append((is_html, len(summary), summary))

    if not candidates:
        return ""

    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    return candidates[0][2]


def _is_hn_url(url: str) -> bool:
    """Return True if the URL points to a Hacker News site or HN RSS feed."""
    if not url:
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if any(host == h or host.endswith(f".{h}") for h in _HN_HOSTS):
        return True
    return "/hackernews" in parsed.path.lower()


def _is_hn_item(
    item,
    feed_url: str = "",
    feed_title: str = "",
    content: str = "",
) -> bool:
    """Detect whether an RSS item originates from Hacker News."""
    if _is_hn_url(feed_url):
        return True
    if feed_title and _HN_TITLE_RE.search(feed_title):
        return True
    if _is_hn_url(item.get("link", "")) or _is_hn_url(item.get("comments", "")):
        return True
    if content and "news.ycombinator.com/item?id=" in content.lower():
        return True
    return False


def _extract_tags(
    item,
    feed_url: str = "",
    feed_title: str = "",
    content: str = "",
) -> list[str]:
    """Generate Notion multi-select tags for a feed item (special tags for HN)."""
    if not _is_hn_item(item, feed_url=feed_url, feed_title=feed_title, content=content):
        return []

    tags = ["HN"]
    title = (item.get("title") or "").strip()
    for pattern, tag_name in _HN_PREFIX_TAGS:
        if pattern.match(title):
            tags.append(tag_name)
            break
    return tags


def _enrich_hn_content(content: str, item, is_hn: bool) -> str:
    """Ensure HN items retain a clickable Hacker News comments link when available."""
    if not is_hn:
        return content

    comments_url = (item.get("comments") or "").strip()
    if not comments_url or comments_url in content:
        return content

    escaped_url = html.escape(comments_url, quote=True)
    comments_block = f'<p>HN Comments: <a href="{escaped_url}">{escaped_url}</a></p>'
    return f"{content}\n{comments_block}" if content else comments_block


def _get_new_feed_items_from(
    feed_url: str,
    existing_titles: set[str],
    existing_links: set[str],
    feed_title: str = "",
) -> list[dict]:
    """Fetch and filter new items from a single RSS feed."""
    try:
        response = request_with_retries(
            "GET",
            feed_url,
            timeout=_RSS_TIMEOUT,
            max_retries=_RSS_RETRIES,
            headers=_RSS_HEADERS,
            operation_name=f"fetch rss {feed_url}",
        )
    except requests.exceptions.RequestException as err:
        logger.warning("Failed to fetch feed %s: %s", feed_url, err)
        return []

    try:
        rss = feedparser.parse(response.content)
    except Exception as err:
        logger.error("Error parsing feed %s: %s", feed_url, err)
        return []

    resolved_feed_title = feed_title or (rss.feed.get("title", "") if getattr(rss, "feed", None) else "")
    current_time = time.time()

    new_items: list[dict] = []
    for item in rss.entries:
        pub_date = item.get("published_parsed") or item.get("updated_parsed")
        if not pub_date:
            continue

        blog_published_time = _parse_struct_time_to_timestamp(pub_date)
        if (current_time - blog_published_time) >= RUN_FREQUENCY:
            continue

        title = (item.get("title") or "").strip()
        link = (item.get("link") or "").strip()

        if title in existing_titles or link in existing_links:
            continue

        content = _extract_content(item)
        tags = _extract_tags(
            item,
            feed_url=feed_url,
            feed_title=resolved_feed_title,
            content=content,
        )
        content = _enrich_hn_content(content, item, is_hn=bool(tags))

        new_items.append(
            {
                "title": title,
                "link": link,
                "content": content,
                "tags": tags,
                "published_parsed": pub_date,
            }
        )

    return new_items


def get_new_feed_items() -> list[dict]:
    """Fetch new items from all enabled RSS feeds concurrently."""
    feeds = get_feed_urls_from_notion()
    existing_titles, existing_links = get_existing_items_since(days=5)

    valid_feeds = [
        (f["feedUrl"], f.get("title", "")) for f in feeds if f.get("feedUrl")
    ]
    all_new_feed_items: list[dict] = []

    with ThreadPoolExecutor(max_workers=_MAX_FETCH_WORKERS) as executor:
        futures = {
            executor.submit(
                _get_new_feed_items_from,
                url,
                existing_titles,
                existing_links,
                title,
            ): url
            for url, title in valid_feeds
        }
        for future in as_completed(futures):
            try:
                all_new_feed_items.extend(future.result())
            except Exception as err:
                logger.error("Error fetching feed %s: %s", futures[future], err)

    all_new_feed_items.sort(
        key=lambda x: _parse_struct_time_to_timestamp(x.get("published_parsed"))
    )

    return all_new_feed_items
