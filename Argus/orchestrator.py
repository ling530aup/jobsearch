"""Concurrent crawl orchestration for the job search agent."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import logging
from threading import Event, Lock
from time import perf_counter
import yaml
from pathlib import Path
from typing import Callable, List, Optional

from .models import Company, Job
from .registry import CompanyRegistry
from .filter import JobFilter, LocationFilter
from .store import JobStore
from .orchestrator_profile import CrawlProfileLoader
from .ats.fetcher_registry import ATSFetcherRegistry
from .ats import (
    ATSDetector,
    GenericFetcher,
)

logger = logging.getLogger(__name__)


class Orchestrator:
    """Orchestrates the job crawling process."""

    def __init__(
        self,
        companies_file: str,
        titles_file: str,
        output_dir: str = "job_results",
        timeout: float = 30.0,
        progress_callback: Optional[Callable[[int, int, str, str], None]] = None,
    ):
        """Initialize orchestrator.

        Args:
            companies_file: Path to companies YAML file.
            titles_file: Path to job titles YAML file.
            output_dir: Directory for storing results.
            timeout: Timeout for HTTP requests in seconds.
        """
        self.companies_file = companies_file
        self.titles_file = titles_file
        self.output_dir = output_dir
        self.timeout = timeout
        self.progress_callback = progress_callback
        self._run_stats_lock = Lock()
        self._run_saved = 0
        self._run_fetched = 0
        self._company_outcomes = {}
        self._company_started = {}
        self._stop_event = Event()
        self._profile_career_urls = {}
        self._cached_registry_urls = {}

        self.registry = CompanyRegistry()
        self.store = JobStore(output_dir)
        # Load configuration
        self.companies = self._load_companies()
        (
            self.target_titles,
            self.target_locations,
            self.exclude_levels,
            self.max_workers,
        ) = self._load_filters()
        self.title_filter = JobFilter(
            self.target_titles,
            exclude_levels=self.exclude_levels
        ) if self.target_titles else None
        self.location_filter = self._create_location_filter()

    def _load_companies(self) -> List[Company]:
        """Load companies from YAML file."""
        companies = []
        path = Path(self.companies_file)

        if not path.exists():
            print(f"Companies file not found: {self.companies_file}")
            return companies

        with open(path, "r") as f:
            data = yaml.safe_load(f)

        # Tests and integrations may construct an orchestrator without calling
        # __init__; initialize these compatibility-safe caches at this boundary.
        if not hasattr(self, "_profile_career_urls"):
            self._profile_career_urls = {}
        if not hasattr(self, "_cached_registry_urls"):
            self._cached_registry_urls = {}
        for company_data in data.get("companies", []):
            name = company_data.get("name")
            career_url = company_data.get("career_url")
            # Keep the user-maintained landing page available if a previously
            # resolved ATS board later expires or the employer changes vendor.
            if name and career_url:
                self._profile_career_urls[name.casefold()] = career_url
            ats_type = company_data.get("ats_type")
            detected = self.registry.get(name) if name else None
            cached_board_is_valid = bool(
                detected
                and detected.ats_type
                and detected.ats_type != "unknown"
                and ATSDetector.is_reusable_cached_board_url(
                    detected.career_url,
                    detected.ats_type,
                )
            )
            if (
                cached_board_is_valid
                and (
                    not ats_type
                    or ats_type == "unknown"
                    or ats_type == detected.ats_type
                )
            ):
                ats_type = detected.ats_type
                # A registry URL has already been resolved and validated as a
                # public ATS board. Reusing it avoids re-detecting hundreds of
                # corporate landing pages on every run. In particular, do not
                # let add_many() below replace that working URL with the
                # profile's corporate URL before crawling starts.
                career_url = detected.career_url
                self._cached_registry_urls[name.casefold()] = career_url
            company = Company(
                name=name,
                career_url=career_url,
                ats_type=ats_type,
            )
            companies.append(company)

        # Rewriting the complete registry once per company made startup
        # perform hundreds of serialized file writes for large profiles.
        self.registry.add_many(companies)

        return companies

    def _load_filters(self) -> tuple:
        """Compatibility facade for the reusable profile configuration loader."""
        profile = CrawlProfileLoader(self.titles_file).load()
        return (
            profile.titles,
            profile.locations,
            profile.exclude_levels,
            profile.max_workers,
        )

    def _create_location_filter(self) -> Optional[LocationFilter]:
        """Create location filter from config."""
        if not self.target_locations:
            return None

        # Check if 'remote' is in locations
        locations_lower = [str(loc).casefold() for loc in self.target_locations]
        allow_remote = "remote" in locations_lower

        # Filter out 'remote' from location list (handled separately).
        physical_locations = [
            loc for loc in self.target_locations if str(loc).casefold() != "remote"
        ]

        return LocationFilter(physical_locations, allow_remote=allow_remote)

    def _get_fetcher(self, company: Company):
        """Get appropriate fetcher for a company."""
        ats_type = company.ats_type
        effective_url = company.career_url

        # Resolve corporate career landing pages to the actual ATS board. This
        # matters even when ats_type is already configured: passing a corporate
        # hostname to a Workday/Greenhouse adapter produces a valid-looking but
        # completely wrong API URL.
        with ATSDetector(timeout=self.timeout) as detector:
            if not ats_type or ats_type in {"unknown", "generic", "custom"}:
                logger.info("[%s] detecting ATS", company.name)
                detected_type = detector.detect(company.career_url)
                if detected_type != "unknown" or not ats_type:
                    ats_type = detected_type
                    company.ats_type = ats_type
                logger.info("[%s] detected ATS=%s", company.name, detected_type)
            elif ats_type in detector.ATS_PATTERNS:
                detected_type = detector.detect(company.career_url)
                if detected_type != "unknown" and detected_type != ats_type:
                    logger.info(
                        "[%s] corrected stale ATS type %s -> %s",
                        company.name,
                        ats_type,
                        detected_type,
                    )
                    ats_type = detected_type
                    company.ats_type = ats_type
                elif detected_type == "unknown":
                    # A cached ATS type can become stale when a company
                    # changes careers vendors. Do not keep sending a stale
                    # adapter to a URL that current detection cannot verify.
                    logger.info(
                        "[%s] clearing stale ATS type %s; detection returned unknown",
                        company.name,
                        ats_type,
                    )
                    ats_type = "unknown"
                    company.ats_type = ats_type
            if ats_type in detector.ATS_PATTERNS:
                effective_url = detector.resolve_url(company.career_url, ats_type)
                if effective_url != company.career_url:
                    logger.info("[%s] resolved ATS URL: %s", company.name, effective_url)
            elif detector.resolved_url and detector.resolved_url != company.career_url:
                # The detector already followed a redirect. Reuse its final
                # page for GenericFetcher instead of starting another client
                # at the original URL and repeating the 301/302 chain.
                effective_url = detector.resolved_url
                logger.info(
                    "[%s] reusing final redirected URL: %s",
                    company.name,
                    effective_url,
                )

        # Do not persist a merely detected URL yet. Corporate pages often
        # contain links to a parent, subsidiary or vendor asset; cache the
        # resolution only after its fetcher proves that it returns jobs.
        company.ats_type = ats_type
        company.career_url = effective_url

        fetcher_class = ATSFetcherRegistry.resolve(ats_type)
        fetcher = fetcher_class(company.name, effective_url, self.timeout)
        fetcher.set_stop_event(self._stop_event)
        return fetcher

    @staticmethod
    def _fetcher_classes() -> dict:
        """Compatibility facade for the reusable ATS fetcher registry."""
        return ATSFetcherRegistry.classes()

    @classmethod
    def _ats_type_for_fetcher(cls, fetcher) -> str:
        """Return the registered ATS name for a concrete fetcher instance."""
        for ats_type, fetcher_class in cls._fetcher_classes().items():
            if isinstance(fetcher, fetcher_class):
                return ats_type
        return "generic"

    def _fetch_with_discovery(self, company: Company, fetcher) -> tuple:
        """Run one fetcher and at most one adapter discovered by that fetcher.

        Returning the proven type and URL separately prevents detection-only
        candidates from leaking into the persistent registry.
        """
        with fetcher:
            jobs = fetcher.fetch_job_list()
            fetcher_client = getattr(fetcher, "_client", None)
            blocked_by_http = bool(
                fetcher_client
                and getattr(fetcher_client, "last_status_code", None) in {403, 451}
            )
            discovered_type = getattr(fetcher, "discovered_ats_type", "")
            discovered_url = getattr(fetcher, "discovered_ats_url", "")

        proven_type = self._ats_type_for_fetcher(fetcher) if jobs else ""
        proven_url = fetcher.career_url if jobs else ""
        discovered_class = self._fetcher_classes().get(discovered_type)
        if (
            discovered_class
            and discovered_class is not fetcher.__class__
            and discovered_url
        ):
            logger.info(
                "[%s] discovered ATS=%s at %s; retrying once with %s",
                company.name,
                discovered_type,
                discovered_url,
                discovered_class.__name__,
            )
            discovered_fetcher = discovered_class(
                company.name,
                discovered_url,
                self.timeout,
            )
            discovered_fetcher.set_stop_event(self._stop_event)
            with discovered_fetcher:
                discovered_jobs = discovered_fetcher.fetch_job_list()
            if discovered_jobs:
                return discovered_jobs, discovered_type, discovered_url, False

        return jobs, proven_type, proven_url, blocked_by_http

    def crawl_company(self, company: Company) -> List[Job]:
        """Crawl jobs from a single company.

        Args:
            company: Company to crawl.

        Returns:
            List of Job objects found.
        """
        started_at = perf_counter()
        with self._run_stats_lock:
            self._company_started[company.name] = started_at
        logger.info("[%s] crawl started", company.name)
        profile_career_url = self._profile_career_urls.get(
            company.name.casefold(),
            company.career_url,
        )
        cached_career_url = self._cached_registry_urls.get(company.name.casefold(), "")

        try:
            fetcher = self._get_fetcher(company)
            jobs, proven_type, proven_url, blocked_by_http = (
                self._fetch_with_discovery(company, fetcher)
            )
            if not jobs and not isinstance(fetcher, GenericFetcher):
                # A stale cached board gets exactly one retry from the profile
                # landing page. Healthy cached paths incur no extra request.
                fallback_url = (
                    profile_career_url
                    if cached_career_url or blocked_by_http
                    else fetcher.career_url
                )
                logger.info(
                    "[%s] %s returned no jobs%s; trying generic fallback at %s",
                    company.name,
                    fetcher.__class__.__name__,
                    " after cached/HTTP failure"
                    if cached_career_url or blocked_by_http
                    else "",
                    fallback_url,
                )
                fallback = GenericFetcher(company.name, fallback_url, self.timeout)
                fallback.set_stop_event(self._stop_event)
                jobs, proven_type, proven_url, _ = self._fetch_with_discovery(
                    company,
                    fallback,
                )

            if jobs:
                company.ats_type = proven_type or "generic"
                company.career_url = proven_url or profile_career_url
            fetched_count = len(jobs)
            with self._run_stats_lock:
                self._run_fetched += fetched_count

            # Keep company metadata with the domain objects. This lets every
            # persistence backend use one save_jobs(jobs) contract.
            for job in jobs:
                job.career_url = company.career_url
                job.ats_type = company.ats_type

            if self.title_filter and jobs:
                jobs = self.title_filter.filter_jobs(jobs)
            title_count = len(jobs)
            if self.location_filter and jobs:
                jobs = self.location_filter.filter_jobs(jobs)
            location_count = len(jobs)

            if fetched_count == 0:
                outcome = "fetch_empty"
            elif title_count == 0:
                outcome = "title_filtered"
            elif location_count == 0:
                outcome = "location_filtered"
            else:
                outcome = "matched"
            with self._run_stats_lock:
                self._company_outcomes[company.name] = outcome

            new_count = self.store.save_jobs(jobs)
            with self._run_stats_lock:
                self._run_saved += new_count

            # Timestamp and proven detection share one atomic registry write.
            self.registry.update_crawl_result(
                company.name,
                company.ats_type if fetched_count else None,
                company.career_url if fetched_count else None,
            )

            logger.info(
                "[%s] crawl finished: fetched=%d title=%d location=%d new=%d elapsed=%.2fs",
                company.name,
                fetched_count,
                title_count,
                location_count,
                new_count,
                perf_counter() - started_at,
            )
            return jobs

        except Exception as e:
            logger.exception("[%s] crawl failed after %.2fs: %s", company.name, perf_counter() - started_at, e)
            with self._run_stats_lock:
                self._company_outcomes[company.name] = "failed"
            return []

    def run(self) -> dict:
        """Run the full crawl process.

        Returns:
            Summary statistics.
        """
        logger.info("Starting job search agent")
        logger.info("Companies: %d", len(self.companies))
        logger.info("Max crawl workers: %d", self.max_workers)
        logger.info("Target titles: %d", len(self.target_titles))
        if self.target_locations:
            logger.info("Target locations: %s", ", ".join(self.target_locations))
        if self.exclude_levels:
            logger.info("Excluding levels: %s", ", ".join(self.exclude_levels))

        total_jobs = 0
        successful_companies = 0
        failed_companies = []
        with self._run_stats_lock:
            self._run_saved = 0
            self._run_fetched = 0
            self._company_outcomes = {}
            self._company_started = {}
        self._stop_event.clear()
        run_id = self.store.mysql_store.start_crawl_run(len(self.companies))
        self.store.mysql_store.set_crawl_run_id(run_id)

        executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="crawl",
        )
        try:
            futures = {
                executor.submit(self.crawl_company, company): company
                for company in self.companies
            }
            pending = set(futures)
            while pending:
                completed_futures, pending = wait(
                    pending,
                    timeout=60,
                    return_when=FIRST_COMPLETED,
                )
                if not completed_futures:
                    with self._run_stats_lock:
                        active = sorted(
                            (
                                perf_counter() - self._company_started.get(
                                    futures[future].name,
                                    perf_counter(),
                                ),
                                futures[future].name,
                            )
                            for future in pending
                        )
                    logger.warning(
                        "No company completed in the last 60s; still running: %s",
                        ", ".join(
                            f"{name} ({elapsed:.0f}s)"
                            for elapsed, name in active[:12]
                        ),
                    )
                    continue
                for future in completed_futures:
                    company = futures[future]
                    outcome = "failed"
                    try:
                        jobs = future.result()
                        with self._run_stats_lock:
                            outcome = self._company_outcomes.get(company.name, "failed")
                        if jobs:
                            total_jobs += len(jobs)
                            successful_companies += 1
                        if outcome == "failed":
                            failed_companies.append(company.name)
                    except Exception:
                        logger.exception("[%s] worker failed", company.name)
                        failed_companies.append(company.name)
                    finally:
                        if self.progress_callback:
                            completed = len(futures) - len(pending)
                            self.progress_callback(completed, len(futures), company.name, outcome)
        except KeyboardInterrupt:
            # Do not let the executor context manager turn one Ctrl-C into an
            # unbounded ``shutdown(wait=True)``. Running requests retain
            # their bounded client timeout; queued companies are cancelled.
            logger.warning("Crawl interrupted; cancelling queued companies")
            self._stop_event.set()
            for future in locals().get("futures", {}):
                future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
            self.store.mysql_store.finish_crawl_run(
                run_id,
                status="interrupted",
                companies_succeeded=sum(
                    1
                    for outcome in self._company_outcomes.values()
                    if outcome in {"matched", "title_filtered", "location_filtered"}
                ),
                companies_failed=0,
                jobs_fetched=self._run_fetched,
                jobs_saved=self._run_saved,
            )
            self.store.mysql_store.set_crawl_run_id(None)
            raise
        else:
            executor.shutdown(wait=True)

        # Cleanup
        companies_fetched = sum(
            1
            for outcome in self._company_outcomes.values()
            if outcome in {"matched", "title_filtered", "location_filtered"}
        )
        self.store.mysql_store.finish_crawl_run(
            run_id,
            status="completed",
            companies_succeeded=companies_fetched,
            companies_failed=len(failed_companies),
            jobs_fetched=self._run_fetched,
            jobs_saved=self._run_saved,
        )
        self.store.mysql_store.set_crawl_run_id(None)

        # Summary
        logger.info("SUMMARY")

        stats = self.store.get_stats()
        summary = {
            "run_id": run_id,
            "companies_crawled": companies_fetched,
            "companies_matched": successful_companies,
            "companies_failed": len(failed_companies),
            "failed_companies": failed_companies,
            "total_matching_jobs": total_jobs,
            "total_jobs_fetched": self._run_fetched,
            "outcomes": {
                outcome: sum(1 for value in self._company_outcomes.values() if value == outcome)
                for outcome in {
                    "matched", "title_filtered", "location_filtered", "fetch_empty", "failed"
                }
            },
            **stats,
        }

        logger.info("Companies fetched: %d/%d", companies_fetched, len(self.companies))
        logger.info("Companies with matching jobs: %d/%d", successful_companies, len(self.companies))
        logger.info("Total matching jobs found: %d", total_jobs)
        logger.info("Results saved to: %s", self.output_dir)

        if failed_companies:
            logger.error("Failed companies: %s", ", ".join(failed_companies))

        return summary
