import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from codphone.adapters import AgentRegistry
from codphone.adapters.claude import ClaudeAdapter
from codphone.approvals import ApprovalManager

FAKE_CLAUDE = r'''
import json, sys
args = sys.argv[1:]
open(ARGS_LOG, "a").write(json.dumps(args) + "\n")
session = args[args.index("--resume") + 1] if "--resume" in args else "sessao-1"
def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("type") != "user":
        continue
    text = msg["message"]["content"]
    out({"type": "system", "subtype": "init", "session_id": session})
    if "comando" in text:
        out({"type": "control_request", "request_id": "r1", "request": {
            "subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "touch x"}, "description": "Cria x"}})
        reply = json.loads(sys.stdin.readline())
        behavior = reply["response"]["response"]["behavior"]
        answer = "rodei" if behavior == "allow" else "recusado"
    elif "falha" in text:
        out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "deu ruim", "session_id": session})
        continue
    else:
        answer = "oi: " + text
    for piece in (answer[:3], answer[3:]):
        out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": piece}}})
    out({"type": "result", "subtype": "success", "is_error": False, "result": answer, "session_id": session})
'''


class ClaudeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.args_log = self.root / "args.jsonl"
        script = self.root / "fake_claude.py"
        script.write_text(f"ARGS_LOG = {str(self.args_log)!r}\n" + FAKE_CLAUDE, encoding="utf-8")
        self.exe = self.root / "claude"
        self.exe.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
        self.exe.chmod(0o700)
        self.approvals = ApprovalManager(timeout_seconds=10)
        self.adapter = ClaudeAdapter(self.root / "ws", self.root / "claude_session.txt", self.approvals, executable=str(self.exe))

    def tearDown(self):
        self.adapter.close()
        self.temp.cleanup()

    def _answer_approvals(self, decision: str, seen: list):
        def run():
            for _ in range(100):
                for item in self.approvals.list_pending():
                    seen.append(item)
                    self.approvals.resolve(item["id"], decision)
                    return
                time.sleep(0.05)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def test_streams_text_and_keeps_session(self):
        events = []
        reply = self.adapter.stream_message("olá", events.append)
        self.assertEqual(reply, "oi: olá")
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "delta"), "oi: olá")
        self.assertEqual((self.root / "claude_session.txt").read_text(), "sessao-1")
        args = json.loads(self.args_log.read_text().splitlines()[0])
        self.assertIn("acceptEdits", args)
        self.assertIn("--append-system-prompt", args)
        self.assertNotIn("--resume", args)

    def test_phone_approval_allows_and_denies(self):
        seen = []
        thread = self._answer_approvals("allow", seen)
        self.assertEqual(self.adapter.send_message("rode um comando"), "rodei")
        thread.join(2)
        self.assertEqual(seen[0]["command"], "touch x")
        self.assertEqual(seen[0]["title"], "Autorizar execução de comando")
        seen.clear()
        thread = self._answer_approvals("deny", seen)
        self.assertEqual(self.adapter.send_message("outro comando"), "recusado")
        thread.join(2)

    def test_error_result_raises_and_next_turn_resumes_session(self):
        self.adapter.send_message("primeira")
        with self.assertRaises(RuntimeError) as ctx:
            self.adapter.send_message("falha")
        self.assertIn("deu ruim", str(ctx.exception))
        self.adapter.send_message("de novo")
        last_args = json.loads(self.args_log.read_text().splitlines()[-1])
        self.assertEqual(last_args[last_args.index("--resume") + 1], "sessao-1")

    def test_switch_folder_keeps_conversation(self):
        self.adapter.send_message("primeira")
        new_ws = self.root / "outra"
        self.adapter.switch_workspace(new_ws)
        self.adapter.send_message("segunda")
        self.assertEqual(self.adapter.workspace, new_ws)
        last_args = json.loads(self.args_log.read_text().splitlines()[-1])
        self.assertIn("--resume", last_args)

    def test_delete_conversation_forgets_session(self):
        self.adapter.send_message("primeira")
        self.assertTrue(self.adapter.delete_conversation())
        self.assertFalse((self.root / "claude_session.txt").exists())

    def test_missing_cli_is_reported(self):
        adapter = ClaudeAdapter(self.root / "ws", self.root / "s.txt", executable=None)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(self.root / "vazio")
        try:
            home = os.environ.get("HOME")
            os.environ["HOME"] = str(self.root)
            status = adapter.status()
        finally:
            os.environ["PATH"] = old_path
            if home is not None:
                os.environ["HOME"] = home
        self.assertFalse(status["available"])
        self.assertIn("Claude Code", status["message"])

    def test_registry_selects_claude(self):
        registry = AgentRegistry([self.adapter])
        self.assertEqual(registry.active.agent_id, "claude")
        self.assertEqual([a.agent_id for a in registry.all()], ["claude"])


if __name__ == "__main__":
    unittest.main()
