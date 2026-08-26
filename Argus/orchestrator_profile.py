"""Profile configuration loading for crawl orchestration."""

from dataclasses import dataclass
import logging
from pathlib import Path
from typing import List

import yaml


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CrawlProfile:
    """Validated, data-driven filtering and concurrency configuration."""

    titles: List[str]
    locations: List[str]
    exclude_levels: List[str]
    max_workers: int


class CrawlProfileLoader:
    """Load one profile YAML file without depending on crawl runtime state."""

    DEFAULT_MAX_WORKERS = 4

    def __init__(self, titles_file: str):
        self.titles_file = titles_file

    def load(self) -> CrawlProfile:
        """Return profile values or the legacy empty-filter defaults if absent."""
        path = Path(self.titles_file)
        if not path.exists():
            print(f"Titles file not found: {self.titles_file}")
            return CrawlProfile([], [], [], self.DEFAULT_MAX_WORKERS)

        with path.open("r") as profile_file:
            data = yaml.safe_load(profile_file) or {}

        try:
            max_workers = max(1, int(data.get("max_workers", self.DEFAULT_MAX_WORKERS)))
        except (TypeError, ValueError):
            logger.warning("Invalid max_workers in %s; using %d", self.titles_file, self.DEFAULT_MAX_WORKERS)
            max_workers = self.DEFAULT_MAX_WORKERS
        # Keep matching data-driven: filter classes receive profile values
        # without a hidden built-in title or location list.
        return CrawlProfile(
            titles=data.get("titles", []) or [],
            locations=data.get("locations", []) or [],
            exclude_levels=data.get("exclude_levels", []) or [],
            max_workers=max_workers,
        )
