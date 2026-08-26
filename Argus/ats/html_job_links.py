"""Small, reusable HTML anchor parsing helpers for ATS fallback pages."""

import html
import re
from typing import Iterator, Tuple


_ANCHOR_PATTERN = re.compile(
    r"<a\b(?P<attributes>[^>]*)>(?P<content>.*?)</a\s*>",
    re.IGNORECASE | re.DOTALL,
)
_HREF_PATTERN = re.compile(
    r'''\bhref\s*=\s*["'](?P<href>[^"']+)["']''',
    re.IGNORECASE,
)
_TAG_PATTERN = re.compile(r"<[^>]+>")


def iter_html_anchor_links(page_html: str) -> Iterator[Tuple[str, str, str]]:
    """Yield ``(href, text, attributes)`` for anchors with readable text.

    Browser-rendered fallback pages often reorder attributes or nest a title in
    several elements. Parsing anchors independently of their attribute order
    keeps each ATS adapter focused on its own URL and class-name policy.
    """
    for match in _ANCHOR_PATTERN.finditer(page_html or ""):
        attributes = match.group("attributes")
        href_match = _HREF_PATTERN.search(attributes)
        if not href_match:
            continue
        text = _TAG_PATTERN.sub(" ", match.group("content"))
        text = re.sub(r"\s+", " ", html.unescape(text)).strip()
        if text:
            yield html.unescape(href_match.group("href")), text, attributes
