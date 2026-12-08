from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
UNINSTALL = PROJECT_ROOT / "uninstall.sh"


class UninstallSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ycp-uninstall-")
        self.home = Path(self.temp.name)
        self.data_home = self.home / ".local" / "share"
        self.install_root = self.data_home / "phonecode"
        self.previous_install_root = self.data_home / "codphone"
        self.legacy_install_root = self.data_home / "yourcodexphone"
        self.wrapper = self.home / ".local" / "bin" / "phonecode"
        self.previous_wrapper = self.home / ".local" / "bin" / "codphone"
        self.legacy_wrapper = self.home / ".local" / "bin" / "yourcodexphone"
        self.desktop = self.data_home / "applications" / "phonecode.desktop"
        self.previous_desktop = self.data_home / "applications" / "codphone.desktop"
        self.icon = self.data_home / "icons" / "hicolor" / "scalable" / "apps" / "phonecode.svg"
        self.previous_icon = self.data_home / "icons" / "hicolor" / "scalable" / "apps" / "codphone.svg"
        self.user_data = self.home / "chatgpt-local"
        for path in (self.install_root, self.previous_install_root, self.legacy_install_root, self.wrapper.parent, self.desktop.parent, self.icon.parent, self.user_data):
            path.mkdir(parents=True, exist_ok=True)
        (self.install_root / "marker.txt").write_text("app", encoding="utf-8")
        (self.previous_install_root / "marker.txt").write_text("previous", encoding="utf-8")
        (self.legacy_install_root / "marker.txt").write_text("legacy", encoding="utf-8")
        self.wrapper.write_text("wrapper", encoding="utf-8")
        self.previous_wrapper.write_text("previous wrapper", encoding="utf-8")
        self.legacy_wrapper.write_text("legacy wrapper", encoding="utf-8")
        self.desktop.write_text("desktop", encoding="utf-8")
        self.previous_desktop.write_text("previous desktop", encoding="utf-8")
        self.icon.write_text("icon", encoding="utf-8")
        self.previous_icon.write_text("previous icon", encoding="utf-8")
        (self.user_data / "important.txt").write_text("keep me", encoding="utf-8")
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["XDG_DATA_HOME"] = str(self.data_home)

    def tearDown(self):
        self.temp.cleanup()

    def run_uninstaller(self, *args, input_text=""):
        return subprocess.run(
            ["bash", str(UNINSTALL), *args],
            cwd=PROJECT_ROOT,
            env=self.env,
            input=input_text,
            text=True,
            capture_output=True,
            check=False,
        )

    def assert_app_removed(self):
        self.assertFalse(self.install_root.exists())
        self.assertFalse(self.previous_install_root.exists())
        self.assertFalse(self.legacy_install_root.exists())
        self.assertFalse(self.wrapper.exists())
        self.assertFalse(self.previous_wrapper.exists())
        self.assertFalse(self.legacy_wrapper.exists())
        self.assertFalse(self.desktop.exists())
        self.assertFalse(self.previous_desktop.exists())
        self.assertFalse(self.icon.exists())
        self.assertFalse(self.previous_icon.exists())

    def test_default_uninstall_removes_app_but_preserves_user_data(self):
        result = self.run_uninstaller()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_app_removed()
        self.assertEqual((self.user_data / "important.txt").read_text(encoding="utf-8"), "keep me")

    def test_purge_option_preserves_data_when_confirmation_is_not_exact(self):
        result = self.run_uninstaller("--purge-data", input_text="apagar\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_app_removed()
        self.assertTrue((self.user_data / "important.txt").is_file())
        self.assertIn("Dados preservados", result.stdout)

    def test_purge_option_deletes_only_after_exact_confirmation(self):
        result = self.run_uninstaller("--purge-data", input_text="APAGAR\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_app_removed()
        self.assertFalse(self.user_data.exists())
        self.assertIn("Dados do PhoneCóde apagados", result.stdout)


if __name__ == "__main__":
    unittest.main()
