"""HTTP client policy shared by ATS detection and fetching."""

import logging
import sys
import time
from urllib.parse import urlparse

import httpx

from .browser_utils import BROWSER_USER_AGENT


logger = logging.getLogger(__name__)


class RetryingClient(httpx.Client):
    """HTTP client with bounded retries for transient crawler failures."""

    RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
    RETRYABLE_EXCEPTIONS = (
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
        httpx.WriteError,
    )

    def __init__(self, *args, retry_attempts: int = 2, **kwargs):
        super().__init__(*args, **kwargs)
        self.retry_attempts = max(1, retry_attempts)
        self.last_status_code = None
        self.stop_event = None
        self._insecure_certificate_client = None
        self._certificate_fallback_origins = set()

    def _ensure_not_cancelled(self) -> None:
        if self.stop_event is not None and self.stop_event.is_set():
            raise RuntimeError("company crawl cancelled")

    def request(self, method: str, url, **kwargs):
        if (
            self._insecure_certificate_client is not None
            and self._request_origin(url) in self._certificate_fallback_origins
        ):
            # A public endpoint with a broken CA chain will fail the verified
            # handshake for every paginated request. Once this client has
            # confirmed that specific failure, reuse its fallback connection
            # instead of paying the full failed-request timeout per page.
            self._ensure_not_cancelled()
            response = self._insecure_certificate_client.request(method, url, **kwargs)
            self.last_status_code = response.status_code
            return response

        for attempt in range(self.retry_attempts):
            self._ensure_not_cancelled()
            response = None
            try:
                response = super().request(method, url, **kwargs)
                self.last_status_code = response.status_code
                if response.status_code in {403, 451}:
                    # These codes are policy decisions, not transient transport
                    # failures. Return promptly so callers can use a browser
                    # fallback without stalling unrelated company crawls.
                    return response
                if response.status_code not in self.RETRYABLE_STATUS_CODES:
                    return response
                if attempt == self.retry_attempts - 1:
                    return response
            except self.RETRYABLE_EXCEPTIONS:
                if self._is_certificate_verification_error():
                    self._certificate_fallback_origins.add(self._request_origin(url))
                    response = self._request_with_system_certificate_fallback(
                        method, url, **kwargs,
                    )
                    self.last_status_code = response.status_code
                    return response
                if attempt == self.retry_attempts - 1:
                    raise
            time.sleep(self._retry_delay(response, attempt))

    @staticmethod
    def _is_certificate_verification_error() -> bool:
        """Return whether the active exception is a missing local CA chain."""
        return "certificate_verify_failed" in str(sys.exception()).casefold()

    @staticmethod
    def _request_origin(url) -> str:
        """Return the network origin used to scope a TLS fallback decision."""
        return urlparse(str(url)).netloc.casefold()

    @staticmethod
    def _retry_delay(response, attempt: int) -> float:
        """Bound a server retry hint while preserving exponential backoff."""
        retry_after = 0.0
        if response is not None:
            try:
                retry_after = min(float(response.headers.get("Retry-After", 0)), 10.0)
            except (TypeError, ValueError):
                pass
        return max(retry_after, 0.4 * (2 ** attempt))

    def _request_with_system_certificate_fallback(self, method: str, url, **kwargs):
        """Retry CA-chain failures once without changing normal HTTP policy."""
        if self._insecure_certificate_client is None:
            logger.warning(
                "TLS verification failed for a public career endpoint; "
                "retrying that request without certificate validation"
            )
            self._insecure_certificate_client = httpx.Client(
                verify=False,
                timeout=self.timeout,
                limits=httpx.Limits(
                    max_connections=10,
                    max_keepalive_connections=5,
                ),
                headers=dict(self.headers),
                follow_redirects=self.follow_redirects,
                max_redirects=self.max_redirects,
            )
        return self._insecure_certificate_client.request(method, url, **kwargs)

    def close(self) -> None:
        if self._insecure_certificate_client is not None:
            self._insecure_certificate_client.close()
            self._insecure_certificate_client = None
        self._certificate_fallback_origins.clear()
        super().close()


def create_http_client(timeout: float) -> RetryingClient:
    """Create the standard HTTP client used by ATS adapters."""
    return RetryingClient(
        timeout=timeout,
        limits=httpx.Limits(
            max_connections=10,
            max_keepalive_connections=5,
        ),
        headers={
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Cache-Control": "no-cache",
        },
        follow_redirects=True,
        # Bound malformed redirect loops so one company cannot repeatedly use
        # the complete request timeout.
        max_redirects=8,
        # Two attempts preserve a transient-failure retry without a large
        # latency multiplier when several companies are unavailable.
        retry_attempts=2,
    )
