import unittest

from parser import (
    NOTION_MAX_RICH_TEXT_ITEMS,
    NOTION_MAX_TEXT_LENGTH,
    html_to_notion_blocks,
)


class TestHtmlToNotionBlocks(unittest.TestCase):
    def test_headings_and_inline_formatting(self):
        html = """
        <h1>Main <em>Title</em></h1>
        <h2>Section 2</h2>
        <h4>Deep Heading</h4>
        <p>Hello <strong>bold</strong>, <em>italic</em>, <code>inline()</code>,
        <del>old</del>, and <a href="/docs">a link</a>.</p>
        """
        blocks = html_to_notion_blocks(html, base_url="https://example.com/blog/post")

        self.assertEqual([b["type"] for b in blocks], ["heading_1", "heading_2", "heading_3", "paragraph"])
        # Heading 1 preserves inline italic
        h1_rt = blocks[0]["heading_1"]["rich_text"]
        self.assertEqual(h1_rt[0]["text"]["content"], "Main ")
        self.assertEqual(h1_rt[1]["text"]["content"], "Title")
        self.assertTrue(h1_rt[1]["annotations"]["italic"])

        # Paragraph preserves all inline annotations and normalized relative link
        p_rt = blocks[3]["paragraph"]["rich_text"]
        by_text = {entry["text"]["content"]: entry for entry in p_rt}
        self.assertTrue(by_text["bold"]["annotations"]["bold"])
        self.assertTrue(by_text["italic"]["annotations"]["italic"])
        self.assertTrue(by_text["inline()"]["annotations"]["code"])
        self.assertTrue(by_text["old"]["annotations"]["strikethrough"])
        self.assertEqual(by_text["a link"]["text"]["link"]["url"], "https://example.com/docs")

    def test_code_block_language_and_splitting(self):
        long_line = "x = 1\n" * 500  # > 2000 chars
        html = f'<pre><code class="language-py">{long_line}</code></pre>'
        blocks = html_to_notion_blocks(html)

        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "code")
        self.assertEqual(blocks[0]["code"]["language"], "python")
        rt = blocks[0]["code"]["rich_text"]
        self.assertGreater(len(rt), 1)
        self.assertTrue(all(len(item["text"]["content"]) <= NOTION_MAX_TEXT_LENGTH for item in rt))
        self.assertEqual("".join(item["text"]["content"] for item in rt), long_line.strip("\r\n"))

    def test_unknown_code_language_falls_back_to_plain_text(self):
        html = '<pre><code class="language-unknownlang">hello world</code></pre>'
        blocks = html_to_notion_blocks(html)
        self.assertEqual(blocks[0]["code"]["language"], "plain text")

    def test_blockquote_and_divider(self):
        html = """
        <blockquote><p>First line</p><p>Second <strong>line</strong></p></blockquote>
        <hr/>
        """
        blocks = html_to_notion_blocks(html)
        self.assertEqual([b["type"] for b in blocks], ["quote", "divider"])
        quote_text = "".join(e["text"]["content"] for e in blocks[0]["quote"]["rich_text"])
        self.assertEqual(quote_text, "First line\nSecond line")

    def test_lists_and_nested_lists(self):
        html = """
        <ul>
            <li>Parent item
                <ol>
                    <li>Child 1</li>
                    <li>Child 2</li>
                </ol>
            </li>
            <li>Second item</li>
        </ul>
        """
        blocks = html_to_notion_blocks(html)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0]["type"], "bulleted_list_item")
        children = blocks[0]["bulleted_list_item"]["children"]
        self.assertEqual([c["type"] for c in children], ["numbered_list_item", "numbered_list_item"])
        self.assertEqual(children[0]["numbered_list_item"]["rich_text"][0]["text"]["content"], "Child 1")

    def test_images_figure_and_tracking_pixel_filtering(self):
        html = """
        <figure>
            <img src="/img/diagram.png" alt="fallback alt" />
            <figcaption>Architecture diagram</figcaption>
        </figure>
        <p>Before <img src="https://cdn.example.com/photo.jpg" alt="Photo" /> After</p>
        <img src="https://feeds.feedburner.com/~r/blog/~4/abc" width="1" height="1" />
        <img src="https://example.com/pixel.gif" width="1" height="1" />
        <img src="data:image/png;base64,iVBORw0KGgo=" />
        <img src="https://example.com/hidden.png" style="display: none" />
        """
        blocks = html_to_notion_blocks(html, base_url="https://example.com/posts/1")

        types = [b["type"] for b in blocks]
        self.assertEqual(types, ["image", "paragraph", "image", "paragraph"])
        self.assertEqual(blocks[0]["image"]["external"]["url"], "https://example.com/img/diagram.png")
        self.assertEqual(blocks[0]["image"]["caption"][0]["text"]["content"], "Architecture diagram")
        self.assertEqual(blocks[2]["image"]["external"]["url"], "https://cdn.example.com/photo.jpg")
        self.assertEqual(blocks[2]["image"]["caption"][0]["text"]["content"], "Photo")

    def test_noise_removal(self):
        html = """
        <!-- HTML comment -->
        <script>alert('xss')</script>
        <style>.foo { color: red; }</style>
        <div style="display:none">Hidden ad</div>
        <p>Visible content</p>
        """
        blocks = html_to_notion_blocks(html)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["paragraph"]["rich_text"][0]["text"]["content"], "Visible content")

    def test_table_conversion(self):
        html = """
        <table>
            <thead><tr><th>Name</th><th>Score</th></tr></thead>
            <tbody>
                <tr><td>Alpha</td><td>95</td></tr>
                <tr><td>Beta</td></tr>
            </tbody>
        </table>
        """
        blocks = html_to_notion_blocks(html)
        self.assertEqual(len(blocks), 1)
        table = blocks[0]["table"]
        self.assertEqual(table["table_width"], 2)
        self.assertTrue(table["has_column_header"])
        self.assertEqual(len(table["children"]), 3)
        # Missing cell padded to table_width
        self.assertEqual(len(table["children"][2]["table_row"]["cells"]), 2)
        self.assertEqual(table["children"][2]["table_row"]["cells"][1], [])

    def test_long_paragraph_does_not_truncate(self):
        text = "A" * 4500
        blocks = html_to_notion_blocks(f"<p>{text}</p>")
        self.assertEqual(len(blocks), 1)
        rt = blocks[0]["paragraph"]["rich_text"]
        self.assertEqual(len(rt), 3)
        self.assertEqual("".join(item["text"]["content"] for item in rt), text)

    def test_many_inline_segments_split_across_blocks(self):
        # 120 distinct alternating bold/plain spans -> > 100 rich_text items
        spans = "".join(f"<strong>b{i}</strong> p{i} " for i in range(60))
        blocks = html_to_notion_blocks(f"<p>{spans}</p>")
        self.assertGreater(len(blocks), 1)
        for block in blocks:
            self.assertLessEqual(len(block["paragraph"]["rich_text"]), NOTION_MAX_RICH_TEXT_ITEMS)

    def test_hnrss_html_and_plain_text_links(self):
        hn_html = """
        <p>Article URL: <a href="https://example.org/post">https://example.org/post</a></p>
        <p>Comments URL: <a href="https://news.ycombinator.com/item?id=12345">https://news.ycombinator.com/item?id=12345</a></p>
        <p>Points: 256</p>
        <p># Comments: 89</p>
        """
        blocks = html_to_notion_blocks(hn_html)
        self.assertEqual(len(blocks), 4)
        comments_rt = blocks[1]["paragraph"]["rich_text"]
        self.assertEqual(comments_rt[1]["text"]["link"]["url"], "https://news.ycombinator.com/item?id=12345")

        plain = "Comments URL: <https://news.ycombinator.com/item?id=99999>\n\nVisit https://example.com."
        plain_blocks = html_to_notion_blocks(plain)
        self.assertEqual(len(plain_blocks), 2)
        self.assertEqual(
            plain_blocks[0]["paragraph"]["rich_text"][1]["text"]["link"]["url"],
            "https://news.ycombinator.com/item?id=99999",
        )
        self.assertEqual(
            plain_blocks[1]["paragraph"]["rich_text"][1]["text"]["link"]["url"],
            "https://example.com",
        )

        mixed_html = "<p>Comments URL: <https://news.ycombinator.com/item?id=42&p=1></p>"
        mixed_blocks = html_to_notion_blocks(mixed_html)
        self.assertEqual(len(mixed_blocks), 1)
        self.assertEqual(
            mixed_blocks[0]["paragraph"]["rich_text"][1]["text"]["link"]["url"],
            "https://news.ycombinator.com/item?id=42&p=1",
        )


if __name__ == "__main__":
    unittest.main()
