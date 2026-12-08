from __future__ import annotations

import re
import unittest
from pathlib import Path

from codphone import __version__


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class VersionPolicyTests(unittest.TestCase):
    def test_runtime_and_package_versions_match(self):
        pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', pyproject)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), __version__)
        self.assertIn(f"# PhoneCóde {__version__}", (PROJECT_ROOT / "README.md").read_text(encoding="utf-8"))

    def test_current_release_has_codex_first_and_provider_neutral_core(self):
        project = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertNotRegex(project, r"(?m)^\[project\.optional-dependencies\]")
        self.assertTrue((PROJECT_ROOT / "codphone" / "adapters" / "codex.py").exists())
        self.assertTrue((PROJECT_ROOT / "codphone" / "adapters" / "registry.py").exists())
        mobile = (PROJECT_ROOT / "codphone" / "web" / "mobile.html").read_text(encoding="utf-8")
        self.assertNotIn("agentSelect", mobile)
        self.assertNotIn("selectedAgent", mobile)


if __name__ == "__main__":
    unittest.main()
