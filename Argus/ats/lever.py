"""Lever ATS adapter."""

import html
import re
from typing import List, Optional
from urllib.parse import urljoin, urlparse

from .fetcher import CareerFetcher
from .html_job_links import iter_html_anchor_links
from ..models import Job


class LeverFetcher(CareerFetcher):
    """Fetcher for Lever ATS job boards."""

    def __init__(self, company_name: str, career_url: str, timeout: float = 30.0):
        super().__init__(company_name, career_url, timeout)
        self.company_slug = self._extract_company_slug()

    def _extract_company_slug(self) -> str:
        """Extract Lever company slug from URL."""
        parsed = urlparse(self.career_url)

        if "lever.co" in parsed.netloc:
            # Direct Lever URL: jobs.lever.co/companyname
            path_parts = parsed.path.strip("/").split("/")
            if path_parts:
                return path_parts[0]

        try:
            response = self.client.get(self.career_url)
            decoded = html.unescape(response.text).replace(r"\/", "/")
            match = re.search(
                r'''(?:jobs\.lever\.co/|api\.lever\.co/v0/postings/)([^/?#"'\\]+)''',
                decoded,
                re.IGNORECASE,
            )
            if match:
                return match.group(1)
        except Exception:
            pass

        # Fallback to company name slug
        return re.sub(r"[^a-z0-9]", "", self.company_name.casefold())

    def fetch_job_list(self) -> List[Job]:
        """Fetch jobs from Lever."""
        jobs = []

        # Ask explicitly for JSON.  A stale/misdetected board can still
        # answer 200 with an HTML challenge or landing page, so validate the
        # payload before treating it as an API result.
        api_url = f"https://api.lever.co/v0/postings/{self.company_slug}?mode=json"

        try:
            response = self.client.get(api_url)
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError:
                    # Do not surface a JSON decoder traceback for a valid
                    # HTTP response that simply is not Lever JSON.  Reuse
                    # the body first; it avoids another request when a proxy
                    # or white-label board returned usable posting HTML.
                    jobs = self._parse_html_jobs(getattr(response, "text", ""))
                    return jobs or self._fetch_from_html()
                if isinstance(data, list):
                    for job_data in data:
                        job = self._parse_job(job_data)
                        if job:
                            jobs.append(job)
                else:
                    jobs = self._parse_html_jobs(getattr(response, "text", ""))
                    if not jobs:
                        jobs = self._fetch_from_html()
            else:
                # Try fetching from HTML page
                jobs = self._fetch_from_html()
        except Exception as e:
            print(f"Error fetching Lever jobs for {self.company_name}: {e}")
            jobs = self._fetch_from_html()

        return jobs

    def _fetch_from_html(self) -> List[Job]:
        """Fetch jobs by parsing the Lever HTML page."""
        jobs = []
        html_url = f"https://jobs.lever.co/{self.company_slug}"

        try:
            response = self.client.get(html_url)
            if response.status_code == 200:
                jobs = self._parse_html_jobs(response.text)
        except Exception:
            pass

        return jobs

    def _parse_job(self, job_data: dict) -> Optional[Job]:
        """Parse job data from API response."""
        if not isinstance(job_data, dict):
            return None
        categories = job_data.get("categories", {})
        if not isinstance(categories, dict):
            categories = {}
        job_url = job_data.get("hostedUrl", "")
        if not job_url:
            return None

        return Job(
            company=self.company_name,
            title=job_data.get("text", "Unknown"),
            url=job_url,
            location=categories.get("location", ""),
            team=categories.get("team", ""),
            source="lever",
        )

    def _parse_html_jobs(self, page_html: str) -> List[Job]:
        """Parse posting links from a Lever board or white-label fallback."""
        jobs = []
        seen_urls = set()
        board_url = f"https://jobs.lever.co/{self.company_slug}/"
        for href, title, attributes in iter_html_anchor_links(page_html):
            url = urljoin(board_url, href)
            parsed = urlparse(url)
            parts = [part for part in parsed.path.split("/") if part]
            is_board_posting = (
                parsed.netloc.casefold() == "jobs.lever.co"
                and len(parts) >= 2
                and parts[0] == self.company_slug
            )
            if "posting-title" not in attributes.casefold() and not is_board_posting:
                continue
            if url in seen_urls:
                continue
            seen_urls.add(url)
            jobs.append(Job(
                company=self.company_name,
                title=title,
                url=url,
                source="lever",
            ))

        return jobs
