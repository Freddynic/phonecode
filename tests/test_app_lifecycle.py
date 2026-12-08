from __future__ import annotations

import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from codphone.app import _ensure_private_data_dir, _start_server_thread


class _QuietHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, _format, *_args):
        return


class AppLifecycleTests(unittest.TestCase):
    def test_private_data_directory_is_restricted_to_owner(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temp:
            path = __import__("pathlib").Path(temp) / "state"
            path.mkdir(mode=0o755)
            path.chmod(0o755)
            _ensure_private_data_dir(path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)

    def test_private_data_directory_refuses_symlink(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "target"
            target.mkdir()
            link = root / "state"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, "diretório seguro"):
                _ensure_private_data_dir(link)

    def test_server_helper_waits_for_loop_before_shutdown(self):
        server = HTTPServer(("127.0.0.1", 0), _QuietHandler)
        thread = _start_server_thread(server, "test-ycp-server")
        try:
            self.assertTrue(thread.is_alive())
            self.assertTrue(isinstance(server.service_actions, type(lambda: None)))
            server.shutdown()
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        finally:
            server.server_close()
            if thread.is_alive():
                server.shutdown()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
