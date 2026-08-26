"""Personio public XML job-feed adapter."""

from typing import List
from urllib.parse import quote, urlparse
from xml.etree import ElementTree

from .fetcher import CareerFetcher
from ..models import Job


class PersonioFetcher(CareerFetcher):
    """Fetch all jobs from a public Personio XML feed."""

    def fetch_job_list(self) -> List[Job]:
        parsed = urlparse(self.career_url)
        if not parsed.netloc.casefold().endswith((".jobs.personio.de", ".jobs.personio.com")):
            return []
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc}"
        try:
            response = self.client.get(f"{origin}/xml", params={"language": "en"})
            if response.status_code != 200:
                return []
            root = ElementTree.fromstring(response.content)
        except Exception:
            return []

        jobs = []
        seen_ids = set()
        # Some Personio tenants declare a default XML namespace; wildcard
        # lookup supports both their namespaced and legacy feeds.
        for position in root.findall(".//{*}position"):
            job_id = self._text(position, "id")
            title = self._text(position, "name")
            if not job_id or not title or job_id in seen_ids:
                continue
            seen_ids.add(job_id)
            jobs.append(Job(
                company=self.company_name,
                title=title,
                url=f"{origin}/job/{quote(job_id, safe='')}?language=en",
                location=self._text(position, "office"),
                team=self._text(position, "department") or self._text(position, "recruitingCategory"),
                source="personio",
            ))
        return jobs

    @staticmethod
    def _text(element, name: str) -> str:
        for child in element:
            if str(child.tag).rsplit("}", 1)[-1] == name:
                return (child.text or "").strip()
        return ""
