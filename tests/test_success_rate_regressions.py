"""Regression tests for low-cost crawl success-rate improvements."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
import unittest
from unittest.mock import patch

from Argus.ats.fetcher import CareerFetcher
from Argus.ats.detector import ATSDetector
from Argus.ats.generic import GenericFetcher
from Argus.ats.pinpoint import PinpointFetcher
from Argus.ats.teamtailor import TeamtailorFetcher
from Argus.models import Company, Job
from Argus.orchestrator import Orchestrator
from Argus.registry import CompanyRegistry


class FakeResponse:
    def __init__(self, url, text="", payload=None, status_code=200):
        self.url = url
        self.text = text
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class SequenceClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def get(self, url):
        self.urls.append(url)
        return self.responses.pop(0)

    def close(self):
        pass


class EmptyFetcher(CareerFetcher):
    def fetch_job_list(self):
        return []


class SuccessfulGenericFetcher(CareerFetcher):
    calls = []

    def __init__(self, company_name, career_url, timeout=30.0):
        super().__init__(company_name, career_url, timeout)
        self.__class__.calls.append(career_url)

    def fetch_job_list(self):
        return [Job(self.company_name, "Engineer", f"{self.career_url}/jobs/1")]


class DiscoveringGenericFetcher(CareerFetcher):
    def __init__(self, company_name, career_url, timeout=30.0):
        super().__init__(company_name, career_url, timeout)
        self.discovered_ats_type = "pinpoint"
        self.discovered_ats_url = "https://acme.pinpointhq.com/"

    def fetch_job_list(self):
        return []


class DiscoveredFetcher(CareerFetcher):
    calls = 0

    def fetch_job_list(self):
        self.__class__.calls += 1
        return [Job(self.company_name, "Engineer", f"{self.career_url}postings/1")]


class RecordingStore:
    def save_jobs(self, jobs):
        return len(jobs)


class RecordingRegistry:
    def __init__(self):
        self.calls = []

    def update_crawl_result(self, *args):
        self.calls.append(args)


class SuccessRateRegressionTests(unittest.TestCase):
    def test_greenhouse_query_ids_remain_distinct_but_tracking_deduplicates(self):
        first = Job("Acme", "One", "https://acme.test/jobs?gh_jid=101&utm=x")
        second = Job("Acme", "Two", "https://acme.test/jobs?gh_jid=202&utm=x")
        duplicate = Job("Acme", "One", "https://acme.test/jobs?utm=y&gh_jid=101")

        self.assertNotEqual(first.canonical_url, second.canonical_url)
        self.assertEqual(first.canonical_url, duplicate.canonical_url)

    def test_generic_accepts_gh_jid_and_rejects_teamtailor_navigation(self):
        html = """
        <a href="/jobs?gh_jid=123">Platform Engineer</a>
        <a href="/people/123-jane-doe">Jane Doe Engineer</a>
        <a href="/locations/123-london">London Jobs</a>
        """
        jobs = GenericFetcher("Acme", "https://acme.test/")._extract_jobs_from_html(
            html, "https://acme.test/"
        )

        self.assertEqual([job.title for job in jobs], ["Platform Engineer"])

    def test_generic_keeps_job_nested_below_a_location_path(self):
        jobs = GenericFetcher("Acme", "https://acme.test/")._extract_jobs_from_html(
            '<a href="/locations/london/jobs/123-platform-engineer">'
            'Platform Engineer</a>',
            "https://acme.test/",
        )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].url, "https://acme.test/locations/london/jobs/123-platform-engineer")

    def test_teamtailor_normalizes_jobs_and_stops_on_repeated_page(self):
        first_page = """
        <ul id="jobs_list_container"><li>
          <a href="/jobs/101-platform-engineer"><span title="Platform Engineer">
            Platform Engineer</span></a>
          <div class="mt-1 text-md"><span>Engineering</span><span>·</span>
            <span>London</span><span>·</span><span>Hybrid</span></div>
        </li></ul><a rel="next" href="/jobs?page=2">Next</a>
        """
        second_page = """
        <ul id="jobs_list_container"><li>
          <a href="/jobs/102-data-engineer"><span title="Data Engineer">
            Data Engineer</span></a>
          <div class="mt-1 text-md"><span>Data</span><span>·</span>
            <span>Remote, UK</span><span>·</span><span>Fully Remote</span></div>
        </li></ul><a rel="next" href="/jobs?page=2">Next</a>
        """
        fetcher = TeamtailorFetcher("Acme", "https://acme.teamtailor.com/locations")
        fetcher._client = SequenceClient([
            FakeResponse("https://acme.teamtailor.com/jobs", first_page),
            FakeResponse("https://acme.teamtailor.com/jobs?page=2", second_page),
        ])

        jobs = fetcher.fetch_job_list()

        self.assertEqual(fetcher._client.urls[0], "https://acme.teamtailor.com/jobs")
        self.assertEqual([job.title for job in jobs], ["Platform Engineer", "Data Engineer"])
        self.assertEqual(jobs[0].location, "London; Hybrid")
        self.assertEqual(jobs[0].team, "Engineering")

    def test_pinpoint_parses_public_feed_and_ignores_bad_records(self):
        fetcher = PinpointFetcher("Acme", "https://acme.pinpointhq.com/jobs")
        fetcher._client = SequenceClient([FakeResponse(
            "https://acme.pinpointhq.com/postings.json",
            payload={"data": [
                None,
                {"title": ["bad"], "url": "/jobs/bad"},
                {
                    "title": "Risk Analyst",
                    "url": "/postings/123",
                    "location": {"name": "Remote, UK"},
                    "workplace_type_text": "Remote",
                    "job": {"department": {"name": "Risk"}},
                },
            ]},
        )])

        jobs = fetcher.fetch_job_list()

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Remote, UK")
        self.assertEqual(jobs[0].team, "Risk")

    def test_teamtailor_and_pinpoint_urls_are_normalized_and_validated(self):
        self.assertEqual(
            ATSDetector._normalize_ats_url(
                "https://acme.teamtailor.com/jobs/123-engineer", "teamtailor"
            ),
            "https://acme.teamtailor.com/jobs",
        )
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://acme.teamtailor.com/people/123-jane", "teamtailor"
        ))
        self.assertFalse(ATSDetector.is_public_board_url(
            "https://www.pinpointhq.com/privacy", "pinpoint"
        ))
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://acme.pinpointhq.com/postings.json", "pinpoint"
        ))

    def test_workday_internship_only_board_is_not_a_reusable_careers_url(self):
        internship_url = "https://3i.wd103.myworkdayjobs.com/en-US/Intern_Career"
        self.assertFalse(ATSDetector.is_public_board_url(internship_url, "workday"))
        self.assertFalse(ATSDetector.is_reusable_cached_board_url(
            internship_url,
            "workday",
        ))
        self.assertTrue(ATSDetector.is_public_board_url(
            "https://3i.wd103.myworkdayjobs.com/en-US/External_Career",
            "workday",
        ))

    def test_stale_cache_retries_profile_url_and_caches_only_success(self):
        orchestrator = Orchestrator.__new__(Orchestrator)
        orchestrator.timeout = 1
        orchestrator._stop_event = Event()
        orchestrator._run_stats_lock = Lock()
        orchestrator._run_fetched = 0
        orchestrator._run_saved = 0
        orchestrator._company_started = {}
        orchestrator._company_outcomes = {}
        orchestrator._profile_career_urls = {"acme": "https://acme.test/careers"}
        orchestrator._cached_registry_urls = {"acme": "https://old.test/jobs"}
        orchestrator.title_filter = None
        orchestrator.location_filter = None
        orchestrator.store = RecordingStore()
        orchestrator.registry = RecordingRegistry()
        company = Company("Acme", "https://old.test/jobs", "workday")
        orchestrator._get_fetcher = lambda unused: EmptyFetcher(
            "Acme", "https://old.test/jobs", 1
        )
        SuccessfulGenericFetcher.calls = []

        with patch("Argus.orchestrator.GenericFetcher", SuccessfulGenericFetcher), patch.object(
            Orchestrator,
            "_fetcher_classes",
            return_value={"workday": EmptyFetcher},
        ):
            jobs = orchestrator.crawl_company(company)

        self.assertEqual(SuccessfulGenericFetcher.calls, ["https://acme.test/careers"])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(
            orchestrator.registry.calls,
            [("Acme", "generic", "https://acme.test/careers")],
        )

    def test_generic_discovery_runs_the_dedicated_fetcher_once(self):
        orchestrator = Orchestrator.__new__(Orchestrator)
        orchestrator.timeout = 1
        orchestrator._stop_event = Event()
        DiscoveredFetcher.calls = 0

        with patch.object(
            Orchestrator,
            "_fetcher_classes",
            return_value={"pinpoint": DiscoveredFetcher},
        ):
            jobs, ats_type, url, _ = orchestrator._fetch_with_discovery(
                Company("Acme", "https://acme.test/careers"),
                DiscoveringGenericFetcher("Acme", "https://acme.test/careers"),
            )

        self.assertEqual(DiscoveredFetcher.calls, 1)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(ats_type, "pinpoint")
        self.assertEqual(url, "https://acme.pinpointhq.com/")

    def test_registry_recovers_from_damage_and_combines_crawl_update(self):
        with TemporaryDirectory() as temp_dir:
            registry_path = Path(temp_dir) / "registry.json"
            registry_path.write_text("{broken")
            registry = CompanyRegistry(str(registry_path))
            self.assertEqual(registry.list_all(), [])

            registry.add(Company("Acme", "https://acme.test/careers", "unknown"))
            with patch.object(registry, "_save", wraps=registry._save) as save:
                registry.update_crawl_result(
                    "Acme", "pinpoint", "https://acme.pinpointhq.com/"
                )
                self.assertEqual(save.call_count, 1)

            saved = json.loads(registry_path.read_text())
            self.assertEqual(saved["companies"][0]["ats_type"], "pinpoint")
            self.assertTrue(saved["companies"][0]["last_crawled"])
            self.assertFalse(any(path.name.endswith(".tmp") for path in Path(temp_dir).iterdir()))


if __name__ == "__main__":
    unittest.main()
