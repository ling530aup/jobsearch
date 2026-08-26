"""Base abstraction for ATS-specific job fetchers."""

from abc import ABC, abstractmethod
from typing import List, Optional

import httpx

from ..models import Job
from .http_client import RetryingClient, create_http_client


class CareerFetcher(ABC):
    """Base class that owns shared HTTP and cancellation lifecycle state."""

    def __init__(self, company_name: str, career_url: str, timeout: float = 30.0):
        self.company_name = company_name
        self.career_url = career_url
        self.timeout = timeout
        self._client: Optional[RetryingClient] = None
        self._stop_event = None

    @property
    def client(self) -> httpx.Client:
        """Lazily create the configured client and attach cancellation state."""
        if self._client is None:
            self._client = create_http_client(self.timeout)
            self._client.stop_event = self._stop_event
        return self._client

    def set_stop_event(self, stop_event) -> None:
        """Attach the orchestrator cancellation signal to this fetcher."""
        self._stop_event = stop_event
        if self._client is not None:
            self._client.stop_event = stop_event

    def stop_requested(self) -> bool:
        """Return whether the enclosing crawl run was cancelled."""
        return bool(self._stop_event is not None and self._stop_event.is_set())

    @abstractmethod
    def fetch_job_list(self) -> List[Job]:
        """Fetch all jobs from the career page."""
        raise NotImplementedError

    def close(self) -> None:
        """Close the lazily-created HTTP client."""
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> "CareerFetcher":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
