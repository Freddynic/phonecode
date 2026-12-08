from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class BeginnerInstallTests(unittest.TestCase):
    def test_plain_language_guide_is_present_and_complete(self):
        guide = (PROJECT_ROOT / "LEIA-ME-PRIMEIRO.txt").read_text(encoding="utf-8")
        for required in (
            "bash install.sh", "INSTALAR.sh", "Abrir no terminal", "sudo",
            "install.log", "bash uninstall.sh", "QR Code", "Extrair aqui",
        ):
            self.assertIn(required, guide)

    def test_double_click_installer_is_executable_and_valid(self):
        launcher = PROJECT_ROOT / "INSTALAR.sh"
        self.assertTrue(launcher.is_file())
        self.assertTrue(os.access(launcher, os.X_OK), "INSTALAR.sh precisa ser executável")
        result = subprocess.run(["bash", "-n", str(launcher)], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = launcher.read_text(encoding="utf-8")
        self.assertIn("bash install.sh", text)
        self.assertNotIn("sudo", text)

    def test_installer_files_keep_executable_bit(self):
        for name in ("install.sh", "uninstall.sh", "INSTALAR.sh"):
            self.assertTrue(os.access(PROJECT_ROOT / name, os.X_OK), name)

    def test_install_script_reexecutes_in_bash_before_bash_only_options(self):
        text = (PROJECT_ROOT / "install.sh").read_text(encoding="utf-8")
        guard = text.index('exec bash "$0"')
        self.assertLess(guard, text.index("set -euo pipefail"))

    def test_install_script_hides_technical_noise_and_explains_errors(self):
        text = (PROJECT_ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("install.log", text)
        self.assertIn("--quiet", text)
        self.assertIn(">>\"$LOG_FILE\" 2>&1", text)
        for message in (
            "[%s/4]", "PhoneCóde instalado com sucesso!", "Como usar:",
            "Não use sudo nem root", "senha não aparece",
        ):
            self.assertIn(message, text)

    def test_install_script_keeps_safety_properties(self):
        text = (PROJECT_ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn('[[ "$EUID" -ne 0 ]]', text)
        self.assertNotIn("systemctl", text)
        self.assertNotIn("sudo ", text.replace("Não use sudo nem root", "").replace("pedimos a senha", ""))

    def test_readme_points_beginners_to_the_guide(self):
        readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("LEIA-ME-PRIMEIRO.txt", readme)


if __name__ == "__main__":
    unittest.main()
