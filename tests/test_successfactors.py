from Argus.ats.detector import ATSDetector
from Argus.ats.successfactors import SuccessFactorsFetcher


def test_detector_recognizes_successfactors_url_and_embed():
    detector = ATSDetector()
    try:
        assert detector._check_url_patterns(
            "https://career012.successfactors.eu/career?company=banquepict"
        ) == "successfactors"
        assert detector._check_html_content(
            '<a href="https://career012.successfactors.eu/career?company=banquepict">'
        ) == "successfactors"
    finally:
        detector.close()


def test_detector_recognizes_branded_successfactors_search_page():
    detector = ATSDetector()
    try:
        assert detector._check_html_content(
            '<script src="https://rmkcdn.successfactors.com/site/search.js"></script>'
            '<script src="/platform/js/search/search.js"></script>'
        ) == "successfactors"
        assert detector.is_reusable_cached_board_url(
            "https://careers.example.com/search/?q=analyst",
            "successfactors",
        )
        assert not detector.is_reusable_cached_board_url(
            "https://careers.example.com/about-us",
            "successfactors",
        )
    finally:
        detector.close()


def test_successfactors_builds_standard_job_search_url():
    fetcher = SuccessFactorsFetcher(
        "Pictet Asset Management",
        "https://career012.successfactors.eu/career?company=banquepict&lang=en_GB",
    )

    assert fetcher._job_search_url(fetcher.career_url) == (
        "https://career012.successfactors.eu/portalcareer?"
        "company=banquepict&career_company=banquepict&navBarLevel=JOB_SEARCH&lang=en_GB"
    )


def test_successfactors_parses_distinct_query_based_job_links():
    fetcher = SuccessFactorsFetcher("Pictet Asset Management", "https://example.com")
    page_html = """
        <a href="/career?company=banquepict&jobReqId=1001">Investment Analyst</a>
        <a href="/career?company=banquepict&jobReqId=1002"><span>Risk Manager</span></a>
    """

    jobs = fetcher._parse_jobs(page_html, "https://career012.successfactors.eu/portalcareer")

    assert [job.title for job in jobs] == ["Investment Analyst", "Risk Manager"]
    assert len({job.canonical_url for job in jobs}) == 2
    assert all(job.source == "successfactors" for job in jobs)
