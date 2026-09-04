"""Company registry with persistence."""

import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Dict, List, Optional
from datetime import datetime
from threading import RLock

from .models import Company


logger = logging.getLogger(__name__)


class CompanyRegistry:
    """Manages company data with file-based persistence."""

    def __init__(self, registry_path: str = "companies_registry.json"):
        self.registry_path = Path(registry_path)
        self._companies: Dict[str, Company] = {}
        self._lock = RLock()
        self._load()

    def _load(self) -> None:
        """Load registry from file."""
        if not self.registry_path.exists():
            return
        try:
            with open(self.registry_path, "r") as f:
                data = json.load(f)
            company_rows = data.get("companies", [])
            if not isinstance(company_rows, list):
                raise ValueError("companies must be a list")
            for company_data in company_rows:
                try:
                    company = Company.from_dict(company_data)
                    self._companies[company.name.lower()] = company
                except (TypeError, ValueError, AttributeError) as exc:
                    logger.warning(
                        "Skipping invalid company registry record %r: %s",
                        company_data,
                        exc,
                    )
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.warning(
                "Unable to read company registry %s; continuing from profiles: %s",
                self.registry_path,
                exc,
            )
            self._companies.clear()

    def _save(self) -> None:
        """Atomically save registry so interruption cannot truncate it."""
        data = {
            "companies": [c.to_dict() for c in self._companies.values()],
            "updated_at": datetime.now().isoformat()
        }
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.registry_path.parent,
                prefix=f".{self.registry_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(data, temporary_file, indent=2)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, self.registry_path)
        finally:
            if temporary_path and temporary_path.exists():
                temporary_path.unlink()

    def add(self, company: Company) -> None:
        """Add or update a company."""
        with self._lock:
            self._companies[company.name.lower()] = company
            self._save()

    def add_many(self, companies: List[Company]) -> None:
        """Add or update companies with one registry write."""
        with self._lock:
            for company in companies:
                self._companies[company.name.lower()] = company
            self._save()

    def get(self, name: str) -> Optional[Company]:
        """Get company by name."""
        return self._companies.get(name.lower())

    def remove(self, name: str) -> bool:
        """Remove a company by name."""
        key = name.lower()
        if key in self._companies:
            del self._companies[key]
            self._save()
            return True
        return False

    def list_all(self) -> List[Company]:
        """Get all companies."""
        return list(self._companies.values())

    def update_ats_type(self, name: str, ats_type: str) -> None:
        """Update the ATS type for a company."""
        with self._lock:
            company = self.get(name)
            if company:
                company.ats_type = ats_type
                self._save()

    def update_detection(self, name: str, ats_type: str, career_url: str) -> None:
        """Persist both the detected ATS and its resolved public board URL."""
        with self._lock:
            company = self.get(name)
            if company:
                company.ats_type = ats_type
                if career_url:
                    company.career_url = career_url
                self._save()

    def update_last_crawled(self, name: str) -> None:
        """Update the last crawled timestamp."""
        with self._lock:
            company = self.get(name)
            if company:
                company.last_crawled = datetime.now().isoformat()
                self._save()

    def update_crawl_result(
        self,
        name: str,
        ats_type: Optional[str] = None,
        career_url: Optional[str] = None,
    ) -> None:
        """Persist one crawl timestamp and, only when supplied, its proven ATS."""
        with self._lock:
            company = self.get(name)
            if company:
                if ats_type:
                    company.ats_type = ats_type
                if career_url:
                    company.career_url = career_url
                company.last_crawled = datetime.now().isoformat()
                self._save()
