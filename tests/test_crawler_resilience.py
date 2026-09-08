"""Regression tests for common crawler completeness failures."""

import unittest
from time import perf_counter
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import yaml

import httpx

from Argus.ats.base import (
    RetryingClient,
    goto_browser_page,
    is_access_challenge_page,
    is_access_challenge_response,
    scroll_page_to_bottom,
)
from Argus.ats.detector import ATSDetector
from Argus.ats.generic import GenericFetcher
from Argus.ats.salesforce import SalesforceFetcher
from Argus.ats.greenhouse import GreenhouseFetcher
from Argus.ats.workable import WorkableFetcher
from Argus.ats.workday import WorkdayFetcher
from Argus.ats.successfactors import SuccessFactorsFetcher
from Argus.orchestrator import Orchestrator
from Argus.registry import CompanyRegistry
from Argus.ats.oracle import OracleFetcher
from Argus.ats.recruitee import RecruiteeFetcher
from Argus.ats.talentbrew import TalentBrewFetcher
from Argus.ats.apple import AppleFetcher
from Argus.ats.eightfold import EightfoldFetcher
from Argus.ats.amazon import AmazonFetcher
from Argus.ats.smartrecruiters import SmartRecruitersFetcher
from Argus.ats.meta import MetaFetcher
from Argus.ats.tiktok import TikTokFetcher
from Argus.ats.google import GoogleFetcher
from Argus.ats.lever import LeverFetcher
from Argus.ats.ashby import AshbyFetcher
from Argus.ats.phenom import PhenomFetcher
from Argus.ats.personio import PersonioFetcher
from Argus.models import Job
from Argus.filter import LocationFilter


class FakeResponse:
    status_code = 200

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class FakeWorkableClient:
    def post(self, *_args, **_kwargs):
        return FakeResponse({
            "results": [{
                "title": "Software Engineer",
                "shortcode": "ABC123",
                "locations": [{"city": "London", "country": "United Kingdom"}],
                "department": ["Engineering"],
            }]
        })


class FakeOracleResponse(FakeResponse):
    def __init__(self, data=None, text="", url="https://acme.fa.oraclecloud.com"):
        super().__init__(data)
        self.text = text
        self.url = url


class FakeOracleClient:
    def __init__(self):
        self.offsets = []

    def get(self, url, params=None, **_kwargs):
        if params is None:
            return FakeOracleResponse(
                text='<base data-sitenumber="CX_42">',
                url="https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/Careers/jobs",
            )
        finder = params["finder"]
        offset = int(finder.rsplit("offset=", 1)[1])
        self.offsets.append(offset)
        postings = [] if offset >= 200 else [
            {"Id": str(offset + index), "Title": f"Engineer {offset + index}",
             "PrimaryLocation": "London", "WorkplaceType": "Hybrid"}
            for index in range(100)
        ]
        return FakeOracleResponse({
            "items": [{
                "TotalJobsCount": 200,
                "requisitionList": {"items": postings},
            }]
        })


class FakeRecruiteeClient:
    def get(self, *_args, **_kwargs):
        return FakeResponse({"offers": [{
            "title": "Platform Engineer",
            "careers_url": "https://acme.recruitee.com/o/platform-engineer",
            "location": "London, United Kingdom",
            "hybrid": True,
            "department": "Engineering",
        }]})


class CrawlerResilienceTests(unittest.TestCase):
    @staticmethod
    def _google_results_page(job_id: str, total: int = 1) -> str:
        record = [
            job_id,
            "Senior Software Engineer",
            None, None, None, None, None, "Google", "en-US",
            [
                ["London, United Kingdom"],
                ["Dublin, Ireland"],
            ],
        ]
        payload = [[record], None, total, 1]
        return (
            '<base href="https://www.google.com/about/careers/applications/">'
            f'<a href="jobs/results/{job_id}-senior-software-engineer">Job</a>'
            '<script class="ds:1">AF_initDataCallback({'
            "key: 'ds:1', hash: 'x', data:"
            f'{json.dumps(payload)}, sideChannel: {{}}}});</script>'
        )

    def test_scroll_page_to_bottom_handles_missing_document_body(self):
        class FakePage:
            def evaluate(self, script):
                self.script = script
                return False

        page = FakePage()

        self.assertFalse(scroll_page_to_bottom(page))
        self.assertIn("document.scrollingElement", page.script)

    def test_scroll_page_to_bottom_returns_false_for_detached_page(self):
        class FakePage:
            def evaluate(self, _script):
                raise RuntimeError("execution context was destroyed")

        self.assertFalse(scroll_page_to_bottom(FakePage()))

    def test_access_challenge_detection_requires_a_real_interstitial(self):
        self.assertTrue(is_access_challenge_page(
            '<title>Just a moment...</title><script src="https://challenges.cloudflare.com/x"></script>'
        ))
        self.assertFalse(is_access_challenge_page(
            '<div class="cf-turnstile">Optional CAPTCHA for contact form</div>'
        ))

    def test_access_challenge_detection_recognizes_aws_waf_202(self):
        response = httpx.Response(
            202,
            headers={"x-amzn-waf-action": "challenge"},
        )
        self.assertTrue(is_access_challenge_response(response))
        self.assertFalse(is_access_challenge_response(httpx.Response(202)))

    def test_browser_navigation_does_not_require_domcontentloaded(self):
        class FakePage:
            def goto(self, url, **kwargs):
                self.goto_args = (url, kwargs)
                return "response"

            def wait_for_load_state(self, *_args, **_kwargs):
                raise RuntimeError("load event timed out")

        page = FakePage()
        self.assertEqual(
            goto_browser_page(page, "https://careers.example", 30),
            "response",
        )
        self.assertEqual(page.goto_args[1]["wait_until"], "commit")

    def test_retrying_client_retries_transient_status(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(503 if len(calls) == 1 else 200, request=request)

        with RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=2,
        ) as client:
            self.assertEqual(client.get("https://example.test").status_code, 200)
        self.assertEqual(len(calls), 2)

    def test_retrying_client_does_not_hammer_forbidden_host(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(403, request=request)

        with RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=3,
        ) as client:
            self.assertEqual(client.get("https://forbidden.example").status_code, 403)
        self.assertEqual(len(calls), 1)


    def test_retrying_client_records_forbidden_status(self):
        request = httpx.Request("GET", "https://forbidden.example")

        def handler(_request):
            return httpx.Response(403, request=request)

        with RetryingClient(transport=httpx.MockTransport(handler)) as client:
            client.get(str(request.url))
            self.assertEqual(client.last_status_code, 403)

    def test_retrying_client_does_not_retry_not_found(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(404, request=request)

        with RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=3,
        ) as client:
            self.assertEqual(client.get("https://missing.example").status_code, 404)
        self.assertEqual(len(calls), 1)

    def test_retrying_client_only_uses_certificate_fallback_for_tls_error(self):
        calls = []

        def handler(request):
            calls.append(request)
            raise httpx.ConnectError(
                "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed",
                request=request,
            )

        with RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=2,
        ) as client:
            client._request_with_system_certificate_fallback = lambda *_args, **_kwargs: (
                httpx.Response(200, request=httpx.Request("GET", "https://example.test"))
            )
            self.assertEqual(client.get("https://example.test").status_code, 200)
        self.assertEqual(len(calls), 1)

    def test_http_client_follows_redirect_without_retrying_original(self):
        calls = []

        def handler(request):
            calls.append(str(request.url))
            if len(calls) == 1:
                return httpx.Response(
                    301,
                    headers={"Location": "https://new.example/careers"},
                    request=request,
                )
            return httpx.Response(200, text="jobs", request=request)

        with RetryingClient(
            transport=httpx.MockTransport(handler),
            follow_redirects=True,
        ) as client:
            response = client.get("https://old.example/careers")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(str(response.url), "https://new.example/careers")
        self.assertEqual(
            calls,
            ["https://old.example/careers", "https://new.example/careers"],
        )

    def test_detector_resolves_embedded_workday_board(self):
        detector = ATSDetector()
        page = '<a href="https://acme.wd3.myworkdayjobs.com/en-US/External/job/Role/123">Apply</a>'
        urls = detector._extract_candidate_urls(page, "https://acme.test/careers")
        self.assertEqual(detector._check_url_patterns(urls[0]), "workday")
        self.assertEqual(
            detector._normalize_ats_url(urls[0], "workday"),
            "https://acme.wd3.myworkdayjobs.com/en-US/External",
        )
        detector.close()

    def test_detector_ignores_url_pattern_with_bracketed_host(self):
        detector = ATSDetector()
        page = (
            '<script>const hostPattern = "https://[a-zA-Z0-9-]+.example.com";</script>'
            '<a href="https://jobs.lever.co/acme">Jobs</a>'
        )

        urls = detector._extract_candidate_urls(page, "https://acme.test/careers")

        self.assertEqual(urls, ["https://jobs.lever.co/acme"])
        detector.close()

    def test_detector_does_not_accept_stale_greenhouse_board(self):
        def handler(request):
            if request.url == "https://company.test/careers":
                return httpx.Response(
                    200,
                    text=(
                        '<a href="https://boards-api.greenhouse.io/v1/boards/'
                        'pantheonventures/jobs">Jobs</a>'
                        '<p>Greenhouse was previously used here.</p>'
                    ),
                    request=request,
                )
            return httpx.Response(404, json={"error": "not found"}, request=request)

        detector = ATSDetector()
        detector.client.close()
        detector.client = RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=1,
        )
        self.assertEqual(detector.detect("https://company.test/careers"), "unknown")
        detector.close()

    def test_detector_identifies_phenom_without_promoting_workday_apply_links(self):
        def handler(request):
            return httpx.Response(
                200,
                text=(
                    '<script src="https://cdn.phenompeople.com/app.js"></script>'
                    '<div class="ph-search-results">'
                    '<a href="https://acme.wd3.myworkdayjobs.com/External/job/1">'
                    'Apply</a></div>'
                ),
                request=request,
            )

        detector = ATSDetector()
        detector.client.close()
        detector.client = RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=1,
        )
        self.assertEqual(detector.detect("https://company.test/careers"), "phenom")
        detector.close()

    def test_detector_prefers_pcsx_marker_over_unrelated_apply_link(self):
        page = (
            '<code id="pcsx-data">{}</code>'
            '<a href="https://jobs.successfactors.com/job/123">Apply</a>'
        )
        detector = ATSDetector()
        response = httpx.Response(
            200,
            text=page,
            request=httpx.Request("GET", "https://company.test/careers"),
        )
        detector._get = lambda _url: response
        self.assertEqual(detector.detect("https://company.test/careers"), "eightfold")
        detector.close()

    def test_detector_identifies_phenom_job_page_without_search_class(self):
        def handler(request):
            return httpx.Response(
                200,
                text=(
                    '<script src="https://cdn.phenompeople.com/app.js"></script>'
                    '<a ph-href="/ca/en/job/123456/Software-Engineer">'
                    'Software Engineer</a>'
                ),
                request=request,
            )

        detector = ATSDetector()
        detector.client.close()
        detector.client = RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=1,
        )
        self.assertEqual(detector.detect("https://company.test/careers"), "phenom")
        detector.close()

    def test_detector_rejects_phenom_shared_cdn_as_job_board(self):
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://cdn.phenompeople.com/CareerConnectResources",
            "phenom",
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://content-ir.phenompeople.com",
            "phenom",
        ))
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://careers.example.test/global/en/search-results",
            "phenom",
        ))

    def test_detector_normalizes_regional_lever_host(self):
        self.assertEqual(
            ATSDetector._normalize_ats_url(
                "https://jobs.eu.lever.co/cirrus/posting-id",
                "lever",
            ),
            "https://jobs.lever.co/cirrus",
        )

    def test_detector_rejects_greenhouse_cdn_locales_resource(self):
        resource = "https://job-boards.cdn.greenhouse.io/locales"
        self.assertFalse(ATSDetector.is_public_board_url(resource, "greenhouse"))
        self.assertEqual(
            GreenhouseFetcher("Acme", resource).board_tokens,
            [],
        )
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://job-boards.eu.greenhouse.io/acme",
            "greenhouse",
        ))

    def test_phenom_fetcher_uses_larger_server_rendered_pages(self):
        def page(records):
            return '<script>var data={"jobs":' + json.dumps(records) + '};</script>'

        first_page = [{
            "jobId": str(index),
            "title": f"Engineer {index}",
            "location": "London, United Kingdom",
            "category": "Engineering",
        } for index in range(100)]
        final_page = [{
            "jobId": "100",
            "title": "Engineer 100",
            "location": "Dublin, Ireland",
        }]

        class Client:
            def __init__(self):
                self.urls = []

            def get(self, url):
                self.urls.append(url)
                return type("Response", (), {
                    "status_code": 200,
                    "text": page(final_page if "from=100" in url else first_page),
                    "url": url,
                })()

        client = Client()
        fetcher = PhenomFetcher(
            "Acme", "https://careers.example.test/global/en/search-results"
        )
        fetcher._client = client
        jobs = fetcher.fetch_job_list()
        self.assertEqual(len(jobs), 101)
        self.assertTrue(all("size=100" in url for url in client.urls))
        self.assertEqual(jobs[0].url, "https://careers.example.test/global/en/job/0/engineer-0")

    def test_detector_accepts_regional_lever_board(self):
        self.assertEqual(
            ATSDetector._check_url_patterns(
                "https://jobs.eu.lever.co/seb/abc123"
            ),
            "lever",
        )

    def test_detector_accepts_existing_greenhouse_board(self):
        def handler(request):
            if request.url == "https://company.test/careers":
                return httpx.Response(
                    200,
                    text=(
                        '<a href="https://boards-api.greenhouse.io/v1/boards/'
                        'acme/jobs">Jobs</a>'
                    ),
                    request=request,
                )
            return httpx.Response(
                200,
                json={"jobs": []},
                request=request,
            )

        detector = ATSDetector()
        detector.client.close()
        detector.client = RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=1,
        )
        self.assertEqual(detector.detect("https://company.test/careers"), "greenhouse")
        detector.close()

    def test_detector_resolves_webflow_greenhouse_board_token(self):
        page = (
            '<div data-board-id="coreweave"></div>'
            '<script>const api = "https://boards-api.greenhouse.io/v1/boards/";</script>'
        )
        detector = ATSDetector()
        response = httpx.Response(
            200,
            text=page,
            request=httpx.Request("GET", "https://company.test/careers"),
        )
        detector._get = lambda _url: response
        self.assertEqual(detector.detect("https://company.test/careers"), "greenhouse")
        self.assertEqual(
            detector.resolve_url("https://company.test/careers", "greenhouse"),
            "https://boards.greenhouse.io/coreweave",
        )
        detector.close()

    def test_phenom_home_url_uses_sibling_search_results_page(self):
        fetcher = PhenomFetcher(
            "Cisco", "https://careers.example.test/global/en/home"
        )
        self.assertEqual(
            fetcher._search_url(),
            "https://careers.example.test/global/en/search-results",
        )
        fetcher.close()

    def test_phenom_skips_non_job_records_before_valid_results(self):
        fetcher = PhenomFetcher("Acme", "https://careers.example.test/search-results")
        jobs = fetcher._parse_jobs(
            '<script>{"jobs":[{"banner":"promoted"},'
            '{"jobId":"123","title":"Platform Engineer"}]}</script>',
            fetcher.career_url,
        )
        self.assertEqual([job.title for job in jobs], ["Platform Engineer"])

    def test_personio_parses_namespaced_positions_and_encodes_job_ids(self):
        class Response:
            status_code = 200
            content = b'''<feed xmlns="urn:personio"><position><id>role/1</id>
                <name>Platform Engineer</name><office>London</office></position></feed>'''

        fetcher = PersonioFetcher("Acme", "https://acme.jobs.personio.de/")
        fetcher._client = type("Client", (), {"get": lambda _self, *_args, **_kwargs: Response()})()
        jobs = fetcher.fetch_job_list()
        self.assertEqual(jobs[0].url, "https://acme.jobs.personio.de/job/role%2F1?language=en")

    def test_plain_greenhouse_brand_mention_is_not_an_ats_signal(self):
        detector = ATSDetector()
        self.assertIsNone(detector._check_html_content(
            "Greenhouse was previously used by this company"
        ))
        detector.close()

    def test_detector_keeps_employer_portal_for_avature_footer_link(self):
        page = (
            '<meta name="avature.portal.id" content="4">'
            '<a href="https://www.avature.net/website-privacy-policy/">Privacy</a>'
        )
        detector = ATSDetector()
        response = httpx.Response(
            200,
            text=page,
            request=httpx.Request("GET", "https://apply.example.test/careers"),
        )
        detector._get = lambda _url: response
        self.assertEqual(detector.detect("https://apply.example.test/careers"), "avature")
        self.assertEqual(
            detector.resolve_url("https://apply.example.test/careers", "avature"),
            "https://apply.example.test/careers",
        )
        detector.close()

    def test_detector_rejects_phenom_cdn_document_url(self):
        document_url = (
            "https://pp-cdn.phenompeople.com/CareerConnectResources/prod/"
            "FIGLUS/documents/FIS-report.pdf"
        )

        self.assertFalse(ATSDetector.is_public_board_url(document_url, "phenom"))

    def test_product_name_does_not_misidentify_successfactors_ats(self):
        detector = ATSDetector()
        self.assertIsNone(detector._check_html_content(
            "Senior Software Engineer - SAP SuccessFactors"
        ))
        detector.close()

    def test_generic_ignores_navigation_and_reads_json_ld(self):
        fetcher = GenericFetcher("Acme", "https://acme.test/careers")
        structured = json.dumps({
            "@type": "JobPosting",
            "title": "Backend Engineer",
            "url": "/jobs/123",
        })
        page = (
            f'<script type="application/ld+json">{structured}</script>'
            '<a href="/careers">Careers</a>'
            '<a href="/search-jobs">Search jobs</a>'
            '<a href="/careers/dashboard">Manage applications</a>'
        )
        jobs = fetcher._extract_jobs_from_html(page, fetcher.career_url)
        self.assertEqual([job.title for job in jobs], ["Backend Engineer"])

    def test_generic_follows_numbered_pagination(self):
        fetcher = GenericFetcher(
            "Acme", "https://careers.example.test/search?team=engineering"
        )
        page = '<a href="/search?page=2">2</a><a href="/search?page=3">3</a>'
        self.assertEqual(
            fetcher._find_next_page_url(page, fetcher.career_url),
            "https://careers.example.test/search?team=engineering&page=2",
        )

    def test_generic_uses_explicit_result_total_for_button_pagination(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/jobs")
        page = '''
          <div class="pagination"><button aria-label="Go to page 2">2</button></div>
          <p>Showing 1 to 20 of 1814 matching jobs</p>
        '''
        self.assertEqual(
            fetcher._next_total_aware_page_url(
                page, fetcher.career_url, page_job_count=20, total_job_count=20,
            ),
            "https://careers.example.test/jobs?page=2",
        )

    def test_generic_does_not_invent_pagination_without_a_pager(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/careers")
        self.assertEqual(
            fetcher._next_total_aware_page_url(
                "Showing 1 to 10 of 100 jobs", fetcher.career_url,
                page_job_count=10, total_job_count=10,
            ),
            "",
        )

    def test_generic_ignores_malformed_result_total(self):
        page = '''
          <div class="pagination"><button aria-label="Go to page 2">2</button></div>
          <p>Showing 1 to 20 of , matching jobs</p>
        '''
        self.assertEqual(
            GenericFetcher._next_total_aware_page_url(
                page, "https://careers.example.test/jobs",
                page_job_count=20, total_job_count=20,
            ),
            "",
        )

    def test_lever_falls_back_when_a_success_response_is_not_json(self):
        class NonJsonResponse:
            status_code = 200
            text = (
                '<a class="posting-title" '
                'href="https://jobs.lever.co/acme/123"><h5>Platform Engineer</h5></a>'
            )

            @staticmethod
            def json():
                raise ValueError("not JSON")

        class NonJsonClient:
            @staticmethod
            def get(_url):
                return NonJsonResponse()

        fetcher = LeverFetcher("Acme", "https://jobs.lever.co/acme")
        fetcher._client = NonJsonClient()
        jobs = fetcher.fetch_job_list()
        self.assertEqual([job.title for job in jobs], ["Platform Engineer"])

    def test_lever_html_fallback_accepts_reordered_attributes_and_relative_urls(self):
        fetcher = LeverFetcher("Acme", "https://jobs.lever.co/acme")
        jobs = fetcher._parse_html_jobs(
            '<a href="platform-engineer" class="posting-title">'
            '<h5>Platform Engineer</h5></a>'
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].url, "https://jobs.lever.co/acme/platform-engineer")

    def test_ashby_falls_back_when_graphql_returns_errors_with_success_status(self):
        class Response:
            status_code = 200

            def __init__(self, data=None, text=""):
                self._data = data
                self.text = text

            def json(self):
                return self._data

        class Client:
            @staticmethod
            def post(*_args, **_kwargs):
                return Response({"errors": [{"message": "board unavailable"}]})

            @staticmethod
            def get(*_args, **_kwargs):
                return Response(text=(
                    '<a href="/acme/abc123"><span>Platform Engineer</span></a>'
                ))

        fetcher = AshbyFetcher("Acme", "https://jobs.ashbyhq.com/acme")
        fetcher._client = Client()
        jobs = fetcher.fetch_job_list()
        self.assertEqual([job.title for job in jobs], ["Platform Engineer"])

    def test_workday_ignores_malformed_api_catalogue_without_raising(self):
        class MalformedClient:
            @staticmethod
            def post(*_args, **_kwargs):
                return FakeResponse(["not a catalogue"])

        fetcher = WorkdayFetcher(
            "Acme", "https://acme.wd1.myworkdayjobs.com/External"
        )
        fetcher._client = MalformedClient()
        self.assertEqual(fetcher._fetch_from_search_api(), [])

    def test_workday_normalizes_partial_job_paths_to_public_board(self):
        fetcher = WorkdayFetcher(
            "Acme", "https://acme.wd1.myworkdayjobs.com/en-US/External"
        )

        self.assertEqual(
            fetcher._job_url("/job/London/123"),
            "https://acme.wd1.myworkdayjobs.com/en-US/External/job/London/123",
        )
        self.assertEqual(
            fetcher._job_url("/External/job/London/123"),
            "https://acme.wd1.myworkdayjobs.com/en-US/External/job/London/123",
        )
        self.assertEqual(
            fetcher._job_url("/en-US/External/job/London/123"),
            "https://acme.wd1.myworkdayjobs.com/en-US/External/job/London/123",
        )

    def test_workday_job_url_keeps_absolute_public_path(self):
        fetcher = WorkdayFetcher(
            "Acme", "https://acme.wd1.myworkdayjobs.com/External"
        )

        self.assertEqual(
            fetcher._job_url(
                "https://acme.wd1.myworkdayjobs.com/External/job/London/123"
            ),
            "https://acme.wd1.myworkdayjobs.com/External/job/London/123",
        )

    def test_workday_html_fallback_preserves_protocol_relative_job_url(self):
        class Response:
            status_code = 200
            text = '<a href="//acme.wd1.myworkdayjobs.com/job/London/123">Engineer</a>'

        fetcher = WorkdayFetcher(
            "Acme", "https://acme.wd1.myworkdayjobs.com/External"
        )
        fetcher._client = type("Client", (), {"get": lambda _self, _url: Response()})()
        jobs = fetcher._fetch_from_html()
        self.assertEqual(
            jobs[0].url,
            "https://acme.wd1.myworkdayjobs.com/job/London/123",
        )

    def test_successfactors_parses_reordered_anchor_attributes_and_pager(self):
        fetcher = SuccessFactorsFetcher("Acme", "https://jobs.acme.test/career")
        page = '''
          <div class="paginationLabel">Results <b>1 - 10</b> of <b>20</b></div>
          <a title="Page 2" href="/go/search-jobs/10">2</a>
          <a class="jobTitle" href="/job/Engineer/12345">Platform Engineer</a>
        '''
        jobs = fetcher._parse_jobs(page, "https://jobs.acme.test/go/search-jobs")
        self.assertEqual([job.title for job in jobs], ["Platform Engineer"])
        self.assertEqual(
            fetcher._public_page_urls(page, "https://jobs.acme.test/go/search-jobs"),
            ["https://jobs.acme.test/go/search-jobs/10"],
        )

    def test_successfactors_builds_search_url_from_career_company(self):
        fetcher = SuccessFactorsFetcher(
            "Acme",
            "https://jobs.acme.test/career?career_company=ACME&lang=en_US",
        )
        self.assertEqual(
            fetcher._job_search_url(fetcher.career_url),
            "https://jobs.acme.test/portalcareer?company=ACME&career_company=ACME&"
            "navBarLevel=JOB_SEARCH&lang=en_US",
        )

    def test_browser_adapters_normalize_malformed_or_scalar_response_fields(self):
        self.assertEqual(TikTokFetcher("TikTok", "https://lifeattiktok.com/")._extract_location({
            "city_info": "not an object",
        }), "")
        self.assertEqual(MetaFetcher._text_values("London"), ["London"])
        self.assertEqual(MetaFetcher._text_values(["Engineering", None, " "]), ["Engineering"])

    def test_generic_extracts_nested_json_jobs(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/")
        data = {"results": [{
            "jobId": "ABC-1",
            "jobTitle": "Senior Platform Engineer",
            "jobUrl": "/jobs/ABC-1",
            "location": {"city": "London", "country": "United Kingdom"},
            "department": {"name": "Engineering"},
        }]}
        jobs = fetcher._extract_jobs_from_json(data, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "London, United Kingdom")
        self.assertEqual(jobs[0].team, "Engineering")

    def test_generic_extracts_common_json_detail_path_variants(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/")
        jobs = fetcher._extract_jobs_from_json({"results": [{
            "jobId": "ABC-2",
            "jobTitle": "Data Engineer",
            "jobPath": "/jobs/ABC-2",
            "primaryLocation": {"city": "Singapore", "country": "Singapore"},
        }]}, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Singapore, Singapore")

    def test_generic_reads_flat_city_and_country_from_search_api(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/")
        jobs = fetcher._extract_jobs_from_json({"results": [{
            "jobId": "ABC-3",
            "title": "Backend Engineer",
            "jobUrl": "/jobs/ABC-3",
            "cityName": "Dublin",
            "countryName": "Ireland",
        }]}, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Dublin, Ireland")

    def test_generic_extracts_white_label_lever_json(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/jobs")
        jobs = fetcher._extract_jobs_from_json([{
            "id": "lever-123",
            "text": "Senior Backend Engineer",
            "hostedUrl": "https://jobs.lever.co/acme/lever-123",
            "categories": {"location": "London, United Kingdom", "team": "Engineering"},
        }], fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].title, "Senior Backend Engineer")
        self.assertEqual(jobs[0].location, "London, United Kingdom")
        self.assertEqual(jobs[0].team, "Engineering")

    def test_generic_reads_next_data_job_catalogue(self):
        page = '''
        <script id="__NEXT_DATA__" type="application/json">
        {"props":{"pageProps":{"jobs":[
          {"jobId":"1","jobTitle":"Backend Engineer","jobUrl":"/jobs/1",
           "jobLocation":{"city":"London","country":"United Kingdom"}}
        ]}}}
        </script>
        '''
        jobs = GenericFetcher("Wise", "https://wise.jobs/jobs")._extract_jobs_from_html(
            page,
            "https://wise.jobs/jobs",
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "London, United Kingdom")

    def test_generic_accepts_common_job_detail_paths_without_navigation_noise(self):
        page = """
            <a href="/en_US/careers/JobDetail/London/12345">Backend Engineer</a>
            <a href="/search-and-apply/job/software-engineer/67890">Software Engineer</a>
            <a href="/careers/engineering">Engineering careers</a>
        """
        jobs = GenericFetcher("Acme", "https://acme.test/careers")._extract_jobs_from_html(
            page,
            "https://acme.test/careers",
        )
        self.assertEqual([job.title for job in jobs], [
            "Backend Engineer",
            "Software Engineer",
        ])

    def test_generic_follows_search_link_from_landing_page(self):
        page = (
            '<a href="/students/job-search?start=0&amp;rows=10">Student job search</a>'
            '<a class="cta" href="/en-us/search-results?start=0&amp;rows=10">'
            'Search jobs</a>'
        )
        self.assertEqual(
            GenericFetcher._find_search_page_url(
                page, "https://careers.example.test/en-us"
            ),
            "https://careers.example.test/en-us/search-results?start=0&rows=100",
        )

    def test_generic_finds_external_jobs_catalogue_and_preserves_folder_paging(self):
        page = (
            '<a href="https://jobs.example.test/en_US/externaljobs/SearchJobs/'
            '?folderId=42&amp;folderOffset=18&amp;folderRecordsPerPage=6">'
            'Explore all jobs</a>'
        )
        self.assertEqual(
            GenericFetcher._find_search_page_url(
                page, "https://careers.example.test/company"
            ),
            "https://jobs.example.test/en_US/externaljobs/SearchJobs/?"
            "folderId=42&folderOffset=0&folderRecordsPerPage=100",
        )

    def test_generic_finds_legacy_search_portals_and_openings_links(self):
        ubs_page = (
            '<a href="/TGnewUI/Search/home/HomeWithPreLoad?PageType=searchResults">'
            'Search job opportunities</a>'
        )
        visa_page = '<a href="/careers/view-job-openings">View job openings</a>'
        self.assertIn(
            "/TGnewUI/Search/home/HomeWithPreLoad",
            GenericFetcher._find_search_page_url(
                ubs_page, "https://www.ubs.com/global/en/careers.html"
            ),
        )
        self.assertEqual(
            GenericFetcher._find_search_page_url(
                visa_page, "https://www.visa.com/careers"
            ),
            "https://www.visa.com/careers/view-job-openings",
        )

    def test_generic_finds_catalogue_from_path_or_button_target(self):
        page = (
            '<a href="/careers/open-positions">Explore our opportunities</a>'
            '<button data-url="/jobs">View all roles</button>'
        )
        self.assertEqual(
            GenericFetcher._find_search_page_url(
                page,
                "https://acme.test/careers",
            ),
            "https://acme.test/careers/open-positions",
        )

    def test_generic_follows_open_roles_link_from_landing_page(self):
        fetcher = GenericFetcher(
            "Goldman Sachs",
            "https://www.goldmansachs.com/careers",
        )
        self.assertEqual(
            fetcher._find_search_page_url(
                '<a href="https://higher.gs.com/results">Open Roles</a>',
                "https://www.goldmansachs.com/careers",
            ),
            "https://higher.gs.com/results",
        )

    def test_generic_advances_offset_without_next_link(self):
        self.assertEqual(
            GenericFetcher._next_offset_url(
                "https://careers.example.test/search?start=0&rows=100", 100
            ),
            "https://careers.example.test/search?start=100&rows=100",
        )
        self.assertEqual(
            GenericFetcher._next_offset_url(
                "https://careers.example.test/search?start=100&rows=100", 37
            ),
            "",
        )
        self.assertEqual(
            GenericFetcher._next_offset_url(
                "https://careers.example.test/search?ref=search&search=getAllJobs&start=100&rows=200",
                100,
            ),
            "https://careers.example.test/search?ref=search&search=getAllJobs&start=200&rows=300",
        )

    def test_workable_public_results_are_parsed(self):
        fetcher = WorkableFetcher("Acme", "https://apply.workable.com/acme/")
        fetcher._client = FakeWorkableClient()
        jobs = fetcher.fetch_job_list()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "London, United Kingdom")
        self.assertEqual(jobs[0].team, "Engineering")

    def test_workable_handles_single_string_department_without_splitting_characters(self):
        class Response:
            status_code = 200

            @staticmethod
            def json():
                return {"results": [{
                    "title": "Engineer",
                    "shortcode": "ENG-1",
                    "department": "Engineering",
                }]}

        fetcher = WorkableFetcher("Acme", "https://apply.workable.com/acme/")
        fetcher._client = type("Client", (), {"post": lambda _self, *_args, **_kwargs: Response()})()
        jobs = fetcher.fetch_job_list()
        self.assertEqual(jobs[0].team, "Engineering")

    def test_amazon_continues_when_total_hits_is_omitted(self):
        class Client:
            def __init__(self):
                self.calls = 0

            def get(self, *_args, **_kwargs):
                self.calls += 1
                if self.calls == 1:
                    return FakeResponse({"jobs": [
                        {"id_icims": str(index), "title": f"Engineer {index}"}
                        for index in range(100)
                    ]})
                return FakeResponse({"jobs": []})

        fetcher = AmazonFetcher("Amazon", "https://www.amazon.jobs/")
        client = Client()
        fetcher._client = client
        jobs = fetcher.fetch_job_list()
        self.assertEqual(len(jobs), 100)
        self.assertEqual(client.calls, 2)

    def test_smartrecruiters_ignores_a_non_object_api_response(self):
        fetcher = SmartRecruitersFetcher(
            "Acme", "https://jobs.smartrecruiters.com/acme"
        )
        fetcher._client = type("Client", (), {
            "get": lambda _self, *_args, **_kwargs: FakeResponse(["invalid"]),
        })()
        self.assertEqual(fetcher.fetch_job_list(), [])

    def test_workday_uses_unlabelled_bullet_field_location(self):
        fetcher = WorkdayFetcher(
            "Acme", "https://acme.wd1.myworkdayjobs.com/External"
        )
        self.assertEqual(
            fetcher._extract_location({
                "bulletFields": ["R00326346", "London", "United Kingdom"],
            }),
            "London; United Kingdom",
        )

    def test_workday_stops_when_offset_repeats_the_same_postings(self):
        class RepeatingWorkdayClient:
            def __init__(self):
                self.calls = 0

            def post(self, *_args, **_kwargs):
                self.calls += 1
                return FakeResponse({
                    "total": 100,
                    "jobPostings": [
                        {
                            "title": "Software Engineer",
                            "externalPath": f"/job/London/{index}",
                            "bulletFields": [f"R{index}", "London"],
                        }
                        for index in range(20)
                    ],
                })

        fetcher = WorkdayFetcher(
            "Acme", "https://acme.wd1.myworkdayjobs.com/External"
        )
        client = RepeatingWorkdayClient()
        fetcher._client = client
        jobs = fetcher._fetch_from_search_api()
        self.assertEqual(len(jobs), 20)
        self.assertEqual(client.calls, 2)

    def test_generic_json_reads_nested_work_location(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/jobs")
        jobs = fetcher._extract_jobs_from_json({
            "jobs": [{
                "id": "123",
                "title": "Software Engineer",
                "url": "/jobs/123",
                "workLocation": {"city": "Dublin", "country": "Ireland"},
            }],
        }, "https://careers.example.test/jobs")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Dublin, Ireland")

    def test_generic_reads_ssr_preload_jobs_with_uppercase_ats_keys(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/jobs")
        html = '''<script>window.__PRELOAD_STATE__ = {"jobSearch": {"jobs": [{
            "requisitionID": "R123", "title": "Software Engineer",
            "applyURL": "https://ats.example.test/job/123",
            "locations": [{"city": "Cork", "country": "Ireland"}]
        }]}};</script>'''
        jobs = fetcher._extract_jobs_from_html(html, "https://careers.example.test/jobs")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Cork, Ireland")

    def test_generic_reads_inline_card_job_location_metadata(self):
        fetcher = GenericFetcher("Acme", "https://careers.example.test/jobs")
        html = '''<a href="/jobs/123" @click='dataLayer.push({"job_location":"Shanghai"})'>
            <h2>Software Engineer</h2></a>'''
        jobs = fetcher._extract_jobs_from_html(html, "https://careers.example.test/jobs")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Shanghai")

    def test_remote_role_is_not_rejected_by_office_country(self):
        location_filter = LocationFilter(["United Kingdom"], allow_remote=True)
        self.assertTrue(location_filter.matches("Tbilisi, Georgia; Remote"))

    def test_country_city_match_does_not_use_partial_city_tokens(self):
        location_filter = LocationFilter(["United Kingdom"], allow_remote=False)
        self.assertFalse(location_filter.matches("New York, NY"))
        self.assertTrue(location_filter.matches("York, England"))

        city_filter = LocationFilter(["York"], allow_remote=False)
        self.assertFalse(city_filter.matches("New York, NY"))
        self.assertTrue(city_filter.matches("York, England"))

    def test_country_name_does_not_match_a_longer_place_word(self):
        location_filter = LocationFilter(["China"], allow_remote=False)
        self.assertFalse(location_filter.matches("Chinatown"))
        self.assertTrue(location_filter.matches("Shanghai, China"))

    def test_lowercase_words_are_not_treated_as_iso_country_codes(self):
        location_filter = LocationFilter(["Germany"], allow_remote=False)
        self.assertFalse(location_filter.matches(
            "Heredia, Provincia de Heredia, Costa Rica"
        ))
        self.assertTrue(location_filter.matches("Berlin, DE"))

    def test_workday_region_labels_match_their_configured_country(self):
        location_filter = LocationFilter(["Australia"], allow_remote=False)
        self.assertTrue(location_filter.matches("Sydney CBD Area"))
        self.assertTrue(location_filter.matches("SA Adelaide CBD Area"))
        self.assertTrue(location_filter.matches("Tasmania Area"))
        self.assertTrue(location_filter.matches("Perth North Coast"))
        self.assertFalse(location_filter.matches("Bangalore - Manyata Tech Park Road"))

    def test_explicit_country_wins_for_same_named_city(self):
        location_filter = LocationFilter(["United Kingdom"], allow_remote=False)
        self.assertFalse(location_filter.matches("London, Ontario, Canada"))
        self.assertTrue(location_filter.matches("London, England, United Kingdom"))

    def test_location_filter_ignores_ats_wrapping_quotes(self):
        location_filter = LocationFilter(["United Kingdom"], allow_remote=False)
        self.assertTrue(location_filter.matches("'London, United Kingdom'"))

    def test_explicit_city_filter_is_not_blocked_without_country_config(self):
        location_filter = LocationFilter(["London"], allow_remote=False)
        self.assertTrue(location_filter.matches("London, England, United Kingdom"))

    def test_generic_reads_location_from_sibling_card_element(self):
        page = '''
            <ul>
              <li class="sr-job-item">
                <a href="/job/london/backend-engineer/287/12345">
                  Backend Engineer &amp; Platform
                </a>
                <span class="sr-job-location">London, England, United Kingdom</span>
              </li>
            </ul>
        '''
        fetcher = GenericFetcher("Acme", "https://jobs.example.test/search-jobs")
        jobs = fetcher._extract_jobs_from_html(page, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].title, "Backend Engineer & Platform")
        self.assertEqual(jobs[0].location, "London, England, United Kingdom")

    def test_generic_reads_avature_literal_location_label(self):
        page = '''
        <li class="result-card">
          <a href="/en_US/careers/JobDetail/123">Platform Engineer</a>
          <span>Location: London, United Kingdom</span>
        </li>
        '''
        jobs = GenericFetcher("Koch", "https://koch.avature.net/en_US/careers/SearchJobs/")._extract_jobs_from_html(
            page,
            "https://koch.avature.net/en_US/careers/SearchJobs/",
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "London, United Kingdom")

    def test_generic_reads_avature_location_from_div_result_card(self):
        page = '''
        <div class="job-list-item">
          <a href="/en_US/careers/JobDetail/456">Data Engineer</a>
          <div class="metadata"><span>Location:</span> Singapore</div>
        </div>
        '''
        jobs = GenericFetcher("Koch", "https://koch.avature.net/en_US/careers/SearchJobs/")._extract_jobs_from_html(
            page,
            "https://koch.avature.net/en_US/careers/SearchJobs/",
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Singapore")

    def test_generic_formats_structured_embedded_locations(self):
        page = '''
        <script type="application/json">
          {"items": [{"title": "Platform Engineer", "url": "/jobs/789",
          "locations": [{"city": "Sydney", "country": "Australia"}]}]}
        </script>
        '''
        fetcher = GenericFetcher("Koch", "https://koch.avature.net/en_US/careers/SearchJobs/")
        jobs = fetcher._extract_jobs_from_html(page, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Sydney, Australia")

    def test_generic_reads_location_from_nested_div_card(self):
        page = '''
            <div class="job-list--card">
              <div class="list-item--card">
                <a href="/job/london/backend-engineer/13015/12345">
                  <strong>Backend Engineer</strong>
                </a>
                <div class="job-location">London, United Kingdom</div>
                <div class="job-date"><span>17 Aug</span></div>
              </div>
              <div class="list-item--card">
                <a href="/job/pune/java-engineer/13015/67890">
                  <strong>Java Engineer</strong>
                </a>
                <div class="job-location">Pune, India</div>
              </div>
            </div>
        '''
        fetcher = GenericFetcher("Acme", "https://jobs.example.test/search-jobs")
        jobs = fetcher._extract_jobs_from_html(page, fetcher.career_url)
        self.assertEqual(
            [(job.title, job.location) for job in jobs],
            [
                ("Backend Engineer", "London, United Kingdom"),
                ("Java Engineer", "Pune, India"),
            ],
        )

    def test_generic_reads_location_from_rendered_div_card(self):
        class FakePage:
            def evaluate(self, _script):
                return [{
                    "url": "https://jobs.example.test/job/12345",
                    "location": "  Dublin, Ireland  ",
                }]

        jobs = [Job(
            company="Acme",
            title="Backend Engineer",
            url="https://jobs.example.test/job/12345",
        )]
        GenericFetcher._enrich_jobs_from_rendered_cards(FakePage(), jobs)
        self.assertEqual(jobs[0].location, "Dublin, Ireland")

    def test_google_parses_server_rendered_jobs_and_all_locations(self):
        fetcher = GoogleFetcher(
            "Google",
            "https://www.google.com/about/careers/applications/jobs/results/",
        )
        jobs, total, page_size = fetcher._parse_structured_page(
            self._google_results_page("123456789012345678", total=42),
            fetcher.career_url,
        )
        self.assertEqual((len(jobs), total, page_size), (1, 42, 1))
        self.assertEqual(
            jobs[0].location,
            "London, United Kingdom; Dublin, Ireland",
        )
        self.assertEqual(
            jobs[0].url,
            "https://www.google.com/about/careers/applications/jobs/results/"
            "123456789012345678-senior-software-engineer",
        )

    def test_google_uses_http_pagination_without_browser(self):
        class FakeGoogleResponse:
            status_code = 200

            def __init__(self, text, url):
                self.text = text
                self.url = url

        class FakeGoogleClient:
            def __init__(self, owner):
                self.owner = owner
                self.pages = []

            def get(self, url):
                page = int(url.rsplit("page=", 1)[1])
                self.pages.append(page)
                return FakeGoogleResponse(
                    self.owner._google_results_page(
                        f"{page:018d}",
                        total=2,
                    ),
                    url,
                )

        fetcher = GoogleFetcher(
            "Google",
            "https://www.google.com/about/careers/applications/jobs/results/",
        )
        fake_client = FakeGoogleClient(self)
        fetcher._client = fake_client
        fetcher._fetch_with_playwright = lambda: self.fail("browser fallback used")
        jobs = fetcher.fetch_job_list()
        self.assertEqual(sorted(fake_client.pages), [1, 2])
        self.assertEqual(len(jobs), 2)

    def test_meta_extracts_jobs_from_changed_graphql_wrappers(self):
        data = {
            "data": {
                "search": {
                    "results": [{
                        "jobId": "12345",
                        "jobTitle": "Software Engineer",
                        "locations": ["London, United Kingdom"],
                        "team": "Engineering",
                    }]
                }
            }
        }
        records = MetaFetcher._extract_job_records(data)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["jobId"], "12345")

    def test_query_job_ids_are_not_deduplicated(self):
        first = Job("Acme", "One", "https://jobs.test/view?jobId=100&utm=x")
        second = Job("Acme", "Two", "https://jobs.test/view?jobId=101&utm=x")
        self.assertNotEqual(first.canonical_url, second.canonical_url)
        self.assertEqual(first.canonical_url, "https://jobs.test/view?jobid=100")

    def test_detector_rejects_non_public_vendor_urls(self):
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://cookie-policy-scripts.icims.com/acme/jobs/script.js", "icims"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://app.teamtailor.com/companies/acme/dashboard", "teamtailor"
        ))
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://acme.teamtailor.com/jobs", "teamtailor"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://app.eightfold.ai", "eightfold"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://rmkcdn.successfactors.com/theme/favicon.ico", "successfactors"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://tbcdn.talentbrew.com/company/1/banner.webp", "talentbrew"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://boards.greenhouse.io/embed", "greenhouse"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://apply.workable.com/j", "workable"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://apply.workable.com/api/v3/accounts/acme/jobs", "workable"
        ))
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://apply.workable.com/acme/jobs", "workable"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://wd1.myworkdaysite.com/recruiting", "workday"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://career.recruitee.com", "recruitee"
        ))
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://acme.recruitee.com/careers", "recruitee"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://jobs.smartrecruiters.com/my-applications", "smartrecruiters"
        ))
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://jobs.smartrecruiters.com/acme", "smartrecruiters"
        ))

    def test_detector_prefers_most_referenced_board(self):
        candidates = [
            "https://job-boards.greenhouse.io/child/jobs/1",
            "https://job-boards.greenhouse.io/main/jobs/2",
            "https://job-boards.greenhouse.io/main/jobs/3",
        ]
        self.assertEqual(
            ATSDetector._normalize_ats_url(
                ATSDetector._best_candidate_url(candidates), "greenhouse"
            ),
            "https://job-boards.greenhouse.io/main",
        )

    def test_detector_normalizes_browser_api_urls_to_public_boards(self):
        self.assertEqual(
            ATSDetector._normalize_ats_url(
                "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/External/jobs",
                "workday",
            ),
            "https://acme.wd3.myworkdayjobs.com/External",
        )
        self.assertEqual(
            ATSDetector._normalize_ats_url(
                "https://boards-api.greenhouse.io/v1/boards/acme/jobs",
                "greenhouse",
            ),
            "https://job-boards.greenhouse.io/acme",
        )
        self.assertEqual(
            ATSDetector._normalize_ats_url(
                "https://boards-api.greenhouse.io/v1/boards/cockroachlabs\\/jobs",
                "greenhouse",
            ),
            "https://job-boards.greenhouse.io/cockroachlabs",
        )

    def test_detector_accepts_regional_greenhouse_board_hosts(self):
        url = "https://job-boards.eu.greenhouse.io/imc"
        self.assertEqual(ATSDetector._check_url_patterns(url), "greenhouse")
        self.assertTrue(ATSDetector.is_public_board_url(url, "greenhouse"))

    def test_pagination_preserves_required_trailing_slash(self):
        self.assertEqual(
            GenericFetcher._merge_query_params(
                "https://jobs.example.com/en/jobs/",
                "https://jobs.example.com/en/jobs?page=2&pagesize=10",
            ),
            "https://jobs.example.com/en/jobs/?page=2&pagesize=10",
        )

    def test_greenhouse_api_url_extracts_token_after_boards_segment(self):
        fetcher = GreenhouseFetcher(
            "Cockroach Labs",
            "https://boards-api.greenhouse.io/v1/boards/cockroachlabs\\/jobs",
        )
        self.assertEqual(fetcher.board_tokens, ["cockroachlabs"])

    def test_greenhouse_rejects_embed_placeholder_tokens(self):
        self.assertEqual(
            GreenhouseFetcher._clean_board_tokens(
                ["embed", "v1", "cockroachlabs\\/jobs", "valid_board"]
            ),
            ["cockroachlabs", "valid_board"],
        )

    def test_greenhouse_recovers_partial_api_from_white_label_board_html(self):
        class Response:
            def __init__(self, status_code, data=None, text="", url=""):
                self.status_code = status_code
                self._data = data
                self.text = text
                self.url = url

            def json(self):
                return self._data

        class Client:
            def get(self, url):
                if "boards-api.greenhouse.io" in url:
                    return Response(
                        200,
                        {
                            "jobs": [{
                                "title": "API Job",
                                "absolute_url": "https://jobs.example.com/jobs/api-job/1",
                                "location": {"name": "Remote"},
                            }],
                            "meta": {"total": 2},
                        },
                        url=url,
                    )
                return Response(
                    200,
                    text=(
                        '<a href="/jobs/html-job/2">'
                        '<span>HTML Job</span></a>'
                    ),
                    url="https://jobs.example.com/",
                )

        fetcher = GreenhouseFetcher("Example", "https://boards.greenhouse.io/example")
        fetcher._client = Client()
        jobs = fetcher.fetch_job_list()

        self.assertEqual({job.title for job in jobs}, {"API Job", "HTML Job"})
        self.assertEqual(jobs[1].url, "https://jobs.example.com/jobs/html-job/2")

    def test_generic_remembers_ats_from_browser_traffic(self):
        fetcher = GenericFetcher("Acme", "https://acme.test/careers")
        fetcher._record_ats_candidate(
            "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/External/jobs"
        )
        self.assertEqual(fetcher.discovered_ats_type, "workday")
        self.assertEqual(
            fetcher.discovered_ats_url,
            "https://acme.wd3.myworkdayjobs.com/External",
        )

    def test_generic_recognizes_eightfold_on_company_owned_career_domain(self):
        fetcher = GenericFetcher("Acme", "https://acme.test/careers")
        fetcher._record_ats_candidates_from_html(
            '<code id="pcsx-data">{}</code>',
            "https://careers.acme.test/careers",
        )
        self.assertEqual(fetcher.discovered_ats_type, "eightfold")
        self.assertEqual(
            fetcher.discovered_ats_url,
            "https://careers.acme.test/careers",
        )

    def test_generic_returns_before_browser_when_static_page_discovers_ats(self):
        fetcher = GenericFetcher("Acme", "https://careers.acme.test/")

        def discover_ats():
            fetcher.discovered_ats_type = "successfactors"
            fetcher.discovered_ats_url = "https://careers.acme.test/"
            return []

        fetcher._fetch_simple = discover_ats
        fetcher._fetch_with_playwright = lambda: self.fail("browser fallback used")
        self.assertEqual(fetcher.fetch_job_list(), [])

    def test_generic_browser_budget_expires_without_affecting_http_fetches(self):
        fetcher = GenericFetcher("Acme", "https://acme.test/careers")
        fetcher._browser_deadline = perf_counter() - 0.01
        self.assertTrue(fetcher._browser_budget_expired())
        fetcher._browser_deadline = None
        self.assertFalse(fetcher._browser_budget_expired())

    def test_generic_probes_one_careers_subdomain_after_www_access_denial(self):
        self.assertEqual(
            GenericFetcher._alternate_careers_host_url(
                "https://www.example.com/careers?source=profile",
                403,
                set(),
            ),
            "https://careers.example.com/",
        )
        self.assertEqual(
            GenericFetcher._alternate_careers_host_url(
                "https://www.example.com/careers",
                404,
                set(),
            ),
            "",
        )

    def test_successfactors_builds_public_pagination_from_pager(self):
        page_html = """
        <span class="paginationLabel">Results <b>1 – 25</b> of <b>321</b></span>
        <a href="/go/Search-Jobs/123/25/?q=" title="Page 2">2</a>
        """
        urls = SuccessFactorsFetcher("Acme", "https://careers.example.com/")._public_page_urls(
            page_html,
            "https://careers.example.com/go/Search-Jobs/123/?q=",
        )
        self.assertEqual(len(urls), 12)
        self.assertEqual(
            urls[0],
            "https://careers.example.com/go/Search-Jobs/123/25/?q=",
        )
        self.assertEqual(
            urls[-1],
            "https://careers.example.com/go/Search-Jobs/123/300/?q=",
        )

    def test_generic_does_not_treat_successfactors_go_categories_as_jobs(self):
        jobs = GenericFetcher("Acme", "https://careers.example.test/")._extract_jobs_from_html(
            '<a href="/go/Professionals/2744501/">Professionals</a>',
            "https://careers.example.test/",
        )
        self.assertEqual(jobs, [])

    def test_orchestrator_reuses_valid_registry_board_url(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            companies_path = root / "companies.yaml"
            registry_path = root / "companies_registry.json"
            companies_path.write_text(yaml.safe_dump({"companies": [{
                "name": "Acme",
                "career_url": "https://www.acme.test/careers",
                "ats_type": "workday",
            }]}))
            registry_path.write_text(json.dumps({"companies": [{
                "name": "Acme",
                "career_url": "https://acme.wd3.myworkdayjobs.com/External",
                "ats_type": "workday",
            }]}))

            orchestrator = Orchestrator.__new__(Orchestrator)
            orchestrator.companies_file = str(companies_path)
            orchestrator.registry = CompanyRegistry(str(registry_path))

            companies = orchestrator._load_companies()

            self.assertEqual(
                companies[0].career_url,
                "https://acme.wd3.myworkdayjobs.com/External",
            )
            self.assertEqual(
                orchestrator._profile_career_urls["acme"],
                "https://www.acme.test/careers",
            )
            self.assertEqual(
                orchestrator.registry.get("Acme").career_url,
                "https://acme.wd3.myworkdayjobs.com/External",
            )

    def test_orchestrator_discards_phenom_content_asset_from_registry(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            companies_path = root / "companies.yaml"
            registry_path = root / "companies_registry.json"
            companies_path.write_text(yaml.safe_dump({"companies": [{
                "name": "Acme",
                "career_url": "https://careers.acme.test/global/en/home",
                "ats_type": "unknown",
            }]}))
            registry_path.write_text(json.dumps({"companies": [{
                "name": "Acme",
                "career_url": "https://content-ir.phenompeople.com",
                "ats_type": "phenom",
            }]}))

            orchestrator = Orchestrator.__new__(Orchestrator)
            orchestrator.companies_file = str(companies_path)
            orchestrator.registry = CompanyRegistry(str(registry_path))

            companies = orchestrator._load_companies()

            self.assertEqual(
                companies[0].career_url,
                "https://careers.acme.test/global/en/home",
            )
            self.assertEqual(companies[0].ats_type, "unknown")

    def test_oracle_fetcher_paginates_all_public_requisitions(self):
        fetcher = OracleFetcher(
            "Acme",
            "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/Careers",
        )
        client = FakeOracleClient()
        fetcher._client = client
        jobs = fetcher.fetch_job_list()
        self.assertEqual(len(jobs), 200)
        self.assertEqual(client.offsets, [0, 100])
        self.assertEqual(jobs[0].location, "London; Hybrid")

    def test_recruitee_public_offers_are_parsed(self):
        fetcher = RecruiteeFetcher("Acme", "https://acme.recruitee.com/")
        fetcher._client = FakeRecruiteeClient()
        jobs = fetcher.fetch_job_list()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "London, United Kingdom; Hybrid")
        self.assertEqual(jobs[0].team, "Engineering")

    def test_talentbrew_reads_total_and_page_size(self):
        page = (
            '<meta name="search-analytics-total-jobs" content="31">'
            '<meta name="search-analytics-jobIds" '
            'content="{&quot;1&quot;:0,&quot;2&quot;:0}">'
        )
        self.assertEqual(
            TalentBrewFetcher._meta_int(page, "search-analytics-total-jobs"),
            31,
        )
        self.assertEqual(TalentBrewFetcher._analytics_page_size(page), 2)
        self.assertEqual(
            TalentBrewFetcher._page_url(
                "https://jobs.example.test/search-jobs?q=java", 3
            ),
            "https://jobs.example.test/search-jobs?q=java&p=3",
        )
        self.assertEqual(TalentBrewFetcher.PAGE_WORKERS, 8)

    def test_talentbrew_reads_meta_values_when_content_precedes_name(self):
        page = (
            '<meta content="31" name="search-analytics-total-jobs">'
            '<meta content="{&quot;1&quot;:0,&quot;2&quot;:0}" '
            'name="search-analytics-jobIds">'
        )
        self.assertEqual(
            TalentBrewFetcher._meta_int(page, "search-analytics-total-jobs"),
            31,
        )
        self.assertEqual(TalentBrewFetcher._analytics_page_size(page), 2)

    def test_apple_parses_job_card_location_and_team(self):
        page = '''
        <li data-core-accordion-item="">
          <a href="/en-us/details/123/platform-engineer?team=SFTWR">
            Platform Engineer
          </a>
          <span class="team-name">Software and Services</span>
          <span id="search-store-name-1">London, United Kingdom</span>
        </li>
        '''
        fetcher = AppleFetcher("Apple", "https://jobs.apple.com/en-us/search")
        jobs = fetcher._parse_page(page, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "London, United Kingdom")
        self.assertEqual(jobs[0].team, "Software and Services")

    def test_eightfold_parses_modern_pcsx_data(self):
        page = (
            '<code id="pcsx-data">'
            '{&quot;domain&quot;:&quot;acme.com&quot;,'
            '&quot;configs&quot;:{&quot;pcsDomain&quot;:&quot;apply.acme.test&quot;}}'
            '</code>'
        )
        self.assertEqual(
            EightfoldFetcher._parse_embedded_data(page),
            {
                "domain": "acme.com",
                "configs": {"pcsDomain": "apply.acme.test"},
            },
        )

    def test_eightfold_formats_structured_location_objects(self):
        self.assertEqual(
            EightfoldFetcher._format_locations([
                {"city": "London", "countryName": "United Kingdom"},
                {"name": "Dublin, Ireland"},
            ]),
            "London, United Kingdom; Dublin, Ireland",
        )

    def test_eightfold_uses_a_per_page_timeout_without_catalogue_cutoff(self):
        self.assertEqual(EightfoldFetcher.PAGE_WORKERS, 4)
        self.assertEqual(EightfoldFetcher.PCSX_PAGE_TIMEOUT_SECONDS, 12.0)
        self.assertFalse(hasattr(EightfoldFetcher, "MAX_PCSX_CATALOGUE_SECONDS"))

    def test_generic_reads_react_job_cards_and_locations(self):
        page = (
            '<script>window.data={"items":[{"title":"AI Engineer",'
            '"location":"London","href":"/join-us/jobs/ai-engineer/"}],'
            '"totalCount":180}</script>'
        )
        fetcher = GenericFetcher("Optiver", "https://example.test/join-us/jobs/")
        jobs = fetcher._extract_jobs_from_html(page, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].title, "AI Engineer")
        self.assertEqual(jobs[0].location, "London")

    def test_generic_reads_icon_label_location_from_result_card(self):
        page = '''
        <article>
          <a href="/careers/JobDetail?jobId=12345">Software Engineer</a>
          <div><img alt="Office Location:" /><p>Sydney Office</p></div>
        </article>
        '''
        fetcher = GenericFetcher("Macquarie Group", "https://example.test/careers")
        jobs = fetcher._extract_jobs_from_html(page, fetcher.career_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Sydney Office")

    def test_generic_supports_job_records_offset_pagination(self):
        fetcher = GenericFetcher("Macquarie Group", "https://example.test/jobs")
        current = "https://example.test/jobs?jobRecordsPerPage=100&jobOffset=0"
        page = '<a href="?jobRecordsPerPage=100&jobOffset=9">2</a>'
        self.assertEqual(
            fetcher._find_next_page_url(page, current),
            "https://example.test/jobs?jobRecordsPerPage=100&jobOffset=9",
        )
        self.assertEqual(
            fetcher._next_offset_url(current, 100),
            "https://example.test/jobs?jobRecordsPerPage=100&jobOffset=100",
        )

    def test_generic_uses_advertised_larger_static_page_size(self):
        page = '''
          <a href="?jobRecordsPerPage=10&amp;jobOffset=10">Next</a>
          <a href="?jobRecordsPerPage=100&amp;jobOffset=0">100</a>
        '''
        self.assertEqual(
            GenericFetcher._maximize_static_page_size_url(
                page,
                "https://careers.example.test/SearchJobs/?jobRecordsPerPage=10&jobOffset=0",
            ),
            "https://careers.example.test/SearchJobs/?jobRecordsPerPage=100&jobOffset=0",
        )

    def test_generic_uses_avature_public_result_window(self):
        page = '<meta name="avature.portal.id" content="4" />'
        self.assertEqual(
            GenericFetcher._avature_page_size_url(
                page,
                "https://careers.example.test/SearchJobs/?jobRecordsPerPage=10&jobOffset=30",
            ),
            "https://careers.example.test/SearchJobs/?jobRecordsPerPage=100&jobOffset=0",
        )

    def test_generic_builds_finite_avature_offset_pages(self):
        page = '''
        <meta name="avature.portal.id" content="4">
        <div>Displaying 1-10 of 25 results</div>
        <a href="/search?jobRecordsPerPage=10&amp;jobOffset=10">2</a>
        '''
        urls = GenericFetcher._avature_page_urls(
            page,
            "https://jobs.example.test/search?jobRecordsPerPage=10&jobOffset=0",
            10,
            set(),
        )
        self.assertEqual(urls, [
            "https://jobs.example.test/search?jobRecordsPerPage=10&jobOffset=10",
            "https://jobs.example.test/search?jobRecordsPerPage=10&jobOffset=20",
        ])

    def test_generic_accepts_avature_searchjobs_child_from_portal_root(self):
        page = '''
        <meta name="avature.portal.id" content="4">
        <div>Displaying 1-10 of 25 results</div>
        <a href="/en_US/careers/SearchJobs?jobRecordsPerPage=10&amp;jobOffset=10">2</a>
        '''
        urls = GenericFetcher._avature_page_urls(
            page,
            "https://jobs.example.test/en_US/careers",
            10,
            {"https://jobs.example.test/en_US/careers"},
        )
        self.assertEqual(len(urls), 2)
        self.assertTrue(all("/en_US/careers/SearchJobs?" in url for url in urls))

    def test_generic_discovers_workday_board_from_ssr_apply_url(self):
        fetcher = GenericFetcher("Example", "https://careers.example.test/jobs")
        found = fetcher._record_embedded_ats_marker(
            '<script>var data={"applyURL":"https://acme.wd1.myworkdayjobs.com/'
            'AcmeCareers/job/London/Engineer_123"};</script>',
            fetcher.career_url,
        )
        self.assertTrue(found)
        self.assertEqual(fetcher.discovered_ats_type, "workday")
        self.assertEqual(
            fetcher.discovered_ats_url,
            "https://acme.wd1.myworkdayjobs.com/AcmeCareers",
        )

    def test_generic_uses_heading_not_whole_job_card_as_title(self):
        page = '''
        <a href="/jobs/123456/platform-engineer">
          <p>August 20, 2026 · London · Engineering</p>
          <h2>Platform Engineer</h2>
          <p>Long company description that is not part of the job title.</p>
        </a>
        '''
        jobs = GenericFetcher(
            "Acme", "https://careers.example.test/jobs"
        )._extract_jobs_from_html(page, "https://careers.example.test/jobs")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].title, "Platform Engineer")

    def test_generic_parallelizes_only_explicit_sprig_page_links(self):
        page = '''
          <button data-hx-get="/actions/sprig-core/components/render"></button>
          <a href="/jobs?page=2" aria-label="Go to page 2">2</a>
          <a href="/jobs?page=21" aria-label="Go to page 21">21</a>
        '''
        self.assertEqual(
            GenericFetcher._sprig_page_urls(
                page,
                "https://careers.example.test/jobs",
                {"https://careers.example.test/jobs"},
            ),
            [
                f"https://careers.example.test/jobs?page={page_number}"
                for page_number in range(2, 22)
            ],
        )

    def test_generic_does_not_parallelize_plain_page_links(self):
        page = '<a href="/jobs?page=21" aria-label="Go to page 21">21</a>'
        self.assertEqual(
            GenericFetcher._sprig_page_urls(
                page,
                "https://careers.example.test/jobs",
                set(),
            ),
            [],
        )

    def test_generic_does_not_treat_a_pagination_or_feed_url_as_a_large_page_option(self):
        page = '''
          <a href="#main">Skip to results</a>
          <a href="/SearchJobs/feed/?jobRecordsPerPage=9&amp;jobOffset=0">RSS</a>
          <a href="/SearchJobs/?jobRecordsPerPage=9&amp;jobOffset=9">Next</a>
        '''
        self.assertEqual(
            GenericFetcher._maximize_static_page_size_url(
                page,
                "https://careers.example.test/SearchJobs/?jobRecordsPerPage=100&jobOffset=0",
            ),
            "",
        )

    def test_generic_supports_taleo_folder_offset_pagination(self):
        current = (
            "https://jobs.example.test/SearchJobs/?folderId=42&"
            "folderOffset=0&folderRecordsPerPage=100"
        )
        self.assertEqual(
            GenericFetcher._next_offset_url(current, 100),
            "https://jobs.example.test/SearchJobs/?folderId=42&"
            "folderOffset=100&folderRecordsPerPage=100",
        )

    def test_generic_reads_optimizely_embedded_job_list(self):
        html = '''
        <pw-lazy-element data-list-json='{&quot;totalHits&quot;:2,&quot;leverListItems&quot;:[
          {&quot;url&quot;:&quot;/jobs/one&quot;,&quot;title&quot;:&quot;Backend Engineer&quot;,&quot;location&quot;:&quot;Stockholm&quot;},
          {&quot;url&quot;:&quot;/jobs/two&quot;,&quot;title&quot;:&quot;Data Engineer&quot;,&quot;location&quot;:&quot;Vilnius&quot;}
        ]}'></pw-lazy-element>
        '''
        jobs = GenericFetcher("SEB", "https://sebgroup.com/career")._extract_jobs_from_html(
            html,
            "https://sebgroup.com/career",
        )
        self.assertEqual([job.title for job in jobs], ["Backend Engineer", "Data Engineer"])
        self.assertEqual([job.location for job in jobs], ["Stockholm", "Vilnius"])

    def test_generic_reads_phenom_job_link_attributes(self):
        page = '<a ph-href="/ca/en/job/123456/Software-Engineer">Software Engineer</a>'
        jobs = GenericFetcher("RBC", "https://jobs.rbc.com/ca/en")._extract_jobs_from_html(
            page,
            "https://jobs.rbc.com/ca/en",
        )
        self.assertEqual(len(jobs), 1)
        self.assertIn("123456", jobs[0].url)

    def test_salesforce_parses_complete_public_feed(self):
        class Response:
            status_code = 200

            def json(self):
                return {"Report_Entry": [{
                    "Job_Posting_Title": "Software Engineer",
                    "External_Job_Posting_Site": "https://example.test/job/1",
                    "Locations": ["London"],
                }]}

        fetcher = SalesforceFetcher("Salesforce", "https://www.salesforce.com/company/careers/jobs")
        fetcher._client = type("Client", (), {"get": lambda _self, _url: Response()})()
        jobs = fetcher.fetch_job_list()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "London")

    def test_salesforce_falls_back_to_public_catalogue(self):
        class Response:
            def __init__(self, status_code, url, text=""):
                self.status_code = status_code
                self.url = url
                self.text = text

            def json(self):
                raise ValueError("not a feed")

        def get(_self, url):
            if "jobs_2.json" in url:
                return Response(404, url)
            return Response(
                200,
                "https://careers.salesforce.com/en/jobs/",
                '<a href="/en/jobs/123/Software-Engineer">Software Engineer</a>',
            )

        fetcher = SalesforceFetcher("Salesforce", "https://www.salesforce.com/company/careers/")
        fetcher._client = type("Client", (), {"get": get})()
        jobs = fetcher.fetch_job_list()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].source, "salesforce")


if __name__ == "__main__":
    unittest.main()
