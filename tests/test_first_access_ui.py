from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "codphone" / "web"


class MobileMarkupParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements: list[tuple[str, dict[str, str]]] = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


class FirstAccessUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mobile = (WEB / "mobile.html").read_text(encoding="utf-8")
        cls.setup = (WEB / "setup.html").read_text(encoding="utf-8")

    def test_admin_options_start_compact_and_expose_context(self):
        parser = MobileMarkupParser()
        parser.feed(self.mobile)
        buttons = [attrs for _tag, attrs in parser.elements if "admin-disclosure" in attrs.get("class", "")]
        self.assertEqual(len(buttons), 5)
        self.assertTrue(all(button.get("aria-expanded") == "false" for button in buttons))
        self.assertEqual(
            {button.get("aria-controls") for button in buttons},
            {"adminDependenciesBody", "adminDiagnosticsBody", "adminCodexSetupBody", "adminWorkspaceBody", "adminServerBody"},
        )
        for body_id in ("adminDependenciesBody", "adminDiagnosticsBody", "adminCodexSetupBody", "adminWorkspaceBody", "adminServerBody"):
            self.assertRegex(self.mobile, rf'<div class="admin-card-body" id="{body_id}" hidden>')
        self.assertIn("Saúde e dependências Linux", self.mobile)
        self.assertIn("Diagnóstico do computador", self.mobile)
        self.assertIn("Escolha onde o agente poderá trabalhar.", self.mobile)
        self.assertNotIn("Telegram", self.mobile)
        self.assertIn('setAdminCardExpanded(other, false)', self.mobile)

    def test_whole_card_header_is_the_button_and_there_is_no_exclamation_mark(self):
        parser = MobileMarkupParser()
        parser.feed(self.mobile)
        buttons = [attrs for _tag, attrs in parser.elements if "admin-disclosure" in attrs.get("class", "")]
        self.assertTrue(all("admin-card-head" in button.get("class", "").split() for button in buttons))
        # (o "!" do botão de métricas do chat é outro recurso e continua)
        self.assertIsNone(re.search(r'class="admin-disclosure[^>]*>\s*!', self.mobile))
        self.assertNotIn('"!"', self.mobile)
        self.assertNotIn("Toque em <strong>!</strong>", self.mobile)
        self.assertIn('class="admin-chevron" aria-hidden="true"', self.mobile)
        # o JS não troca mais o texto do botão por "−" / "!"
        self.assertNotIn('card.textContent', self.mobile)

    def test_server_shutdown_and_end_conversation_share_one_card(self):
        body = re.search(r'<div class="admin-card-body" id="adminServerBody" hidden>(.*?)\n    </section>', self.mobile, re.S)
        self.assertIsNotNone(body)
        self.assertIn('id="serverShutdown"', body.group(1))
        self.assertIn('id="endConversation"', body.group(1))
        self.assertIn("Encerrar o servidor", body.group(1))
        self.assertIn("Encerrar definitivamente", body.group(1))
        self.assertNotIn('class="end-session-block"', self.mobile)
        self.assertEqual(self.mobile.count('id="endConversation"'), 1)

    def test_workspace_card_is_simple_and_the_top_strip_is_gone(self):
        # a faixa da pasta no topo do chat foi retirada na 0.9.23
        self.assertNotIn("folderChip", self.mobile)
        self.assertNotIn("folder-chip", self.mobile)
        # o cartão tem poucos botões, todos com função clara
        body = re.search(r'<div class="admin-card-body" id="adminWorkspaceBody" hidden>(.*?)\n    </section>', self.mobile, re.S)
        self.assertIsNotNone(body)
        ids = re.findall(r'<button id="([^"]+)"', body.group(1))
        self.assertEqual(ids, ["workspaceChange", "directoryChoose", "directoryCancel", "workspaceReset"])
        for removed in ("workspacePath", "workspaceBrowse", "workspaceSave", "directoryRoots", "directoryParent"):
            self.assertNotIn(f'id="{removed}"', self.mobile)
        # "Usar esta pasta" só habilita onde o servidor aceitaria salvar
        self.assertIn("data.canChoose === true", self.mobile)
        self.assertIn('id="directoryChoose" type="button" disabled', self.mobile)
        self.assertIn("renderDirectoryCrumbs", self.mobile)

    def test_first_access_assistant_has_three_steps_and_can_be_skipped_or_reopened(self):
        parser = MobileMarkupParser()
        parser.feed(self.mobile)
        pages = [attrs for _tag, attrs in parser.elements if "onboarding-page" in attrs.get("class", "").split()]
        steps = {attrs.get("data-onboarding-step") for attrs in pages}
        self.assertEqual(steps, {"0", "1", "2"})
        self.assertIn("Etapa 1 de 3", self.mobile)
        self.assertIn('id="firstAccessOverlay"', self.mobile)
        self.assertIn('id="onboardingSkip"', self.mobile)
        self.assertIn('id="onboardingRestart"', self.mobile)
        self.assertIn('const FIRST_ACCESS_KEY = "codphone_first_access_v1";', self.mobile)
        self.assertIn('localStorage.setItem(FIRST_ACCESS_KEY, "completed")', self.mobile)
        self.assertIn('api("/api/admin/overview")', self.mobile)
        self.assertIn("maybeShowFirstAccessAssistant();", self.mobile)
        self.assertIn("O computador precisa estar ligado", self.mobile)
        self.assertNotIn("Telegram", self.mobile)
        self.assertIn('id="onboardingPrepareCodex"', self.mobile)
        self.assertIn('api("/api/setup/codex")', self.mobile)
        self.assertIn('id="codexInstallButton"', self.mobile)
        self.assertIn('id="codexLoginButton"', self.mobile)
        self.assertIn('id="codexDeviceAuthCode"', self.mobile)
        self.assertIn('https://auth.openai.com/codex/device', self.mobile)
        self.assertIn('A autenticação por código é beta', self.mobile)

    def test_first_access_only_uses_browser_local_marker_and_has_no_credential_fields(self):
        overlay = self.mobile.split('<div id="firstAccessOverlay"', 1)[1].split('<div id="scannerOverlay"', 1)[0]
        self.assertNotRegex(overlay, r'<input[^>]+(?:password|token|credential)')
        self.assertNotIn("botToken", overlay)
        self.assertNotIn("auth.json", overlay)

    def test_bootstrap_setup_page_is_android_first_and_keeps_pairing_secret_off_http(self):
        self.assertIn("Confirme a identidade do computador", self.setup)
        self.assertIn("Instale o certificado no Android", self.setup)
        self.assertIn("Baixar certificado Android", self.setup)
        self.assertIn("Se iniciou pelo modo Headless", self.setup)
        self.assertIn("link HTTPS de pareamento", self.setup)
        self.assertNotIn("{{PAIRING_CODE}}", self.setup)
        self.assertNotIn("{{PAIRING_URL}}", self.setup)
        self.assertIn("não pareia o aparelho", self.setup)
        self.assertNotIn("iPhone / iPad", self.setup)

    def test_codex_setup_card_is_compact_and_has_only_explicit_actions(self):
        parser = MobileMarkupParser()
        parser.feed(self.mobile)
        buttons = [attrs for _tag, attrs in parser.elements if attrs.get("id") in {
            "codexSetupRefresh", "codexInstallButton", "codexLoginButton", "codexLoginCancelButton", "codexCodeCopy"
        }]
        self.assertEqual(len(buttons), 5)
        self.assertIn('id="adminCodexSetupBody" hidden', self.mobile)
        self.assertIn('id="codexDeviceAuthPanel" class="directory-picker" hidden', self.mobile)
        self.assertIn('body: JSON.stringify({ confirm: true })', self.mobile)
        self.assertIn('"/api/setup/codex/login"', self.mobile)
        self.assertNotIn('id="codexApiKey"', self.mobile)
        self.assertNotIn('id="codexAuthJson"', self.mobile)

    def test_chat_failure_details_survive_conversation_refresh(self):
        recovery = self.mobile.split("function addInstructionRecovery(", 1)[1].split("\n}\n\n$(\"chatForm\")", 1)[0]
        handler = self.mobile.split('$("chatForm").addEventListener("submit", async event => {', 1)[1].split("\n});", 1)[0]

        self.assertIn('card.setAttribute("role", "alert")', recovery)
        self.assertIn('node("pre", "error-detail", technicalDetail)', recovery)
        self.assertIn("let recovery = null;", handler)
        self.assertIn("String(error && error.message", handler)
        restore_position = handler.index("await restoreConversation(true)")
        diagnostic_position = handler.index("if (recovery) addInstructionRecovery(")
        self.assertLess(restore_position, diagnostic_position)
        self.assertIn("não confirmou a conclusão desta instrução", self.mobile)
        self.assertIn("não será reenviada automaticamente", self.mobile)

    def test_about_area_offers_onboarding_reentry(self):
        self.assertIn('id="onboardingRestart"', self.mobile)
        self.assertIn("Rever assistente inicial", self.mobile)
        self.assertIn('localStorage.removeItem(FIRST_ACCESS_KEY)', self.mobile)


if __name__ == "__main__":
    unittest.main()
