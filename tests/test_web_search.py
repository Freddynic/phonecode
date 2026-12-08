"""Busca na web ao vivo para o Codex (perguntas sobre o presente, como o clima)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.adapters.codex import CodexAdapter, resolve_web_search_mode
from tests.test_codex_streaming import FAKE_CODEX


class ResolveWebSearchModeTests(unittest.TestCase):
    def test_default_is_live_and_known_values_are_kept(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PHONECODE_WEB_SEARCH", None)
            self.assertEqual(resolve_web_search_mode(), "live")
        self.assertEqual(resolve_web_search_mode("cached"), "cached")
        self.assertEqual(resolve_web_search_mode(" Disabled "), "disabled")
        self.assertEqual(resolve_web_search_mode("qualquer coisa"), "live")
        self.assertIsNone(resolve_web_search_mode("codex"))


class AppServerLaunchTests(unittest.TestCase):
    def _env(self, root: Path, *, reject_override: bool) -> dict[str, str]:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        fake = root / "fake_codex.py"
        fake.write_text(FAKE_CODEX, encoding="utf-8")
        wrapper = bin_dir / "codex"
        wrapper.write_text(
            "#!/usr/bin/env bash\n"
            f'echo "$*" >> "{root / "args.log"}"\n'
            + ('if [ "$1" = "-c" ]; then echo "unknown config key" >&2; exit 2; fi\n' if reject_override else "")
            + f'exec python3 "{fake}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o700)
        return {
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_CODEX_STARTS": str(root / "starts.txt"),
            "FAKE_CODEX_CALLS": str(root / "calls.txt"),
            "FAKE_CODEX_TRACE": str(root / "trace.jsonl"),
            "PHONECODE_INSTRUCTIONS": "off",
        }

    def _launches(self, root: Path) -> list[str]:
        return (root / "args.log").read_text(encoding="utf-8").splitlines()

    def test_codex_starts_with_live_web_search_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = self._env(root, reject_override=False)
            env.pop("PHONECODE_WEB_SEARCH", None)
            with patch.dict(os.environ, env):
                os.environ.pop("PHONECODE_WEB_SEARCH", None)
                adapter = CodexAdapter(root / "ws", root / "thread.txt", sandbox_mode="compat")
                self.assertEqual(adapter.send_message("oi"), "resposta:oi")
                adapter.close()
            self.assertEqual(self._launches(root), ['-c web_search="live" app-server --listen stdio://'])

    def test_codex_gets_phone_instructions_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = self._env(root, reject_override=False)
            env.pop("PHONECODE_INSTRUCTIONS")
            with patch.dict(os.environ, env):
                os.environ.pop("PHONECODE_INSTRUCTIONS", None)
                os.environ.pop("PHONECODE_WEB_SEARCH", None)
                adapter = CodexAdapter(root / "ws", root / "thread.txt", sandbox_mode="compat")
                self.assertEqual(adapter.send_message("oi"), "resposta:oi")
                adapter.close()
            launch = self._launches(root)[0]
            self.assertIn("developer_instructions=", launch)
            self.assertIn("xdg-open", launch)

    def test_user_can_keep_their_own_codex_setting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = self._env(root, reject_override=False)
            env["PHONECODE_WEB_SEARCH"] = "codex"
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(root / "ws", root / "thread.txt", sandbox_mode="compat")
                self.assertEqual(adapter.send_message("oi"), "resposta:oi")
                adapter.close()
            self.assertEqual(self._launches(root), ["app-server --listen stdio://"])

    def test_older_codex_that_rejects_the_override_still_works(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = self._env(root, reject_override=True)
            with patch.dict(os.environ, env):
                os.environ.pop("PHONECODE_WEB_SEARCH", None)
                adapter = CodexAdapter(root / "ws", root / "thread.txt", sandbox_mode="compat", request_timeout=5)
                self.assertEqual(adapter.send_message("oi"), "resposta:oi")
                # the fallback is remembered: the next start does not try the override again
                adapter._stop_process()
                adapter._thread_id = ""
                self.assertEqual(adapter.send_message("de novo"), "resposta:de novo")
                adapter.close()
            self.assertEqual(
                self._launches(root),
                ['-c web_search="live" app-server --listen stdio://',
                 "app-server --listen stdio://",
                 "app-server --listen stdio://"],
            )


if __name__ == "__main__":
    unittest.main()
