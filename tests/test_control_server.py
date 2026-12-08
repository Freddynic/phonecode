from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from codphone import __version__
from codphone.approvals import ApprovalManager
from codphone.control_server import build_control_server
from codphone.security import SessionStore, SESSION_COOKIE


class LocalControlServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.sessions = SessionStore(Path(self.temp.name) / "sessions.json")
        self.approvals = ApprovalManager(timeout_seconds=5)
        self.shutdown_event = threading.Event()
        self.token = "local-control-token-test"
        self.server = build_control_server(
            self.token, self.sessions, self.approvals, self.shutdown_event
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/shutdown"
        self.assertEqual(
            self.server.RequestHandlerClass.server_version,
            f"PhoneCodeLocalControl/{__version__}",
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def post(self, token: str):
        request = Request(
            self.url,
            data=urlencode({"token": token}).encode("utf-8"),
            headers={"Origin": "null", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        return urlopen(request, timeout=3)

    def test_valid_local_token_disconnects_devices_and_requests_shutdown(self):
        phone_token = self.sessions.create("Celular")
        approval_id = self.approvals.create(
            kind="command", title="Autorizar", command="pwd"
        )
        outcome = {}
        worker = threading.Thread(
            target=lambda: outcome.setdefault("decision", self.approvals.wait(approval_id))
        )
        worker.start()
        response = self.post(self.token)
        body = response.read()
        self.assertEqual(response.status, 202)
        self.assertIn(b"celulares foram desconectados", body)
        self.assertTrue(self.shutdown_event.wait(timeout=1))
        self.assertFalse(self.sessions.is_valid(f"{SESSION_COOKIE}={phone_token}"))
        worker.join(timeout=1)
        self.assertEqual(outcome.get("decision"), "deny")

    def test_shutdown_control_rate_limits_repeated_invalid_tokens(self):
        for _ in range(5):
            with self.assertRaises(HTTPError) as error:
                self.post("wrong-token")
            self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            self.post("wrong-token")
        self.assertEqual(error.exception.code, 429)
        self.assertFalse(self.shutdown_event.is_set())

    def test_rejects_non_null_origin_even_with_valid_token(self):
        phone_token = self.sessions.create("Celular")
        request = Request(
            self.url,
            data=urlencode({"token": self.token}).encode("utf-8"),
            headers={"Origin": "https://example.invalid", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as error:
            urlopen(request, timeout=3)
        self.assertEqual(error.exception.code, 403)
        self.assertFalse(self.shutdown_event.is_set())
        self.assertTrue(self.sessions.is_valid(f"{SESSION_COOKIE}={phone_token}"))

    def test_invalid_token_does_not_stop_server_or_disconnect_devices(self):
        phone_token = self.sessions.create("Celular")
        with self.assertRaises(HTTPError) as error:
            self.post("wrong-token")
        self.assertEqual(error.exception.code, 403)
        self.assertFalse(self.shutdown_event.is_set())
        self.assertTrue(self.sessions.is_valid(f"{SESSION_COOKIE}={phone_token}"))


if __name__ == "__main__":
    unittest.main()
