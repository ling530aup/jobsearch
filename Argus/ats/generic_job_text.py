"""Small, reusable parsing primitives for generic career-page job records."""

import re
from html import unescape
from urllib.parse import urlparse


class GenericJobText:
    """Stateless normalization and recognition rules used by generic parsers."""

    TITLE_SUFFIXES = (
        " - Apply", " - View", " - Learn More", "Apply Now", "View Job",
    )

    @classmethod
    def clean_title(cls, text: str) -> str:
        """Normalize visible link text while retaining the prior title policy."""
        normalized = " ".join(unescape(text).split())
        for suffix in cls.TITLE_SUFFIXES:
            normalized = normalized.replace(suffix, "")
        return normalized.strip()

    @staticmethod
    def looks_like_job_url(url: str) -> bool:
        """Recognize detail-shaped public job URLs, not catalogue links."""
        parsed = urlparse(url)
        searchable = f"{parsed.path}?{parsed.query}".casefold()
        return bool(re.search(
            r"(?:^|[/_?&=-])(?:jobs?|positions?|requisitions?|vacancies|openings)(?:[/_?&=-]|$)",
            searchable,
        ))

    @staticmethod
    def json_ld_location(value) -> str:
        """Render schema.org job locations consistently for later filtering."""
        locations = value if isinstance(value, list) else [value]
        names = []
        for location in locations:
            if not isinstance(location, dict):
                continue
            address = location.get("address") or {}
            if not isinstance(address, dict):
                address = {}
            name = ", ".join(
                str(part) for part in (
                    address.get("addressLocality"),
                    address.get("addressRegion"),
                    address.get("addressCountry"),
                ) if part
            ) or str(location.get("name") or "")
            if name and name not in names:
                names.append(name)
        return "; ".join(names)
