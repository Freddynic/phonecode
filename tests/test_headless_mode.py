from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codphone.app import (
    _prepare_pairing_display,
    _print_pairing_qr,
    _require_headless_terminal,
    _start_pairing_qr_refresh,
)
from codphone.config import load_settings
from codphone.security import PairingManager


class TTYBuffer(io.StringIO):
    def isatty(self):
        return True


class HeadlessModeTests(unittest.TestCase):
    def setUp(self):
        self.settings = SimpleNamespace(
            host="192.168.10.20", port=8765, setup_port=8764, headless=True
        )
        self.pairing = PairingManager(ttl_seconds=900)

    def test_headless_flag_disables_browser_open_and_is_recorded(self):
        settings = load_settings(["--headless", "--host", "192.168.10.20", "--network", "192.168.10.0/24"])
        self.assertTrue(settings.headless)
        self.assertTrue(settings.no_open)
        self.assertEqual(settings.host, "192.168.10.20")

    def test_no_open_does_not_enable_headless_qr_output(self):
        settings = load_settings(["--no-open", "--host", "192.168.10.20", "--network", "192.168.10.0/24"])
        self.assertTrue(settings.no_open)
        self.assertFalse(settings.headless)

    def test_headless_terminal_shows_copyable_setup_and_pairing_urls(self):
        output = TTYBuffer()
        code = self.pairing.current_code()
        self.assertTrue(_print_pairing_qr(self.settings, self.pairing, output=output))
        rendered = output.getvalue()
        self.assertIn("QR de pareamento", rendered)
        self.assertIn("http://192.168.10.20:8764/setup", rendered)
        self.assertIn(f"https://192.168.10.20:8765/pair#{code}", rendered)
        self.assertGreater(len(rendered), 100)

    def test_desktop_and_terminal_qr_carry_ca_fingerprint_for_the_app(self):
        import qrcode
        from codphone.app import _build_pairing_qr

        captured: list[str] = []
        original = qrcode.QRCode.add_data

        def spy(qr_self, data, *args, **kwargs):
            captured.append(data)
            return original(qr_self, data, *args, **kwargs)

        code = self.pairing.current_code()
        with patch.object(qrcode.QRCode, "add_data", spy):
            _build_pairing_qr(self.settings, self.pairing, code)
            self.pairing.ca_fingerprint = "cd" * 32
            _build_pairing_qr(self.settings, self.pairing, code)
        self.assertEqual(captured[0], f"https://192.168.10.20:8765/pair#{code}")
        self.assertEqual(captured[1], f"https://192.168.10.20:8765/pair#{code}&fp={'cd' * 32}")

    def test_terminal_too_narrow_uses_copyable_link_without_wrapping_qr(self):
        output = TTYBuffer()
        with patch("codphone.app.shutil.get_terminal_size", return_value=SimpleNamespace(columns=20)):
            self.assertTrue(_print_pairing_qr(self.settings, self.pairing, output=output))
        rendered = output.getvalue()
        self.assertIn("O QR exige", rendered)
        self.assertIn("https://192.168.10.20:8765/pair#", rendered)
        self.assertNotIn("QR de pareamento — escaneie", rendered)

    def test_non_tty_does_not_print_pairing_secret_or_links(self):
        code = self.pairing.current_code()
        output = io.StringIO()
        self.assertFalse(_print_pairing_qr(self.settings, self.pairing, output=output))
        self.assertIn("terminal interativo", output.getvalue())
        self.assertNotIn(code, output.getvalue())
        self.assertNotIn("/pair#", output.getvalue())

    def test_headless_requires_tty_before_starting_server(self):
        with self.assertRaisesRegex(SystemExit, "ssh -t"):
            _require_headless_terminal(self.settings, output=io.StringIO())
        _require_headless_terminal(self.settings, output=TTYBuffer())

    def test_headless_does_not_create_desktop_pairing_page_or_qr_asset(self):
        with tempfile.TemporaryDirectory() as temp:
            settings = SimpleNamespace(headless=True, base_dir=Path(temp))
            result = _prepare_pairing_display(
                settings, self.pairing, "http://setup", "http://shutdown", "token"
            )
            self.assertIsNone(result)
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_installer_skips_desktop_entries_without_display_server(self):
        installer = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")
        self.assertIn('if [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then', installer)
        self.assertIn("Sessão sem ambiente gráfico detectada; atalhos de desktop foram ignorados.", installer)
        self.assertIn('exec "$VENV_DIR/bin/$command_name"', installer)
        self.assertNotIn("systemctl enable", installer)

    def test_headless_qr_rotation_prints_new_link_without_writing_desktop_asset(self):
        stop = threading.Event()
        output = TTYBuffer()
        with patch("codphone.app.sys.stdout", output), \
             patch("codphone.app._write_pairing_qr") as write_asset, \
             patch("codphone.app._print_pairing_qr") as print_qr:
            thread = _start_pairing_qr_refresh(
                self.settings, self.pairing, stop, render_terminal=True, write_asset=False
            )
            try:
                self.pairing.rotate()
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and not print_qr.called:
                    time.sleep(0.05)
                self.assertTrue(print_qr.called)
                print_qr.assert_called_once()
                self.assertFalse(write_asset.called)
            finally:
                stop.set()
                thread.join(timeout=2)

    def test_importing_headless_application_does_not_import_webbrowser(self):
        completed = subprocess.run(
            [sys.executable, "-c", "import sys, codphone.app; assert 'webbrowser' not in sys.modules"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True, text=True, timeout=5, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
