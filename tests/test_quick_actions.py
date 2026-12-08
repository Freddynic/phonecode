import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone import quick_actions
from codphone.http_server import run_quick_action


class MatchTests(unittest.TestCase):
    def test_opens_known_sites(self):
        cases = {
            "Abre o YouTube": "https://www.youtube.com",
            "HeyPhone, abre o Globoplay": "https://globoplay.globo.com",
            "Pode abrir o YouTube pra mim?": "https://www.youtube.com",
            "você pode abrir a netflix aí?": "https://www.netflix.com",
            "entra no whatsapp": "https://web.whatsapp.com",
        }
        for text, url in cases.items():
            with self.subTest(text=text):
                self.assertEqual(quick_actions.match(text).url, url)

    def test_searches_keep_accents(self):
        action = quick_actions.match("pesquisa receita de pão de queijo no YouTube")
        self.assertEqual(action.url, "https://www.youtube.com/results?search_query=receita+de+p%C3%A3o+de+queijo")
        self.assertIn("pão de queijo", action.label)
        self.assertTrue(quick_actions.match("abre o youtube e pesquisa gato engraçado").url.startswith("https://www.youtube.com/results?"))
        self.assertTrue(quick_actions.match("toca Legião Urbana no Spotify").url.startswith("https://open.spotify.com/search/"))

    def test_links_keep_original_case(self):
        self.assertEqual(
            quick_actions.match("abre https://www.youtube.com/watch?v=AbC123").url,
            "https://www.youtube.com/watch?v=AbC123",
        )
        self.assertEqual(quick_actions.match("acessa g1.globo.com").url, "https://g1.globo.com")

    def test_anything_else_goes_to_codex(self):
        for text in [
            "abre o arquivo notas.txt",
            "crie um arquivo e abra o youtube",
            "abre o youtube e baixa o vídeo",
            "procura o arquivo notas no google drive",
            "o que é o youtube?",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(quick_actions.match(text))


class OpenUrlTests(unittest.TestCase):
    def test_calls_xdg_open_with_the_url_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            log = root / "aberto.txt"
            fake = root / "xdg-open"
            fake.write_text(f'#!/usr/bin/env bash\nprintf "%s" "$*" > "{log}"\n', encoding="utf-8")
            fake.chmod(0o700)
            env = {"PATH": str(root) + os.pathsep + os.environ.get("PATH", ""), "DISPLAY": ":0"}
            with patch.dict(os.environ, env):
                reply = run_quick_action("abre o youtube")
            self.assertEqual(reply, "Pronto: abri o YouTube no computador.")
            self.assertEqual(log.read_text(encoding="utf-8"), "https://www.youtube.com")

    def test_does_not_kill_a_browser_that_is_still_opening(self):
        import signal
        import time
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pid_file = root / "pid.txt"
            fake = root / "xdg-open"
            # Simula o navegador abrindo pela primeira vez: o xdg-open fica rodando.
            fake.write_text(f'#!/usr/bin/env bash\necho $$ > "{pid_file}"\nsleep 30\n', encoding="utf-8")
            fake.chmod(0o700)
            env = {"PATH": str(root) + os.pathsep + os.environ.get("PATH", ""), "DISPLAY": ":0"}
            started = time.monotonic()
            with patch.dict(os.environ, env):
                reply = run_quick_action("abre o youtube")
            self.assertLess(time.monotonic() - started, 6)
            self.assertEqual(reply, "Pronto: abri o YouTube no computador.")
            pid = int(pid_file.read_text().strip())
            os.kill(pid, 0)  # continua vivo
            os.kill(pid, signal.SIGTERM)

    def test_explains_when_there_is_no_screen(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DISPLAY", None)
            os.environ.pop("WAYLAND_DISPLAY", None)
            with patch("shutil.which", return_value="/usr/bin/xdg-open"):
                reply = run_quick_action("abre o youtube")
        self.assertIn("sem acesso à tela", reply)

    def test_refuses_non_web_links(self):
        with self.assertRaises(quick_actions.QuickActionError):
            quick_actions.open_url("file:///etc/passwd")

    def test_other_messages_are_not_handled(self):
        self.assertIsNone(run_quick_action("crie um arquivo notas.txt"))


if __name__ == "__main__":
    unittest.main()
