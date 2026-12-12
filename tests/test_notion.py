import unittest
from unittest.mock import MagicMock, patch

import requests

import notion


class TestNotionWriter(unittest.TestCase):
    @patch("notion._notion_request")
    def test_add_feed_item_with_tags(self, mock_req):
        resp = MagicMock()
        resp.json.return_value = {"id": "page-123"}
        mock_req.return_value = resp

        ok = notion.add_feed_item_to_notion(
            {
                "title": "Show HN: Cool Project",
                "link": "https://example.com/cool",
                "tags": ["HN", "Show HN"],
                "content": [{"type": "paragraph", "paragraph": {"rich_text": []}}],
            }
        )

        self.assertTrue(ok)
        mock_req.assert_called_once()
        payload = mock_req.call_args.kwargs["json"]
        self.assertEqual(
            payload["properties"]["Tags"],
            {"multi_select": [{"name": "HN"}, {"name": "Show HN"}]},
        )
        self.assertEqual(payload["properties"]["Link"], {"url": "https://example.com/cool"})

    @patch("notion._notion_request")
    def test_add_feed_item_without_tags_omits_tags_property(self, mock_req):
        resp = MagicMock()
        resp.json.return_value = {"id": "page-456"}
        mock_req.return_value = resp

        ok = notion.add_feed_item_to_notion(
            {
                "title": "Regular Article",
                "link": "",
                "tags": [],
                "content": [],
            }
        )

        self.assertTrue(ok)
        payload = mock_req.call_args.kwargs["json"]
        self.assertNotIn("Tags", payload["properties"])
        self.assertEqual(payload["properties"]["Link"], {"url": None})

    @patch("notion._notion_request")
    def test_400_fallback_preserves_tags(self, mock_req):
        bad_resp = MagicMock()
        bad_resp.status_code = 400
        bad_resp.text = "Invalid block"
        err = requests.exceptions.HTTPError("400 Bad Request", response=bad_resp)

        ok_resp = MagicMock()
        ok_resp.json.return_value = {"id": "page-fallback"}
        mock_req.side_effect = [err, ok_resp]

        ok = notion.add_feed_item_to_notion(
            {
                "title": "Ask HN: Something",
                "link": "https://news.ycombinator.com/item?id=1",
                "tags": ["HN", "Ask HN"],
                "content": [{"type": "paragraph", "paragraph": {"rich_text": []}}],
            }
        )

        self.assertTrue(ok)
        self.assertEqual(mock_req.call_count, 2)
        fallback_payload = mock_req.call_args_list[1].kwargs["json"]
        self.assertEqual(fallback_payload["children"], [])
        self.assertEqual(
            fallback_payload["properties"]["Tags"],
            {"multi_select": [{"name": "HN"}, {"name": "Ask HN"}]},
        )


if __name__ == "__main__":
    unittest.main()
