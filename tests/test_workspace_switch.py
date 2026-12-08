"""0.9.24: trocar de pasta sem reiniciar; cada pasta tem a sua conversa."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.adapters.codex import CodexAdapter
from codphone.config import Settings, thread_file_for_workspace
from tests.test_codex_streaming import FAKE_CODEX


def _settings(base: Path) -> Settings:
    return Settings(
        host="127.0.0.1", port=1, network=__import__("ipaddress").ip_network("127.0.0.0/8"),
        base_dir=base, workspace=base / "workspace", thread_file=base / "thread_id.txt",
        session_file=base / "sessions.json",
    )


class SingleConversationTests(unittest.TestCase):
    def test_every_folder_uses_the_same_conversation(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            settings = _settings(base)
            for folder in (base / "workspace", base / "a", base / "b"):
                folder.mkdir()
                self.assertEqual(thread_file_for_workspace(settings, folder), settings.thread_file)


class AdapterSwitchTests(unittest.TestCase):
    def _env(self, root: Path) -> dict[str, str]:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        exe = bin_dir / "codex"
        exe.write_text(FAKE_CODEX, encoding="utf-8")
        exe.chmod(0o700)
        return {
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_CODEX_STARTS": str(root / "starts.txt"),
            "FAKE_CODEX_CALLS": str(root / "calls.txt"),
            "FAKE_CODEX_TRACE": str(root / "trace.jsonl"),
        }

    def test_switching_folders_uses_each_folders_own_conversation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = self._env(root)
            ws_a, ws_b = root / "a", root / "b"
            tf_a, tf_b = root / "thread_a.txt", root / "thread_b.txt"
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(ws_a, tf_a, sandbox_mode="compat")
                self.assertEqual(adapter.send_message("a1"), "resposta:a1")
                adapter.switch_workspace(ws_b, tf_b)
                self.assertEqual(adapter.workspace, ws_b)
                self.assertEqual(adapter.send_message("b1"), "resposta:b1")
                adapter.switch_workspace(ws_a, tf_a)
                self.assertEqual(adapter.send_message("a2"), "resposta:a2")
                adapter.close()
            requests = [json.loads(line) for line in (root / "trace.jsonl").read_text().splitlines()]
            methods = [r["method"] for r in requests if r.get("method") in {"thread/start", "thread/resume", "turn/start"}]
            self.assertEqual(
                methods,
                ["thread/start", "turn/start", "thread/start", "turn/start", "thread/resume", "turn/start"],
            )
            cwds = [r["params"]["cwd"] for r in requests if r.get("method") == "turn/start"]
            self.assertEqual(cwds, [str(ws_a), str(ws_b), str(ws_a)])
            # um processo do Codex novo para cada pasta
            self.assertEqual((root / "starts.txt").read_text().count("start"), 3)
            self.assertTrue(tf_a.exists() and tf_b.exists())

    def test_switch_is_refused_while_a_task_runs_or_is_queued_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = self._env(root)
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(root / "a", root / "ta.txt", sandbox_mode="compat")
                held, release = threading.Event(), threading.Event()

                def hold():
                    with adapter._lock:
                        held.set()
                        release.wait(5)

                worker = threading.Thread(target=hold)
                worker.start()
                held.wait(5)
                try:
                    with self.assertRaisesRegex(RuntimeError, "executando uma tarefa"):
                        adapter.switch_workspace(root / "b", root / "tb.txt")
                finally:
                    release.set()
                    worker.join()
                self.assertEqual(adapter.workspace, root / "a")
                self.assertEqual(adapter.thread_file, root / "ta.txt")
                adapter._queued_tasks = 1
                with self.assertRaisesRegex(RuntimeError, "fila"):
                    adapter.switch_workspace(root / "b", root / "tb.txt")
                adapter._queued_tasks = 0
                adapter.close()
                with self.assertRaises(RuntimeError):
                    adapter.switch_workspace(root / "b", root / "tb.txt")


if __name__ == "__main__":
    unittest.main()
