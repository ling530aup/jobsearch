"""Stateful ATS detection and board-resolution coordinator."""

import re
from typing import Optional

from .detector_patterns import (
    ATS_PATTERNS,
    HTML_INDICATORS,
    get_ats_type_from_html,
    get_ats_type_from_url,
)
from .detector_url_utils import (
    extract_candidate_urls,
    is_public_board_url,
    is_reusable_cached_board_url,
    normalize_ats_url,
    select_best_candidate_url,
)
from .greenhouse import GreenhouseFetcher
from .http_client import create_http_client


class ATSDetector:
    """Detect ATS types and resolve corporate pages to public job boards.

    Keep HTTP caching and vendor-specific validation here. Stateless pattern
    matching and URL policy live in focused utility modules so adapters and
    future detector workflows can reuse them without a network client.
    """

    ATS_PATTERNS = ATS_PATTERNS
    HTML_INDICATORS = HTML_INDICATORS

    # Preserve the established detector API while delegating pure operations
    # to reusable modules.
    _check_url_patterns = staticmethod(get_ats_type_from_url)
    _extract_candidate_urls = staticmethod(extract_candidate_urls)
    _normalize_ats_url = staticmethod(normalize_ats_url)
    is_public_board_url = staticmethod(is_public_board_url)
    is_reusable_cached_board_url = staticmethod(is_reusable_cached_board_url)

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self.client = create_http_client(timeout)
        self._response_cache = {}
        self.resolved_url = ""

    def detect(self, career_url: str) -> str:
        """Detect a supported ATS from a career URL and its public page."""
        ats_type = self._check_url_patterns(career_url)
        if ats_type and self.is_public_board_url(career_url, ats_type):
            return ats_type

        try:
            response = self._get(career_url)
            return self._detect_response(response)
        except Exception:
            # Detection is advisory: an unexpected page shape must fall back
            # to the generic fetcher instead of failing the company worker.
            # Keep this boundary around both I/O and response parsing.
            return "unknown"

    def _detect_response(self, response) -> str:
        """Apply ordered ATS signals to one fetched career-page response."""
        # httpx follows redirects. Retain the successful destination so callers
        # do not repeat the redirect chain with another client.
        if response.status_code == 200:
            self.resolved_url = str(response.url)
        else:
            return "unknown"

        response_url = str(response.url)
        ats_type = self._check_url_patterns(response_url)
        if ats_type and self.is_public_board_url(response_url, ats_type):
            return ats_type

        page_html = response.text
        page_text = page_html.casefold()
        # TalentBrew's catalogue page often links to a secondary talent
        # network; the page itself remains the board and must take priority.
        if any(indicator in page_text for indicator in self.HTML_INDICATORS["talentbrew"]):
            return "talentbrew"
        if self._webflow_greenhouse_board_url(page_html):
            return "greenhouse"
        # Phenom pages may embed individual Workday apply links, which are not
        # evidence that Workday owns the full result catalogue.
        if "phenompeople" in page_text and (
            "ph-search-results" in page_text
            or "data-ph-at-id" in page_text
            or "ph-href" in page_text
        ):
            return "phenom"
        # PCSX is Eightfold's first-party public state. Check it before any
        # unrelated external apply link in a job description or footer.
        if re.search(r'''<code[^>]+id=["']pcsx-data["']''', page_html, re.I):
            return "eightfold"

        candidate = self._best_candidate_url(
            self._extract_candidate_urls(page_html, response_url)
        )
        if candidate:
            candidate_type = self._check_url_patterns(candidate)
            # Shared Avature privacy/help links are never an employer board.
            if candidate_type == "avature":
                candidate_type = None
            if candidate_type and (
                candidate_type != "greenhouse"
                or self._greenhouse_candidate_is_usable(candidate)
            ):
                return candidate_type

        ats_type = self._check_html_content(page_html)
        # A bare Eightfold brand or Workday marker without a public endpoint is
        # often an embedded widget, not the page's job catalogue.
        if ats_type == "workday" and "/wday/cxs/" not in page_text:
            ats_type = None
        if ats_type and ats_type != "eightfold":
            return ats_type

        return self._check_iframe_sources(page_html) or "unknown"

    def resolve_url(self, career_url: str, ats_type: str) -> str:
        """Resolve a corporate careers page to its embedded ATS board URL."""
        if (
            self._check_url_patterns(career_url) == ats_type
            and self.is_public_board_url(career_url, ats_type)
        ):
            return self._normalize_ats_url(career_url, ats_type)
        try:
            response = self._get(career_url)
        except Exception:
            return career_url

        response_url = str(response.url)
        if (
            self._check_url_patterns(response_url) == ats_type
            and self.is_public_board_url(response_url, ats_type)
        ):
            return self._normalize_ats_url(response_url, ats_type)
        if ats_type == "avature":
            # Employer-hosted portals are the board; never replace one with a
            # shared vendor privacy/help asset from a footer.
            return response_url or career_url
        if ats_type == "greenhouse":
            webflow_board_url = self._webflow_greenhouse_board_url(response.text)
            if webflow_board_url:
                return webflow_board_url

        candidates = self._candidates_for_type(response.text, response_url, ats_type)
        normalized = {
            self._normalize_ats_url(candidate_url, ats_type)
            for candidate_url in candidates
        }
        # Aggregate company pages can expose multiple Greenhouse boards. Keep
        # the original page so GreenhouseFetcher can merge all of them.
        if ats_type == "greenhouse" and len(normalized) > 1:
            return career_url
        candidate = self._best_candidate_url(candidates, ats_type)
        if candidate:
            return self._normalize_ats_url(candidate, ats_type)
        return response_url or career_url

    def _candidates_for_type(
        self,
        page_html: str,
        base_url: str,
        ats_type: str,
    ) -> list[str]:
        """Return public candidate URLs belonging to the requested ATS."""
        return [
            candidate_url
            for candidate_url in self._extract_candidate_urls(page_html, base_url)
            if self._check_url_patterns(candidate_url) == ats_type
            and self.is_public_board_url(candidate_url, ats_type)
            and (
                ats_type != "greenhouse"
                or self._greenhouse_candidate_is_usable(candidate_url)
            )
        ]

    def _greenhouse_candidate_is_usable(self, candidate_url: str) -> bool:
        """Verify that a Greenhouse candidate identifies an existing board."""
        if self._check_url_patterns(candidate_url) != "greenhouse":
            return False
        return GreenhouseFetcher.is_usable_board_url(candidate_url, self._get)

    @staticmethod
    def _webflow_greenhouse_board_url(page_html: str) -> str:
        """Return a Greenhouse board encoded in a Webflow widget, if any."""
        return GreenhouseFetcher.extract_webflow_board_url(page_html)

    @classmethod
    def _best_candidate_url(
        cls,
        candidates: list[str],
        required_type: Optional[str] = None,
    ) -> str:
        """Choose the most frequently referenced valid public ATS board."""
        return select_best_candidate_url(
            candidates,
            required_type,
            classify_url=cls._check_url_patterns,
            board_url_is_public=cls.is_public_board_url,
            normalize_url=cls._normalize_ats_url,
        )

    @staticmethod
    def _check_html_content(page_html: str) -> Optional[str]:
        """Check page HTML against known ATS indicators."""
        return get_ats_type_from_html(page_html)

    def _check_iframe_sources(self, page_html: str) -> Optional[str]:
        """Check iframe sources for usable ATS URLs."""
        matches = re.findall(r'<iframe[^>]+src=["\']([^"\']+)["\']', page_html, re.I)
        for src in matches:
            ats_type = self._check_url_patterns(src)
            if ats_type == "greenhouse" and not self._greenhouse_candidate_is_usable(src):
                continue
            if ats_type and self.is_public_board_url(src, ats_type):
                return ats_type
        return None

    def _get(self, url: str):
        """Fetch a URL once per detector instance."""
        response = self._response_cache.get(url)
        if response is None:
            response = self.client.get(url)
            self._response_cache[url] = response
        return response

    def close(self) -> None:
        """Close the HTTP client."""
        self.client.close()

    def __enter__(self) -> "ATSDetector":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
