from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "codphone" / "web"


class UiPreferencesAndLegalDocsTests(unittest.TestCase):
    def test_visual_settings_are_browser_local_and_have_no_toml_dependency(self):
        mobile = (WEB / "mobile.html").read_text(encoding="utf-8")
        self.assertIn('id="settingsToggle"', mobile)
        self.assertIn('id="settingsTheme"', mobile)
        self.assertIn('id="settingsCompact"', mobile)
        self.assertIn('id="settingsAnimations"', mobile)
        self.assertIn('localStorage.setItem(UI_PREFERENCES_KEY', mobile)
        self.assertIn('localStorage.getItem(UI_PREFERENCES_KEY', mobile)
        self.assertIn('UI_PREFERENCES_KEY = "ycp_ui_preferences_v1"', mobile)
        self.assertNotIn("config.toml", mobile)
        self.assertNotIn("tomllib", mobile)

    def test_legal_pages_are_packaged(self):
        for filename in ("terms.html", "privacy.html", "license.html"):
            self.assertTrue((WEB / filename).is_file(), filename)

    def test_project_uses_polyform_noncommercial_with_required_notice_and_no_open_source_claim(self):
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith(
            "Required Notice: Copyright 2026 V.IsaacFreddy (https://github.com/Freddynic/phonecode)\n"))
        self.assertIn("# PolyForm Noncommercial License 1.0.0", license_text)
        self.assertIn("32 days of receiving notice", license_text)
        summary = (ROOT / "docs" / "legal" / "LICENCA.md").read_text(encoding="utf-8")
        self.assertIn("PolyForm Noncommercial License 1.0.0", summary)
        self.assertIn("Não é \"Open Source\" no sentido formal", summary)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('license = { text = "PolyForm-Noncommercial-1.0.0" }', pyproject)
        self.assertFalse((ROOT / "docs" / "legal" / "LICENSE-DRAFT.md").exists())

    def test_terms_and_privacy_name_the_owner_contact_and_cover_the_android_app(self):
        terms = (ROOT / "docs" / "legal" / "TERMS_OF_USE.md").read_text(encoding="utf-8")
        privacy = (ROOT / "docs" / "legal" / "PRIVACY_POLICY.md").read_text(encoding="utf-8")
        for text in (terms, privacy):
            self.assertIn("V.IsaacFreddy", text)
            self.assertIn("https://github.com/Freddynic/phonecode", text)
            self.assertIn("não passou por revisão de advogado", text.replace("não passaram", "não passou"))
        self.assertIn("não é produto oficial", terms)
        self.assertIn("App Android", terms)
        self.assertIn("Câmera", privacy)
        self.assertIn("Avisos no celular", privacy)
        self.assertIn("Mensagem de voz (microfone)", privacy)
        self.assertIn("o áudio não é gravado nem enviado ao seu computador", privacy)
        self.assertIn("não recebe, não armazena e não vende dados", privacy)

    def test_legal_pages_in_the_app_match_the_documents(self):
        import subprocess
        import sys
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "build_legal_pages.py"), "--check"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        license_page = (WEB / "license.html").read_text(encoding="utf-8")
        self.assertIn("Licença do projeto", license_page)
        self.assertIn("Required Notice: Copyright 2026 V.IsaacFreddy", license_page)

    def test_privacy_document_discloses_external_codex_flow_and_has_no_telegram(self):
        privacy = (ROOT / "docs" / "legal" / "PRIVACY_POLICY.md").read_text(encoding="utf-8")
        self.assertIn("serviço da OpenAI", privacy)
        self.assertNotIn("Telegram", privacy)
        self.assertIn("armazenamento local do navegador", privacy)


if __name__ == "__main__":
    unittest.main()
