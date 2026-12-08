from __future__ import annotations

import threading
import unittest
from http.server import BaseHTTPRequestHandler
from urllib.error import HTTPError
from urllib.request import urlopen

from codphone.rate_limit import BoundedThreadingHTTPServer, SlidingWindowRateLimiter


class SlidingWindowRateLimiterTests(unittest.TestCase):
    def test_sliding_window_blocks_then_allows_after_expiry(self):
        limiter = SlidingWindowRateLimiter()
        policy = [("global", 2, 10)]

        self.assertTrue(limiter.allow("192.168.1.10", policy, now=100).allowed)
        self.assertTrue(limiter.allow("192.168.1.10", policy, now=101).allowed)
        blocked = limiter.allow("192.168.1.10", policy, now=102)
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.retry_after, 8)
        self.assertTrue(limiter.allow("192.168.1.10", policy, now=110).allowed)

    def test_limits_are_independent_per_client_and_scope(self):
        limiter = SlidingWindowRateLimiter()
        pair_policy = [("global", 3, 60), ("pair", 1, 60)]
        self.assertTrue(limiter.allow("phone-a", pair_policy, now=1).allowed)
        self.assertFalse(limiter.allow("phone-a", pair_policy, now=2).allowed)
        # A rejected pair attempt does not consume another global request.
        self.assertTrue(
            limiter.allow("phone-a", [("global", 3, 60)], now=3).allowed
        )
        self.assertTrue(limiter.allow("phone-b", pair_policy, now=3).allowed)

    def test_bucket_storage_is_bounded(self):
        limiter = SlidingWindowRateLimiter(max_buckets=2)
        for index in range(10):
            self.assertTrue(
                limiter.allow(f"192.168.1.{index + 1}", [("global", 5, 60)], now=index).allowed
            )
        self.assertLessEqual(len(limiter._events), 2)


class BoundedThreadingHTTPServerTests(unittest.TestCase):
    def test_rejects_connections_when_concurrency_limit_is_reached(self):
        entered = threading.Event()
        release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                entered.set()
                release.wait(timeout=3)
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        server = BoundedThreadingHTTPServer(("127.0.0.1", 0), Handler, max_concurrent=1)
        self.assertEqual(server.max_concurrent, 1)
        self.assertGreater(server.idle_timeout, 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        first_result = {}

        def first_request():
            try:
                with urlopen(f"http://127.0.0.1:{server.server_port}/", timeout=3) as response:
                    first_result["status"] = response.status
                    first_result["body"] = response.read()
            except Exception as exc:  # pragma: no cover - surfaced by assertion below
                first_result["error"] = exc

        first = threading.Thread(target=first_request, daemon=True)
        try:
            first.start()
            self.assertTrue(entered.wait(timeout=2))
            with self.assertRaises(HTTPError) as caught:
                urlopen(f"http://127.0.0.1:{server.server_port}/", timeout=3)
            self.assertEqual(caught.exception.code, 503)
            self.assertEqual(caught.exception.headers.get("Retry-After"), "2")
            self.assertEqual(len(caught.exception.read()), 47)
        finally:
            release.set()
            first.join(timeout=3)
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)
        self.assertEqual(first_result.get("status"), 200)
        self.assertEqual(first_result.get("body"), b"ok")


if __name__ == "__main__":
    unittest.main()
