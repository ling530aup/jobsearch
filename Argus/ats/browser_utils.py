"""Shared Playwright helpers for ATS adapters."""

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "Accept-Language": "en-US,en;q=0.9",
}

COOKIE_ACCEPT_SELECTORS = (
    "#onetrust-accept-btn-handler",
    "#accept-recommended-btn-handler",
    "button[data-testid*='accept' i]",
    "button[id*='accept' i][id*='cookie' i]",
    "button[class*='accept' i][class*='cookie' i]",
)

COOKIE_ACCEPT_LABELS = (
    "Accept all", "Accept all cookies", "Allow all", "Allow all cookies",
    "I agree", "Agree and continue", "Accept cookies", "Accept Cookies",
    "Consent", "Got it",
)

DISMISS_LABELS = (
    "Dismiss", "Close", "No thanks", "No, thanks", "Not now",
    "Maybe later", "Continue without accepting",
)


def is_access_challenge_page(page_html: str) -> bool:
    """Return whether a response is an access-verification interstitial.

    Identify the interstitial itself rather than a page that merely embeds a
    CAPTCHA widget. Repeatedly paginating a verification page cannot find jobs
    and can make a later legitimate retry less likely to succeed.
    """
    text = (page_html or "").casefold()
    cloudflare_challenge = (
        "challenges.cloudflare.com" in text
        or "cf-chl-" in text
        or "__cf_chl_" in text
    )
    challenge_copy = any(
        marker in text
        for marker in (
            "just a moment...",
            "enable javascript and cookies to continue",
            "attention required | cloudflare",
            "checking your browser before accessing",
        )
    )
    return cloudflare_challenge and challenge_copy


def is_access_challenge_response(response) -> bool:
    """Return whether response metadata explicitly identifies a WAF challenge."""
    try:
        waf_action = str(response.headers.get("x-amzn-waf-action", "")).casefold()
        status_code = response.status_code
    except (AttributeError, TypeError):
        return False
    # AWS WAF's challenge is an empty 202 response, so body inspection cannot
    # distinguish it from an ordinary asynchronous request.
    return status_code == 202 and waf_action == "challenge"


def install_browser_page_handlers(page) -> None:
    """Install non-blocking handlers before navigating a Playwright page."""
    page.on("dialog", lambda dialog: dialog.accept())


def goto_browser_page(page, url: str, timeout: float):
    """Navigate without requiring a page's potentially endless load event.

    Career pages often keep analytics, chat, or personalization resources open.
    Commit starts the navigation and the short, best-effort DOM wait gives
    normal pages time to settle without blocking job extraction indefinitely.
    """
    response = page.goto(
        url,
        wait_until="commit",
        timeout=timeout * 1000,
    )
    try:
        page.wait_for_load_state(
            "domcontentloaded",
            timeout=min(timeout * 1000, 8_000),
        )
    except Exception:
        pass
    return response


def create_browser_context(browser):
    """Create a normal browser context for sites that reject bare HTTP clients."""
    return browser.new_context(
        user_agent=BROWSER_USER_AGENT,
        locale="en-US",
        viewport={"width": 1440, "height": 900},
        extra_http_headers=BROWSER_HEADERS,
    )


def dismiss_browser_overlays(page) -> int:
    """Accept consent and close common blocking overlays, including in frames.

    Limit clicks to consent and dismiss controls so normal application controls
    are not activated accidentally during a crawl.
    """
    clicked = 0
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass

    targets = [page]
    try:
        targets.extend(frame for frame in page.frames if frame != page.main_frame)
    except Exception:
        pass

    for target in targets:
        accepted = _accept_cookie_consent(target)
        if accepted:
            clicked += 1
        if _dismiss_overlay(target):
            clicked += 1
    return clicked


def _accept_cookie_consent(target) -> bool:
    """Click one consent control, preferring provider-specific selectors."""
    for selector in COOKIE_ACCEPT_SELECTORS:
        try:
            if _click_visible(target.locator(selector).first, timeout=1_000):
                return True
        except Exception:
            continue
    return _click_button_with_labels(target, COOKIE_ACCEPT_LABELS)


def _dismiss_overlay(target) -> bool:
    """Close one non-consent overlay after cookie handling has completed."""
    return _click_button_with_labels(target, DISMISS_LABELS)


def _click_button_with_labels(target, labels) -> bool:
    """Click the first visible button with an exact label."""
    for label in labels:
        try:
            control = target.get_by_role("button", name=label, exact=True).first
            if _click_visible(control, timeout=1_000, visibility_timeout=100):
                return True
        except Exception:
            continue
    return False


def _click_visible(control, timeout: int, visibility_timeout: int = 150) -> bool:
    """Click a control only when Playwright confirms it is visible."""
    try:
        if control.count() and control.is_visible(timeout=visibility_timeout):
            control.click(timeout=timeout)
            return True
    except Exception:
        return False
    return False


def scroll_page_to_bottom(page) -> bool:
    """Scroll to the document bottom when the page has a usable scroll root.

    During navigation, a site may briefly expose a document without a body.
    Treat that and a detached page as recoverable states for the caller.
    """
    try:
        return bool(page.evaluate(
            """() => {
                const scrollingElement = document.scrollingElement
                    || document.documentElement
                    || document.body;
                if (!scrollingElement) return false;
                window.scrollTo(0, scrollingElement.scrollHeight || 0);
                return true;
            }"""
        ))
    except Exception:
        # Navigation can detach the page between pagination steps. Let the
        # caller decide whether to retry rather than aborting the crawl here.
        return False
