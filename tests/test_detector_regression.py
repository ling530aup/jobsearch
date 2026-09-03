"""Regression coverage for ATS detector failure isolation."""

import unittest

from Argus.ats.detector import ATSDetector


class DetectorRegressionTests(unittest.TestCase):
    def test_detector_returns_unknown_when_response_parsing_fails(self):
        """A malformed page must not make the enclosing company crawl fail."""
        class MalformedResponse:
            status_code = 200
            url = "https://example.test/careers"

            @property
            def text(self):
                raise ValueError("malformed response body")

        detector = ATSDetector()
        try:
            detector._get = lambda _url: MalformedResponse()
            self.assertEqual(detector.detect("https://example.test/careers"), "unknown")
        finally:
            detector.close()
