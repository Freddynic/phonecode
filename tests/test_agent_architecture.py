from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.adapters import AgentAdapter, AgentRegistry, CodexAdapter

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class AgentArchitectureTests(unittest.TestCase):
    def test_mobile_interface_has_no_provider_selector(self):
        mobile = (PROJECT_ROOT / "codphone" / "web" / "mobile.html").read_text(encoding="utf-8")
        self.assertNotIn("agentSelect", mobile)
        self.assertNotIn("selectedAgent", mobile)
        self.assertIn("O que você quer que o Codex faça?", mobile)

    def test_provider_contract_and_registry_are_present_with_codex_as_only_adapter(self):
        self.assertTrue((PROJECT_ROOT / "codphone" / "adapters" / "base.py").is_file())
        self.assertTrue((PROJECT_ROOT / "codphone" / "adapters" / "registry.py").is_file())
        self.assertTrue((PROJECT_ROOT / "codphone" / "adapters" / "codex.py").is_file())
        self.assertTrue(issubclass(AgentAdapter, __import__("typing").Protocol))
        adapter = CodexAdapter(PROJECT_ROOT / "workspace-test", PROJECT_ROOT / "thread-test")
        registry = AgentRegistry([adapter])
        self.assertEqual([item["id"] for item in registry.describe()], ["codex"])
        self.assertEqual(registry.active, adapter)
        registry.close()

    def test_codex_status_reports_missing_cli_without_claiming_authentication(self):
        adapter = CodexAdapter(PROJECT_ROOT / "workspace-test", PROJECT_ROOT / "thread-test")
        with patch("codphone.adapters.codex.shutil.which", return_value=None):
            status = adapter.status()
        self.assertFalse(status["available"])
        self.assertIn("Codex CLI", status["message"])

    def test_install_and_uninstall_scripts_have_valid_shell_syntax(self):
        for name in ("install.sh", "uninstall.sh"):
            result = subprocess.run(
                ["bash", "-n", str(PROJECT_ROOT / name)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
