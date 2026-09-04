"""Lightweight adapter for server-rendered Teamtailor job boards."""

from html import unescape
import re
from typing import List
from urllib.parse import urljoin, urlparse, urlunparse

from .fetcher import CareerFetcher
from ..models import Job


class TeamtailorFetcher(CareerFetcher):
    """Fetch Teamtailor catalogues without starting a browser."""

    MAX_PAGES = 50
    JOB_PATH = re.compile(
        r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?jobs/\d+-[a-z0-9-]+/?$",
        re.IGNORECASE,
    )

    def fetch_job_list(self) -> List[Job]:
        page_url = self._jobs_url(self.career_url)
        board_host = urlparse(page_url).netloc.casefold()
        seen_pages = set()
        seen_jobs = set()
        jobs = []

        for _ in range(self.MAX_PAGES):
            if self.stop_requested() or page_url in seen_pages:
                break
            seen_pages.add(page_url)
            try:
                response = self.client.get(page_url)
            except Exception:
                break
            if response.status_code != 200:
                break

            response_url = str(response.url)
            for job in self._parse_jobs(response.text, response_url, board_host):
                if job.canonical_url not in seen_jobs:
                    seen_jobs.add(job.canonical_url)
                    jobs.append(job)

            next_url = self._next_page_url(response.text, response_url, board_host)
            if not next_url or next_url in seen_pages:
                break
            page_url = next_url

        return jobs

    @staticmethod
    def _jobs_url(url: str) -> str:
        """Normalize roots and Teamtailor navigation pages to ``/jobs``."""
        parsed = urlparse(url)
        return urlunparse(parsed._replace(
            path="/jobs",
            params="",
            query="",
            fragment="",
        ))

    def _parse_jobs(self, page_html: str, base_url: str, board_host: str) -> List[Job]:
        jobs = []
        cards = re.findall(
            r"<li\b[^>]*>(.*?)</li>",
            page_html,
            re.DOTALL | re.IGNORECASE,
        )
        for card in cards:
            anchor = re.search(
                r'''<a\b([^>]*\bhref=["']([^"']+)["'][^>]*)>(.*?)</a>''',
                card,
                re.DOTALL | re.IGNORECASE,
            )
            if not anchor:
                continue
            job_url = urljoin(base_url, unescape(anchor.group(2)))
            parsed_url = urlparse(job_url)
            if (
                parsed_url.netloc.casefold() != board_host
                or not self.JOB_PATH.fullmatch(parsed_url.path)
            ):
                continue

            title_match = re.search(
                r'''\btitle=["']([^"']+)["']''',
                card,
                re.IGNORECASE,
            )
            title = unescape(title_match.group(1)).strip() if title_match else ""
            if not title:
                title = self._text(anchor.group(3))
            if not title:
                continue

            metadata_match = re.search(
                r'''<div\b[^>]*class=["'][^"']*\btext-md\b[^"']*["'][^>]*>(.*?)</div>''',
                card,
                re.DOTALL | re.IGNORECASE,
            )
            metadata = []
            if metadata_match:
                metadata = [
                    self._text(value)
                    for value in re.findall(
                        r"<span\b[^>]*>(.*?)</span>",
                        metadata_match.group(1),
                        re.DOTALL | re.IGNORECASE,
                    )
                ]
                metadata = [value for value in metadata if value and value != "·"]

            team = metadata[0] if metadata else ""
            location = metadata[1] if len(metadata) > 1 else ""
            workplace = metadata[2] if len(metadata) > 2 else ""
            if workplace and workplace.casefold() not in location.casefold():
                location = f"{location}; {workplace}" if location else workplace
            jobs.append(Job(
                company=self.company_name,
                title=title,
                url=job_url,
                location=location,
                team=team,
                source="teamtailor",
            ))
        return jobs

    @staticmethod
    def _next_page_url(page_html: str, base_url: str, board_host: str) -> str:
        """Follow only explicit same-board ``rel=next`` pagination."""
        for attributes in re.findall(r"<a\b([^>]*)>", page_html, re.IGNORECASE):
            if not re.search(r'''\brel=["'][^"']*\bnext\b''', attributes, re.I):
                continue
            href = re.search(r'''\bhref=["']([^"']+)["']''', attributes, re.I)
            if not href:
                continue
            candidate = urljoin(base_url, unescape(href.group(1)))
            parsed = urlparse(candidate)
            if parsed.netloc.casefold() == board_host and parsed.path.rstrip("/") == "/jobs":
                return candidate
        return ""

    @staticmethod
    def _text(value: str) -> str:
        return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())
