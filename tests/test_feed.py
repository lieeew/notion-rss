import calendar
import time
import unittest

from feed import (
    _enrich_hn_content,
    _extract_content,
    _extract_tags,
    _is_hn_item,
    _parse_struct_time_to_timestamp,
)


class TestFeedLogic(unittest.TestCase):
    def test_parse_struct_time_uses_utc(self):
        utc_struct = time.gmtime(1700000000)
        self.assertEqual(_parse_struct_time_to_timestamp(utc_struct), float(calendar.timegm(utc_struct)))
        self.assertEqual(_parse_struct_time_to_timestamp(None), 0.0)

    def test_extract_content_prefers_html_and_longer_body(self):
        item = {
            "content": [
                {"type": "text/plain", "value": "Short plain text"},
                {"type": "text/html", "value": "<p>Full rich HTML article body</p>"},
            ],
            "summary": "<p>Brief summary</p>",
        }
        self.assertEqual(_extract_content(item), "<p>Full rich HTML article body</p>")

    def test_extract_content_falls_back_to_summary(self):
        item = {"content": [{"type": "text/html", "value": "   "}], "summary": "<p>Summary text</p>"}
        self.assertEqual(_extract_content(item), "<p>Summary text</p>")

    def test_hn_detection_sources(self):
        self.assertTrue(_is_hn_item({}, feed_url="https://hnrss.org/frontpage"))
        self.assertTrue(_is_hn_item({}, feed_url="https://news.ycombinator.com/rss"))
        self.assertTrue(_is_hn_item({}, feed_url="https://rsshub.app/hackernews/best"))
        self.assertTrue(_is_hn_item({}, feed_url="https://custom.example/rss", feed_title="Hacker News Frontpage"))
        self.assertTrue(_is_hn_item({}, feed_url="https://custom.example/rss", feed_title="HN Daily"))
        self.assertTrue(
            _is_hn_item(
                {"comments": "https://news.ycombinator.com/item?id=424242"},
                feed_url="https://custom.example/rss",
            )
        )
        self.assertTrue(
            _is_hn_item(
                {},
                feed_url="https://custom.example/rss",
                content='<a href="https://news.ycombinator.com/item?id=123">Comments</a>',
            )
        )
        # Regular blog (including YC blog) should NOT be tagged as HN
        self.assertFalse(_is_hn_item({"link": "https://www.ycombinator.com/blog/post"}, feed_url="https://www.ycombinator.com/blog/rss", feed_title="YC Blog"))
        self.assertFalse(_is_hn_item({"link": "https://simonwillison.net/2026/"}, feed_url="https://simonwillison.net/atom/everything/", feed_title="Simon Willison"))

    def test_extract_tags_for_hn_and_subtypes(self):
        cases = [
            ("SQLite in Production", ["HN"]),
            ("Show HN: My Local RSS Reader", ["HN", "Show HN"]),
            ("show hn: lowercase prefix", ["HN", "Show HN"]),
            ("Ask HN: Best books on compilers?", ["HN", "Ask HN"]),
            ("Launch HN: Acme (YC S26) – Fast DB", ["HN", "Launch HN"]),
            ("Tell HN: Thank you community", ["HN", "Tell HN"]),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                tags = _extract_tags({"title": title}, feed_url="https://hnrss.org/frontpage")
                self.assertEqual(tags, expected)

        self.assertEqual(
            _extract_tags({"title": "Show HN: Not from HN"}, feed_url="https://blog.example.com/rss", feed_title="Tech Blog"),
            [],
        )

    def test_enrich_hn_content_appends_missing_comments_link(self):
        item = {"comments": "https://news.ycombinator.com/item?id=777"}
        enriched = _enrich_hn_content("<p>Body</p>", item, is_hn=True)
        self.assertIn("https://news.ycombinator.com/item?id=777", enriched)

        # Does not duplicate if already present
        already = '<p>Comments URL: <a href="https://news.ycombinator.com/item?id=777">link</a></p>'
        self.assertEqual(_enrich_hn_content(already, item, is_hn=True), already)

        # Does not touch non-HN items
        self.assertEqual(_enrich_hn_content("<p>Body</p>", item, is_hn=False), "<p>Body</p>")


if __name__ == "__main__":
    unittest.main()
