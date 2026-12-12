import html
import logging
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

logger = logging.getLogger(__name__)

NOTION_MAX_TEXT_LENGTH = 2000
NOTION_MAX_URL_LENGTH = 2000
NOTION_MAX_RICH_TEXT_ITEMS = 100
NOTION_MAX_CHILDREN = 100

_ALLOWED_URL_SCHEMES = {"http", "https"}
_URL_RE = re.compile(r"<?(https?://[^\s<>]+)>?")
_ANGLE_URL_RE = re.compile(r"<(https?://[^<>\s]+)>")
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?/?>")
_WHITESPACE_RE = re.compile(r"[ \t\r\n]+")
_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.IGNORECASE
)
_TINY_STYLE_DIM_RE = re.compile(
    r"(?:^|;)\s*(?:width|height)\s*:\s*(?:0|1)(?:px)?\s*(?:;|$)", re.IGNORECASE
)
_LANG_CLASS_RE = re.compile(
    r"(?:^|[\s_-])(?:language|lang|highlight-source|brush)[:_-]\s*([a-z0-9#+.+-]+)",
    re.IGNORECASE,
)

_STRIP_TAGS = {
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "form",
    "button",
    "input",
    "select",
    "textarea",
    "template",
    "head",
    "meta",
    "link",
}

_CONTAINER_TAGS = {
    "div",
    "section",
    "article",
    "main",
    "header",
    "footer",
    "aside",
    "nav",
    "body",
    "html",
    "dl",
    "dd",
    "dt",
    "details",
    "summary",
    "center",
}

_BLOCK_TAGS = _CONTAINER_TAGS | {
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "pre",
    "blockquote",
    "ul",
    "ol",
    "li",
    "hr",
    "table",
    "figure",
    "figcaption",
}

_HEADING_MAP = {
    "h1": "heading_1",
    "h2": "heading_2",
    "h3": "heading_3",
    "h4": "heading_3",
    "h5": "heading_3",
    "h6": "heading_3",
}

_TRACKING_URL_PATTERNS = (
    "feeds.feedburner.com/~",
    "pixel.wp.com",
    "stats.wordpress.com",
    "pixel.quantserve.com",
    "b.scorecardresearch.com",
    "doubleclick.net",
    "1x1.gif",
    "1x1.png",
    "spacer.gif",
)

_NOTION_CODE_LANGUAGES = {
    "abap",
    "arduino",
    "bash",
    "basic",
    "c",
    "clojure",
    "coffeescript",
    "c++",
    "c#",
    "css",
    "dart",
    "diff",
    "docker",
    "elixir",
    "elm",
    "erlang",
    "flow",
    "fortran",
    "f#",
    "gherkin",
    "glsl",
    "go",
    "graphql",
    "groovy",
    "haskell",
    "html",
    "java",
    "javascript",
    "json",
    "julia",
    "kotlin",
    "latex",
    "less",
    "lisp",
    "livescript",
    "lua",
    "makefile",
    "markdown",
    "markup",
    "matlab",
    "mermaid",
    "nix",
    "objective-c",
    "ocaml",
    "pascal",
    "perl",
    "php",
    "plain text",
    "powershell",
    "prolog",
    "protobuf",
    "python",
    "r",
    "reason",
    "ruby",
    "rust",
    "sass",
    "scala",
    "scheme",
    "scss",
    "shell",
    "sql",
    "swift",
    "typescript",
    "vb.net",
    "verilog",
    "vhdl",
    "visual basic",
    "webassembly",
    "xml",
    "yaml",
}

_CODE_LANGUAGE_ALIASES = {
    "py": "python",
    "python3": "python",
    "js": "javascript",
    "jsx": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "sh": "shell",
    "zsh": "bash",
    "shellsession": "shell",
    "console": "shell",
    "yml": "yaml",
    "cpp": "c++",
    "cxx": "c++",
    "cc": "c++",
    "h": "c",
    "hpp": "c++",
    "cs": "c#",
    "csharp": "c#",
    "dockerfile": "docker",
    "rs": "rust",
    "rb": "ruby",
    "kt": "kotlin",
    "md": "markdown",
    "golang": "go",
    "objc": "objective-c",
    "objectivec": "objective-c",
    "ps1": "powershell",
    "pwsh": "powershell",
    "proto": "protobuf",
    "text": "plain text",
    "txt": "plain text",
    "plaintext": "plain text",
    "none": "plain text",
    "tex": "latex",
    "wasm": "webassembly",
    "vb": "visual basic",
}


@dataclass(frozen=True)
class _InlineStyle:
    bold: bool = False
    italic: bool = False
    code: bool = False
    strikethrough: bool = False
    link: str | None = None

    def with_updates(self, **kwargs) -> "_InlineStyle":
        return _InlineStyle(
            bold=kwargs.get("bold", self.bold),
            italic=kwargs.get("italic", self.italic),
            code=kwargs.get("code", self.code),
            strikethrough=kwargs.get("strikethrough", self.strikethrough),
            link=kwargs.get("link", self.link),
        )

    def to_annotations(self) -> dict[str, bool]:
        annotations: dict[str, bool] = {}
        if self.bold:
            annotations["bold"] = True
        if self.italic:
            annotations["italic"] = True
        if self.code:
            annotations["code"] = True
        if self.strikethrough:
            annotations["strikethrough"] = True
        return annotations


def _normalize_url(url: str | None, base_url: str = "") -> str | None:
    """Resolve a possibly relative URL into an absolute http(s) URL Notion accepts."""
    if not url:
        return None
    parts = url.strip().split()
    if not parts:
        return None

    absolute = urljoin(base_url, parts[0].strip("<>"))
    parsed = urlparse(absolute)
    if parsed.scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc:
        return None
    if len(absolute) > NOTION_MAX_URL_LENGTH:
        return None
    return absolute


def _parse_pixel_dim(value: str | None) -> int | None:
    if not value:
        return None
    cleaned = value.strip().lower().removesuffix("px").strip()
    if cleaned.isdigit():
        return int(cleaned)
    return None


def _is_hidden_tag(tag: Tag) -> bool:
    if tag.has_attr("hidden"):
        return True
    style = tag.get("style", "")
    return bool(style and _HIDDEN_STYLE_RE.search(str(style)))


def _is_tracking_image(tag: Tag, normalized_url: str | None) -> bool:
    if not normalized_url:
        return True

    width = _parse_pixel_dim(tag.get("width"))
    height = _parse_pixel_dim(tag.get("height"))
    if (width is not None and width <= 1) or (height is not None and height <= 1):
        return True

    style = str(tag.get("style", ""))
    if style and _TINY_STYLE_DIM_RE.search(style):
        return True

    lowered = normalized_url.lower()
    return any(pattern in lowered for pattern in _TRACKING_URL_PATTERNS)


def _extract_image_url(tag: Tag, base_url: str) -> str | None:
    for attr in ("src", "data-src", "data-original", "data-lazy-src"):
        candidate = tag.get(attr)
        if candidate:
            normalized = _normalize_url(str(candidate), base_url)
            if normalized and not _is_tracking_image(tag, normalized):
                return normalized
    return None


def _clean_soup(soup: BeautifulSoup) -> None:
    """Strip non-content tags, HTML comments, and hidden elements in place."""
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()

    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        if tag.name in _STRIP_TAGS or _is_hidden_tag(tag):
            tag.decompose()


def _split_text_chunks(text: str, max_len: int = NOTION_MAX_TEXT_LENGTH) -> list[str]:
    if not text:
        return []
    return [text[i : i + max_len] for i in range(0, len(text), max_len)]


def _make_rich_text_entries(text: str, style: _InlineStyle) -> list[dict]:
    entries: list[dict] = []
    annotations = style.to_annotations()
    for chunk in _split_text_chunks(text):
        text_obj: dict = {"content": chunk}
        if style.link:
            text_obj["link"] = {"url": style.link}
        entry: dict = {"type": "text", "text": text_obj}
        if annotations:
            entry["annotations"] = annotations.copy()
        entries.append(entry)
    return entries


def _linkify_segment(text: str, style: _InlineStyle) -> list[tuple[str, _InlineStyle]]:
    """Turn bare http(s) URLs in plain text segments into clickable rich text."""
    if style.link or style.code or "http" not in text:
        return [(text, style)]

    result: list[tuple[str, _InlineStyle]] = []
    last_end = 0

    for match in _URL_RE.finditer(text):
        raw_match = match.group(0)
        url_candidate = match.group(1)

        trailing = ""
        while url_candidate and url_candidate[-1] in ".,;:!?)]}":
            if url_candidate[-1] == ")" and url_candidate.count("(") >= url_candidate.count(")"):
                break
            trailing = url_candidate[-1] + trailing
            url_candidate = url_candidate[:-1]

        normalized = _normalize_url(url_candidate)
        if not normalized:
            continue

        if match.start() > last_end:
            result.append((text[last_end : match.start()], style))

        result.append((url_candidate, style.with_updates(link=normalized)))

        if trailing and not raw_match.endswith(">"):
            result.append((trailing, style))

        last_end = match.end()

    if last_end == 0:
        return [(text, style)]
    if last_end < len(text):
        result.append((text[last_end:], style))
    return result


def _finalize_segments(segments: list[tuple[str, _InlineStyle]]) -> list[dict]:
    """Merge, trim, linkify, and chunk inline segments into Notion rich_text items."""
    if not segments:
        return []

    expanded: list[tuple[str, _InlineStyle]] = []
    for text, style in segments:
        if not text:
            continue
        expanded.extend(_linkify_segment(text, style))

    merged: list[tuple[str, _InlineStyle]] = []
    for text, style in expanded:
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + text, style)
        else:
            merged.append((text, style))

    # Clean spaces immediately adjacent to explicit newlines
    cleaned: list[tuple[str, _InlineStyle]] = []
    for text, style in merged:
        text = re.sub(r" *\n *", "\n", text)
        if text:
            cleaned.append((text, style))

    # Strip leading whitespace from the first non-empty segment
    while cleaned:
        first_text, first_style = cleaned[0]
        stripped = first_text.lstrip()
        if stripped:
            cleaned[0] = (stripped, first_style)
            break
        cleaned.pop(0)

    # Strip trailing whitespace from the last non-empty segment
    while cleaned:
        last_text, last_style = cleaned[-1]
        stripped = last_text.rstrip()
        if stripped:
            cleaned[-1] = (stripped, last_style)
            break
        cleaned.pop()

    rich_text: list[dict] = []
    for text, style in cleaned:
        rich_text.extend(_make_rich_text_entries(text, style))
    return rich_text


def _make_text_blocks(block_type: str, rich_text: list[dict]) -> list[dict]:
    """Create one or more blocks, splitting when rich_text exceeds Notion's 100-item limit."""
    if not rich_text:
        return []
    blocks: list[dict] = []
    for i in range(0, len(rich_text), NOTION_MAX_RICH_TEXT_ITEMS):
        chunk = rich_text[i : i + NOTION_MAX_RICH_TEXT_ITEMS]
        blocks.append({"type": block_type, block_type: {"rich_text": chunk}})
    return blocks


def _make_image_block(url: str, caption_text: str = "") -> dict:
    image_obj: dict = {"type": "external", "external": {"url": url}}
    caption_clean = _WHITESPACE_RE.sub(" ", caption_text).strip()
    if caption_clean:
        image_obj["caption"] = _make_rich_text_entries(caption_clean, _InlineStyle())[:NOTION_MAX_RICH_TEXT_ITEMS]
    return {"type": "image", "image": image_obj}


def _detect_code_language(pre_tag: Tag) -> str:
    candidates: list[str] = []
    code_tag = pre_tag.find("code")
    for tag in (code_tag, pre_tag):
        if not tag:
            continue
        classes = tag.get("class") or []
        if isinstance(classes, str):
            classes = classes.split()
        for cls in classes:
            match = _LANG_CLASS_RE.search(cls)
            if match:
                candidates.append(match.group(1).lower())
            else:
                candidates.append(cls.lower())
        data_lang = tag.get("data-lang") or tag.get("data-language")
        if data_lang:
            candidates.append(str(data_lang).lower().strip())

    for cand in candidates:
        mapped = _CODE_LANGUAGE_ALIASES.get(cand, cand)
        if mapped in _NOTION_CODE_LANGUAGES:
            return mapped
    return "plain text"


def _make_code_blocks(pre_tag: Tag) -> list[dict]:
    raw_text = pre_tag.get_text()
    code_text = raw_text.strip("\r\n")
    if not code_text.strip():
        return []

    language = _detect_code_language(pre_tag)
    rich_text = _make_rich_text_entries(code_text, _InlineStyle())
    blocks: list[dict] = []
    for i in range(0, len(rich_text), NOTION_MAX_RICH_TEXT_ITEMS):
        chunk = rich_text[i : i + NOTION_MAX_RICH_TEXT_ITEMS]
        blocks.append(
            {
                "type": "code",
                "code": {
                    "rich_text": chunk,
                    "language": language,
                },
            }
        )
    return blocks


def _collect_inline_into(
    node,
    style: _InlineStyle,
    base_url: str,
    segments: list[tuple[str, _InlineStyle]],
    extra_blocks: list[dict] | None = None,
) -> None:
    """Recursively collect inline segments (and optional embedded images)."""
    if isinstance(node, NavigableString):
        if isinstance(node, Comment):
            return
        text = _WHITESPACE_RE.sub(" ", str(node))
        if text:
            segments.append((text, style))
        return

    if not isinstance(node, Tag):
        return

    name = node.name.lower()
    if name == "br":
        segments.append(("\n", style))
        return

    if name == "img":
        if extra_blocks is not None:
            img_url = _extract_image_url(node, base_url)
            if img_url:
                extra_blocks.append(_make_image_block(img_url, str(node.get("alt", ""))))
        return

    next_style = style
    if name in ("strong", "b"):
        next_style = style.with_updates(bold=True)
    elif name in ("em", "i"):
        next_style = style.with_updates(italic=True)
    elif name in ("code", "kbd", "samp"):
        next_style = style.with_updates(code=True)
    elif name in ("s", "del", "strike"):
        next_style = style.with_updates(strikethrough=True)
    elif name == "a":
        href = _normalize_url(node.get("href"), base_url)
        if href:
            next_style = style.with_updates(link=href)

    for child in node.children:
        _collect_inline_into(child, next_style, base_url, segments, extra_blocks)


def _convert_paragraph(tag: Tag, base_url: str) -> list[dict]:
    """Convert a paragraph tag, splitting out any embedded images cleanly."""
    blocks: list[dict] = []
    segments: list[tuple[str, _InlineStyle]] = []

    def flush_segments() -> None:
        nonlocal segments
        rich_text = _finalize_segments(segments)
        if rich_text:
            blocks.extend(_make_text_blocks("paragraph", rich_text))
        segments = []

    def walk(node, style: _InlineStyle) -> None:
        if isinstance(node, NavigableString):
            if not isinstance(node, Comment):
                text = _WHITESPACE_RE.sub(" ", str(node))
                if text:
                    segments.append((text, style))
            return

        if not isinstance(node, Tag):
            return

        name = node.name.lower()
        if name == "img":
            img_url = _extract_image_url(node, base_url)
            if img_url:
                flush_segments()
                blocks.append(_make_image_block(img_url, str(node.get("alt", ""))))
            return
        if name == "br":
            segments.append(("\n", style))
            return
        if name in _BLOCK_TAGS:
            flush_segments()
            blocks.extend(_convert_block_tag(node, base_url))
            return

        next_style = style
        if name in ("strong", "b"):
            next_style = style.with_updates(bold=True)
        elif name in ("em", "i"):
            next_style = style.with_updates(italic=True)
        elif name in ("code", "kbd", "samp"):
            next_style = style.with_updates(code=True)
        elif name in ("s", "del", "strike"):
            next_style = style.with_updates(strikethrough=True)
        elif name == "a":
            href = _normalize_url(node.get("href"), base_url)
            if href:
                next_style = style.with_updates(link=href)

        for child in node.children:
            walk(child, next_style)

    for child in tag.children:
        walk(child, _InlineStyle())
    flush_segments()
    return blocks


def _convert_figure(tag: Tag, base_url: str) -> list[dict]:
    caption_tag = tag.find("figcaption")
    caption_text = caption_tag.get_text(" ", strip=True) if caption_tag else ""
    images = tag.find_all("img")

    blocks: list[dict] = []
    for idx, img in enumerate(images):
        img_url = _extract_image_url(img, base_url)
        if img_url:
            cap = caption_text if idx == 0 and caption_text else str(img.get("alt", ""))
            blocks.append(_make_image_block(img_url, cap))

    if blocks:
        return blocks

    # Fallback if figure contains non-image content (e.g., code snippet or table)
    fallback_blocks: list[dict] = []
    for child in tag.children:
        if isinstance(child, Tag) and child.name.lower() == "figcaption":
            continue
        if isinstance(child, Tag):
            fallback_blocks.extend(_convert_block_tag(child, base_url))
    return fallback_blocks


def _convert_blockquote(tag: Tag, base_url: str) -> list[dict]:
    segments: list[tuple[str, _InlineStyle]] = []
    extra_blocks: list[dict] = []

    p_tags = tag.find_all("p", recursive=False)
    if p_tags:
        for idx, p in enumerate(p_tags):
            if idx > 0:
                segments.append(("\n", _InlineStyle()))
            _collect_inline_into(p, _InlineStyle(), base_url, segments, extra_blocks)
    else:
        for child in tag.children:
            _collect_inline_into(child, _InlineStyle(), base_url, segments, extra_blocks)

    blocks = _make_text_blocks("quote", _finalize_segments(segments))
    blocks.extend(extra_blocks)
    return blocks


def _convert_list(tag: Tag, base_url: str, depth: int = 0) -> list[dict]:
    list_type = "numbered_list_item" if tag.name.lower() == "ol" else "bulleted_list_item"
    blocks: list[dict] = []

    for li in tag.find_all("li", recursive=False):
        segments: list[tuple[str, _InlineStyle]] = []
        nested_blocks: list[dict] = []
        extra_images: list[dict] = []

        for child in li.children:
            if isinstance(child, Tag) and child.name.lower() in ("ul", "ol"):
                nested_blocks.extend(_convert_list(child, base_url, depth=depth + 1))
            elif isinstance(child, Tag) and child.name.lower() == "p":
                if segments:
                    segments.append(("\n", _InlineStyle()))
                _collect_inline_into(child, _InlineStyle(), base_url, segments, extra_images)
            elif isinstance(child, Tag) and child.name.lower() == "pre":
                nested_blocks.extend(_make_code_blocks(child))
            else:
                _collect_inline_into(child, _InlineStyle(), base_url, segments, extra_images)

        rich_text = _finalize_segments(segments)
        if rich_text:
            item_blocks = _make_text_blocks(list_type, rich_text)
            if nested_blocks and depth == 0:
                # Notion allows 1 nested level cleanly in a single request (max 100 children)
                item_blocks[0][list_type]["children"] = nested_blocks[:NOTION_MAX_CHILDREN]
                blocks.extend(item_blocks)
                if len(nested_blocks) > NOTION_MAX_CHILDREN:
                    blocks.extend(nested_blocks[NOTION_MAX_CHILDREN:])
            else:
                blocks.extend(item_blocks)
                blocks.extend(nested_blocks)
        else:
            blocks.extend(nested_blocks)

        blocks.extend(extra_images)

    return blocks


def _convert_table(tag: Tag, base_url: str) -> list[dict]:
    rows: list[list[list[dict]]] = []
    has_column_header = bool(tag.find("thead"))

    tr_tags = tag.find_all("tr")
    for row_idx, tr in enumerate(tr_tags):
        cell_tags = tr.find_all(["th", "td"], recursive=False)
        if not cell_tags:
            continue
        if row_idx == 0 and all(c.name.lower() == "th" for c in cell_tags):
            has_column_header = True
        row_cells: list[list[dict]] = []
        for cell in cell_tags:
            segments: list[tuple[str, _InlineStyle]] = []
            for child in cell.children:
                _collect_inline_into(child, _InlineStyle(), base_url, segments)
            rich_text = _finalize_segments(segments)[:NOTION_MAX_RICH_TEXT_ITEMS]
            row_cells.append(rich_text)
        rows.append(row_cells)

    if not rows:
        return []

    table_width = max(len(r) for r in rows)
    if table_width == 0:
        return []

    table_rows = []
    for row in rows:
        padded = row + [[] for _ in range(table_width - len(row))]
        table_rows.append({"type": "table_row", "table_row": {"cells": padded}})

    blocks: list[dict] = []
    for i in range(0, len(table_rows), NOTION_MAX_CHILDREN):
        chunk = table_rows[i : i + NOTION_MAX_CHILDREN]
        blocks.append(
            {
                "type": "table",
                "table": {
                    "table_width": table_width,
                    "has_column_header": has_column_header if i == 0 else False,
                    "has_row_header": False,
                    "children": chunk,
                },
            }
        )
    return blocks


def _convert_container(container: Tag, base_url: str) -> list[dict]:
    blocks: list[dict] = []
    inline_segments: list[tuple[str, _InlineStyle]] = []

    def flush_inline() -> None:
        nonlocal inline_segments
        rich_text = _finalize_segments(inline_segments)
        if rich_text:
            blocks.extend(_make_text_blocks("paragraph", rich_text))
        inline_segments = []

    for child in container.children:
        if isinstance(child, Tag) and child.name.lower() in _BLOCK_TAGS:
            flush_inline()
            blocks.extend(_convert_block_tag(child, base_url))
        elif isinstance(child, Tag) and child.name.lower() == "img":
            img_url = _extract_image_url(child, base_url)
            if img_url:
                flush_inline()
                blocks.append(_make_image_block(img_url, str(child.get("alt", ""))))
        else:
            extra_images: list[dict] = []
            _collect_inline_into(child, _InlineStyle(), base_url, inline_segments, extra_images)
            if extra_images:
                flush_inline()
                blocks.extend(extra_images)

    flush_inline()
    return blocks


def _convert_block_tag(tag: Tag, base_url: str) -> list[dict]:
    name = tag.name.lower()

    if name in _HEADING_MAP:
        segments: list[tuple[str, _InlineStyle]] = []
        extra_images: list[dict] = []
        for child in tag.children:
            _collect_inline_into(child, _InlineStyle(), base_url, segments, extra_images)
        blocks = _make_text_blocks(_HEADING_MAP[name], _finalize_segments(segments))
        blocks.extend(extra_images)
        return blocks

    if name == "p":
        return _convert_paragraph(tag, base_url)

    if name == "pre":
        return _make_code_blocks(tag)

    if name == "blockquote":
        return _convert_blockquote(tag, base_url)

    if name in ("ul", "ol"):
        return _convert_list(tag, base_url)

    if name == "hr":
        return [{"type": "divider", "divider": {}}]

    if name == "figure":
        return _convert_figure(tag, base_url)

    if name == "table":
        return _convert_table(tag, base_url)

    if name in _CONTAINER_TAGS:
        return _convert_container(tag, base_url)

    # Fallback for unexpected tags
    return _convert_paragraph(tag, base_url)


def _plain_text_to_blocks(text: str) -> list[dict]:
    """Convert plain-text RSS content (no HTML tags) into Notion paragraph blocks."""
    blocks: list[dict] = []
    # Split on blank lines, or individual lines if single-newline separated metadata
    paragraphs = re.split(r"\r?\n\s*\r?\n", text.strip())
    for para in paragraphs:
        lines = [line.strip() for line in para.splitlines() if line.strip()]
        if not lines:
            continue
        segments: list[tuple[str, _InlineStyle]] = []
        for idx, line in enumerate(lines):
            if idx > 0:
                segments.append(("\n", _InlineStyle()))
            segments.append((line, _InlineStyle()))
        rich_text = _finalize_segments(segments)
        blocks.extend(_make_text_blocks("paragraph", rich_text))
    return blocks


def html_to_notion_blocks(html_content: str, base_url: str = "") -> list[dict]:
    """Convert HTML (or plain text) RSS content directly into Notion blocks."""
    if not html_content or not html_content.strip():
        return []

    # Pure plain text (no real HTML tags; avoids treating <https://...> as an HTML tag)
    if not _HTML_TAG_RE.search(html_content):
        return _plain_text_to_blocks(html_content)

    # Rewrite invalid angle-bracket autolinks <https://...> before HTML parsing
    sanitized_html = _ANGLE_URL_RE.sub(
        lambda m: f'<a href="{html.escape(m.group(1), quote=True)}">{html.escape(m.group(1))}</a>',
        html_content,
    )

    try:
        soup = BeautifulSoup(sanitized_html, "html.parser")
    except Exception as err:
        logger.error("Error parsing HTML content: %s", err)
        return _plain_text_to_blocks(html_content)

    _clean_soup(soup)
    return _convert_container(soup, base_url)
