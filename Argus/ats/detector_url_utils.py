"""Pure URL extraction, validation, and canonicalisation helpers for ATS detection."""

from collections import Counter
import html
import re
from typing import Callable, Optional
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

from .detector_patterns import get_ats_type_from_url


def extract_candidate_urls(page_html: str, base_url: str) -> list[str]:
    """Extract unique link-like URLs from HTML attributes and embedded scripts."""
    decoded = re.sub(r"\\+/", "/", html.unescape(page_html))
    candidates = re.findall(
        r'''(?:href|src|action|data-url)\s*=\s*["']([^"']+)["']''',
        decoded,
        re.IGNORECASE,
    )
    candidates.extend(re.findall(r'''https?://[^\s"'<>\\]+''', decoded, re.IGNORECASE))
    urls = []
    seen = set()
    for candidate in candidates:
        try:
            url = urljoin(base_url, candidate.strip())
        except ValueError:
            # JavaScript URL-pattern regexes can look like absolute URLs but
            # contain bracketed character classes, which urllib rejects.
            continue
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def is_public_board_url(url: str, ats_type: Optional[str] = None) -> bool:
    """Reject vendor assets, admin pages, and other non-crawlable ATS URLs."""
    url = re.sub(r"\\+/", "/", str(url))
    parsed = urlparse(url)
    host = parsed.netloc.casefold()
    path = parsed.path.casefold()
    detected_type = ats_type or get_ats_type_from_url(url)
    if not detected_type:
        return False

    blocked_path_parts = (
        "/login", "/sign-in", "/signin", "/my-profile",
        "/privacy", "_privacy", "/legal", "/cookie", "/dashboard",
    )
    blocked_extensions = (
        ".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".ico",
        ".webp", ".gif", ".woff", ".woff2", ".pdf",
    )
    if any(part in path for part in blocked_path_parts) or path.endswith(blocked_extensions):
        return False

    if detected_type == "teamtailor":
        return (
            host not in {"www.teamtailor.com", "app.teamtailor.com", "teamtailor.com"}
            and not any(part in path for part in (
                "/people", "/locations", "/departments", "/posts", "/stories",
            ))
        )
    if detected_type == "pinpoint":
        return (
            host.endswith(".pinpointhq.com")
            and host not in {"www.pinpointhq.com", "app.pinpointhq.com"}
            and not any(part in path for part in ("/admin", "/account", "/assets"))
        )
    if detected_type == "icims":
        return (
            not host.startswith("cookie-policy-scripts.")
            and host != "www.icims.com"
            and "/icims2/servlet" not in path
        )
    if detected_type == "greenhouse":
        parts = [part for part in path.split("/") if part]
        if host.startswith("boards-api."):
            return len(parts) >= 3 and parts[:2] == ["v1", "boards"]
        # Greenhouse CDN hosts match broad vendor patterns but only the public
        # board host family contains crawlable employer boards.
        public_board_host = bool(re.fullmatch(
            r"(?:boards|job-boards)(?:\.[a-z]{2,3})?\.greenhouse\.(?:io|eu)",
            host,
        ))
        return public_board_host and bool(parts and parts[0] not in {"embed", "v1", "locales"})
    if detected_type == "workable":
        parts = [part for part in path.split("/") if part]
        # Workable API traffic starts with ``api`` or ``j`` rather than an
        # employer slug, so it must not become a fabricated public board.
        return bool(parts and parts[0] not in {"j", "api"})
    if detected_type == "smartrecruiters":
        parts = [part for part in path.split("/") if part]
        return bool(parts and parts[0] not in {
            "my-applications", "login", "signup", "job-alerts",
        })
    if detected_type == "workday" and "myworkdaysite.com" in host:
        parts = [part for part in path.split("/") if part]
        return not (parts == ["recruiting"])
    if detected_type == "workday":
        # A board whose route is explicitly internship-only is not a general
        # careers catalogue. Do not let it displace a company's main careers
        # page in the registry cache.
        return not any("intern" in part for part in path.split("/") if part)
    if detected_type == "successfactors":
        return (
            not host.startswith("rmkcdn.")
            and "navbarlevel=my_profile" not in parsed.query.casefold()
            and "loginflowrequired=true" not in parsed.query.casefold()
            and (
                "/career" in path
                or "/portalcareer" in path
                or "company=" in parsed.query.casefold()
                or "career_company=" in parsed.query.casefold()
            )
        )
    if detected_type == "eightfold":
        if host in {"app.eightfold.ai", "www.eightfold.ai", "eightfold.ai"}:
            return False
        if "/careers/join" in path:
            return bool(parse_qs(parsed.query).get("domain"))
        return "/careers" in path
    if detected_type == "talentbrew":
        return not host.startswith("tbcdn.")
    if detected_type == "recruitee":
        return host not in {
            "recruitee.com", "www.recruitee.com", "career.recruitee.com",
        }
    if detected_type == "phenom":
        # Shared Phenom assets must not be cached as employer boards.
        return not (
            host.endswith(".phenompeople.com")
            and (
                host.startswith("cdn.")
                or host.startswith("pp-cdn.")
                or host.startswith("assets.")
                or host.startswith("content-")
            )
        )
    if detected_type == "taleo":
        return not path.endswith("/profile.ftl")
    return True


def is_reusable_cached_board_url(url: str, ats_type: str) -> bool:
    """Return whether a previously proven registry URL is safe to reuse.

    Most ATS boards can be identified from their URL. SAP SuccessFactors also
    supports employer-branded ``/search`` pages, so those URLs need a narrow
    exception or every run falls back to the corporate landing page first.
    This is only for a URL already persisted after returning jobs; it is not
    used to classify new, arbitrary corporate pages.
    """
    if get_ats_type_from_url(url) == ats_type and is_public_board_url(url, ats_type):
        return True
    if ats_type != "successfactors":
        return False

    parsed = urlparse(url)
    return (
        parsed.scheme in {"http", "https"}
        and bool(parsed.netloc)
        and parsed.path.casefold().startswith(("/search", "/job/", "/go/search-jobs"))
    )


def normalize_ats_url(url: str, ats_type: str) -> str:
    """Turn a job-detail link into the corresponding public board URL."""
    url = re.sub(r"\\+/", "/", str(url))
    parsed = urlparse(url)
    parts = [part for part in parsed.path.split("/") if part]
    keep_query = ats_type in {"successfactors", "eightfold"}
    path = parsed.path

    if ats_type == "workday" and len(parts) >= 4 and parts[:2] == ["wday", "cxs"]:
        path = f"/{parts[3]}"
    elif ats_type == "workday" and parts:
        board_index = 1 if re.fullmatch(r"[a-z]{2}-[A-Z]{2}", parts[0]) and len(parts) > 1 else 0
        path = "/" + "/".join(parts[:board_index + 1])
    elif ats_type == "greenhouse" and len(parts) >= 3 and parts[:2] == ["v1", "boards"]:
        path = f"/{parts[2]}"
        parsed = parsed._replace(netloc="job-boards.greenhouse.io")
    elif ats_type in {"greenhouse", "lever", "ashby", "workable", "smartrecruiters"} and parts:
        path = "/" + parts[0]
        if ats_type == "lever" and re.fullmatch(
            r"jobs\.[a-z0-9-]+\.lever\.co",
            parsed.netloc,
            re.IGNORECASE,
        ):
            # Regional Lever hosts share the public board/API; persist the
            # canonical host so retries do not depend on a regional route.
            parsed = parsed._replace(netloc="jobs.lever.co")
    elif ats_type == "teamtailor":
        path = "/jobs"
    elif ats_type == "pinpoint":
        path = "/"

    return urlunparse(parsed._replace(
        path=path,
        params="",
        query=parsed.query if keep_query else "",
        fragment="",
    ))


def select_best_candidate_url(
    candidates: list[str],
    required_type: Optional[str] = None,
    classify_url: Callable[[str], Optional[str]] = get_ats_type_from_url,
    board_url_is_public: Callable[[str, Optional[str]], bool] = is_public_board_url,
    normalize_url: Callable[[str, str], str] = normalize_ats_url,
) -> str:
    """Choose the most frequently referenced valid public ATS board.

    Accept policy callables so stateful detector subclasses can retain their
    custom URL rules while reusing the shared candidate-selection algorithm.
    """
    valid = []
    for candidate in candidates:
        ats_type = classify_url(candidate)
        if not ats_type or (required_type and ats_type != required_type):
            continue
        if not board_url_is_public(candidate, ats_type):
            continue
        normalized = normalize_url(candidate, ats_type)
        valid.append((candidate, ats_type, normalized))
    if not valid:
        return ""
    counts = Counter((ats_type, normalized) for _, ats_type, normalized in valid)
    best_key = max(counts, key=lambda key: counts[key])
    return next(candidate for candidate, ats_type, normalized in valid if (
        ats_type, normalized
    ) == best_key)
