from __future__ import annotations

import ipaddress
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from unittest.mock import patch

from codphone import __version__
from codphone.app import (
    _schedule_pairing_display_open,
    _start_pairing_qr_refresh,
    _write_pairing_display,
    _write_pairing_qr,
)
from codphone.security import PairingManager


class DesktopPairingDisplayTests(unittest.TestCase):
    def test_creates_private_graphical_qr_page_with_pair_route(self):
        with tempfile.TemporaryDirectory() as temp:
            settings = SimpleNamespace(
                host="192.168.1.50",
                port=8765,
                base_dir=Path(temp),
            )
            pairing = PairingManager(ttl_seconds=900)
            code = pairing.current_code()
            page = _write_pairing_display(
                settings, pairing, "http://192.168.1.50:8764/setup",
                "http://127.0.0.1:43210/shutdown", "local-secret"
            )

            self.assertTrue(page.is_file())
            self.assertEqual(page.stat().st_mode & 0o777, 0o600)
            html = page.read_text(encoding="utf-8")
            self.assertIn('src="pairing-qr.svg"', html)
            self.assertIn("pairing-qr.svg?t=", html)
            self.assertIn(f"Versão v{__version__}", html)
            self.assertIn("https://192.168.1.50:8765/pair", html)
            self.assertIn("http://192.168.1.50:8764/setup", html)
            self.assertIn("Configurar HTTPS / instalar certificado (primeiro acesso)", html)
            self.assertIn('target="_blank" rel="noopener"', html)
            self.assertIn("http://127.0.0.1:43210/shutdown", html)
            self.assertIn("local-secret", html)
            self.assertIn("Desconectar celulares e encerrar", html)
            self.assertNotIn(code, html)
            qr_path = Path(temp) / "pairing-qr.svg"
            self.assertTrue(qr_path.is_file())
            self.assertEqual(qr_path.stat().st_mode & 0o777, 0o600)
            self.assertIn(b"<svg", qr_path.read_bytes())

    def test_pairing_qr_asset_changes_when_code_is_rotated(self):
        with tempfile.TemporaryDirectory() as temp:
            settings = SimpleNamespace(host="192.168.1.50", port=8765, base_dir=Path(temp))
            pairing = PairingManager(ttl_seconds=900)
            old_code = pairing.current_code()
            qr_path = _write_pairing_qr(settings, pairing, old_code)
            old_svg = qr_path.read_bytes()

            new_code = pairing.rotate()
            _write_pairing_qr(settings, pairing, new_code)

            self.assertNotEqual(old_code, new_code)
            self.assertNotEqual(old_svg, qr_path.read_bytes())
            self.assertEqual(qr_path.stat().st_mode & 0o777, 0o600)

    def test_background_refresh_updates_qr_after_pairing_code_is_consumed(self):
        import threading
        import time
        with tempfile.TemporaryDirectory() as temp:
            settings = SimpleNamespace(host="192.168.1.50", port=8765, base_dir=Path(temp))
            pairing = PairingManager(ttl_seconds=900)
            old_code = pairing.current_code()
            qr_path = _write_pairing_qr(settings, pairing, old_code)
            old_svg = qr_path.read_bytes()
            stop = threading.Event()
            thread = _start_pairing_qr_refresh(settings, pairing, stop)
            try:
                self.assertTrue(pairing.consume(old_code))
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    if qr_path.read_bytes() != old_svg:
                        break
                    time.sleep(0.05)
                self.assertNotEqual(old_svg, qr_path.read_bytes())
                self.assertIsNotNone(pairing.current_code())
            finally:
                stop.set()
                thread.join(timeout=2)


    def test_normal_start_schedules_only_the_single_pairing_page(self):
        with tempfile.TemporaryDirectory() as temp:
            page = Path(temp) / "pairing-display.html"
            page.write_text("ok", encoding="utf-8")
            with patch("codphone.app.threading.Timer") as timer_factory, \
                 patch("webbrowser.open") as browser_open:
                timer = timer_factory.return_value
                _schedule_pairing_display_open(page)
                timer_factory.assert_called_once()
                timer.start.assert_called_once_with()
                callback = timer_factory.call_args.args[1]
                args = timer_factory.call_args.kwargs.get("args", ())
                kwargs = timer_factory.call_args.kwargs.get("kwargs", {})
                callback(*args, **kwargs)
                browser_open.assert_called_once_with(page.as_uri(), new=2)


if __name__ == "__main__":
    unittest.main()
