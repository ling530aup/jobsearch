"""TalentBrew/Radancy server-rendered job search adapter."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import html
import json
import math
import re
from typing import List
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from .generic import GenericFetcher
from ..models import Job


class TalentBrewFetcher(GenericFetcher):
    """Fetch all TalentBrew pages using their public search result HTML."""

    # TalentBrew exposes an explicit total but commonly caps public pages at
    # ten postings. A bounded per-company pool avoids hundreds of serial
    # requests for large catalogues such as Disney without changing global
    # crawler concurrency.
    PAGE_WORKERS = 8
    MAX_PAGES = 1_000

    def fetch_job_list(self) -> List[Job]:
        search_url = self._resolve_search_url()
        if not search_url:
            return super().fetch_job_list()
        try:
            response = self.client.get(search_url)
            if response.status_code != 200:
                return super().fetch_job_list()
        except Exception:
            return super().fetch_job_list()

        first_html = response.text
        first_url = str(response.url)
        page_jobs = {1: self._extract_jobs_from_html(first_html, first_url)}
        total = self._meta_int(first_html, "search-analytics-total-jobs")
        page_size = self._analytics_page_size(first_html)
        if not total or not page_size:
            # Its normal Next links still work with the generic paginator.
            self.career_url = first_url
            return super().fetch_job_list()

        page_count = min(self.MAX_PAGES, math.ceil(total / page_size))
        if page_count <= 1:
            return self._job_detail_links_only(page_jobs[1], first_url)

        def fetch_page(page_number: int) -> List[Job]:
            if self.stop_requested():
                return []
            page_url = self._page_url(first_url, page_number)
            try:
                page_response = self.client.get(page_url)
                if page_response.status_code == 200:
                    return self._extract_jobs_from_html(
                        page_response.text,
                        str(page_response.url),
                    )
            except Exception:
                pass
            return []

        with ThreadPoolExecutor(
            max_workers=self.PAGE_WORKERS,
            thread_name_prefix="talentbrew-page",
        ) as executor:
            futures = {
                executor.submit(fetch_page, page): page
                for page in range(2, page_count + 1)
            }
            for future in as_completed(futures):
                if self.stop_requested():
                    break
                page_jobs[futures[future]] = future.result()

        # ``as_completed`` is intentionally unordered; restore board page
        # order before persistence so repeated crawls produce stable output.
        jobs = [job for page in sorted(page_jobs) for job in page_jobs[page]]

        detail_jobs = self._job_detail_links_only(jobs, first_url)
        unique = {}
        for job in detail_jobs:
            unique.setdefault(job.canonical_url, job)
        return list(unique.values())

    def _resolve_search_url(self) -> str:
        if "search-jobs" in urlparse(self.career_url).path.casefold():
            return self.career_url
        try:
            response = self.client.get(self.career_url)
            if response.status_code != 200:
                return ""
        except Exception:
            return ""
        match = re.search(
            r'''(?:href|action)=["']([^"']*search-jobs[^"']*)["']''',
            response.text,
            re.IGNORECASE,
        )
        return urljoin(str(response.url), html.unescape(match.group(1))) if match else ""

    @staticmethod
    def _meta_content(page_html: str, name: str) -> str:
        """Read a named meta value regardless of HTML attribute ordering."""
        for attributes in re.findall(r"<meta\b([^>]*)>", page_html, re.I):
            name_match = re.search(r'''\bname\s*=\s*["']([^"']+)["']''', attributes, re.I)
            if not name_match or name_match.group(1).casefold() != name.casefold():
                continue
            content_match = re.search(r'''\bcontent\s*=\s*["']([^"']*)["']''', attributes, re.I)
            return html.unescape(content_match.group(1)) if content_match else ""
        return ""

    @classmethod
    def _meta_int(cls, page_html: str, name: str) -> int:
        value = cls._meta_content(page_html, name)
        return int(value) if value.isdigit() else 0

    @staticmethod
    def _analytics_page_size(page_html: str) -> int:
        value = TalentBrewFetcher._meta_content(page_html, "search-analytics-jobIds")
        if not value:
            return 0
        try:
            value = json.loads(value)
            return len(value) if isinstance(value, dict) else 0
        except (json.JSONDecodeError, TypeError):
            return 0

    @staticmethod
    def _page_url(url: str, page_number: int) -> str:
        parsed = urlparse(url)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query["p"] = str(page_number)
        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

    @staticmethod
    def _job_detail_links_only(jobs: List[Job], search_url: str) -> List[Job]:
        search_host = urlparse(search_url).netloc.casefold()
        return [
            job for job in jobs
            if urlparse(job.url).netloc.casefold() == search_host
            and bool(re.search(r"/job/[^/]+/.+?/\d+", urlparse(job.url).path, re.I))
        ]
