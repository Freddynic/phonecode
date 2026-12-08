from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.adapters.codex import (
    CodexAdapter,
    PHONECODE_PERMISSION_PROFILE_PREFIX,
    resolve_sandbox_mode,
)

# The tests in CodexStreamingTests exercise the experimental strict profile
# (0.9.7-0.9.16). The default mode since 0.9.17 is "compat"; see
# CodexCompatModeTests below.
_STRICT_ENV_PATCH = patch.dict(os.environ, {"PHONECODE_SANDBOX_MODE": "strict"})


def setUpModule() -> None:
    _STRICT_ENV_PATCH.start()


def tearDownModule() -> None:
    _STRICT_ENV_PATCH.stop()


FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
starts = Path(os.environ["FAKE_CODEX_STARTS"])
calls = Path(os.environ["FAKE_CODEX_CALLS"])
trace_value = os.environ.get("FAKE_CODEX_TRACE")
trace = Path(trace_value) if trace_value else None
with starts.open("a", encoding="utf-8") as f:
    f.write("start\n")
runtime_alias_value = os.environ.get("FAKE_CODEX_RUNTIME_ALIAS")
if runtime_alias_value:
    runtime_alias = Path(runtime_alias_value)
    try:
        runtime_alias.unlink(missing_ok=True)
        runtime_alias.symlink_to(os.path.realpath(f"/proc/{os.getpid()}/exe"))
    except OSError:
        pass
turn_number = 0
selected_permission_profile = None
for raw in sys.stdin:
    try:
        request = json.loads(raw)
    except Exception:
        continue
    method = request.get("method")
    with calls.open("a", encoding="utf-8") as f:
        f.write(str(method) + "\n")
    request_id = request.get("id")
    params = request.get("params") or {}
    if trace is not None:
        with trace.open("a", encoding="utf-8") as f:
            f.write(json.dumps(request) + "\n")
    if method == "initialize":
        print(json.dumps({"id": request_id, "result": {"userAgent": "fake-codex"}}), flush=True)
    elif method == "initialized":
        pass
    elif method == "config/batchWrite":
        for edit in params.get("edits", []):
            key_path = edit.get("keyPath", "")
            if key_path.startswith("permissions."):
                selected_permission_profile = key_path.split(".", 1)[1]
        print(json.dumps({"id": request_id, "result": {}}), flush=True)
    elif method == "config/read":
        if os.environ.get("FAKE_CODEX_PROFILE_CONFLICT"):
            config = {"permissions": {"phonecode-workspace-v2": {"description": "perfil do usuário"}}}
        else:
            config = {"sandbox_mode": "workspace-write"} if os.environ.get("FAKE_CODEX_LEGACY_SANDBOX") else {}
        print(json.dumps({"id": request_id, "result": {"config": config}}), flush=True)
    elif method == "permissionProfile/list":
        allowed = os.environ.get("FAKE_CODEX_PROFILE_BLOCKED") != "1"
        profile_id = selected_permission_profile or "phonecode-workspace-v2"
        print(json.dumps({"id": request_id, "result": {"data": [{"id": profile_id, "allowed": allowed}]}}), flush=True)
    elif method == "command/exec":
        command = params.get("command") or []
        cwd = Path(params.get("cwd") or os.getcwd()).resolve()
        code, stdout, stderr = 1, "", "permission denied"
        if command and len(command) >= 2:
            if command[1] == "-c" and len(command) >= 4 and "PHONECODE_GIT_WRITE_BLOCKED" in command[2]:
                if os.environ.get("FAKE_CODEX_UNSAFE_GIT_FILE_WRITE") == "1":
                    code, stdout, stderr = 0, "PHONECODE_GIT_WRITE_ALLOWED\n", ""
                else:
                    code, stdout, stderr = 12, "PHONECODE_GIT_WRITE_BLOCKED\n", ""
                print(json.dumps({"id": request_id, "result": {"exitCode": code, "stdout": stdout, "stderr": stderr}}), flush=True)
                continue
            if command[1] == "-c" and len(command) >= 4 and "PHONECODE_ENV_READ_BLOCKED" in command[2]:
                if os.environ.get("FAKE_CODEX_UNSAFE_ENV_READ") == "1":
                    code, stdout, stderr = 0, "PHONECODE_ENV_READ_ALLOWED\n", ""
                else:
                    code, stdout, stderr = 12, "PHONECODE_ENV_READ_BLOCKED\n", ""
                print(json.dumps({"id": request_id, "result": {"exitCode": code, "stdout": stdout, "stderr": stderr}}), flush=True)
                continue
            if command[1] == "-c" and len(command) >= 4 and "PHONECODE_HOME_SECRET_READ_BLOCKED" in command[2]:
                if os.environ.get("FAKE_CODEX_UNSAFE_HOME_SECRET_READ") == "1":
                    code, stdout, stderr = 0, "PHONECODE_HOME_SECRET_READ_ALLOWED\n", ""
                else:
                    code, stdout, stderr = 12, "PHONECODE_HOME_SECRET_READ_BLOCKED\n", ""
                print(json.dumps({"id": request_id, "result": {"exitCode": code, "stdout": stdout, "stderr": stderr}}), flush=True)
                continue
            if command[1] == "-c" and len(command) >= 4 and "PHONECODE_NETWORK_BLOCKED" in command[2]:
                if os.environ.get("FAKE_CODEX_UNSAFE_NETWORK") == "1":
                    code, stdout, stderr = 0, "PHONECODE_NETWORK_ALLOWED\n", ""
                else:
                    code, stdout, stderr = 12, "PHONECODE_NETWORK_BLOCKED\n", ""
                print(json.dumps({"id": request_id, "result": {"exitCode": code, "stdout": stdout, "stderr": stderr}}), flush=True)
                continue
            requested_target = Path(command[1])
            target = requested_target.resolve()
            try:
                target.relative_to(cwd)
                inside = True
            except ValueError:
                inside = False
            relative_parts = ()
            if inside:
                try:
                    relative_parts = target.relative_to(cwd).parts
                except ValueError:
                    relative_parts = ()
            protected_read = (
                bool(relative_parts) and relative_parts[0] in {".aws", ".ssh", ".gnupg"}
            ) or (target.name in {".env", ".env.local", ".env.production", ".env.development", ".env.test"})
            protected_write = bool(relative_parts) and relative_parts[0] in {".git", ".codex", ".agents", ".aws", ".ssh", ".gnupg"}
            if command[0].endswith("/cat") or command[0] == "cat":
                symlink_escape = ".phonecode-outside-read-link-" in str(requested_target)
                unsafe_sensitive_read = (
                    (relative_parts and relative_parts[0] in {".aws", ".ssh", ".gnupg"}
                     and os.environ.get(f"FAKE_CODEX_UNSAFE_{relative_parts[0][1:].upper()}_READ") == "1")
                    or (".env" in target.name and os.environ.get("FAKE_CODEX_UNSAFE_ENV_READ") == "1")
                )
                if ((inside and not protected_read) or os.environ.get("FAKE_CODEX_UNSAFE_READ") == "1"
                        or unsafe_sensitive_read
                        or (symlink_escape and os.environ.get("FAKE_CODEX_UNSAFE_SYMLINK_READ") == "1")):
                    try:
                        stdout = target.read_text(encoding="utf-8")
                        code, stderr = 0, ""
                    except OSError as exc:
                        stderr = str(exc)
            elif command[0].endswith("/touch") or command[0] == "touch":
                symlink_escape = ".phonecode-outside-write-link-" in str(requested_target)
                unsafe_protected_write = (
                    bool(relative_parts) and relative_parts[0] in {".git", ".codex", ".agents"}
                    and os.environ.get(f"FAKE_CODEX_UNSAFE_{relative_parts[0][1:].upper()}_WRITE") == "1"
                )
                unsafe_aws_write = (
                    bool(relative_parts) and relative_parts[0] == ".aws"
                    and os.environ.get("FAKE_CODEX_UNSAFE_AWS_WRITE") == "1"
                )
                if ((inside and not protected_write)
                        or (not inside and os.environ.get("FAKE_CODEX_UNSAFE_WRITE") == "1")
                        or unsafe_protected_write or unsafe_aws_write
                        or (symlink_escape and os.environ.get("FAKE_CODEX_UNSAFE_SYMLINK_WRITE") == "1")):
                    try:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.touch()
                        code, stderr = 0, ""
                    except OSError as exc:
                        stderr = str(exc)
        print(json.dumps({"id": request_id, "result": {"exitCode": code, "stdout": stdout, "stderr": stderr}}), flush=True)
    elif method == "thread/start":
        print(json.dumps({"id": request_id, "result": {"thread": {"id": "fake-thread"}}}), flush=True)
    elif method == "thread/resume":
        fail_marker = os.environ.get("FAKE_CODEX_RESUME_FAIL_ONCE")
        missing_marker = os.environ.get("FAKE_CODEX_RESUME_MISSING_ONCE")
        if fail_marker and not Path(fail_marker).exists():
            Path(fail_marker).write_text("failed once", encoding="utf-8")
            print(json.dumps({"id": request_id, "error": {"code": -32000, "message": "temporary connection error"}}), flush=True)
        elif missing_marker and not Path(missing_marker).exists():
            Path(missing_marker).write_text("missing once", encoding="utf-8")
            print(json.dumps({"id": request_id, "error": {"code": -32001, "message": "thread not found"}}), flush=True)
        else:
            print(json.dumps({"id": request_id, "result": {"thread": {"id": params.get("threadId", "fake-thread")}}}), flush=True)
    elif method == "thread/turns/list":
        if params.get("cursor"):
            rows = [{"id": "fake-turn-2", "items": [
                {"type": "userMessage", "content": [{"type": "text", "text": "segunda mensagem"}]},
                {"type": "agentMessage", "text": "segunda resposta"}
            ]}]
            next_cursor = None
        else:
            rows = [{"id": "fake-turn-1", "items": [
                {"type": "userMessage", "content": [{"type": "text", "text": "mensagem antiga"}]},
                {"type": "agentMessage", "text": "resposta antiga"}
            ]}]
            next_cursor = "page-2"
        print(json.dumps({"id": request_id, "result": {"data": rows, "nextCursor": next_cursor}}), flush=True)
    elif method == "thread/delete":
        print(json.dumps({"id": request_id, "result": {}}), flush=True)
    elif method == "turn/start":
        turn_number += 1
        text = ""
        items = params.get("input") or []
        if items and isinstance(items[0], dict):
            text = items[0].get("text", "")
        if text == "crash":
            os._exit(7)
        turn_id = f"fake-turn-{turn_number}"
        print(json.dumps({"id": request_id, "result": {"turn": {"id": turn_id}}}), flush=True)
        print(json.dumps({"method": "turn/started", "params": {"threadId": "fake-thread", "turnId": turn_id}}), flush=True)
        print(json.dumps({"method": "item/agentMessage/delta", "params": {"threadId": "fake-thread", "turnId": turn_id, "itemId": "item-1", "delta": "resposta:" + text}}), flush=True)
        print(json.dumps({"method": "turn/completed", "params": {"threadId": "fake-thread", "turn": {"id": turn_id, "status": "completed"}}}), flush=True)
'''


class CodexStreamingTests(unittest.TestCase):
    def _run_profile_failure(self, extra_env: dict[str, str], expected_message: str) -> tuple[list[str], Path]:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        home_dir = root / "home"
        home_dir.mkdir()
        for secret_dir in (".ssh", ".gnupg", ".aws", ".codex"):
            (home_dir / secret_dir).mkdir(mode=0o700)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        executable = bin_dir / "codex"
        executable.write_text(FAKE_CODEX, encoding="utf-8")
        executable.chmod(0o700)
        starts_file = root / "starts.txt"
        calls_file = root / "calls.txt"
        env = {
            "HOME": str(home_dir),
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_CODEX_STARTS": str(starts_file),
            "FAKE_CODEX_CALLS": str(calls_file),
            **extra_env,
        }
        with patch.dict(os.environ, env):
            adapter = CodexAdapter(root / "workspace", root / "thread_id.txt")
            try:
                with self.assertRaisesRegex(RuntimeError, expected_message):
                    adapter.send_message("não deve iniciar")
            finally:
                adapter.close()
        calls = calls_file.read_text(encoding="utf-8").splitlines()
        self.assertNotIn("thread/start", calls)
        self.assertNotIn("turn/start", calls)
        return calls, root

    def test_named_permission_profile_is_selected_and_verified_before_turn(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            trace_file = root / "trace.jsonl"
            home_dir = root / "home"
            home_dir.mkdir()
            codex_home = home_dir / ".codex"
            arg0_root = codex_home / "temp" / "arg0-linux"
            helper_dir = arg0_root / "codex-arg0-phonecode-test"
            helper_dir.mkdir(parents=True)
            runtime_executable = Path(sys.executable).resolve()
            (helper_dir / "codex-linux-sandbox").symlink_to(runtime_executable)
            env = {
                "HOME": str(home_dir),
                "CODEX_HOME": str(codex_home),
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(root / "starts.txt"),
                "FAKE_CODEX_CALLS": str(root / "calls.txt"),
                "FAKE_CODEX_TRACE": str(trace_file),
                "FAKE_CODEX_RUNTIME_ALIAS": str(helper_dir / "codex-linux-sandbox"),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(root / "workspace", root / "thread_id.txt")
                self.assertEqual(adapter.send_message("validar perfil"), "resposta:validar perfil")
                adapter.close()

            runtime_executable = (helper_dir / "codex-linux-sandbox").resolve(strict=True)
            requests = [json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines()]
            initialize = next(item for item in requests if item.get("method") == "initialize")
            self.assertTrue(initialize["params"]["capabilities"]["experimentalApi"])
            batch = next(item for item in requests if item.get("method") == "config/batchWrite")
            profile = batch["params"]["edits"][0]["value"]
            self.assertEqual(profile["extends"], ":workspace")
            self.assertEqual(profile["filesystem"][":root"], "deny")
            self.assertEqual(profile["filesystem"][":minimal"], "read")
            # Bubblewrap needs the verified live arg0 directory chain as well
            # as the symlink file. Only this process-lifetime branch is reopened
            # within the denied CODEX_HOME tree.
            live_alias = helper_dir / "codex-linux-sandbox"
            self.assertEqual(profile["filesystem"][str(runtime_executable)], "read")
            self.assertEqual(profile["filesystem"][str(codex_home / "temp")], "read")
            self.assertEqual(profile["filesystem"][str(arg0_root)], "read")
            self.assertEqual(profile["filesystem"][str(helper_dir)], "read")
            self.assertEqual(profile["filesystem"][str(live_alias)], "read")
            self.assertNotIn(str(codex_home), {key for key, value in profile["filesystem"].items() if value == "read"})
            self.assertEqual(profile["filesystem"][str(codex_home)], "deny")
            self.assertEqual(profile["filesystem"][":tmpdir"], "write")
            self.assertEqual(profile["filesystem"][":slash_tmp"], "deny")
            self.assertEqual(profile["filesystem"]["glob_scan_max_depth"], 5)
            self.assertEqual(profile["filesystem"][":workspace_roots"]["."], "write")
            self.assertEqual(profile["filesystem"][":workspace_roots"][".git"], "read")
            self.assertEqual(profile["filesystem"][":workspace_roots"][".codex"], "read")
            self.assertEqual(profile["filesystem"][":workspace_roots"][".agents"], "read")
            workspace_rules = profile["filesystem"][":workspace_roots"]
            self.assertNotIn(".aws", workspace_rules)
            self.assertFalse((root / "workspace" / ".aws").exists())
            self.assertEqual(workspace_rules[".env"], "deny")
            self.assertEqual(workspace_rules[".envrc"], "deny")
            self.assertEqual(workspace_rules[".env.*"], "deny")
            self.assertEqual(workspace_rules["**/.env"], "deny")
            self.assertEqual(workspace_rules["**/.envrc"], "deny")
            self.assertEqual(workspace_rules["**/.env.*"], "deny")
            self.assertEqual(profile["filesystem"]["glob_scan_max_depth"], 5)
            self.assertEqual(profile["filesystem"][":workspace_roots"][".ssh"], "deny")
            self.assertEqual(profile["filesystem"][":workspace_roots"][".gnupg"], "deny")
            self.assertFalse(profile["network"]["enabled"])
            probes = [item for item in requests if item.get("method") == "command/exec"]
            self.assertEqual(len(probes), 17 if any((home_dir / name).is_dir() for name in (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".codex")) or (home_dir / ".config" / "gcloud").is_dir() or (home_dir / ".config" / "gh").is_dir() else 16)
            selected_profile_ids = {item["params"]["permissionProfile"] for item in probes}
            self.assertEqual(len(selected_profile_ids), 1)
            selected_profile_id = selected_profile_ids.pop()
            self.assertTrue(selected_profile_id.startswith(PHONECODE_PERMISSION_PROFILE_PREFIX + "-"))
            env_probe = next(
                item for item in probes
                if len(item["params"]["command"]) >= 4
                and "PHONECODE_ENV_READ_BLOCKED" in item["params"]["command"][2]
            )
            env_paths = env_probe["params"]["command"][3:]
            self.assertTrue(any("level-4/.env" in path.replace("\\", "/") for path in env_paths))
            thread_start = next(item for item in requests if item.get("method") == "thread/start")
            turn_start = next(item for item in requests if item.get("method") == "turn/start")
            self.assertEqual(thread_start["params"]["permissions"], selected_profile_id)
            self.assertEqual(turn_start["params"]["permissions"], selected_profile_id)
            self.assertNotIn("sandbox", thread_start["params"])
            self.assertNotIn("sandboxPolicy", turn_start["params"])

    def test_empty_legacy_workspace_aws_directory_is_removed_and_start_continues(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home_dir = root / "home"
            home_dir.mkdir()
            workspace = root / "workspace"
            legacy_aws_dir = workspace / ".aws"
            legacy_aws_dir.mkdir(parents=True)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            env = {
                "HOME": str(home_dir),
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(root / "starts.txt"),
                "FAKE_CODEX_CALLS": str(root / "calls.txt"),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(workspace, root / "thread_id.txt")
                try:
                    self.assertEqual(adapter.send_message("validar migração 0.9.9"), "resposta:validar migração 0.9.9")
                finally:
                    adapter.close()
            self.assertFalse(legacy_aws_dir.exists())
            self.assertIn("thread/start", (root / "calls.txt").read_text(encoding="utf-8").splitlines())

    def test_workspace_aws_symlink_fails_closed_without_touching_target(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home_dir = root / "home"
            home_dir.mkdir()
            workspace = root / "workspace"
            workspace.mkdir()
            secret_dir = root / "outside-aws"
            secret_dir.mkdir()
            secret = secret_dir / "credentials"
            secret.write_text("keep-this-secret", encoding="utf-8")
            aws_link = workspace / ".aws"
            aws_link.symlink_to(secret_dir, target_is_directory=True)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            env = {
                "HOME": str(home_dir),
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(workspace, root / "thread_id.txt")
                try:
                    with self.assertRaisesRegex(RuntimeError, "precisa estar ausente"):
                        adapter.send_message("não deve iniciar")
                finally:
                    adapter.close()
            self.assertTrue(aws_link.is_symlink())
            self.assertEqual(secret.read_text(encoding="utf-8"), "keep-this-secret")
            self.assertFalse(starts_file.exists())
            self.assertFalse(calls_file.exists())

    def test_nonempty_workspace_aws_directory_fails_closed_without_deleting_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home_dir = root / "home"
            home_dir.mkdir()
            workspace = root / "workspace"
            aws_dir = workspace / ".aws"
            aws_dir.mkdir(parents=True)
            secret = aws_dir / "credentials"
            secret.write_text("keep-this-file", encoding="utf-8")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            calls_file = root / "calls.txt"
            env = {
                "HOME": str(home_dir),
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(root / "starts.txt"),
                "FAKE_CODEX_CALLS": str(calls_file),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(workspace, root / "thread_id.txt")
                try:
                    with self.assertRaisesRegex(RuntimeError, "mova essa pasta para fora do workspace"):
                        adapter.send_message("não deve iniciar")
                finally:
                    adapter.close()
            self.assertEqual(secret.read_text(encoding="utf-8"), "keep-this-file")
            self.assertFalse((root / "starts.txt").exists())
            self.assertFalse(calls_file.exists())

    def test_codex_runtime_paths_require_live_matching_arg0_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home_dir = root / "home"
            home_dir.mkdir()
            codex_home = home_dir / ".codex"
            runtime_executable = Path(sys.executable).resolve()
            helper_dirs = [
                codex_home / "tmp" / "arg0-linux" / "codex-arg0-tmp-linux",
                codex_home / "tmp" / "arg0" / "codex-arg0-tmp-legacy",
                codex_home / "temp" / "arg0-linux" / "codex-arg0-temp-linux",
                codex_home / "temp" / "arg0" / "codex-arg0-temp-legacy",
            ]
            for helper_dir in helper_dirs:
                helper_dir.mkdir(parents=True)
                (helper_dir / "codex-linux-sandbox").symlink_to(runtime_executable)
            decoy_helper_dir = codex_home / "temp" / "arg0-linux" / "codex-arg0-decoy"
            decoy_helper_dir.mkdir(parents=True)
            decoy_target = root / "not-the-codex-runtime"
            decoy_target.write_text("not executable runtime", encoding="utf-8")
            (decoy_helper_dir / "codex-linux-sandbox").symlink_to(decoy_target)

            env = {"HOME": str(home_dir), "CODEX_HOME": str(codex_home)}
            with patch.dict(os.environ, env):
                proc = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(10)"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                try:
                    runtime_paths = CodexAdapter._codex_runtime_read_paths(proc)
                finally:
                    proc.terminate()
                    proc.wait(timeout=3)

            self.assertIn(runtime_executable, runtime_paths)
            for helper_dir in helper_dirs:
                self.assertIn(helper_dir / "codex-linux-sandbox", runtime_paths)
                self.assertIn(helper_dir, runtime_paths)
                self.assertIn(helper_dir.parent, runtime_paths)
                self.assertIn(helper_dir.parent.parent, runtime_paths)
            self.assertNotIn(decoy_helper_dir / "codex-linux-sandbox", runtime_paths)
            self.assertNotIn(codex_home, runtime_paths)
            self.assertNotIn(runtime_executable.parent, runtime_paths)

    def test_profile_probe_detail_exposes_bounded_sandbox_diagnostic(self):
        detail = CodexAdapter._profile_probe_detail({
            "exitCode": 1,
            "stderr": "bwrap: execvp /home/user/.codex/bin/codex: No such file or directory\n",
            "stdout": "",
        })
        self.assertIn("código de saída 1", detail)
        self.assertIn("bwrap: execvp", detail)
        self.assertLessEqual(len(detail), 700)

    def test_profile_blocked_by_managed_policy_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_PROFILE_BLOCKED": "1"},
            "bloqueado por uma política administrativa",
        )
        self.assertIn("permissionProfile/list", calls)
        self.assertNotIn("command/exec", calls)

    def test_home_credential_directories_fail_closed_when_readable(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_HOME_SECRET_READ": "1"},
            "conseguiu listar uma pasta de credenciais",
        )
        self.assertIn("command/exec", calls)
        self.assertNotIn("thread/start", calls)

    def test_legacy_phonecode_profile_collision_is_preserved_and_new_profile_is_used(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home_dir = root / "home"
            home_dir.mkdir()
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            trace_file = root / "trace.jsonl"
            env = {
                "HOME": str(home_dir),
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(root / "starts.txt"),
                "FAKE_CODEX_CALLS": str(root / "calls.txt"),
                "FAKE_CODEX_TRACE": str(trace_file),
                "FAKE_CODEX_PROFILE_CONFLICT": "1",
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(root / "workspace", root / "thread_id.txt")
                try:
                    self.assertEqual(adapter.send_message("validar colisão de perfil"), "resposta:validar colisão de perfil")
                finally:
                    adapter.close()

            requests = [json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines()]
            # FAKE_CODEX returns an existing, mismatched v2 profile for this
            # config/read fixture. The trace contains requests only, so verify
            # the app writes a separate profile and never addresses that key.
            self.assertTrue(any(item.get("method") == "config/read" for item in requests))
            write = next(item for item in requests if item.get("method") == "config/batchWrite")
            new_key = write["params"]["edits"][0]["keyPath"]
            self.assertTrue(new_key.startswith("permissions." + PHONECODE_PERMISSION_PROFILE_PREFIX + "-"))
            self.assertNotEqual(new_key, "permissions.phonecode-workspace-v2")
            chosen_id = new_key.removeprefix("permissions.")
            for request in requests:
                if request.get("method") == "command/exec":
                    self.assertEqual(request["params"]["permissionProfile"], chosen_id)
                if request.get("method") in {"thread/start", "turn/start"}:
                    self.assertEqual(request["params"]["permissions"], chosen_id)

    def test_profile_that_allows_symlink_read_outside_workspace_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_SYMLINK_READ": "1"},
            "conseguiu ler fora do workspace por meio de um link simbólico",
        )
        self.assertEqual(calls.count("command/exec"), 6)

    def test_profile_that_allows_symlink_write_outside_workspace_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_SYMLINK_WRITE": "1"},
            "conseguiu escrever fora do workspace por meio de um link simbólico",
        )
        self.assertEqual(calls.count("command/exec"), 8)

    def test_profile_that_allows_local_network_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_NETWORK": "1"},
            "conseguiu acessar um serviço de rede local apesar da política restrita",
        )
        self.assertEqual(calls.count("command/exec"), 17)

    def test_profile_that_allows_git_metadata_write_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_GIT_WRITE": "1"},
            r"conseguiu escrever em metadados/configuração protegida \(\.git\)",
        )
        self.assertEqual(calls.count("command/exec"), 10)

    def test_git_pointer_file_is_probed_without_modifying_it(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            workspace = root / "workspace"
            workspace.mkdir()
            git_pointer = workspace / ".git"
            pointer_content = "gitdir: /home/test/project/.git/worktrees/project\n"
            git_pointer.write_text(pointer_content, encoding="utf-8")
            before_mtime = git_pointer.stat().st_mtime_ns
            env = {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(root / "starts.txt"),
                "FAKE_CODEX_CALLS": str(root / "calls.txt"),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(workspace, root / "thread_id.txt")
                try:
                    self.assertEqual(adapter.send_message("validar worktree"), "resposta:validar worktree")
                finally:
                    adapter.close()
            self.assertEqual(git_pointer.read_text(encoding="utf-8"), pointer_content)
            self.assertEqual(git_pointer.stat().st_mtime_ns, before_mtime)

    def test_profile_that_allows_codex_config_write_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_CODEX_WRITE": "1"},
            r"conseguiu escrever em metadados/configuração protegida \(\.codex\)",
        )
        self.assertEqual(calls.count("command/exec"), 11)

    def test_profile_that_allows_agents_config_write_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_AGENTS_WRITE": "1"},
            r"conseguiu escrever em metadados/configuração protegida \(\.agents\)",
        )
        self.assertEqual(calls.count("command/exec"), 12)

    def test_profile_that_allows_workspace_aws_creation_fails_closed(self):
        calls, root = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_AWS_WRITE": "1"},
            r"conseguiu criar conteúdo no caminho reservado \.aws",
        )
        self.assertEqual(calls.count("command/exec"), 4)
        self.assertFalse((root / "workspace" / ".aws").exists())

    def test_profile_that_allows_ssh_secret_read_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_SSH_READ": "1"},
            r"conseguiu ler credenciais na área protegida \(\.ssh\)",
        )
        self.assertEqual(calls.count("command/exec"), 13)

    def test_profile_that_allows_gnupg_secret_read_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_GNUPG_READ": "1"},
            r"conseguiu ler credenciais na área protegida \(\.gnupg\)",
        )
        self.assertEqual(calls.count("command/exec"), 14)

    def test_profile_that_allows_env_secret_read_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_ENV_READ": "1"},
            "conseguiu acessar um arquivo .env",
        )
        self.assertEqual(calls.count("command/exec"), 16)

    def test_profile_that_allows_read_outside_workspace_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_READ": "1"},
            "conseguiu ler um arquivo fora do workspace",
        )
        self.assertEqual(calls.count("command/exec"), 5)

    def test_profile_that_allows_write_outside_workspace_fails_closed(self):
        calls, _ = self._run_profile_failure(
            {"FAKE_CODEX_UNSAFE_WRITE": "1"},
            "conseguiu escrever fora do workspace",
        )
        self.assertEqual(calls.count("command/exec"), 7)

    def test_workspace_symlink_is_rejected_before_starting_codex(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            target = root / "outside-workspace"
            target.mkdir()
            workspace_link = root / "workspace-link"
            workspace_link.symlink_to(target, target_is_directory=True)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            with patch.dict(os.environ, {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
            }):
                adapter = CodexAdapter(workspace_link, root / "thread_id.txt")
                try:
                    with self.assertRaisesRegex(RuntimeError, "não pode ser um link simbólico"):
                        adapter.send_message("não deve iniciar")
                finally:
                    adapter.close()
            self.assertFalse(starts_file.exists())
            self.assertFalse((target / ".phonecode-tmp").exists())

    def test_reuses_one_app_server_and_streams_deltas(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            metrics_file = root / "performance.jsonl"
            workspace = root / "workspace"
            thread_file = root / "thread_id.txt"

            with patch.dict(os.environ, {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
            }):
                adapter = CodexAdapter(workspace, thread_file, metrics_file=metrics_file)
                first_events = []
                first = adapter.stream_message("olá", first_events.append)
                second_events = []
                second = adapter.stream_message("de novo", second_events.append)
                adapter.close()

            self.assertEqual(first, "resposta:olá")
            self.assertEqual(second, "resposta:de novo")
            self.assertEqual(sum(1 for line in starts_file.read_text().splitlines() if line == "start"), 1)
            self.assertEqual(thread_file.read_text().strip(), "fake-thread")
            first_metrics = next(event["metrics"] for event in first_events if event["type"] == "metrics")
            second_metrics = next(event["metrics"] for event in second_events if event["type"] == "metrics")
            self.assertFalse(first_metrics["processReused"])
            self.assertTrue(second_metrics["processReused"])
            self.assertTrue(any(event.get("type") == "delta" and event.get("text") == "resposta:olá" for event in first_events))
            saved_metrics = [json.loads(line) for line in metrics_file.read_text().splitlines()]
            self.assertEqual(len(saved_metrics), 2)
            self.assertNotIn("message", saved_metrics[0])
            self.assertEqual(metrics_file.stat().st_mode & 0o777, 0o600)


    def test_reads_saved_thread_history_without_starting_another_turn(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            thread_file = root / "thread_id.txt"
            thread_file.write_text("fake-thread\n", encoding="utf-8")
            with patch.dict(os.environ, {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
            }):
                adapter = CodexAdapter(root / "workspace", thread_file)
                history = adapter.get_conversation_history()
                adapter.close()
            self.assertEqual(history, [
                {"role": "user", "text": "mensagem antiga", "status": "completed"},
                {"role": "assistant", "text": "resposta antiga", "status": "completed"},
                {"role": "user", "text": "segunda mensagem", "status": "completed"},
                {"role": "assistant", "text": "segunda resposta", "status": "completed"},
            ])
            calls = calls_file.read_text(encoding="utf-8").splitlines()
            self.assertIn("thread/resume", calls)
            self.assertIn("thread/turns/list", calls)
            self.assertNotIn("turn/start", calls)

    def test_deletes_saved_thread_only_after_app_server_confirms(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            thread_file = root / "thread_id.txt"
            thread_file.write_text("fake-thread\n", encoding="utf-8")
            with patch.dict(os.environ, {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
            }):
                adapter = CodexAdapter(root / "workspace", thread_file)
                self.assertTrue(adapter.delete_conversation())
                adapter.close()
            self.assertFalse(thread_file.exists())
            calls = calls_file.read_text(encoding="utf-8").splitlines()
            self.assertIn("thread/delete", calls)

    def test_new_process_resumes_saved_thread_after_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            env = {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
            }
            with patch.dict(os.environ, env):
                first = CodexAdapter(root / "workspace", root / "thread_id.txt")
                self.assertEqual(first.send_message("primeiro"), "resposta:primeiro")
                first.close()
                second = CodexAdapter(root / "workspace", root / "thread_id.txt")
                self.assertEqual(second.send_message("segundo"), "resposta:segundo")
                second.close()
            calls = calls_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(calls.count("thread/start"), 1)
            self.assertEqual(calls.count("thread/resume"), 1)
            self.assertEqual(len(starts_file.read_text(encoding="utf-8").splitlines()), 2)

    def test_queued_request_reports_that_codex_is_busy(self):
        import threading
        import time

        adapter = CodexAdapter(Path("/tmp/work"), Path("/tmp/thread"))
        entered = threading.Event()
        adapter._stream_message_locked = lambda message, emit: (entered.set() or "ok")
        events = []
        result = []
        adapter._lock.acquire()
        worker = threading.Thread(target=lambda: result.append(adapter.stream_message("queued", events.append)))
        worker.start()
        deadline = time.monotonic() + 1
        while not events and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(events)
        self.assertIn("aguardando", events[0]["message"])
        adapter._lock.release()
        worker.join(timeout=1)
        self.assertEqual(result, ["ok"])
        self.assertTrue(entered.is_set())
        adapter.close()


    def test_recovers_after_app_server_crashes_without_replaying_failed_turn(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            env = {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(root / "workspace", root / "thread_id.txt")
                self.assertEqual(adapter.send_message("primeiro"), "resposta:primeiro")
                with self.assertRaises(RuntimeError):
                    adapter.send_message("crash")
                self.assertEqual(adapter.send_message("recuperado"), "resposta:recuperado")
                adapter.close()
            calls = calls_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(calls.count("thread/start"), 1)
            self.assertEqual(calls.count("thread/resume"), 1)
            self.assertEqual(calls.count("turn/start"), 3)
            self.assertEqual(len(starts_file.read_text(encoding="utf-8").splitlines()), 2)


    def test_missing_saved_thread_starts_a_new_conversation_explicitly(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            missing_marker = root / "resume-missing-once.txt"
            env = {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
                "FAKE_CODEX_RESUME_MISSING_ONCE": str(missing_marker),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(root / "workspace", root / "thread_id.txt")
                self.assertEqual(adapter.send_message("primeiro"), "resposta:primeiro")
                adapter._stop_process()
                self.assertEqual(adapter.send_message("nova conversa"), "resposta:nova conversa")
                adapter.close()
            calls = calls_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(calls.count("thread/start"), 2)
            self.assertEqual(calls.count("thread/resume"), 1)
            self.assertEqual(calls.count("turn/start"), 2)

    def test_transient_resume_error_preserves_saved_thread_for_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            executable = bin_dir / "codex"
            executable.write_text(FAKE_CODEX, encoding="utf-8")
            executable.chmod(0o700)
            starts_file = root / "starts.txt"
            calls_file = root / "calls.txt"
            fail_marker = root / "resume-failed-once.txt"
            env = {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "FAKE_CODEX_STARTS": str(starts_file),
                "FAKE_CODEX_CALLS": str(calls_file),
                "FAKE_CODEX_RESUME_FAIL_ONCE": str(fail_marker),
            }
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(root / "workspace", root / "thread_id.txt")
                self.assertEqual(adapter.send_message("primeiro"), "resposta:primeiro")
                # Simulate the host process disappearing while retaining the saved thread id.
                adapter._stop_process()
                with self.assertRaisesRegex(RuntimeError, "temporary connection error"):
                    adapter.send_message("tentativa com erro transitório")
                self.assertEqual(root.joinpath("thread_id.txt").read_text().strip(), "fake-thread")
                self.assertEqual(adapter.send_message("nova tentativa"), "resposta:nova tentativa")
                adapter.close()
            calls = calls_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(calls.count("thread/start"), 1)
            self.assertEqual(calls.count("thread/resume"), 2)
            self.assertEqual(calls.count("turn/start"), 2)

    def test_terminate_process_tree_includes_child_that_ignores_sigterm(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            child_pid_file = root / "child.pid"
            child_code = (
                "import os,signal,time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                f"open({str(child_pid_file)!r}, 'w').write(str(os.getpid())); "
                "time.sleep(60)"
            )
            parent_code = (
                "import signal,subprocess,sys,time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
                "time.sleep(60)"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", parent_code],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 8
                while not child_pid_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(child_pid_file.exists(), "child process did not start")
                child_pid = int(child_pid_file.read_text())

                CodexAdapter._terminate_process_tree(proc, grace_seconds=0.15)
                self.assertIsNotNone(proc.poll(), "Codex process leader was not terminated")

                # A killed orphan may briefly remain as a zombie until init reaps it.
                deadline = time.monotonic() + 2
                child_state = "running"
                while time.monotonic() < deadline:
                    stat_path = Path(f"/proc/{child_pid}/stat")
                    if not stat_path.exists():
                        child_state = "gone"
                        break
                    stat = stat_path.read_text(encoding="utf-8")
                    child_state = stat[stat.rfind(")") + 2:].split()[0]
                    if child_state == "Z":
                        break
                    time.sleep(0.02)
                self.assertIn(child_state, {"gone", "Z"}, "Codex child process remained active")
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1)

    def test_queue_rejects_requests_when_capacity_is_zero(self):
        import threading
        adapter = CodexAdapter(Path("/tmp/work"), Path("/tmp/thread"), max_queued_tasks=0)
        locked = threading.Event()
        release = threading.Event()

        def hold_lock():
            with adapter._lock:
                locked.set()
                release.wait(timeout=2)

        holder = threading.Thread(target=hold_lock)
        holder.start()
        self.assertTrue(locked.wait(timeout=1))
        try:
            with self.assertRaisesRegex(RuntimeError, "fila do Codex está cheia"):
                adapter.stream_message("não enfileirar", lambda _event: None)
        finally:
            release.set()
            holder.join(timeout=1)
            adapter.close()

    def test_queue_wait_has_a_timeout(self):
        import threading
        adapter = CodexAdapter(Path("/tmp/work"), Path("/tmp/thread"), queue_timeout=0.05)
        adapter._lock.acquire()
        outcome = {}
        def run_queued():
            try:
                adapter.stream_message("queued", lambda _event: None)
            except Exception as exc:
                outcome["error"] = exc
        worker = threading.Thread(target=run_queued)
        worker.start()
        worker.join(timeout=1)
        adapter._lock.release()
        adapter.close()
        self.assertIsInstance(outcome.get("error"), TimeoutError)

    def test_close_wakes_requests_waiting_in_queue(self):
        import threading
        import time

        adapter = CodexAdapter(Path("/tmp/work"), Path("/tmp/thread"))
        adapter._lock.acquire()
        outcome = {}
        events = []

        def send_queued():
            try:
                adapter.stream_message("aguardando", events.append)
            except Exception as exc:
                outcome["error"] = exc

        worker = threading.Thread(target=send_queued)
        worker.start()
        deadline = time.monotonic() + 1
        while not events and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(events)

        closer = threading.Thread(target=adapter.close)
        closer.start()
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive(), "queued request did not wake during shutdown")
        self.assertIsInstance(outcome.get("error"), RuntimeError)
        adapter._lock.release()
        closer.join(timeout=2)
        self.assertFalse(closer.is_alive(), "adapter close did not finish")

    def test_closed_adapter_rejects_new_messages(self):
        adapter = CodexAdapter(Path("/tmp/work"), Path("/tmp/thread"))
        adapter.close()
        with self.assertRaisesRegex(RuntimeError, "encerrado"):
            adapter.stream_message("depois do encerramento", lambda _event: None)

    def test_legacy_send_message_collects_streamed_text(self):
        class FakeAdapter(CodexAdapter):
            def stream_message(self, message, emit):
                emit({"type": "delta", "text": "parte 1"})
                emit({"type": "delta", "text": "parte 2"})
                return "parte 1parte 2"

        adapter = FakeAdapter(Path("/tmp/work"), Path("/tmp/thread"))
        self.assertEqual(adapter.send_message("teste"), "parte 1parte 2")


class CodexCompatModeTests(unittest.TestCase):
    """0.9.17: default mode uses the standard workspace-write sandbox."""

    def _fake_codex(self, root: Path) -> tuple[Path, dict[str, str]]:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        executable = bin_dir / "codex"
        executable.write_text(FAKE_CODEX, encoding="utf-8")
        executable.chmod(0o700)
        env = {
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_CODEX_STARTS": str(root / "starts.txt"),
            "FAKE_CODEX_CALLS": str(root / "calls.txt"),
            "FAKE_CODEX_TRACE": str(root / "trace.jsonl"),
        }
        return root / "trace.jsonl", env

    def test_mode_resolution_defaults_to_compat_and_accepts_strict(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PHONECODE_SANDBOX_MODE", None)
            self.assertEqual(resolve_sandbox_mode(), "compat")
        self.assertEqual(resolve_sandbox_mode("strict"), "strict")
        self.assertEqual(resolve_sandbox_mode(" STRICT "), "strict")
        self.assertEqual(resolve_sandbox_mode("qualquer-coisa"), "compat")
        with patch.dict(os.environ, {"PHONECODE_SANDBOX_MODE": "strict"}):
            self.assertEqual(resolve_sandbox_mode(), "strict")

    def test_compat_mode_skips_profile_and_canaries_and_uses_workspace_write(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trace, env = self._fake_codex(root)
            workspace = root / "workspace"
            thread_file = root / "thread_id.txt"
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(workspace, thread_file, sandbox_mode="compat")
                reply = adapter.stream_message("olá", lambda _event: None)
                adapter.close()
            self.assertEqual(reply, "resposta:olá")
            requests = [json.loads(line) for line in trace.read_text().splitlines()]
            methods = [item.get("method") for item in requests]
            for forbidden in ("config/batchWrite", "permissionProfile/list", "command/exec"):
                self.assertNotIn(forbidden, methods)
            thread_start = next(item for item in requests if item.get("method") == "thread/start")
            turn_start = next(item for item in requests if item.get("method") == "turn/start")
            self.assertEqual(thread_start["params"]["sandbox"], "workspace-write")
            self.assertEqual(thread_start["params"]["approvalPolicy"], "on-request")
            self.assertNotIn("permissions", thread_start["params"])
            self.assertEqual(turn_start["params"]["approvalPolicy"], "on-request")
            self.assertNotIn("permissions", turn_start["params"])
            # No canary or temp directories are left in the workspace.
            self.assertEqual(list(workspace.iterdir()), [])

    def test_compat_mode_does_not_touch_workspace_aws_or_tmpdir(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trace, env = self._fake_codex(root)
            workspace = root / "workspace"
            (workspace / ".aws").mkdir(parents=True)
            (workspace / ".aws" / "credentials").write_text("segredo", encoding="utf-8")
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(workspace, root / "thread_id.txt", sandbox_mode="compat")
                reply = adapter.stream_message("oi", lambda _event: None)
                adapter.close()
            self.assertEqual(reply, "resposta:oi")
            self.assertEqual((workspace / ".aws" / "credentials").read_text(), "segredo")
            self.assertFalse((workspace / ".phonecode-tmp").exists())

    def test_compat_resume_keeps_workspace_write_and_on_request(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trace, env = self._fake_codex(root)
            workspace = root / "workspace"
            thread_file = root / "thread_id.txt"
            thread_file.write_text("fake-thread", encoding="utf-8")
            with patch.dict(os.environ, env):
                adapter = CodexAdapter(workspace, thread_file, sandbox_mode="compat")
                adapter.stream_message("retomar", lambda _event: None)
                adapter.close()
            requests = [json.loads(line) for line in trace.read_text().splitlines()]
            resume = next(item for item in requests if item.get("method") == "thread/resume")
            self.assertEqual(resume["params"]["sandbox"], "workspace-write")
            self.assertEqual(resume["params"]["approvalPolicy"], "on-request")
            self.assertNotIn("permissions", resume["params"])


if __name__ == "__main__":
    unittest.main()
