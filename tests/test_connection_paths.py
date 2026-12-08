from __future__ import annotations

import re
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SETUP = (PROJECT_ROOT / "codphone" / "web" / "setup.html").read_text(encoding="utf-8")


def _section(html: str, element_id: str) -> str:
    start = html.index(f'<details class="path" id="{element_id}">')
    return html[start:html.index("</details>", start)]


class ConnectionPathsTests(unittest.TestCase):
    def test_setup_page_offers_a_quick_and_a_secure_path(self):
        self.assertIn("Caminho rápido", SETUP)
        self.assertIn("Caminho seguro", SETUP)
        quick, secure = _section(SETUP, "rapido"), _section(SETUP, "seguro")
        self.assertIn("Avançado", quick)
        self.assertIn("Continuar", quick)
        self.assertIn("Sua conexão não é particular", quick)
        self.assertIn("Baixar certificado Android", secure)
        self.assertIn("Certificado de CA", secure)

    def test_quick_path_states_the_security_tradeoff_honestly(self):
        quick = _section(SETUP, "rapido")
        self.assertIn("criptografada", quick)
        self.assertIn("não consegue confirmar", quick)
        self.assertIn("Wi-Fi público", quick)
        self.assertIn("rede da sua casa", quick)

    def test_secure_path_keeps_mandatory_fingerprint_check_and_explains_android(self):
        quick, secure = _section(SETUP, "rapido"), _section(SETUP, "seguro")
        self.assertIn("{{FINGERPRINT}}", secure)
        self.assertNotIn("{{FINGERPRINT}}", quick)
        self.assertIn("Só continue se os dois valores forem iguais", secure)
        self.assertIn("Android 11", secure)
        self.assertIn("Instalar mesmo assim", secure)
        self.assertIn("somente se a impressão digital do passo 1 conferiu", secure)

    def test_setup_page_stays_static_and_never_carries_the_pairing_secret(self):
        self.assertNotRegex(SETUP, r"(?i)<script")
        self.assertNotRegex(SETUP, r"(?i)<form|<input")
        self.assertNotIn("{{PAIRING", SETUP)
        self.assertNotIn("/pair#", SETUP)
        self.assertEqual(
            sorted(set(re.findall(r"\{\{([A-Z_]+)\}\}", SETUP))), ["FINGERPRINT", "HTTPS_URL"]
        )

    def test_pc_screen_and_terminal_mention_the_quick_path(self):
        app = (PROJECT_ROOT / "codphone" / "app.py").read_text(encoding="utf-8")
        self.assertIn("caminho rápido", app)
        self.assertIn("Caminho rápido: se preferir não instalar o certificado", app)

    def test_beginner_guide_documents_both_paths(self):
        guide = (PROJECT_ROOT / "LEIA-ME-PRIMEIRO.txt").read_text(encoding="utf-8")
        self.assertIn("CONECTAR O CELULAR", guide)
        self.assertIn("CAMINHO RÁPIDO", guide)
        self.assertIn("CAMINHO SEGURO", guide)
        self.assertIn("nunca em Wi-Fi público", guide)


if __name__ == "__main__":
    unittest.main()
