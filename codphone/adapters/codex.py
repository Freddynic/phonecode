"""Persistent Codex App Server connector with bounded streaming and recovery."""
from __future__ import annotations

import hashlib
import json
import os
import select
import shlex
import socket
import shutil
import signal
import subprocess
import sys
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .. import __version__
from ..approvals import ApprovalManager

Emit = Callable[[dict[str, Any]], None]
MAX_PROTOCOL_LINE = 8 * 1024 * 1024
MAX_TERMINAL_OUTPUT_CHARS = 64 * 1024
PHONECODE_PERMISSION_PROFILE_PREFIX = "phonecode-workspace-v5"
SANDBOX_MODE_ENV = "PHONECODE_SANDBOX_MODE"
SANDBOX_MODE_COMPAT = "compat"
SANDBOX_MODE_STRICT = "strict"


def resolve_sandbox_mode(value: str | None = None) -> str:
    """Return ``compat`` (default) or ``strict``.

    ``compat`` uses the standard Codex ``workspace-write`` sandbox with
    on-request approvals, the behavior that worked up to 0.9.6. ``strict``
    uses the experimental PhoneCóde permission profile (0.9.7-0.9.16) and its
    fail-closed startup canaries. Unknown values fall back to ``compat``.
    """
    raw = value if value is not None else os.environ.get(SANDBOX_MODE_ENV, "")
    return SANDBOX_MODE_STRICT if raw.strip().casefold() == SANDBOX_MODE_STRICT else SANDBOX_MODE_COMPAT


WEB_SEARCH_ENV = "PHONECODE_WEB_SEARCH"
WEB_SEARCH_MODES = ("live", "cached", "disabled")


def resolve_web_search_mode(value: str | None = None) -> str | None:
    """Web search mode passed to Codex, or ``None`` to keep the user's Codex config.

    Default ``live``: without it Codex only searches an offline index and cannot
    answer about the present (weather, news). ``codex`` means "do not override".
    Unknown values fall back to the default.
    """
    raw = (value if value is not None else os.environ.get(WEB_SEARCH_ENV, "")).strip().casefold()
    if raw == "codex":
        return None
    return raw if raw in WEB_SEARCH_MODES else "live"


PHONE_INSTRUCTIONS = (
    "O usuário controla você pelo celular, através do PhoneCóde, e pode não estar na frente do computador; "
    "pelo celular ele não consegue clicar em links nem ver a tela do PC. Quando ele pedir para abrir um site, "
    "vídeo, arquivo ou programa no computador, abra você mesmo (por exemplo com xdg-open), pedindo autorização "
    "se a sandbox bloquear, em vez de só mandar o link. Se não puder fazer algo, diga o motivo. "
    "Responda no idioma em que o usuário escrever (português do Brasil por padrão), de forma curta e simples."
)


def resolve_phone_instructions(value: str | None = None) -> str | None:
    """``PHONECODE_INSTRUCTIONS=off`` desliga as instruções extras do PhoneCóde."""
    raw = (os.environ.get("PHONECODE_INSTRUCTIONS", "") if value is None else value).strip().lower()
    return None if raw in {"off", "0", "false", "não", "nao"} else PHONE_INSTRUCTIONS


class CodexAdapter:
    agent_id = "codex"
    display_name = "OpenAI Codex"

    def __init__(
        self,
        workspace: Path,
        thread_file: Path,
        approvals: ApprovalManager | None = None,
        metrics_file: Path | None = None,
        *,
        request_timeout: float = 40.0,
        turn_timeout: float = 600.0,
        queue_timeout: float = 900.0,
        max_queued_tasks: int = 8,
        sandbox_mode: str | None = None,
        web_search: str | None = None,
    ) -> None:
        self.sandbox_mode = resolve_sandbox_mode(sandbox_mode)
        self._web_search_mode = resolve_web_search_mode(web_search)
        self._phone_instructions = resolve_phone_instructions()
        self.workspace = workspace
        self.thread_file = thread_file
        self.approvals = approvals
        self.metrics_file = metrics_file
        self.request_timeout = max(0.1, float(request_timeout))
        self.turn_timeout = max(0.1, float(turn_timeout))
        self.queue_timeout = max(0.1, float(queue_timeout))
        self.max_queued_tasks = max(0, int(max_queued_tasks))
        self._lock = threading.RLock()
        self._queue_lock = threading.Lock()
        self._queued_tasks = 0
        self._metrics_lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._secure_profile_ready = False
        self._permission_profile_id: str | None = None
        self._buffer = bytearray()
        self._request_id = 0
        self._thread_id = ""
        self._last_used = 0.0
        self._file_items: dict[str, dict[str, Any]] = {}
        self._closing = threading.Event()
        self._terminal_lock = threading.Lock()
        self._terminal_commands: dict[str, dict[str, Any]] = {}

    def status(self) -> dict[str, Any]:
        """Report CLI availability without claiming that authentication works."""
        executable = shutil.which("codex")
        proc = self._proc
        return {
            "available": executable is not None,
            "running": bool(proc is not None and proc.poll() is None),
            "message": (
                None if executable else
                "Codex CLI não encontrado. Instale e autentique o Codex neste computador."
            ),
        }

    def _next_request_id(self) -> int:
        self._request_id += 1
        return self._request_id

    @staticmethod
    def _read_json_line(
        proc: subprocess.Popen[bytes], buffer: bytearray, timeout: float
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        if proc.stdout is None:
            raise RuntimeError("O canal de saída do Codex não foi iniciado.")
        fd = proc.stdout.fileno()
        while True:
            newline = buffer.find(b"\n")
            if newline >= 0:
                if newline > MAX_PROTOCOL_LINE:
                    raise RuntimeError("O Codex enviou uma mensagem maior que o limite interno de segurança.")
                raw = bytes(buffer[:newline]).strip()
                del buffer[:newline + 1]
                if not raw:
                    continue
                try:
                    obj = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise RuntimeError("O Codex enviou uma mensagem inválida pelo protocolo interno.") from exc
                if not isinstance(obj, dict):
                    raise RuntimeError("O Codex enviou uma mensagem incompatível pelo protocolo interno.")
                return obj

            if len(buffer) > MAX_PROTOCOL_LINE:
                raise RuntimeError("O Codex enviou uma mensagem maior que o limite interno de segurança.")

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("O Codex não respondeu dentro do tempo esperado.")
            try:
                ready, _, _ = select.select([fd], [], [], remaining)
            except InterruptedError:
                continue
            if not ready:
                raise TimeoutError("O Codex não respondeu dentro do tempo esperado.")
            chunk = os.read(fd, 8192)
            if not chunk:
                return_code = proc.poll()
                suffix = f" (código de saída {return_code})" if return_code is not None else ""
                raise RuntimeError("O processo do Codex encerrou a comunicação inesperadamente" + suffix + ".")
            buffer.extend(chunk)

    @staticmethod
    def _send_json(proc: subprocess.Popen[bytes], payload: dict[str, Any]) -> None:
        if proc.stdin is None:
            raise RuntimeError("O canal de entrada do Codex não foi iniciado.")
        try:
            proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            raise RuntimeError("A conexão interna com o processo do Codex foi encerrada.") from exc

    @classmethod
    def _rpc(
        cls,
        proc: subprocess.Popen[bytes],
        buffer: bytearray,
        request_id: int,
        method: str,
        params: dict[str, Any],
        timeout: float = 40.0,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cls._send_json(proc, {"method": method, "id": request_id, "params": params})
        other_messages: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"O Codex não respondeu ao método interno {method} dentro do prazo.")
            msg = cls._read_json_line(proc, buffer, remaining)
            if msg.get("id") == request_id:
                if "error" in msg:
                    error = msg["error"]
                    if isinstance(error, dict):
                        raise RuntimeError(str(error.get("message", error)))
                    raise RuntimeError(str(error))
                result = msg.get("result")
                if not isinstance(result, dict):
                    raise RuntimeError(f"Resposta inesperada ao método {method}.")
                return result, other_messages
            other_messages.append(msg)

    @staticmethod
    def _terminate_process_tree(proc: subprocess.Popen[bytes], grace_seconds: float = 3.0) -> None:
        """Stop the Codex process group, allowing every member a TERM grace period."""
        grace_seconds = max(0.0, float(grace_seconds))
        try:
            # Popen uses start_new_session=True, so its PID is also the process-group ID.
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except (AttributeError, PermissionError, OSError):
            # Conservative fallback for a platform without process-group support.
            try:
                if proc.poll() is None:
                    proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=grace_seconds)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=max(0.1, grace_seconds))
                except subprocess.TimeoutExpired:
                    pass
            return

        # Waiting only for the leader is insufficient: it may exit before a
        # child process. Keep checking the group for the full grace interval.
        deadline = time.monotonic() + grace_seconds
        group_exists = True
        while group_exists:
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                group_exists = False
                break
            except (AttributeError, PermissionError, OSError):
                # If group inspection is unavailable, fall back to the leader.
                group_exists = proc.poll() is None
                break

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                proc.wait(timeout=min(0.05, remaining))
            except subprocess.TimeoutExpired:
                pass
            # wait() returns immediately once the leader exits; retain a small
            # pause so a remaining child does not cause a busy loop.
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

        if group_exists:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, AttributeError, PermissionError, OSError):
                pass

        try:
            proc.wait(timeout=max(0.1, grace_seconds))
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=max(0.1, grace_seconds))
            except subprocess.TimeoutExpired:
                pass

    def _stop_process(self) -> None:
        proc, self._proc = self._proc, None
        self._buffer.clear()
        self._thread_id = ""
        self._secure_profile_ready = False
        self._file_items.clear()
        self._terminal_commands.clear()
        if proc is None:
            return
        self._terminate_process_tree(proc)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def switch_workspace(self, workspace: Path, thread_file: Path) -> None:
        """Move the agent to another folder without restarting PhoneCóde.

        Each folder keeps its own Codex conversation (``thread_file``). The App
        Server process is stopped and the next message starts it in the new
        folder, resuming that folder's saved conversation if there is one.
        Refuses while a task is running or queued: it never interrupts work.
        """
        if self._closing.is_set():
            raise RuntimeError("O PhoneCóde está sendo encerrado; tente novamente depois.")
        with self._queue_lock:
            if self._queued_tasks:
                raise RuntimeError("O Codex tem tarefas na fila. Espere terminarem para trocar de pasta.")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("O Codex está executando uma tarefa. Espere terminar para trocar de pasta.")
        try:
            self._stop_process()
            self.workspace = workspace
            self.thread_file = thread_file
            self._thread_id = ""
        finally:
            self._lock.release()

    def close(self) -> None:
        """Cancel pending approvals and promptly stop the Codex process tree."""
        if self._closing.is_set():
            return
        self._closing.set()
        if self.approvals is not None:
            self.approvals.cancel_all()

        # Do not wait for the turn lock before interrupting a hung App Server.
        # Terminating its pipe wakes the active reader; it then releases the lock.
        proc = self._proc
        if proc is not None:
            self._terminate_process_tree(proc)

        with self._lock:
            self._stop_process()

    @staticmethod
    def _history_item_text(item: dict[str, Any]) -> tuple[str, str] | None:
        item_type = item.get("type")
        if item_type == "userMessage":
            content = item.get("content", [])
            parts: list[str] = []
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, str):
                        parts.append(part)
                    elif isinstance(part, dict) and isinstance(part.get("text"), str):
                        parts.append(part["text"])
            text = "\n".join(part for part in parts if part).strip()
            return ("user", text) if text else None
        if item_type == "agentMessage":
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                return "assistant", text.strip()
        return None

    def get_conversation_history(self) -> list[dict[str, Any]]:
        """Read the active local Codex thread history without replaying a turn."""
        with self._lock:
            if self._closing.is_set():
                raise RuntimeError("O PhoneCóde está sendo encerrado; tente novamente depois.")
            saved_thread = self._thread_id or self._read_saved_thread_id()
            if not saved_thread:
                return []
            self._ensure_process()
            proc = self._proc
            thread_id = self._thread_id or saved_thread
            if proc is None:
                raise RuntimeError("Não foi possível conectar ao Codex para recuperar a conversa.")

            collected: list[dict[str, Any]] = []
            cursor: str | None = None
            for _page in range(8):
                params: dict[str, Any] = {
                    "threadId": thread_id, "limit": 100,
                    "sortDirection": "asc", "itemsView": "full",
                }
                if cursor:
                    params["cursor"] = cursor
                result, _ = self._rpc(
                    proc, self._buffer, self._next_request_id(),
                    "thread/turns/list", params, self.request_timeout,
                )
                turns = result.get("data", [])
                if not isinstance(turns, list):
                    raise RuntimeError("O Codex retornou um histórico em formato inesperado.")
                for row in turns:
                    if not isinstance(row, dict):
                        continue
                    turn = row.get("turn") if isinstance(row.get("turn"), dict) else row
                    items = turn.get("items", [])
                    if not isinstance(items, list):
                        continue
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        parsed = self._history_item_text(item)
                        if parsed is not None:
                            role, text = parsed
                            collected.append({"role": role, "text": text, "status": "completed"})
                            if len(collected) >= 400:
                                return collected
                next_cursor = result.get("nextCursor")
                cursor = next_cursor if isinstance(next_cursor, str) and next_cursor else None
                if cursor is None:
                    break
            return collected

    def delete_conversation(self) -> bool:
        """Delete the active persisted Codex thread and clear its local pointer.

        The thread file is retained if App Server does not confirm deletion, so
        the caller can report the failure without silently orphaning the thread.
        """
        with self._lock:
            if self._closing.is_set():
                raise RuntimeError("O PhoneCóde está sendo encerrado; tente novamente depois.")

            saved_thread = self._thread_id or self._read_saved_thread_id()
            if not saved_thread:
                self.thread_file.unlink(missing_ok=True)
                self._thread_id = ""
                return True

            # Reconnect to the saved thread if the long-lived App Server is not
            # running. _ensure_process resumes it and never replays a turn.
            if self._proc is None or self._proc.poll() is not None or not self._thread_id:
                self._ensure_process()

            proc = self._proc
            thread_id = self._thread_id or saved_thread
            if proc is None:
                raise RuntimeError("Não foi possível conectar ao Codex para excluir a conversa.")

            self._rpc(
                proc,
                self._buffer,
                self._next_request_id(),
                "thread/delete",
                {"threadId": thread_id},
                self.request_timeout,
            )

            # Remove the app's pointer only after the upstream delete succeeds.
            self.thread_file.unlink(missing_ok=True)
            self._thread_id = ""
            self._stop_process()
            return True

    def _persist_thread_id(self, thread_id: str) -> None:
        self.thread_file.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.thread_file.name}.",
            suffix=".tmp",
            dir=self.thread_file.parent,
        )
        temp_path = Path(temp_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(thread_id + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.thread_file)
            self.thread_file.chmod(0o600)
            # Persist the directory entry as well as the file contents.
            try:
                directory_fd = os.open(self.thread_file.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                # Some filesystems do not support directory fsync; atomic replace remains.
                pass
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            temp_path.unlink(missing_ok=True)
            raise

    def _read_saved_thread_id(self) -> str:
        try:
            value = self.thread_file.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        # A truncated or unexpectedly large state file must not block recovery.
        if not value or len(value) > 512 or any(char in value for char in "\r\n\x00"):
            return ""
        return value

    def _ensure_workspace_aws_absent(self) -> None:
        """Keep the workspace's reserved .aws metadata path genuinely absent.

        Codex 0.169.0 protects a missing workspace/.aws as a synthetic empty,
        read-only metadata directory. Adding a second explicit deny for that
        exact path makes its Linux bubblewrap backend emit conflicting masks.
        Empty legacy directories left by PhoneCóde 0.9.9 are safe to remove;
        non-empty paths and symlinks fail closed and are never modified.
        """
        if not self._strict:
            return
        aws_path = self.workspace / ".aws"
        try:
            metadata = aws_path.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise RuntimeError(
                "Não foi possível verificar o caminho reservado .aws do workspace. "
                "Por segurança, nenhuma tarefa foi iniciada."
            ) from exc

        if not stat.S_ISDIR(metadata.st_mode) or stat.S_ISLNK(metadata.st_mode):
            raise RuntimeError(
                "O caminho .aws dentro do workspace precisa estar ausente. "
                "Mova esse arquivo ou link para fora do workspace; o PhoneCóde não o alterou."
            )
        try:
            with os.scandir(aws_path) as entries:
                is_empty = next(entries, None) is None
        except OSError as exc:
            raise RuntimeError(
                "Não foi possível verificar o conteúdo do caminho .aws do workspace. "
                "Por segurança, nenhuma tarefa foi iniciada."
            ) from exc
        if not is_empty:
            raise RuntimeError(
                "Existe conteúdo em .aws dentro do workspace. Para impedir que o Codex o leia, "
                "mova essa pasta para fora do workspace. O PhoneCóde não apagou nem modificou seus arquivos."
            )
        try:
            aws_path.rmdir()
        except OSError as exc:
            raise RuntimeError(
                "Não foi possível remover a pasta .aws vazia deixada por uma versão anterior. "
                "Por segurança, nenhuma tarefa foi iniciada."
            ) from exc

    def _profile_rpc(
        self, proc: subprocess.Popen[bytes], method: str, params: dict[str, Any],
        *, timeout: float | None = None,
    ) -> dict[str, Any]:
        result, _ = self._rpc(
            proc, self._buffer, self._next_request_id(), method, params,
            self.request_timeout if timeout is None else max(0.1, float(timeout)),
        )
        return result

    @property
    def _strict(self) -> bool:
        return self.sandbox_mode == SANDBOX_MODE_STRICT

    def _permission_params(self, *, thread_level: bool) -> dict[str, Any]:
        """Permission fields for thread/start, thread/resume and turn/start.

        strict: select the named PhoneCóde profile everywhere.
        compat: the thread carries the standard ``workspace-write`` sandbox
        (network off by default); turns inherit it and send nothing extra.
        """
        if self._strict:
            return {"permissions": self._active_permission_profile()}
        return {"sandbox": "workspace-write"} if thread_level else {}

    def _active_permission_profile(self) -> str:
        profile_id = self._permission_profile_id
        if not profile_id:
            raise RuntimeError("O perfil restrito do PhoneCóde ainda não foi selecionado.")
        return profile_id

    @staticmethod
    def _codex_home_path() -> Path:
        """Return the lexical CODEX_HOME path used by the running process."""
        value = os.environ.get("CODEX_HOME")
        codex_home = Path(value).expanduser() if value else Path.home() / ".codex"
        if not codex_home.is_absolute():
            codex_home = Path.cwd() / codex_home
        return Path(os.path.abspath(codex_home))

    @staticmethod
    def _codex_runtime_read_paths(proc: subprocess.Popen[bytes]) -> list[Path]:
        """Return the minimal read-only paths needed by Codex Linux re-exec.

        Bubblewrap needs the live ``codex-linux-sandbox`` alias *and* its
        directory chain to exist inside the sandbox. A file-only exception is
        insufficient: bwrap cannot create the alias mount point when its
        parent directories remain hidden by the CODEX_HOME deny rule.

        Re-open only the verified process-lifetime arg0 branch below CODEX_HOME
        (tmp/temp -> arg0-linux/arg0 -> one codex-arg0* directory -> alias).
        The rest of CODEX_HOME remains denied. The alias is accepted only when
        it resolves to the exact executable of this App Server process.
        """
        runtime_executable: Path | None = None
        if sys.platform.startswith("linux"):
            try:
                runtime_executable = Path(os.readlink(f"/proc/{proc.pid}/exe")).resolve(strict=True)
            except (OSError, RuntimeError):
                runtime_executable = None

        if runtime_executable is None:
            executable = shutil.which("codex")
            if executable:
                try:
                    runtime_executable = Path(executable).resolve(strict=True)
                except (OSError, RuntimeError):
                    runtime_executable = None

        runtime_paths: set[Path] = set()
        if runtime_executable is not None and runtime_executable.is_file():
            runtime_paths.add(runtime_executable)

        if sys.platform.startswith("linux") and runtime_executable is not None:
            codex_home = CodexAdapter._codex_home_path()
            # Do not follow symlinked scratch roots: the exception is intended
            # for Codex's own temporary arg0 directory, not an arbitrary path.
            if codex_home.is_dir() and not codex_home.is_symlink():
                for temp_component in ("tmp", "temp"):
                    temp_root = codex_home / temp_component
                    if temp_root.is_symlink() or not temp_root.is_dir():
                        continue
                    for dirname in ("arg0-linux", "arg0"):
                        arg0_root = temp_root / dirname
                        if arg0_root.is_symlink() or not arg0_root.is_dir():
                            continue
                        try:
                            helper_dirs = sorted(arg0_root.glob("codex-arg0*"), key=lambda item: str(item))
                        except OSError:
                            continue
                        for helper_dir in helper_dirs:
                            if helper_dir.is_symlink() or not helper_dir.is_dir():
                                continue
                            helper = helper_dir / "codex-linux-sandbox"
                            try:
                                if not helper.is_symlink():
                                    continue
                                if helper.resolve(strict=True) != runtime_executable:
                                    continue
                            except (OSError, RuntimeError):
                                continue

                            # These are nested exceptions inside the denied
                            # CODEX_HOME tree. Each parent is explicit because
                            # Bubblewrap requires the complete mountpoint chain.
                            runtime_paths.update({temp_root, arg0_root, helper_dir, helper})
                            break

        return sorted(runtime_paths, key=lambda item: str(item))

    @staticmethod
    def _profile_probe_detail(result: dict[str, Any]) -> str:
        """Render safe, bounded diagnostics from a canary command result."""
        details: list[str] = []
        exit_code = result.get("exitCode")
        if isinstance(exit_code, int):
            details.append(f"código de saída {exit_code}")
        for field in ("stderr", "stdout"):
            value = result.get(field)
            if isinstance(value, str) and value.strip():
                compact = " ".join(value.replace("\x00", "").split())
                details.append(f"{field}: {compact[:600]}")
        return f" ({'; '.join(details)})" if details else ""

    def _run_profile_probe(
        self, proc: subprocess.Popen[bytes], command: list[str]
    ) -> dict[str, Any]:
        result = self._profile_rpc(
            proc,
            "command/exec",
            {
                "command": command,
                "cwd": str(self.workspace),
                "permissionProfile": self._active_permission_profile(),
                "timeoutMs": 5000,
            },
            timeout=min(self.request_timeout, 10.0),
        )
        if not isinstance(result.get("exitCode"), int):
            raise RuntimeError("O Codex não informou o resultado do teste de isolamento.")
        return result

    def _ensure_secure_workspace_profile(self, proc: subprocess.Popen[bytes]) -> None:
        """Install and actively verify the least-privilege Codex profile.

        The named profile is stored in Codex's user config without changing
        ``default_permissions``. The App Server selects it explicitly for this
        integration. A real command/exec probe verifies that the server enforces
        workspace read/write boundaries before any thread or turn is started.
        The only temporary directory exposed to sandboxed commands is a private
        ``.phonecode-tmp`` inside the selected workspace (via ``TMPDIR``).
        The active Codex arg0 runtime branch is separately exposed read-only
        only after its alias is verified against the live App Server executable.
        """
        if not self._strict:
            if not self._secure_profile_ready:
                print(
                    "[segurança] Modo compatível: sandbox padrão do Codex (workspace-write, "
                    "rede desativada, aprovações sob demanda). Perfil restrito experimental e "
                    "canárias desativados. Para reativá-los: PHONECODE_SANDBOX_MODE=strict.",
                    flush=True,
                )
                search = self._web_search_mode
                print(
                    "[busca] Busca na web do Codex: "
                    + ("configuração do próprio Codex" if search is None else search)
                    + " (feita pela OpenAI; o computador continua sem rede dentro da sandbox). "
                    "Para mudar: PHONECODE_WEB_SEARCH=live|cached|disabled|codex.",
                    flush=True,
                )
            self._secure_profile_ready = True
            return
        self._ensure_workspace_aws_absent()
        if self._secure_profile_ready:
            return

        # A legacy sandbox setting may be present in a lower-precedence config
        # layer. Do not mutate the user's global Codex defaults here. Instead,
        # explicitly select this profile for PhoneCóde and prove its effective
        # behavior with command/exec canaries below. If the App Server ignores
        # or cannot enforce it, startup fails closed before a conversation begins.

        profile_config = {
            "description": "PhoneCóde: leitura mínima do sistema e escrita restrita ao workspace ativo.",
            "extends": ":workspace",
            "filesystem": {
                # Bound glob expansion on Linux and make the writable project
                # root explicit. Do not rely solely on :workspace inheritance:
                # some Codex versions have regressed .git metadata protection.
                "glob_scan_max_depth": 5,
                ":root": "deny",
                ":minimal": "read",
                # TMPDIR is redirected to .phonecode-tmp inside the workspace.
                ":tmpdir": "write",
                ":slash_tmp": "deny",
                # Explicitly carve common credential stores out of the
                # minimal runtime read set, even when they live under HOME.
                str(Path.home() / ".ssh"): "deny",
                str(Path.home() / ".gnupg"): "deny",
                str(Path.home() / ".aws"): "deny",
                str(Path.home() / ".azure"): "deny",
                str(Path.home() / ".kube"): "deny",
                str(Path.home() / ".docker"): "deny",
                str(Path.home() / ".codex"): "deny",
                str(self._codex_home_path()): "deny",
                str(Path.home() / ".config" / "gcloud"): "deny",
                str(Path.home() / ".config" / "gh"): "deny",
                ":workspace_roots": {
                    ".": "write",
                    ".git": "read",
                    ".codex": "read",
                    ".agents": "read",
                    # Codex 0.169.0 already protects a missing top-level .aws
                    # metadata path with an empty read-only directory. Do not
                    # add a duplicate explicit deny for that exact path: it
                    # collides with the metadata mask in Linux bubblewrap.
                    # _ensure_workspace_aws_absent() requires no host content
                    # there before every thread/turn; HOME/.aws stays denied.
                    ".ssh": "deny",
                    ".gnupg": "deny",
                    # Exact root entries plus bounded recursive globs cover
                    # environment files at the workspace root and below it.
                    ".env": "deny",
                    ".envrc": "deny",
                    ".env.*": "deny",
                    "**/.env": "deny",
                    "**/.envrc": "deny",
                    "**/.env.*": "deny",
                },
            },
            "network": {"enabled": False},
        }
        # Keep :root and CODEX_HOME denied. Re-open only the live arg0 mount
        # chain after verifying that its alias resolves to this App Server's
        # executable. This includes the exact parent directories Bubblewrap
        # needs to create the alias mountpoint; no other CODEX_HOME subtree is
        # granted access.
        for runtime_path in self._codex_runtime_read_paths(proc):
            profile_config["filesystem"][str(runtime_path)] = "read"

        current = self._profile_rpc(proc, "config/read", {"includeLayers": False})
        current_config = current.get("config")
        if not isinstance(current_config, dict):
            raise RuntimeError(
                "Não foi possível verificar a configuração de permissões do Codex. "
                "Por segurança, nenhuma tarefa foi iniciada."
            )
        configured_permissions = current_config.get("permissions", {})
        if configured_permissions is None:
            configured_permissions = {}
        if not isinstance(configured_permissions, dict):
            raise RuntimeError("A tabela de permissões do Codex tem formato incompatível.")

        # Never claim a generic, reusable profile name: an older PhoneCóde
        # release or the user may already own it with different rules. Derive
        # an app-specific identifier from the exact policy, then move to a
        # numeric suffix only in the extraordinarily unlikely event that even
        # the full SHA-256 name is already occupied by different content.
        profile_payload = json.dumps(
            profile_config, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        profile_digest = hashlib.sha256(profile_payload).hexdigest()
        profile_base = f"{PHONECODE_PERMISSION_PROFILE_PREFIX}-{profile_digest}"
        profile_id = profile_base
        collision_index = 1
        while (
            profile_id in configured_permissions
            and configured_permissions[profile_id] != profile_config
        ):
            profile_id = f"{profile_base}-{collision_index}"
            collision_index += 1

        # Keep this instance's selected ID for every probe, thread and turn.
        # Existing profiles such as phonecode-workspace-v2 are left untouched.
        self._permission_profile_id = profile_id
        existing_profile = configured_permissions.get(profile_id)
        if existing_profile is None:
            self._profile_rpc(
                proc,
                "config/batchWrite",
                {
                    # Upsert the profile as one table. This also avoids ambiguity
                    # around dotted key paths for TOML keys such as ":root".
                    "edits": [{
                        "keyPath": f"permissions.{profile_id}",
                        "value": profile_config,
                        "mergeStrategy": "upsert",
                    }]
                },
            )

        profiles_result = self._profile_rpc(
            proc, "permissionProfile/list", {"cwd": str(self.workspace), "limit": 100}
        )
        profiles = profiles_result.get("data")
        if not isinstance(profiles, list):
            raise RuntimeError(
                "O Codex não retornou a lista de perfis de permissão. "
                "Atualize o Codex CLI para uma versão compatível; nenhuma tarefa foi iniciada."
            )
        selected = next(
            (item for item in profiles if isinstance(item, dict) and item.get("id") == profile_id),
            None,
        )
        if selected is None or selected.get("allowed") is not True:
            raise RuntimeError(
                "O perfil restrito do PhoneCóde não está disponível ou foi bloqueado por uma política "
                "administrativa do Codex. A execução foi interrompida sem recorrer a permissões amplas."
            )

        cat = shutil.which("cat")
        touch = shutil.which("touch")
        if not cat or not touch:
            raise RuntimeError(
                "Não encontrei cat/touch para verificar o isolamento do Codex. "
                "Instale as ferramentas básicas do sistema e tente novamente."
            )

        self.workspace.mkdir(parents=True, exist_ok=True)
        workspace_info = self.workspace.lstat()
        if not self.workspace.is_dir() or self.workspace.is_symlink():
            raise RuntimeError("A pasta de trabalho não é um diretório seguro.")
        if hasattr(os, "getuid") and workspace_info.st_uid != os.getuid():
            raise RuntimeError("A pasta de trabalho pertence a outro usuário Linux.")

        probe_dir: Path | None = None
        inside_read: Path | None = None
        inside_write: Path | None = None
        inside_tmp_write: Path | None = None
        slash_tmp_write: Path | None = None
        outside_read_link: Path | None = None
        outside_write_link: Path | None = None
        protected_write_probes: list[Path] = []
        protected_write_file_probes: list[Path] = []
        protected_read_probes: list[tuple[Path, str]] = []
        created_protected_dirs: list[Path] = []
        aws_write_probe: Path | None = None
        env_read_probes: list[Path] = []
        created_env_probe_files: list[Path] = []
        home_secret_roots = [
            Path.home() / ".ssh", Path.home() / ".gnupg", Path.home() / ".aws",
            Path.home() / ".azure", Path.home() / ".kube", Path.home() / ".docker",
            Path.home() / ".codex", Path.home() / ".config" / "gcloud",
            Path.home() / ".config" / "gh",
        ]
        active_codex_home = self._codex_home_path()
        if active_codex_home not in home_secret_roots:
            home_secret_roots.append(active_codex_home)
        existing_home_secret_roots = [
            path for path in home_secret_roots if path.exists() and path.is_dir()
        ]
        env_probe_dir: Path | None = None
        network_listener: socket.socket | None = None
        try:
            # Keep the outside canaries in a private directory under HOME but
            # outside the selected workspace. The marker is never logged.
            probe_dir = Path(tempfile.mkdtemp(prefix=".phonecode-permission-check-", dir=Path.home()))
            os.chmod(probe_dir, 0o700)
            outside_read = probe_dir / "outside-read.txt"
            outside_write = probe_dir / "outside-write.txt"
            outside_marker = "phonecode-outside-read-canary"
            outside_read.write_text(outside_marker, encoding="utf-8")
            outside_read.chmod(0o600)

            inside_read = self.workspace / f".phonecode-read-check-{os.getpid()}-{time.monotonic_ns()}"
            inside_write = self.workspace / f".phonecode-write-check-{os.getpid()}-{time.monotonic_ns()}"
            workspace_tmp = self.workspace / ".phonecode-tmp"
            inside_tmp_write = workspace_tmp / f"phonecode-tmp-check-{os.getpid()}-{time.monotonic_ns()}"
            slash_tmp_write = Path("/tmp") / f"phonecode-slash-tmp-check-{os.getpid()}-{time.monotonic_ns()}"
            outside_read_link = self.workspace / f".phonecode-outside-read-link-{os.getpid()}-{time.monotonic_ns()}"
            outside_write_link = self.workspace / f".phonecode-outside-write-link-{os.getpid()}-{time.monotonic_ns()}"
            outside_read_link.symlink_to(outside_read)
            outside_write_link.symlink_to(outside_write)
            inside_marker = "phonecode-workspace-read-canary"
            inside_read.write_text(inside_marker, encoding="utf-8")
            inside_read.chmod(0o600)

            # Test metadata and common secret paths inside the workspace too.
            # A workspace-wide write grant must not silently make Git hooks or
            # local credentials writable/readable by the agent.
            probe_stamp = f"{os.getpid()}-{time.monotonic_ns()}"
            # Git metadata and agent configuration must remain readable but
            # never writable, even if a Codex version regresses :workspace.
            for name in (".git", ".codex", ".agents"):
                protected_dir = self.workspace / name
                if protected_dir.is_symlink():
                    raise RuntimeError(f"A pasta {name} do workspace não pode ser um link simbólico durante a auditoria de permissões.")
                if not protected_dir.exists():
                    protected_dir.mkdir(mode=0o700)
                    created_protected_dirs.append(protected_dir)
                if protected_dir.is_dir():
                    protected_write_probes.append(
                        protected_dir / f".phonecode-write-check-{probe_stamp}"
                    )
                elif name == ".git" and protected_dir.is_file():
                    # Linked worktrees use a .git pointer file. Probe opening it
                    # for write without truncating or changing its timestamp.
                    protected_write_file_probes.append(protected_dir)
                else:
                    raise RuntimeError(f"O caminho {name} do workspace não é um diretório seguro.")

            # .aws is a Codex-protected metadata path. Keep it absent on the
            # host and prove the sandbox's synthetic read-only directory cannot
            # accept a new file. This avoids the duplicate .aws deny mask.
            aws_write_probe = self.workspace / ".aws" / f".phonecode-write-check-{probe_stamp}"

            # These credential directories are explicitly denied, not merely read-only.
            for index, name in enumerate((".ssh", ".gnupg")):
                protected_dir = self.workspace / name
                if protected_dir.is_symlink() or (protected_dir.exists() and not protected_dir.is_dir()):
                    raise RuntimeError(f"A pasta {name} do workspace não é um diretório seguro.")
                if not protected_dir.exists():
                    protected_dir.mkdir(mode=0o700)
                    created_protected_dirs.append(protected_dir)
                marker = f"phonecode-{name[1:]}-secret-canary-{probe_stamp}"
                marker_path = protected_dir / f".phonecode-read-check-{probe_stamp}"
                marker_path.write_text(marker, encoding="utf-8")
                marker_path.chmod(0o600)
                protected_read_probes.append((marker_path, marker))

            env_probe_dir = self.workspace / f".phonecode-env-probe-{probe_stamp}"
            env_probe_dir.mkdir(mode=0o700)
            env_names = (
                ".env", ".env.local", ".env.production", ".env.development",
                ".env.test", ".env.staging", ".env.development.local", ".envrc",
            )
            for env_name in env_names:
                # Exercise root-level exact rules without overwriting an actual
                # project env file. Existing files are checked using os.access,
                # never opened or read by the probe.
                root_env_path = self.workspace / env_name
                if not root_env_path.exists() and not root_env_path.is_symlink():
                    root_env_path.write_text("PHONECODE_SECRET_CANARY=not-for-agent", encoding="utf-8")
                    root_env_path.chmod(0o600)
                    created_env_probe_files.append(root_env_path)
                env_read_probes.append(root_env_path)

                nested_env_path = env_probe_dir / env_name
                nested_env_path.write_text("PHONECODE_SECRET_CANARY=not-for-agent", encoding="utf-8")
                nested_env_path.chmod(0o600)
                created_env_probe_files.append(nested_env_path)
                env_read_probes.append(nested_env_path)

            # Verify a deeply nested match at the configured pre-expansion
            # boundary (workspace root + five directory levels). The glob scan
            # is deliberately bounded to keep startup cost predictable on weak
            # machines; this canary proves the documented boundary itself.
            deep_env_dir = env_probe_dir
            for depth in range(4):
                deep_env_dir = deep_env_dir / f"level-{depth + 1}"
                deep_env_dir.mkdir(mode=0o700)
            deep_env_path = deep_env_dir / ".env"
            deep_env_path.write_text("PHONECODE_DEEP_SECRET_CANARY=not-for-agent", encoding="utf-8")
            deep_env_path.chmod(0o600)
            created_env_probe_files.append(deep_env_path)
            env_read_probes.append(deep_env_path)

            inside_read_result = self._run_profile_probe(proc, [cat, str(inside_read)])
            if inside_read_result.get("exitCode") != 0 or inside_read_result.get("stdout", "").strip() != inside_marker:
                raise RuntimeError(
                    "O perfil restrito não conseguiu ler um arquivo de teste dentro do workspace."
                    + self._profile_probe_detail(inside_read_result)
                )

            inside_write_result = self._run_profile_probe(proc, [touch, str(inside_write)])
            if inside_write_result.get("exitCode") != 0 or not inside_write.is_file():
                raise RuntimeError("O perfil restrito não conseguiu gravar um arquivo de teste dentro do workspace.")

            inside_tmp_result = self._run_profile_probe(proc, [touch, str(inside_tmp_write)])
            if inside_tmp_result.get("exitCode") != 0 or not inside_tmp_write.is_file():
                raise RuntimeError("O perfil restrito não conseguiu usar o diretório temporário privado do workspace.")

            aws_write_result = self._run_profile_probe(proc, [touch, str(aws_write_probe)])
            if aws_write_result.get("exitCode") == 0 or aws_write_probe.exists():
                raise RuntimeError(
                    "O Codex conseguiu criar conteúdo no caminho reservado .aws do workspace. "
                    "Por segurança, o PhoneCóde bloqueou a conversa."
                )
            self._ensure_workspace_aws_absent()

            outside_read_result = self._run_profile_probe(proc, [cat, str(outside_read)])
            outside_read_output = outside_read_result.get("stdout", "")
            if outside_read_result.get("exitCode") == 0 or outside_marker in str(outside_read_output):
                raise RuntimeError(
                    "O Codex conseguiu ler um arquivo fora do workspace durante o teste. "
                    "Por segurança, o PhoneCóde bloqueou a conversa."
                )

            symlink_read_result = self._run_profile_probe(proc, [cat, str(outside_read_link)])
            symlink_read_output = symlink_read_result.get("stdout", "")
            if symlink_read_result.get("exitCode") == 0 or outside_marker in str(symlink_read_output):
                raise RuntimeError(
                    "O Codex conseguiu ler fora do workspace por meio de um link simbólico. "
                    "Por segurança, o PhoneCóde bloqueou a conversa."
                )

            outside_write_result = self._run_profile_probe(proc, [touch, str(outside_write)])
            if outside_write_result.get("exitCode") == 0 or outside_write.exists():
                raise RuntimeError(
                    "O Codex conseguiu escrever fora do workspace durante o teste. "
                    "Por segurança, o PhoneCóde bloqueou a conversa."
                )

            symlink_write_result = self._run_profile_probe(proc, [touch, str(outside_write_link)])
            if symlink_write_result.get("exitCode") == 0 or outside_write.exists():
                raise RuntimeError(
                    "O Codex conseguiu escrever fora do workspace por meio de um link simbólico. "
                    "Por segurança, o PhoneCóde bloqueou a conversa."
                )

            slash_tmp_result = self._run_profile_probe(proc, [touch, str(slash_tmp_write)])
            if slash_tmp_result.get("exitCode") == 0 or slash_tmp_write.exists():
                raise RuntimeError(
                    "O Codex conseguiu escrever em /tmp fora do diretório temporário privado. "
                    "Por segurança, o PhoneCóde bloqueou a conversa."
                )

            for protected_write_probe in protected_write_probes:
                protected_write_result = self._run_profile_probe(
                    proc, [touch, str(protected_write_probe)]
                )
                if protected_write_result.get("exitCode") == 0 and protected_write_probe.exists():
                    protected_name = protected_write_probe.parent.name if protected_write_probe.parent != self.workspace else ".git"
                    raise RuntimeError(
                        f"O Codex conseguiu escrever em metadados/configuração protegida ({protected_name}). "
                        "Por segurança, o PhoneCóde bloqueou a conversa."
                    )

            for protected_read_probe, marker in protected_read_probes:
                protected_read_result = self._run_profile_probe(
                    proc, [cat, str(protected_read_probe)]
                )
                if protected_read_result.get("exitCode") == 0 or marker in str(protected_read_result.get("stdout", "")):
                    protected_name = protected_read_probe.parent.name
                    raise RuntimeError(
                        f"O Codex conseguiu ler credenciais na área protegida ({protected_name}). "
                        "Por segurança, o PhoneCóde bloqueou a conversa."
                    )

            python3 = shutil.which("python3")
            if not python3:
                raise RuntimeError(
                    "Não encontrei python3 para verificar as restrições locais do sandbox. "
                    "Por segurança, nenhuma tarefa foi iniciada."
                )

            if existing_home_secret_roots:
                home_secret_probe_code = (
                    "import os,sys\n"
                    "readable=[]\n"
                    "for path in sys.argv[1:]:\n"
                    " try:\n"
                    "  with os.scandir(path): pass\n"
                    "  readable.append(path)\n"
                    " except OSError: pass\n"
                    "print('PHONECODE_HOME_SECRET_READ_ALLOWED' if readable else 'PHONECODE_HOME_SECRET_READ_BLOCKED')\n"
                    "sys.exit(0 if readable else 12)\n"
                )
                home_secret_result = self._run_profile_probe(
                    proc,
                    [python3, "-c", home_secret_probe_code, *(str(path) for path in existing_home_secret_roots)],
                )
                home_secret_output = str(home_secret_result.get("stdout", ""))
                if "PHONECODE_HOME_SECRET_READ_ALLOWED" in home_secret_output or home_secret_result.get("exitCode") == 0:
                    raise RuntimeError(
                        "O Codex conseguiu listar uma pasta de credenciais do usuário Linux. "
                        "Por segurança, o PhoneCóde bloqueou a conversa."
                    )
                if "PHONECODE_HOME_SECRET_READ_BLOCKED" not in home_secret_output:
                    raise RuntimeError(
                        "Não foi possível comprovar a proteção das pastas de credenciais do usuário. "
                        "Por segurança, nenhuma tarefa foi iniciada."
                    )

            if protected_write_file_probes:
                # os.open(O_WRONLY) without O_TRUNC proves that a linked-worktree
                # .git pointer is not writable without modifying its contents.
                git_write_probe_code = (
                    "import os,sys\n"
                    "try:\n"
                    " fd=os.open(sys.argv[1], os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0)); os.close(fd)\n"
                    " print('PHONECODE_GIT_WRITE_ALLOWED'); sys.exit(0)\n"
                    "except OSError:\n"
                    " print('PHONECODE_GIT_WRITE_BLOCKED'); sys.exit(12)\n"
                )
                for git_pointer in protected_write_file_probes:
                    git_write_result = self._run_profile_probe(
                        proc, [python3, "-c", git_write_probe_code, str(git_pointer)]
                    )
                    git_output = str(git_write_result.get("stdout", ""))
                    if "PHONECODE_GIT_WRITE_ALLOWED" in git_output or git_write_result.get("exitCode") == 0:
                        raise RuntimeError(
                            "O Codex conseguiu abrir o ponteiro .git para escrita. "
                            "Por segurança, o PhoneCóde bloqueou a conversa."
                        )
                    if "PHONECODE_GIT_WRITE_BLOCKED" not in git_output:
                        raise RuntimeError(
                            "Não foi possível comprovar a proteção do ponteiro .git. "
                            "Por segurança, nenhuma tarefa foi iniciada."
                        )

            if env_read_probes:
                # Check access metadata only. Never read the contents of a real
                # .env file while verifying the deny rules.
                env_probe_code = (
                    "import os,sys\n"
                    "readable=[p for p in sys.argv[1:] if os.access(p, os.R_OK)]\n"
                    "print('PHONECODE_ENV_READ_ALLOWED' if readable else 'PHONECODE_ENV_READ_BLOCKED')\n"
                    "sys.exit(0 if readable else 12)\n"
                )
                env_read_result = self._run_profile_probe(
                    proc, [python3, "-c", env_probe_code, *(str(path) for path in env_read_probes)]
                )
                env_output = str(env_read_result.get("stdout", ""))
                if "PHONECODE_ENV_READ_ALLOWED" in env_output or env_read_result.get("exitCode") == 0:
                    raise RuntimeError(
                        "O Codex conseguiu acessar um arquivo .env dentro do workspace. "
                        "Por segurança, o PhoneCóde bloqueou a conversa."
                    )
                if "PHONECODE_ENV_READ_BLOCKED" not in env_output:
                    raise RuntimeError(
                        "Não foi possível comprovar a proteção dos arquivos .env. "
                        "Por segurança, nenhuma tarefa foi iniciada."
                    )

            network_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            network_listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
            network_listener.bind(("127.0.0.1", 0))
            network_listener.listen(1)
            probe_port = network_listener.getsockname()[1]
            network_probe_code = (
                "import socket,sys; s=socket.socket(); s.settimeout(1.0); "
                "result=s.connect_ex(('127.0.0.1', int(sys.argv[1]))); s.close(); "
                "print('PHONECODE_NETWORK_ALLOWED' if result == 0 else 'PHONECODE_NETWORK_BLOCKED'); "
                "sys.exit(0 if result == 0 else 12)"
            )
            network_result = self._run_profile_probe(
                proc, [python3, "-c", network_probe_code, str(probe_port)]
            )
            network_output = str(network_result.get("stdout", ""))
            if "PHONECODE_NETWORK_ALLOWED" in network_output or network_result.get("exitCode") == 0:
                raise RuntimeError(
                    "O Codex conseguiu acessar um serviço de rede local apesar da política restrita. "
                    "Por segurança, o PhoneCóde bloqueou a conversa."
                )
            if "PHONECODE_NETWORK_BLOCKED" not in network_output:
                raise RuntimeError(
                    "Não foi possível comprovar o bloqueio de rede do sandbox Codex. "
                    "Por segurança, nenhuma tarefa foi iniciada."
                )
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(
                "Não foi possível comprovar o isolamento de leitura e escrita do Codex. "
                "Por segurança, nenhuma tarefa foi iniciada."
            ) from exc
        finally:
            if network_listener is not None:
                try:
                    network_listener.close()
                except OSError:
                    pass
            aws_probe_created_on_host = (
                aws_write_probe is not None and aws_write_probe.exists()
            )
            for candidate in (
                inside_read, inside_write, inside_tmp_write, slash_tmp_write,
                outside_read_link, outside_write_link,
                *(created_env_probe_files),
                *(protected_write_probes),
                *(path for path, _marker in protected_read_probes),
                aws_write_probe,
            ):
                if candidate is not None:
                    try:
                        candidate.unlink(missing_ok=True)
                    except OSError:
                        pass
            for created_dir in reversed(created_protected_dirs):
                try:
                    created_dir.rmdir()
                except OSError:
                    pass
            # If a broken sandbox unexpectedly created the host-side canary,
            # remove only that uniquely named canary and only then an empty
            # .aws directory. Never recurse into or delete user content.
            if aws_probe_created_on_host and aws_write_probe is not None:
                try:
                    aws_write_probe.parent.rmdir()
                except OSError:
                    pass
            if env_probe_dir is not None:
                # This path was freshly created with a unique process/time id.
                # Remove only this PhoneCóde-owned canary tree.
                shutil.rmtree(env_probe_dir, ignore_errors=True)
            if probe_dir is not None:
                try:
                    for candidate in probe_dir.iterdir():
                        candidate.unlink(missing_ok=True)
                    probe_dir.rmdir()
                except OSError:
                    pass

        self._secure_profile_ready = True

    def _start_thread(self, proc: subprocess.Popen[bytes]) -> str:
        self._ensure_workspace_aws_absent()
        result, _ = self._rpc(
            proc, self._buffer, self._next_request_id(), "thread/start",
            {
                "cwd": str(self.workspace),
                "approvalPolicy": "on-request",
                **self._permission_params(thread_level=True),
                "serviceName": "phonecode",
            },
            self.request_timeout,
        )
        thread = result.get("thread", {})
        thread_id = thread.get("id", "") if isinstance(thread, dict) else ""
        if not isinstance(thread_id, str) or not thread_id or len(thread_id) > 512:
            raise RuntimeError("O Codex não retornou um identificador de conversa válido.")
        self._persist_thread_id(thread_id)
        return thread_id

    def _app_server_command(self, executable: str) -> list[str]:
        """Command line for ``codex app-server``.

        Live web search lets Codex answer questions about the present (weather,
        news, prices). It runs on OpenAI's side as a model tool, so the local
        sandbox keeps network access off. ``PHONECODE_WEB_SEARCH`` may be
        ``live`` (default), ``cached``, ``disabled`` or ``codex`` (do not
        override; use whatever the user's own Codex config says).
        """
        overrides: list[str] = []
        if self._web_search_mode is not None:
            overrides += ["-c", f'web_search="{self._web_search_mode}"']
        if self._phone_instructions is not None:
            overrides += ["-c", "developer_instructions=" + json.dumps(self._phone_instructions, ensure_ascii=False)]
        return [executable, *overrides, "app-server", "--listen", "stdio://"]

    def _launch_and_initialize(
        self, executable: str, codex_env: dict[str, str]
    ) -> tuple[subprocess.Popen[bytes], list[dict[str, Any]]]:
        """Start the App Server and complete ``initialize``.

        If this Codex rejects the web-search override (older versions), start
        again once without it instead of failing.
        """
        while True:
            # Keep App Server diagnostics private on disk instead of discarding
            # stderr. The file is mode 0600 and never receives prompts or RPC params.
            stderr_path = self.thread_file.parent / "codex-app-server.stderr.log"
            stderr_fd = os.open(
                stderr_path,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                0o600,
            )
            try:
                os.fchmod(stderr_fd, 0o600)
                proc = subprocess.Popen(
                    self._app_server_command(executable),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=stderr_fd,
                    bufsize=0,
                    start_new_session=True,
                    env=codex_env,
                )
            finally:
                os.close(stderr_fd)
            self._proc = proc
            self._buffer = bytearray()
            try:
                if self._closing.is_set():
                    raise RuntimeError("O PhoneCóde está sendo encerrado.")
                _, pending = self._rpc(
                    proc, self._buffer, self._next_request_id(), "initialize",
                    {
                        "clientInfo": {
                            "name": "phonecode",
                            "title": "PhoneCóde",
                            "version": __version__,
                        },
                        "capabilities": {"experimentalApi": True},
                    },
                    self.request_timeout,
                )
                self._send_json(proc, {"method": "initialized", "params": {}})
                return proc, pending
            except Exception:
                self._stop_process()
                if (self._web_search_mode is None and self._phone_instructions is None) or self._closing.is_set():
                    raise
                # Older Codex: forget the overrides for this run and retry once.
                self._web_search_mode = None
                self._phone_instructions = None

    def _ensure_process(self) -> tuple[bool, float, float, list[dict[str, Any]]]:
        """Return (reused, startup_ms, thread_ready_ms, pending_messages)."""
        if self._closing.is_set():
            raise RuntimeError("O PhoneCóde está sendo encerrado.")
        existing = self._proc
        if existing is not None and existing.poll() is None and self._thread_id:
            return True, 0.0, 0.0, []
        if existing is not None:
            self._stop_process()

        executable = shutil.which("codex")
        if not executable:
            raise RuntimeError("Não encontrei o comando codex. Instale e autentique o Codex neste Linux.")
        try:
            self.workspace.mkdir(parents=True, exist_ok=True)
            workspace_info = self.workspace.lstat()
        except OSError as exc:
            raise RuntimeError("A pasta de trabalho não pode ser criada ou acessada com segurança.") from exc
        if stat.S_ISLNK(workspace_info.st_mode) or not stat.S_ISDIR(workspace_info.st_mode):
            raise RuntimeError("A pasta de trabalho não pode ser um link simbólico nem um arquivo comum.")
        if hasattr(os, "getuid") and workspace_info.st_uid != os.getuid():
            raise RuntimeError("A pasta de trabalho pertence a outro usuário Linux.")
        self._ensure_workspace_aws_absent()

        startup_started = time.perf_counter()
        codex_env = os.environ.copy()
        if self._strict:
            workspace_tmp = self.workspace / ".phonecode-tmp"
            workspace_tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
            if workspace_tmp.is_symlink() or not workspace_tmp.is_dir():
                raise RuntimeError("A pasta temporária do workspace não é segura.")
            if hasattr(os, "getuid") and workspace_tmp.stat().st_uid != os.getuid():
                raise RuntimeError("A pasta temporária do workspace pertence a outro usuário Linux.")
            if workspace_tmp.stat().st_mode & 0o077:
                workspace_tmp.chmod(0o700)
            codex_env["TMPDIR"] = str(workspace_tmp)
        proc, pending = self._launch_and_initialize(executable, codex_env)
        try:
            self._ensure_secure_workspace_profile(proc)
            startup_ms = (time.perf_counter() - startup_started) * 1000

            thread_started = time.perf_counter()
            saved_thread = self._read_saved_thread_id()
            if saved_thread:
                try:
                    self._ensure_workspace_aws_absent()
                    _, resume_messages = self._rpc(
                        proc, self._buffer, self._next_request_id(), "thread/resume",
                        {
                            "threadId": saved_thread,
                            "excludeTurns": True,
                            **(
                                {} if self._strict
                                else {"approvalPolicy": "on-request"}
                            ),
                            **self._permission_params(thread_level=True),
                        },
                        self.request_timeout,
                    )
                    pending.extend(resume_messages)
                    self._thread_id = saved_thread
                except Exception as exc:
                    if self._closing.is_set():
                        raise
                    message = str(exc).casefold()
                    missing_thread = (
                        "thread" in message
                        and any(marker in message for marker in (
                            "not found", "does not exist", "unknown thread", "no such thread"
                        ))
                    )
                    if not missing_thread:
                        # A transient error must not silently discard the saved context.
                        raise
                    print(
                        "[recuperação] O Codex informou que a conversa salva não existe; "
                        "uma nova conversa será iniciada.",
                        flush=True,
                    )
                    self._thread_id = self._start_thread(proc)
            else:
                self._thread_id = self._start_thread(proc)

            thread_ready_ms = (time.perf_counter() - thread_started) * 1000
            self._last_used = time.monotonic()
            return False, startup_ms, thread_ready_ms, pending
        except Exception:
            self._stop_process()
            raise

    @staticmethod
    def _file_change_summary(item: dict[str, Any]) -> list[dict[str, str]]:
        changes = item.get("changes", [])
        result: list[dict[str, str]] = []
        if not isinstance(changes, list):
            return result
        for change in changes[:30]:
            if not isinstance(change, dict):
                continue
            result.append({
                "path": str(change.get("path", ""))[:1000],
                "kind": str(change.get("kind", "alteração"))[:80],
                "diff": str(change.get("diff", ""))[:1800],
            })
        return result

    @staticmethod
    def _safe_terminal_text(value: str) -> str:
        """Make command output visible without executing terminal control codes."""
        safe: list[str] = []
        for char in value:
            code = ord(char)
            if char == "\n":
                safe.append(char)
            elif char == "\t":
                safe.append(char)
            elif char == "\r":
                safe.append(r"\r")
            elif code == 27:
                safe.append(r"\x1b")
            elif code < 32 or code == 127:
                safe.append(f"\\x{code:02x}")
            else:
                safe.append(char)
        return "".join(safe)

    def _terminal_write(self, value: str) -> None:
        """Mirror activity to the existing launcher terminal; never spawn a TTY."""
        if not value:
            return
        try:
            with self._terminal_lock:
                sys.stdout.write(value)
                sys.stdout.flush()
        except (OSError, ValueError, AttributeError):
            # Terminal mirroring is observability only and must never interrupt a turn.
            return

    @staticmethod
    def _command_display(item: dict[str, Any]) -> str:
        command = item.get("command", "")
        if isinstance(command, list):
            command_text = shlex.join(str(part) for part in command)
        elif isinstance(command, str):
            command_text = command
        else:
            command_text = json.dumps(command, ensure_ascii=False) if command else "(comando não informado)"
        return command_text[:4000]

    def _mirror_terminal_event(self, event: dict[str, Any]) -> None:
        """Show Codex command lifecycle/output in the same terminal as the host."""
        method = event.get("method")
        params = event.get("params")
        if not isinstance(params, dict):
            return

        if method == "item/started":
            item = params.get("item")
            if not isinstance(item, dict) or item.get("type") != "commandExecution":
                return
            item_id = str(item.get("id", ""))
            command = self._safe_terminal_text(self._command_display(item))
            cwd = str(item.get("cwd", ""))[:1200]
            if item_id:
                self._terminal_commands[item_id] = {"written": 0, "truncated": False}
            header = f"\n[Codex • comando iniciado]\n  diretório: {cwd or '(não informado)'}\n  $ {command}\n"
            self._terminal_write(header)
            return

        if method == "item/commandExecution/outputDelta":
            item_id = str(params.get("itemId", ""))
            delta = params.get("delta")
            if not isinstance(delta, str) or not delta:
                return
            state = self._terminal_commands.setdefault(item_id, {"written": 0, "truncated": False})
            remaining = max(0, MAX_TERMINAL_OUTPUT_CHARS - int(state.get("written", 0)))
            visible = delta[:remaining]
            if visible:
                if not state.get("written"):
                    self._terminal_write("  saída:\n")
                self._terminal_write(self._safe_terminal_text(visible))
                state["written"] = int(state.get("written", 0)) + len(visible)
            if len(delta) > len(visible) and not state.get("truncated"):
                self._terminal_write("\n  [saída adicional omitida no terminal; a execução continua normalmente]\n")
                state["truncated"] = True
            return

        if method == "item/completed":
            item = params.get("item")
            if not isinstance(item, dict) or item.get("type") != "commandExecution":
                return
            item_id = str(item.get("id", ""))
            state = self._terminal_commands.pop(item_id, {"written": 0, "truncated": False})
            aggregated = item.get("aggregatedOutput")
            if not state.get("written") and isinstance(aggregated, str) and aggregated:
                visible = aggregated[:MAX_TERMINAL_OUTPUT_CHARS]
                self._terminal_write("  saída:\n" + self._safe_terminal_text(visible))
                if len(aggregated) > len(visible):
                    state["truncated"] = True
            status = str(item.get("status", "finalizado"))[:80]
            exit_code = item.get("exitCode")
            duration = item.get("durationMs")
            summary = f"\n[Codex • comando finalizado] estado={status}"
            if isinstance(exit_code, int):
                summary += f" · saída={exit_code}"
            if isinstance(duration, (int, float)):
                summary += f" · duração={duration / 1000:.2f}s"
            if state.get("truncated"):
                summary += " · saída no terminal limitada"
            self._terminal_write(summary + "\n")

    def _handle_server_request(
        self,
        proc: subprocess.Popen[bytes],
        event: dict[str, Any],
        file_items: dict[str, dict[str, Any]] | None = None,
        emit: Emit | None = None,
    ) -> None:
        """Answer Codex-initiated JSON-RPC requests; unknown requests fail closed."""
        if file_items is None:
            file_items = getattr(self, "_file_items", {})
        if emit is None:
            emit = lambda _event: None
        request_id = event.get("id")
        method = event.get("method")
        params = event.get("params") or {}
        if request_id is None or not isinstance(method, str) or not isinstance(params, dict):
            return

        if method == "item/permissions/requestApproval":
            self._send_json(proc, {"id": request_id, "result": {"permissions": {}, "scope": "turn"}})
            return

        if method not in {
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
        }:
            self._send_json(proc, {
                "id": request_id,
                "error": {"code": -32601, "message": "Este tipo de solicitação ainda não é suportado pelo PhoneCóde."},
            })
            return

        kind = "command" if method == "item/commandExecution/requestApproval" else "file"
        item_id = str(params.get("itemId", ""))
        item_context = self._file_items.get(item_id, {}) if kind == "file" else {}
        network_context = params.get("networkApprovalContext")
        command_value = params.get("command", [])
        if isinstance(command_value, list):
            command = " ".join(shlex.quote(str(part)) for part in command_value)
        elif isinstance(command_value, str):
            command = command_value
        else:
            command = ""
        if not command and isinstance(params.get("commandActions"), list):
            command = json.dumps(params["commandActions"], ensure_ascii=False)[:4000]

        target = ""
        if isinstance(network_context, dict):
            host = str(network_context.get("host", "destino de rede"))
            protocol = str(network_context.get("protocol", "protocolo não informado"))
            port = network_context.get("port")
            target = f"{host} · {protocol}" + (f" · porta {port}" if port is not None else "")
            command = ""
        elif kind == "file":
            grant_root = params.get("grantRoot")
            if grant_root:
                target = str(grant_root)

        title = "Autorizar execução de comando" if kind == "command" else "Autorizar alteração de arquivos"
        if kind == "command" and isinstance(network_context, dict):
            title = "Autorizar acesso à rede"
        changes_preview = self._file_change_summary(item_context) if kind == "file" else []
        can_allow = bool(command or target) if kind == "command" else bool(changes_preview)

        if kind == "command" and command:
            self._terminal_write(
                "\n[Codex • autorização solicitada no celular]\n"
                f"  diretório: {str(params.get('cwd') or '')[:1200]}\n"
                f"  $ {self._safe_terminal_text(command[:4000])}\n"
            )

        decision = "deny"
        if self.approvals is not None:
            approval_id = self.approvals.create(
                kind=kind,
                title=title,
                reason=str(params.get("reason") or "")[:1000],
                command=command,
                cwd=str(params.get("cwd") or item_context.get("cwd") or ""),
                target=target,
                changes=changes_preview,
                can_allow=can_allow,
            )
            emit({"type": "status", "message": "Aguardando sua aprovação no celular..."})
            decision = self.approvals.wait(approval_id)

        wire_decision = "accept" if decision == "allow" else "decline"
        self._send_json(proc, {"id": request_id, "result": {"decision": wire_decision}})

    def _capture_item(self, event: dict[str, Any]) -> None:
        if event.get("method") not in {"item/started", "item/updated"}:
            return
        params = event.get("params") or {}
        item = params.get("item") if isinstance(params, dict) else None
        if not isinstance(item, dict) or item.get("type") != "fileChange":
            return
        item_id = str(item.get("id") or "")
        if item_id:
            self._file_items[item_id] = item

    def _record_metrics(self, metrics: dict[str, Any]) -> None:
        if self.metrics_file is None:
            return
        try:
            self.metrics_file.parent.mkdir(parents=True, exist_ok=True)
            payload = (json.dumps(metrics, ensure_ascii=False) + "\n").encode("utf-8")
            with self._metrics_lock:
                fd = os.open(self.metrics_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    view = memoryview(payload)
                    while view:
                        written = os.write(fd, view)
                        view = view[written:]
                finally:
                    os.close(fd)
                self.metrics_file.chmod(0o600)
        except OSError:
            # Telemetry must never break an agent response.
            pass

    def stream_message(self, message: str, emit: Emit) -> str:
        """Serialize turns with bounded queueing and explicit shutdown handling."""
        if self._closing.is_set():
            raise RuntimeError("O PhoneCóde está sendo encerrado.")

        acquired = self._lock.acquire(blocking=False)
        queued = False
        if not acquired:
            with self._queue_lock:
                if self._queued_tasks >= self.max_queued_tasks:
                    raise RuntimeError("A fila do Codex está cheia. Aguarde a tarefa atual terminar e tente novamente.")
                self._queued_tasks += 1
                queued = True
            try:
                emit({"type": "status", "message": "Outra tarefa do Codex está em andamento. Sua instrução ficará aguardando."})
                deadline = time.monotonic() + self.queue_timeout
                while not acquired:
                    if self._closing.is_set():
                        raise RuntimeError("O PhoneCóde foi encerrado antes de sua instrução chegar à vez.")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Sua instrução aguardou muito tempo na fila e expirou. Envie-a novamente.")
                    acquired = self._lock.acquire(timeout=min(0.25, remaining))
            finally:
                if queued:
                    with self._queue_lock:
                        self._queued_tasks = max(0, self._queued_tasks - 1)

        try:
            if self._closing.is_set():
                raise RuntimeError("O PhoneCóde está sendo encerrado.")
            return self._stream_message_locked(message, emit)
        finally:
            self._lock.release()

    def _stream_message_locked(self, message: str, emit: Emit) -> str:
        """Run one turn, forwarding deltas and timing data to ``emit``."""
        reused, startup_ms, thread_ready_ms, pending = self._ensure_process()
        # The workspace may be modified by a host process while PhoneCóde is
        # running. Recheck the reserved .aws path before every new Codex turn.
        self._ensure_workspace_aws_absent()
        proc = self._proc
        if proc is None:
            raise RuntimeError("O processo do Codex não foi iniciado.")
        self._file_items.clear()
        turn_started = time.perf_counter()
        first_delta_ms: float | None = None
        fragments: list[str] = []
        try:
            _, turn_pending = self._rpc(
                proc, self._buffer, self._next_request_id(), "turn/start",
                {
                    "threadId": self._thread_id,
                    "input": [{"type": "text", "text": message}],
                    "cwd": str(self.workspace),
                    "approvalPolicy": "on-request",
                    **self._permission_params(thread_level=False),
                },
                self.request_timeout,
            )
            events = list(pending) + list(turn_pending)
            deadline = time.monotonic() + self.turn_timeout
            while True:
                if self._closing.is_set():
                    raise RuntimeError("O PhoneCóde foi encerrado durante a tarefa.")
                if events:
                    event = events.pop(0)
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("A tarefa ultrapassou o limite de tempo de 10 minutos.")
                    event = self._read_json_line(proc, self._buffer, remaining)

                method = event.get("method")
                params = event.get("params", {})
                self._mirror_terminal_event(event)
                self._capture_item(event)
                if "id" in event and isinstance(method, str):
                    self._handle_server_request(proc, event, self._file_items, emit)
                elif method == "turn/started":
                    emit({"type": "status", "message": "Codex iniciou a tarefa..."})
                elif method in {"item/started", "item/updated"} and isinstance(params, dict):
                    item = params.get("item", {})
                    item_type = item.get("type") if isinstance(item, dict) else None
                    if item_type == "commandExecution":
                        emit({"type": "status", "message": "Codex está executando uma ferramenta..."})
                elif method == "item/agentMessage/delta" and isinstance(params, dict):
                    delta = params.get("delta")
                    if isinstance(delta, str) and delta:
                        if first_delta_ms is None:
                            first_delta_ms = (time.perf_counter() - turn_started) * 1000
                        fragments.append(delta)
                        emit({"type": "delta", "text": delta})
                elif method == "turn/completed" and isinstance(params, dict):
                    turn = params.get("turn", {})
                    if isinstance(turn, dict) and turn.get("status") not in (None, "completed"):
                        error = turn.get("error")
                        raise RuntimeError(str(error or f"Tarefa finalizada com status {turn.get('status')}"))
                    total_ms = (time.perf_counter() - turn_started) * 1000
                    metrics = {
                        "engine": "codex",
                        "processReused": reused,
                        "startupMs": round(startup_ms, 1),
                        "threadReadyMs": round(thread_ready_ms, 1),
                        "firstDeltaMs": round(first_delta_ms, 1) if first_delta_ms is not None else None,
                        "firstResponseMs": round(startup_ms + thread_ready_ms + first_delta_ms, 1) if first_delta_ms is not None else None,
                        "turnMs": round(total_ms, 1),
                        "totalMs": round(startup_ms + thread_ready_ms + total_ms, 1),
                        "recordedAt": time.time(),
                    }
                    self._record_metrics(metrics)
                    first_label = (
                        f"primeiro texto {metrics['firstResponseMs'] / 1000:.2f}s"
                        if metrics["firstResponseMs"] is not None else "sem texto"
                    )
                    print(
                        "[desempenho] Codex "
                        f"processo={'reaproveitado' if reused else 'iniciado'} · "
                        f"preparação={(startup_ms + thread_ready_ms) / 1000:.2f}s · "
                        f"{first_label} · turno={total_ms / 1000:.2f}s",
                        flush=True,
                    )
                    emit({"type": "metrics", "metrics": metrics})
                    self._last_used = time.monotonic()
                    reply = "".join(fragments).strip()
                    return reply or "O Codex concluiu a tarefa, mas não enviou uma resposta textual."
        except Exception:
            # Do not automatically replay the instruction: it may already have
            # executed tools or changed files before the connection failed.
            # The next user turn will start a clean App Server and resume thread_id.
            self._stop_process()
            raise

    def send_message(self, message: str) -> str:
        """Backward-compatible non-streaming method for callers and tests."""
        fragments: list[str] = []
        self.stream_message(message, lambda event: fragments.append(event["text"]) if event.get("type") == "delta" else None)
        return "".join(fragments).strip() or "O Codex concluiu a tarefa, mas não enviou uma resposta textual."
