"""Adapter for Pinpoint's public postings feed."""

from typing import List
from urllib.parse import urljoin, urlparse

from .fetcher import CareerFetcher
from ..models import Job


class PinpointFetcher(CareerFetcher):
    """Fetch all published jobs from a Pinpoint employer board."""

    def fetch_job_list(self) -> List[Job]:
        parsed = urlparse(self.career_url)
        if not parsed.netloc.casefold().endswith(".pinpointhq.com"):
            return []
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc}"
        try:
            response = self.client.get(f"{origin}/postings.json")
            if response.status_code != 200:
                return []
            payload = response.json()
        except Exception:
            return []

        records = payload.get("data", []) if isinstance(payload, dict) else []
        jobs = []
        seen_urls = set()
        for record in records if isinstance(records, list) else []:
            if not isinstance(record, dict):
                continue
            title = record.get("title")
            href = record.get("url") or record.get("path")
            if not isinstance(title, str) or not isinstance(href, str):
                continue
            job_url = urljoin(origin, href)
            if job_url in seen_urls:
                continue
            seen_urls.add(job_url)
            location = self._location_text(record.get("location"))
            workplace = record.get("workplace_type_text") or record.get("workplace_type")
            if isinstance(workplace, str) and workplace.casefold() not in location.casefold():
                location = f"{location}; {workplace}" if location else workplace
            jobs.append(Job(
                company=self.company_name,
                title=title.strip(),
                url=job_url,
                location=location,
                team=self._department_text(record),
                source="pinpoint",
            ))
        return jobs

    @staticmethod
    def _location_text(value) -> str:
        if isinstance(value, str):
            return value.strip()
        if not isinstance(value, dict):
            return ""
        if isinstance(value.get("name"), str):
            return value["name"].strip()
        return ", ".join(
            str(value[key]).strip()
            for key in ("city", "province", "state", "country")
            if value.get(key)
        )

    @staticmethod
    def _department_text(record: dict) -> str:
        job_data = record.get("job")
        department = job_data.get("department") if isinstance(job_data, dict) else None
        if isinstance(department, dict):
            department = department.get("name")
        if department is None:
            department = record.get("department")
            if isinstance(department, dict):
                department = department.get("name")
        return department.strip() if isinstance(department, str) else ""
