"""Regression tests for generic static-navigation URL policies."""

import unittest

from Argus.ats.generic_navigation import StaticPageUrlResolver


class StaticPageUrlResolverTests(unittest.TestCase):
    def test_keeps_filters_when_pager_only_sets_page_number(self):
        self.assertEqual(
            StaticPageUrlResolver.merge_query_params(
                "https://jobs.example.test/search/?department=engineering",
                "https://jobs.example.test/search?page=2",
            ),
            "https://jobs.example.test/search/?department=engineering&page=2",
        )

    def test_advances_only_complete_offset_window(self):
        self.assertEqual(
            StaticPageUrlResolver.next_offset_url(
                "https://jobs.example.test/jobs?offset=0&limit=25", 25,
            ),
            "https://jobs.example.test/jobs?offset=25&limit=25",
        )
        self.assertEqual(
            StaticPageUrlResolver.next_offset_url(
                "https://jobs.example.test/jobs?offset=0&limit=25", 24,
            ),
            "",
        )

    def test_does_not_probe_careers_host_without_access_denial(self):
        self.assertEqual(
            StaticPageUrlResolver.alternate_careers_host_url(
                "https://www.example.test/jobs", 200, set(),
            ),
            "",
        )
