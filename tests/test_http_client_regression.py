"""Regression coverage for shared HTTP client fallback behaviour."""

import httpx
import unittest

from Argus.ats.http_client import RetryingClient


class HttpClientRegressionTests(unittest.TestCase):
    def test_certificate_fallback_is_reused_for_subsequent_requests(self):
        """Avoid a failed TLS handshake for every page of one public catalogue."""
        primary_calls = []

        def handler(request):
            primary_calls.append(request)
            raise httpx.ConnectError(
                "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed",
                request=request,
            )

        class FallbackClient:
            def __init__(self):
                self.calls = []

            def request(self, method, url, **kwargs):
                self.calls.append((method, url, kwargs))
                return httpx.Response(200, request=httpx.Request(method, url))

            def close(self):
                pass

        fallback = FallbackClient()
        with RetryingClient(
            transport=httpx.MockTransport(handler),
            retry_attempts=1,
        ) as client:
            def install_fallback(method, url, **kwargs):
                client._insecure_certificate_client = fallback
                return fallback.request(method, url, **kwargs)

            client._request_with_system_certificate_fallback = install_fallback
            self.assertEqual(client.get("https://example.test/one").status_code, 200)
            self.assertEqual(client.get("https://example.test/two").status_code, 200)

        self.assertEqual(len(primary_calls), 1)
        self.assertEqual(
            [url for _, url, _ in fallback.calls],
            ["https://example.test/one", "https://example.test/two"],
        )

    def test_certificate_fallback_does_not_disable_tls_for_other_hosts(self):
        """Scope an insecure fallback to the host that proved its CA failure."""
        primary_calls = []

        def handler(request):
            primary_calls.append(str(request.url))
            return httpx.Response(200, request=request)

        class FallbackClient:
            def request(self, *_args, **_kwargs):
                raise AssertionError("unexpected fallback request")

            def close(self):
                pass

        with RetryingClient(transport=httpx.MockTransport(handler)) as client:
            client._insecure_certificate_client = FallbackClient()
            client._certificate_fallback_origins.add("broken.example")
            self.assertEqual(client.get("https://secure.example/jobs").status_code, 200)

        self.assertEqual(primary_calls, ["https://secure.example/jobs"])
