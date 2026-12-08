from __future__ import annotations

import re
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ReleaseProcessTests(unittest.TestCase):
    def test_release_validation_script_checks_tests_and_package_install(self):
        script = PROJECT_ROOT / "scripts" / "validate_release.sh"
        self.assertTrue(script.is_file())
        content = script.read_text(encoding="utf-8")
        self.assertIn('"$PYTHON" -m unittest "$module" -q', content)
        self.assertIn("find tests -maxdepth 1", content)
        self.assertIn("pip wheel", content)
        self.assertIn("pip install", content)
        self.assertIn("node --check", content)
        self.assertIn("compileall -q codphone phonecode yourcodexphone scripts tests", content)
        self.assertIn("preflight_install.py", content)

    def test_preflight_is_read_only_and_invoked_before_system_install(self):
        preflight = PROJECT_ROOT / "scripts" / "preflight_install.py"
        installer = (PROJECT_ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertTrue(preflight.is_file())
        self.assertIn("preflight_install.py", installer)
        self.assertLess(installer.index("preflight_install.py"), installer.index("install_system_deps.py"))
        source = preflight.read_text(encoding="utf-8")
        self.assertIn("os.geteuid() == 0", source)
        self.assertIn("Não execute o instalador como root", source)

    def test_recovery_guide_warns_about_private_ca_key(self):
        guide = (PROJECT_ROOT / "docs" / "guides" / "RECOVERY.md").read_text(encoding="utf-8")
        self.assertIn("ca-key.pem", guide)
        self.assertIn("não o envie", guide)
        self.assertIn("Ctrl+C", guide)
        self.assertIn("sudo", guide)



if __name__ == "__main__":
    unittest.main()
