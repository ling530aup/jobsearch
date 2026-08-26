"""URL navigation policies shared by the generic career-page fetcher.

The generic adapter needs conservative navigation rules: it may follow only
public, same-site URLs which are explicitly advertised by a board.  Keeping
those pure URL transformations here makes them reusable and independently
testable without a browser or HTTP client.
"""

import re
from html import unescape
from typing import Set
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse


class StaticPageUrlResolver:
    """Build safe URLs for finite server-rendered job-board navigation."""

    @staticmethod
    def alternate_careers_host_url(
        page_url: str,
        status_code: int,
        seen_pages: Set[str],
    ) -> str:
        """Return one public careers-subdomain probe after a denied www URL."""
        if status_code not in {403, 451}:
            return ""
        parsed = urlparse(page_url)
        host = parsed.netloc.casefold()
        if not host.startswith("www."):
            return ""
        alternate_url = urlunparse(parsed._replace(
            netloc=f"careers.{host[4:]}", path="/", query="", fragment="",
        ))
        return "" if alternate_url in seen_pages else alternate_url

    @staticmethod
    def maximize_page_size_url(page_html: str, current_url: str) -> str:
        """Use a page size explicitly advertised for the current endpoint."""
        size_keys = {
            "jobrecordsperpage", "folderrecordsperpage", "pagesize", "page_size",
        }
        candidates = re.findall(
            r'''(?:href|action|data-url)\s*=\s*["']([^"']+)["']''',
            page_html,
            re.IGNORECASE,
        )
        current = urlparse(current_url)
        for raw_candidate in candidates:
            # Require the raw link itself to declare the page-size parameter;
            # urljoin would otherwise make a same-page anchor look eligible.
            raw_query = dict(parse_qsl(
                urlparse(unescape(raw_candidate)).query,
                keep_blank_values=True,
            ))
            if not any(key.casefold() in size_keys for key in raw_query):
                continue
            parsed = urlparse(urljoin(current_url, unescape(raw_candidate)))
            if (
                parsed.netloc.casefold() != current.netloc.casefold()
                or parsed.path.rstrip("/") != current.path.rstrip("/")
            ):
                continue
            query = dict(parse_qsl(parsed.query, keep_blank_values=True))
            size_key = next((key for key in query if key.casefold() in size_keys), "")
            if not size_key or not str(query[size_key]).isdigit():
                continue
            # Never invent a large size from a normal pagination link.
            if int(query[size_key]) < 100:
                continue
            for key in list(query):
                if key.casefold() in {"joboffset", "folderoffset", "offset", "start"}:
                    query[key] = "0"
            optimized = urlunparse(parsed._replace(query=urlencode(query, doseq=True)))
            if optimized != current_url:
                return optimized
        return ""

    @staticmethod
    def avature_page_size_url(page_html: str, current_url: str) -> str:
        """Return Avature's supported 100-result window when signalled."""
        if not re.search(r'<meta\b[^>]*\bavature\.', page_html, re.IGNORECASE):
            return ""
        parsed = urlparse(current_url)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        size_key = next(
            (key for key in query if key.casefold() == "jobrecordsperpage"), ""
        )
        if not size_key or not str(query[size_key]).isdigit():
            return ""
        if not 0 < int(query[size_key]) < 100:
            return ""
        query[size_key] = "100"
        for key in list(query):
            if key.casefold() == "joboffset":
                query[key] = "0"
        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

    @staticmethod
    def next_total_aware_page_url(
        page_html: str,
        current_url: str,
        page_job_count: int,
        total_job_count: int,
    ) -> str:
        """Advance a button pager only when HTML exposes a reliable total."""
        if page_job_count <= 0 or total_job_count <= 0:
            return ""
        totals = re.findall(
            r'''(?:showing|results?)\s+\d[\d,]*\s*(?:to|[-–])\s*\d[\d,]*\s+of\s+([\d,]+)''',
            page_html,
            re.IGNORECASE,
        )
        totals.extend(re.findall(
            r'''\b([\d,]+)\s+(?:matching\s+)?results\b''',
            page_html,
            re.IGNORECASE,
        ))
        total = max(
            (int(value.replace(",", "")) for value in totals
             if value.replace(",", "").isdigit()),
            default=0,
        )
        if total <= total_job_count or not re.search(
            r'''(?:pagination|pager|page\s*\d+|go\s+to\s+page|results\s+per\s+page)''',
            page_html,
            re.IGNORECASE,
        ):
            return ""
        parsed = urlparse(current_url)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        page_key = next(
            (key for key in query if key.casefold() in {
                "page", "p", "pg", "pagenumber", "page_number",
            }),
            "page",
        )
        raw_current = query.get(page_key, "1")
        if not str(raw_current).isdigit():
            return ""
        query[page_key] = str(int(raw_current) + 1)
        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

    @staticmethod
    def next_offset_url(current_url: str, result_count: int) -> str:
        """Advance common offset pagination without guessing absent controls."""
        parsed = urlparse(current_url)
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        query = dict(pairs)
        folded = {key.casefold(): key for key, _ in pairs}
        offset_name = next((folded[key] for key in (
            "start", "offset", "from", "joboffset", "folderoffset",
        ) if key in folded), "")
        size_name = next((folded[key] for key in (
            "rows", "limit", "pagesize", "page_size", "size",
            "jobrecordsperpage", "folderrecordsperpage",
        ) if key in folded), "")
        if not offset_name or not size_name:
            return ""
        if not str(query[offset_name]).isdigit() or not str(query[size_name]).isdigit():
            return ""
        page_size, offset = int(query[size_name]), int(query[offset_name])
        rows_is_end_index = (
            size_name.casefold() == "rows"
            and any(key.casefold() in {"search", "ref"} for key in query)
            and page_size > offset
        )
        if rows_is_end_index:
            window_size = page_size - offset
            if window_size <= 0 or result_count < window_size:
                return ""
            query[offset_name] = str(page_size)
            query[size_name] = str(page_size + window_size)
            return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))
        if page_size <= 0 or result_count < page_size:
            return ""
        query[offset_name] = str(offset + page_size)
        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

    @staticmethod
    def merge_query_params(current_url: str, next_url: str) -> str:
        """Keep active search filters when a pager supplies only its page."""
        current = urlparse(current_url)
        target = urlparse(next_url)
        if (
            current.path.endswith("/")
            and target.path.rstrip("/") == current.path.rstrip("/")
        ):
            target = target._replace(path=current.path)
        query = dict(parse_qsl(current.query, keep_blank_values=True))
        query.update(parse_qsl(target.query, keep_blank_values=True))
        return urlunparse(target._replace(query=urlencode(query, doseq=True)))
