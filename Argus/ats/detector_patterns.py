"""Reusable ATS URL and page-content recognition patterns."""

import re
from typing import Mapping, Optional, Sequence


ATS_PATTERNS: Mapping[str, Sequence[str]] = {
    "greenhouse": [
        r"boards\.greenhouse\.io",
        r"job-boards\.greenhouse\.io",
        r"(?:boards|job-boards)\.[a-z0-9-]+\.greenhouse\.io",
        r"boards\.greenhouse\.eu",
        r"greenhouse\.io/embed",
        r"api\.greenhouse\.io",
    ],
    "lever": [r"jobs(?:\.[a-z0-9-]+)?\.lever\.co", r"lever\.co/embed"],
    "ashby": [r"jobs\.ashbyhq\.com", r"ashbyhq\.com/api"],
    "workday": [r"\.myworkdayjobs\.com", r"\.myworkdaysite\.com", r"/wday/cxs/"],
    "eightfold": [r"\.eightfold\.ai", r"portal\.careers\."],
    "successfactors": [
        r"(?:career\d+|jobs\d*|[a-z0-9-]+)\.successfactors\.(?:com|eu)",
        r"successfactors\.(?:com|eu)/(?:career|portalcareer)",
    ],
    "workable": [r"apply\.workable\.com"],
    "smartrecruiters": [r"(?:jobs|careers)\.smartrecruiters\.com"],
    "teamtailor": [r"\.teamtailor\.com"],
    "pinpoint": [r"\.pinpointhq\.com"],
    "icims": [r"\.icims\.com"],
    "oracle": [r"\.oraclecloud\.com/(?:hcmUI|hcmRestApi)"],
    "avature": [r"\.avature\.(?:net|com)"],
    "taleo": [r"\.taleo\.net"],
    "jobvite": [r"jobs\.jobvite\.com"],
    "personio": [r"jobs\.personio\.(?:de|com)"],
    "recruitee": [r"\.recruitee\.com"],
    "bamboohr": [r"\.bamboohr\.com/careers"],
    "tribepad": [r"tribepad"],
    "talentbrew": [r"(?:tbcdn\.talentbrew\.com|\.talentbrew\.com)"],
    "apple": [r"jobs\.apple\.com/(?:[a-z]{2}-[a-z]{2}/)?search"],
    "salesforce": [r"salesforce\.com/company/careers(?:/|$)"],
    "phenom": [r"phenompeople\.com"],
}

HTML_INDICATORS: Mapping[str, Sequence[str]] = {
    "greenhouse": ["grnhse_app", "greenhouse-job-board"],
    "lever": [
        "lever-jobs-container", "lever-job-title", "jobs.lever.co",
        "jobs.eu.lever.co", "leverlistitems",
    ],
    "ashby": ["ashby-job-posting", "ashbyhq"],
    "workday": ["myworkdayjobs", "myworkdaysite", "/wday/cxs/"],
    "eightfold": ["eightfold", "smartapplydata", "/api/apply/v2/jobs"],
    "successfactors": [
        "careerjobsearchcontroller", "portalcareer?company=",
        "portalcareer?career_company=",
        # Branded SAP career sites keep the public catalogue on the employer's
        # domain, but retain these SAP-owned assets and search bootstrap code.
        "rmkcdn.successfactors.com", "platform/js/search/search.js",
    ],
    "workable": ["apply.workable.com"],
    "smartrecruiters": ["smartrecruiters.com"],
    "teamtailor": ["teamtailor.com"],
    "pinpoint": ["pinpointhq.com", "/postings.json"],
    "icims": ["icims.com"],
    "oracle": ["candidateexperience", "hcmui/candidateexperience"],
    "avature": ["avature.net", "avature.com"],
    "taleo": ["taleo.net"],
    "jobvite": ["jobs.jobvite.com"],
    "personio": ["jobs.personio"],
    "recruitee": ["recruitee.com"],
    "bamboohr": ["bamboohr.com/careers"],
    "tribepad": ["tribepad"],
    "talentbrew": ["tbcdn.talentbrew.com", "radancy", "talentbrew"],
    "apple": ["jobs.apple.com"],
    "salesforce": ["salesforce.com/company/careers"],
    "phenom": ["phenompeople", "ph-search-results", "data-ph-id"],
}


def get_ats_type_from_url(url: str) -> Optional[str]:
    """Return the first supported ATS whose URL pattern matches ``url``."""
    for ats_type, patterns in ATS_PATTERNS.items():
        if any(re.search(pattern, url, re.IGNORECASE) for pattern in patterns):
            return ats_type
    return None


def get_ats_type_from_html(page_html: str) -> Optional[str]:
    """Return the first supported ATS whose HTML indicator is present."""
    page_text = page_html.lower()
    for ats_type, indicators in HTML_INDICATORS.items():
        if any(indicator.lower() in page_text for indicator in indicators):
            return ats_type
    return None
