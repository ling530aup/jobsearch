"""Backward-compatible exports for legacy ATS base-module imports.

New adapters should import the focused `browser_utils`, `http_client`, or
`fetcher` module directly.
"""

from .browser_utils import (
    BROWSER_HEADERS,
    BROWSER_USER_AGENT,
    COOKIE_ACCEPT_LABELS,
    COOKIE_ACCEPT_SELECTORS,
    DISMISS_LABELS,
    create_browser_context,
    dismiss_browser_overlays,
    goto_browser_page,
    install_browser_page_handlers,
    is_access_challenge_page,
    is_access_challenge_response,
    scroll_page_to_bottom,
)
from .fetcher import CareerFetcher
from .http_client import RetryingClient, create_http_client


__all__ = [
    "BROWSER_HEADERS",
    "BROWSER_USER_AGENT",
    "CareerFetcher",
    "COOKIE_ACCEPT_LABELS",
    "COOKIE_ACCEPT_SELECTORS",
    "DISMISS_LABELS",
    "RetryingClient",
    "create_browser_context",
    "create_http_client",
    "dismiss_browser_overlays",
    "goto_browser_page",
    "install_browser_page_handlers",
    "is_access_challenge_page",
    "is_access_challenge_response",
    "scroll_page_to_bottom",
]
