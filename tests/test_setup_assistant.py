from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.setup_assistant import CodexSetupError, CodexSetupManager


class CodexSetupManagerTests(unittest.TestCase):
    def test_device_url_is_limited_to_official_codex_device_page(self):
        self.assertEqual(
            CodexSetupManager._safe_device_url("Open https://auth.openai.com/codex/device now"),
            "https://auth.openai.com/codex/device",
        )
        self.assertIsNone(CodexSetupManager._safe_device_url("https://example.com/codex/device"))
        self.assertIsNone(CodexSetupManager._safe_device_url("https://auth.openai.com.evil.test/codex/device"))
        self.assertIsNone(CodexSetupManager._safe_device_url("http://auth.openai.com/codex/device"))
        self.assertIsNone(CodexSetupManager._safe_device_url("https://auth.openai.com/other"))

    def test_device_code_parser_accepts_alphanumeric_and_alpha_only_codes(self):
        self.assertEqual(CodexSetupManager._extract_device_code("AB12-CD34"), "AB12-CD34")
        self.assertEqual(CodexSetupManager._extract_device_code("ABCD-EFGH"), "ABCD-EFGH")
        self.assertIsNone(CodexSetupManager._extract_device_code("15 minutes"))
        self.assertIsNone(CodexSetupManager._extract_device_code("short"))

    def test_auth_method_is_reduced_to_safe_label(self):
        self.assertEqual(CodexSetupManager._auth_method("Logged in using ChatGPT"), "Conta ChatGPT")
        self.assertEqual(CodexSetupManager._auth_method("Logged in using API key"), "Chave de API")
        self.assertEqual(CodexSetupManager._auth_method("Workload identity configured"), "Identidade de carga de trabalho")

    def test_status_reports_ready_without_exposing_cli_output(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "codex"
            executable.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo 'codex-cli 0.180.0'; exit 0; fi\n"
                "if [ \"$1\" = \"login\" ] && [ \"$2\" = \"status\" ]; then echo 'Logged in using ChatGPT'; echo 'private-token-marker'; exit 0; fi\n"
                "exit 1\n",
                encoding="utf-8",
            )
            executable.chmod(0o700)
            manager = CodexSetupManager()
            with patch.object(CodexSetupManager, "_codex_executable", return_value=str(executable)), \
                 patch.object(CodexSetupManager, "_is_root", return_value=False):
                status = manager.status()
            self.assertEqual(status["state"], "ready")
            self.assertEqual(status["version"], "codex-cli 0.180.0")
            self.assertEqual(status["authMethod"], "Conta ChatGPT")
            self.assertNotIn("private-token-marker", repr(status))
            self.assertFalse(status["canLogin"])
            self.assertIn("Não é necessário gerar código de uso único", status["message"])
            self.assertIsNone(status["userCode"])
            manager.close()

    def test_status_reports_install_and_auth_requirements(self):
        manager = CodexSetupManager()
        with patch.object(CodexSetupManager, "_codex_executable", return_value=None), \
             patch.object(CodexSetupManager, "_is_root", return_value=False):
            status = manager.status()
        self.assertEqual(status["state"], "needs_install")
        self.assertTrue(status["canInstall"])
        manager.close()

        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "codex"
            executable.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo 'codex-cli 0.180.0'; exit 0; fi\n"
                "if [ \"$1\" = \"login\" ] && [ \"$2\" = \"status\" ]; then echo 'Not logged in'; exit 1; fi\n"
                "exit 1\n",
                encoding="utf-8",
            )
            executable.chmod(0o700)
            manager = CodexSetupManager()
            with patch.object(CodexSetupManager, "_codex_executable", return_value=str(executable)), \
                 patch.object(CodexSetupManager, "_is_root", return_value=False):
                status = manager.status()
            self.assertEqual(status["state"], "needs_auth")
            self.assertTrue(status["canLogin"])
            self.assertFalse(status["canInstall"])
            manager.close()

    def test_device_login_refuses_to_replace_existing_auth(self):
        manager = CodexSetupManager()
        completed = subprocess.CompletedProcess(["codex", "login", "status"], 0, "Logged in using ChatGPT", "")
        with patch.object(CodexSetupManager, "_codex_executable", return_value="/usr/bin/codex"), \
             patch.object(CodexSetupManager, "_run_status_command", return_value=completed), \
             patch.object(CodexSetupManager, "_is_root", return_value=False):
            with self.assertRaisesRegex(CodexSetupError, "autenticação válida"):
                manager.start_device_login(confirmed=True)
        self.assertIsNone(manager._thread)
        manager.close()

    def test_root_user_cannot_install_or_authenticate(self):
        manager = CodexSetupManager()
        with patch.object(CodexSetupManager, "_is_root", return_value=True):
            with self.assertRaisesRegex(CodexSetupError, "root"):
                manager.start_install(confirmed=True)
            with self.assertRaisesRegex(CodexSetupError, "root"):
                manager.start_device_login(confirmed=True)
        manager.close()

    def test_install_and_login_require_explicit_confirmation(self):
        manager = CodexSetupManager()
        with patch.object(CodexSetupManager, "_is_root", return_value=False):
            with self.assertRaisesRegex(CodexSetupError, "Confirme"):
                manager.start_install(confirmed=False)
            with self.assertRaisesRegex(CodexSetupError, "Confirme"):
                manager.start_device_login(confirmed=False)
        manager.close()

    def test_device_prompt_exposes_only_official_url_and_one_time_code(self):
        manager = CodexSetupManager()
        manager._consume_login_line("Open this page: https://auth.openai.com/codex/device")
        manager._consume_login_line("Enter this one-time code")
        manager._consume_login_line("ABCD-EFGH")
        with patch.object(CodexSetupManager, "_inspect_cli_only", return_value={
            "installed": True, "version": "codex-cli 0.180.0", "authenticated": False,
            "authMethod": None, "executableAvailable": True,
        }), patch.object(CodexSetupManager, "_codex_executable", return_value="/usr/bin/codex"), \
             patch.object(CodexSetupManager, "_is_root", return_value=False):
            status = manager.status()
        self.assertEqual(status["state"], "awaiting_device_code")
        self.assertEqual(status["verificationUrl"], "https://auth.openai.com/codex/device")
        self.assertEqual(status["userCode"], "ABCD-EFGH")
        manager.close()

    def test_device_login_not_enabled_message_is_user_friendly(self):
        message = CodexSetupManager._login_failure_message("device code login is not enabled")
        self.assertIn("Configurações → Segurança", message)


if __name__ == "__main__":
    unittest.main()
