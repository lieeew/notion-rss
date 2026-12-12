import logging

from feed import get_new_feed_items
from notion import add_feed_item_to_notion, delete_old_unread_feed_items_from_notion
from parser import html_to_notion_blocks

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)
logger = logging.getLogger(__name__)


def main():
    """Main entry point for the Notion Feeder application."""
    feed_items = get_new_feed_items()
    logger.info("Fetched %d new feed items", len(feed_items))

    success, failed = 0, 0
    for item in feed_items:
        notion_item = {
            "title": item.get("title", ""),
            "link": item.get("link", ""),
            "tags": item.get("tags", []),
            "content": html_to_notion_blocks(
                item.get("content", ""), base_url=item.get("link", "")
            ),
        }
        if add_feed_item_to_notion(notion_item):
            success += 1
        else:
            failed += 1

    logger.info("Notion write complete: %d success, %d failed", success, failed)

    delete_old_unread_feed_items_from_notion()


if __name__ == "__main__":
    main()
