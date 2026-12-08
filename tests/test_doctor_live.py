"""0.9.20: `phonecode doctor [--live]` contra um Codex simulado."""
from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.doctor import REPORT_NAME, explain_failure, run_doctor

FAKE_DOCTOR_CODEX = r'''#!/usr/bin/env python3
import json, os, re, sys
from pathlib import Path

mode = os.environ.get("DOCTOR_FAKE_MODE", "ok")
log = Path(os.environ["DOCTOR_FAKE_LOG"])

def note(text):
    with log.open("a", encoding="utf-8") as handle:
        handle.write(text + "\n")

if len(sys.argv) > 1 and sys.argv[1] == "--version":
    print("codex-cli 9.9.9-fake")
    raise SystemExit(0)
if len(sys.argv) > 2 and sys.argv[1] == "login":
    if mode == "logged_out":
        print("Not logged in")
        raise SystemExit(1)
    print("Logged in using ChatGPT")
    raise SystemExit(0)

def send(obj):
    print(json.dumps(obj), flush=True)

turn = 0
for raw in sys.stdin:
    try:
        request = json.loads(raw)
    except Exception:
        continue
    method = request.get("method")
    rid = request.get("id")
    params = request.get("params") or {}
    note(str(method))
    if method == "initialized":
        continue
    if method == "thread/start":
        send({"id": rid, "result": {"thread": {"id": "doctor-thread"}}})
        continue
    if method == "turn/start":
        turn += 1
        text = (params.get("input") or [{}])[0].get("text", "")
        turn_id = f"t{turn}"
        send({"id": rid, "result": {"turn": {"id": turn_id}}})
        send({"method": "turn/started", "params": {"threadId": "doctor-thread", "turnId": turn_id}})
        reply = "ok"
        match = re.search(r"echo \$\(\((\d+)\+(\d+)\)\)", text)
        if match:
            cwd = Path(params.get("cwd") or ".")
            total = int(match.group(1)) + int(match.group(2))
            if mode == "ok":
                (cwd / "phonecode-doctor.txt").write_text(f"{total}\n", encoding="utf-8")
                reply = "feito"
            elif mode == "bwrap":
                home = os.environ.get("HOME", "")
                reply = (
                    "O comando falhou: bwrap: Can't create file at "
                    f"{home}/.codex/tmp/arg0-linux/codex-arg0xyz/codex-linux-sandbox: No such file or directory"
                )
            elif mode == "approval":
                send({"id": "srv-1", "method": "item/commandExecution/requestApproval",
                      "params": {"itemId": "i1", "command": ["sh", "-c", "echo hi"], "cwd": str(cwd)}})
                answer = json.loads(sys.stdin.readline())
                note("approval:" + json.dumps(answer.get("result")))
                if (answer.get("result") or {}).get("decision") == "accept":
                    (cwd / "phonecode-doctor.txt").write_text(f"{total}\n", encoding="utf-8")
                reply = "não consegui"
        elif mode == "first_turn_fails":
            send({"method": "turn/completed", "params": {"turn": {"id": turn_id, "status": "failed", "error": "usage limit reached"}}})
            continue
        send({"method": "item/agentMessage/delta", "params": {"threadId": "doctor-thread", "turnId": turn_id, "itemId": "m", "delta": reply}})
        send({"method": "turn/completed", "params": {"threadId": "doctor-thread", "turn": {"id": turn_id, "status": "completed"}}})
        continue
    if rid is not None:
        send({"id": rid, "result": {}})
'''


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.base = self.home / "chatgpt-local"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        exe = self.bin / "codex"
        exe.write_text(FAKE_DOCTOR_CODEX, encoding="utf-8")
        exe.chmod(0o700)
        self.log = self.root / "calls.log"
        self.lines: list[str] = []

    def _env(self, mode: str = "ok", with_codex: bool = True) -> dict[str, str]:
        path_dir = self.bin if with_codex else self.root / "empty"
        path_dir.mkdir(exist_ok=True)
        return {
            "HOME": str(self.home),
            "PATH": str(path_dir) + os.pathsep + os.path.dirname(sys.executable) + os.pathsep + "/usr/bin:/bin",
            "DOCTOR_FAKE_MODE": mode,
            "DOCTOR_FAKE_LOG": str(self.log),
            "PHONECODE_SANDBOX_MODE": "compat",
        }

    def _run(self, mode="ok", with_codex=True, **kwargs):
        # shutil.which precisa enxergar o PATH de teste; o python usado pelo shebang vem de /usr/bin/env.
        with patch.dict(os.environ, self._env(mode, with_codex)):
            code = run_doctor(out=self.lines.append, base_dir=self.base, **kwargs)
        return code, "\n".join(self.lines)

    def _calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    # --- explicação de erros -------------------------------------------------
    def test_explain_failure_recognises_known_errors_without_hiding_them(self):
        bwrap = explain_failure("bwrap: Can't create file at /x/codex-linux-sandbox: No such file or directory")
        self.assertTrue(any("sandbox" in hint.casefold() for hint in bwrap))
        ns = explain_failure("bwrap: No permissions to create new namespace, Operation not permitted")
        self.assertTrue(any("apparmor_restrict_unprivileged_userns" in hint for hint in ns))
        self.assertTrue(any("codex login" in hint for hint in explain_failure("Error: Not logged in")))
        self.assertTrue(any("limite de uso" in hint for hint in explain_failure("usage limit reached")))
        self.assertEqual(explain_failure("algo totalmente desconhecido"), [])

    # --- sem --live ----------------------------------------------------------
    def test_without_live_checks_only_free_things_and_never_starts_a_turn(self):
        code, text = self._run()
        self.assertEqual(code, 0, text)
        self.assertIn("[OK] Codex instalado", text)
        self.assertIn("[OK] Versão do Codex: codex-cli 9.9.9-fake", text)
        self.assertIn("[OK] Codex logado", text)
        self.assertIn("phonecode doctor --live", text)
        self.assertNotIn("turn/start", self._calls())
        self.assertNotIn("Conversa simples", text)

    def test_missing_codex_is_reported_plainly(self):
        code, text = self._run(with_codex=False)
        self.assertEqual(code, 1)
        self.assertIn("[FALHOU] Codex instalado", text)
        self.assertIn("não foi encontrado", text)

    def test_logged_out_stops_before_any_conversation_and_suggests_login(self):
        code, text = self._run("logged_out", live=True, assume_yes=True)
        self.assertEqual(code, 1)
        self.assertIn("[FALHOU] Codex logado", text)
        self.assertIn("codex login", text)
        self.assertEqual(self._calls(), [])

    # --- com --live ----------------------------------------------------------
    def test_live_success_checks_the_file_on_disk_and_cleans_up(self):
        code, text = self._run("ok", live=True, assume_yes=True)
        self.assertEqual(code, 0, text)
        self.assertIn("[OK] Conversa simples com o Codex", text)
        self.assertIn("[OK] Codex executou um comando e gravou um arquivo", text)
        self.assertIn("Resultado: tudo certo.", text)
        # nada de temporários nem dos dados reais do usuário
        leftovers = [p.name for p in self.base.iterdir()]
        self.assertEqual(leftovers, [REPORT_NAME])
        report = self.base / REPORT_NAME
        self.assertEqual(stat.S_IMODE(report.stat().st_mode), 0o600)
        self.assertIn("tudo certo", report.read_text(encoding="utf-8"))

    def test_live_sandbox_failure_shows_raw_message_hint_and_anonymised_report(self):
        code, text = self._run("bwrap", live=True, assume_yes=True)
        self.assertEqual(code, 1)
        self.assertIn("[OK] Conversa simples com o Codex", text)
        self.assertIn("[FALHOU] Codex executou um comando e gravou um arquivo", text)
        self.assertIn("Can't create file at", text)  # erro cru preservado
        self.assertIn("Dica: O sandbox do Codex (Bubblewrap) falhou", text)
        self.assertIn("Resultado: há problemas", text)
        saved = (self.base / REPORT_NAME).read_text(encoding="utf-8")
        self.assertIn("Can't create file at", saved)
        self.assertNotIn(str(self.home), saved)
        self.assertIn("~/.codex/tmp/arg0-linux", saved)
        self.assertEqual([p.name for p in self.base.iterdir()], [REPORT_NAME])

    def test_live_approval_request_is_denied_and_explained(self):
        code, text = self._run("approval", live=True, assume_yes=True)
        self.assertEqual(code, 1)
        self.assertIn("pediu autorização", text)
        self.assertIn("recusa autorizações automaticamente", text)
        self.assertIn("approval:" + '{"decision": "decline"}', self._calls())

    def test_live_first_conversation_failure_skips_the_command_step(self):
        code, text = self._run("first_turn_fails", live=True, assume_yes=True)
        self.assertEqual(code, 1)
        self.assertIn("[FALHOU] Conversa simples com o Codex", text)
        self.assertIn("usage limit reached", text)
        self.assertIn("limite de uso", text)
        self.assertNotIn("Codex executou um comando", text)

    def test_live_asks_for_confirmation_and_cancel_tests_nothing(self):
        answers = iter(["n"])
        code, text = self._run("ok", live=True, ask=lambda _prompt: next(answers))
        self.assertEqual(code, 1)
        self.assertIn("Cancelado. Nada foi testado.", text)
        self.assertIn("usa um pouquinho do seu limite", text)
        self.assertNotIn("turn/start", self._calls())

    def test_live_confirmation_accepts_sim(self):
        code, text = self._run("ok", live=True, ask=lambda _prompt: "sim")
        self.assertEqual(code, 0, text)

    def test_doctor_never_touches_real_thread_or_workspace(self):
        self.base.mkdir(parents=True)
        (self.base / "thread_id.txt").write_text("minha-conversa", encoding="utf-8")
        (self.base / "workspace").mkdir()
        (self.base / "workspace" / "projeto.txt").write_text("meu projeto", encoding="utf-8")
        code, text = self._run("ok", live=True, assume_yes=True)
        self.assertEqual(code, 0, text)
        self.assertEqual((self.base / "thread_id.txt").read_text(encoding="utf-8"), "minha-conversa")
        self.assertEqual([p.name for p in (self.base / "workspace").iterdir()], ["projeto.txt"])

    # --- ligação com o programa ---------------------------------------------
    def test_cli_and_app_dispatch_doctor(self):
        from codphone import app, system_cli

        with patch.dict(os.environ, self._env("ok", with_codex=False)):
            with patch("codphone.doctor.print", create=True):
                self.assertEqual(system_cli.main(["doctor"]), 1)
        with patch.object(sys, "argv", ["phonecode", "doctor", "--live"]), \
                patch("codphone.system_cli.main", return_value=0) as fake_main:
            with self.assertRaises(SystemExit) as caught:
                app.main()
        self.assertEqual(caught.exception.code, 0)
        fake_main.assert_called_once_with(["doctor", "--live"])

    def test_cli_parser_exposes_live_and_yes(self):
        from codphone import system_cli

        args = system_cli._parser().parse_args(["doctor", "--live", "--yes"])
        self.assertTrue(args.live and args.yes)
        args = system_cli._parser().parse_args(["doctor"])
        self.assertFalse(args.live or args.yes)


class DoctorDocsTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_beginner_guide_and_readme_document_doctor(self):
        guide = (self.ROOT / "LEIA-ME-PRIMEIRO.txt").read_text(encoding="utf-8")
        readme = (self.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("phonecode doctor --live", guide)
        self.assertIn("doctor-report.txt", guide)
        self.assertIn("phonecode doctor --live", readme)
        self.assertIn("gasta um pouco do limite", readme)


if __name__ == "__main__":
    unittest.main()
