"""Focused tests for extracted orchestration components."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from Argus.ats.fetcher_registry import ATSFetcherRegistry
from Argus.ats.generic import GenericFetcher
from Argus.ats.greenhouse import GreenhouseFetcher
from Argus.orchestrator_profile import CrawlProfileLoader


class OrchestratorComponentTests(unittest.TestCase):
    def test_profile_loader_keeps_filter_values_and_clamps_workers(self):
        with TemporaryDirectory() as temp_dir:
            profile_path = Path(temp_dir) / "titles.yaml"
            profile_path.write_text(yaml.safe_dump({
                "titles": ["Engineer"],
                "locations": ["United Kingdom"],
                "exclude_levels": ["Principal"],
                "max_workers": 0,
            }))

            profile = CrawlProfileLoader(str(profile_path)).load()

        self.assertEqual(profile.titles, ["Engineer"])
        self.assertEqual(profile.locations, ["United Kingdom"])
        self.assertEqual(profile.exclude_levels, ["Principal"])
        self.assertEqual(profile.max_workers, 1)

    def test_fetcher_registry_preserves_dedicated_and_generic_resolution(self):
        self.assertIs(ATSFetcherRegistry.resolve("greenhouse"), GreenhouseFetcher)
        self.assertIs(ATSFetcherRegistry.resolve("unknown"), GenericFetcher)

