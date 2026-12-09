"""Claude (Claude Code CLI) como agente do PhoneCóde.

Usa o modo não interativo do Claude Code com JSON em fluxo (o mesmo protocolo do Agent SDK):
o PhoneCóde manda a mensagem, recebe o texto aos poucos e responde aos pedidos de permissão
("can_use_tool") com a decisão tomada no celular. Edições de arquivo dentro da pasta de trabalho
são aceitas sozinhas (como o Codex); comandos e o resto passam pelo celular.
"""
from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..approvals import ApprovalManager

Emit = Callable[[dict[str, Any]], None]

PHONE_INSTRUCTIONS = (
    "O usuário controla você pelo celular, através do PhoneCóde, e pode não estar na frente do computador; "
    "pelo celular ele não consegue clicar em links nem ver a tela do PC. Quando ele pedir para abrir um site, "
    "vídeo, arquivo ou programa no computador, abra você mesmo (por exemplo com xdg-open). "
    "Se não puder fazer algo, diga o motivo. Responda no idioma em que o usuário escrever (português do Brasil por padrão), de forma curta e simples."
)

# Ferramentas que só leem: o Claude Code já não pede permissão para elas.
_FILE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def find_claude() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    for candidate in (Path.home() / ".claude" / "local" / "claude", Path.home() / ".local" / "bin" / "claude"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


class ClaudeAdapter:
    agent_id = "claude"
    display_name = "Claude"

    def __init__(
        self,
        workspace: Path,
        session_file: Path,
        approvals: ApprovalManager | None = None,
        *,
        executable: str | None = None,
        turn_timeout: float = 600,
        extra_args: list[str] | None = None,
    ) -> None:
        self.workspace = Path(workspace)
        self.session_file = Path(session_file)
        self.approvals = approvals
        self._executable = executable
        self.turn_timeout = turn_timeout
        self._extra_args = list(extra_args or [])
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._buffer = b""
        self._stderr_tail = b""
        self._closing = threading.Event()
        self._session_id: str | None = self._read_session()

    # ---- estado ----

    def _read_session(self) -> str | None:
        try:
            value = self.session_file.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return value if value and len(value) <= 100 and all(c.isalnum() or c == "-" for c in value) else None

    def _save_session(self, session_id: str) -> None:
        if not session_id or session_id == self._session_id:
            return
        self._session_id = session_id
        try:
            self.session_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.session_file.with_suffix(".tmp")
            tmp.write_text(session_id, encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(self.session_file)
        except OSError:
            pass

    def status(self) -> dict[str, Any]:
        executable = self._executable or find_claude()
        if executable is None:
            return {
                "available": False,
                "message": "O Claude Code não está instalado neste computador. Instale com: "
                           "curl -fsSL https://claude.ai/install.sh | bash  e depois rode  claude  uma vez para entrar na sua conta.",
            }
        return {"available": True, "message": None}

    # ---- processo ----

    def _command(self) -> list[str]:
        executable = self._executable or find_claude()
        if executable is None:
            raise RuntimeError(self.status()["message"])
        command = [
            executable, "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--permission-mode", "acceptEdits",
            "--permission-prompt-tool", "stdio",
            "--append-system-prompt", PHONE_INSTRUCTIONS,
            *self._extra_args,
        ]
        if self._session_id:
            command += ["--resume", self._session_id]
        return command

    def _start(self) -> subprocess.Popen[bytes]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self.workspace.mkdir(parents=True, exist_ok=True)
        self._buffer = b""
        try:
            self._proc = subprocess.Popen(
                self._command(),
                cwd=str(self.workspace),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise RuntimeError(f"Não consegui iniciar o Claude Code: {exc}") from exc
        self._stderr_tail = b""
        threading.Thread(target=self._drain_stderr, args=(self._proc,), name="claude-stderr", daemon=True).start()
        return self._proc

    def _drain_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        """Lê o stderr sem parar (senão o Claude Code pode travar) e guarda o final para mensagens de erro."""
        if proc.stderr is None:
            return
        try:
            for chunk in iter(lambda: proc.stderr.read1(4096), b""):
                self._stderr_tail = (self._stderr_tail + chunk)[-4000:]
        except (OSError, ValueError):
            pass

    def _stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        for pipe in (proc.stdout, proc.stderr):
            try:
                if pipe is not None:
                    pipe.close()
            except OSError:
                pass

    def _send(self, proc: subprocess.Popen[bytes], payload: dict[str, Any]) -> None:
        if proc.stdin is None:
            raise RuntimeError("O Claude Code não está aceitando mensagens.")
        try:
            proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise RuntimeError("O Claude Code fechou inesperadamente.") from exc

    def _read_event(self, proc: subprocess.Popen[bytes], timeout: float) -> dict[str, Any] | None:
        """Próxima linha JSON do Claude Code; None se o processo terminou."""
        deadline = time.monotonic() + timeout
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        while True:
            while b"\n" in self._buffer:
                line, self._buffer = self._buffer.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict):
                    return event
            if self._closing.is_set():
                raise RuntimeError("O PhoneCóde está sendo encerrado.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("A tarefa ultrapassou o limite de tempo de 10 minutos.")
            ready, _, _ = select.select([fd], [], [], min(0.5, remaining))
            if not ready:
                if proc.poll() is not None:
                    return None
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                return None
            self._buffer += chunk
            if len(self._buffer) > 8 * 1024 * 1024:
                raise RuntimeError("Resposta grande demais do Claude Code.")

    def _failure_text(self, proc: subprocess.Popen[bytes]) -> str:
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        detail = self._stderr_tail[-800:].decode("utf-8", errors="replace").strip()
        lowered = detail.lower()
        if "login" in lowered or "auth" in lowered or "api key" in lowered:
            return "O Claude Code não está logado. No computador, rode  claude  no terminal e entre na sua conta."
        return "O Claude Code parou antes de terminar." + (f" Detalhe: {detail}" if detail else "")

    # ---- permissões ----

    def _answer_permission(self, proc: subprocess.Popen[bytes], event: dict[str, Any], emit: Emit) -> None:
        request = event.get("request") or {}
        request_id = event.get("request_id")
        tool = str(request.get("tool_name") or "ferramenta")
        tool_input = request.get("input") if isinstance(request.get("input"), dict) else {}
        decision = "deny"
        if self.approvals is not None:
            if tool == "Bash":
                kind, title = "command", "Autorizar execução de comando"
                command, target = str(tool_input.get("command", "")), ""
            elif tool in _FILE_TOOLS:
                kind, title = "file", "Autorizar alteração de arquivos"
                command, target = "", str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
            else:
                kind, title = "command", f"Autorizar o Claude a usar {request.get('display_name') or tool}"
                command = json.dumps(tool_input, ensure_ascii=False)[:2000]
                target = ""
            approval_id = self.approvals.create(
                kind=kind,
                title=title,
                reason=str(request.get("description") or tool_input.get("description") or "")[:1000],
                command=command,
                cwd=str(self.workspace),
                target=target,
            )
            emit({"type": "status", "message": "Aguardando sua aprovação no celular..."})
            decision = self.approvals.wait(approval_id)
        if decision == "allow":
            response: dict[str, Any] = {"behavior": "allow", "updatedInput": tool_input}
        else:
            response = {"behavior": "deny", "message": "O usuário recusou pelo celular."}
        self._send(proc, {
            "type": "control_response",
            "response": {"subtype": "success", "request_id": request_id, "response": response},
        })

    # ---- conversa ----

    def stream_message(self, message: str, emit: Emit) -> str:
        if self._closing.is_set():
            raise RuntimeError("O PhoneCóde está sendo encerrado.")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("O Claude ainda está trabalhando na tarefa anterior. Espere terminar.")
        try:
            return self._turn(message, emit)
        finally:
            self._lock.release()

    def _turn(self, message: str, emit: Emit) -> str:
        proc = self._start()
        emit({"type": "status", "message": "Claude iniciou a tarefa..."})
        started = time.perf_counter()
        fragments: list[str] = []
        first_delta: float | None = None
        try:
            self._send(proc, {
                "type": "user",
                "message": {"role": "user", "content": message},
                "parent_tool_use_id": None,
                "session_id": self._session_id or "",
            })
            while True:
                event = self._read_event(proc, self.turn_timeout)
                if event is None:
                    raise RuntimeError(self._failure_text(proc))
                kind = event.get("type")
                if kind == "system" and event.get("subtype") == "init":
                    self._save_session(str(event.get("session_id") or ""))
                elif kind == "stream_event":
                    inner = event.get("event") or {}
                    delta = inner.get("delta") if isinstance(inner, dict) else None
                    if isinstance(delta, dict) and delta.get("type") == "text_delta":
                        text = delta.get("text") or ""
                        if text:
                            if first_delta is None:
                                first_delta = (time.perf_counter() - started) * 1000
                            fragments.append(text)
                            emit({"type": "delta", "text": text})
                elif kind == "assistant":
                    content = (event.get("message") or {}).get("content") or []
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            emit({"type": "status", "message": f"Claude está usando {block.get('name') or 'uma ferramenta'}..."})
                            # Separa o texto de antes e de depois da ferramenta.
                            if fragments and not fragments[-1].endswith("\n"):
                                fragments.append("\n\n")
                                emit({"type": "delta", "text": "\n\n"})
                elif kind == "control_request":
                    request = event.get("request") or {}
                    if request.get("subtype") == "can_use_tool":
                        self._answer_permission(proc, event, emit)
                    else:
                        self._send(proc, {
                            "type": "control_response",
                            "response": {"subtype": "error", "request_id": event.get("request_id"),
                                         "error": "Não suportado pelo PhoneCóde."},
                        })
                elif kind == "result":
                    self._save_session(str(event.get("session_id") or ""))
                    if event.get("is_error") or event.get("subtype") not in (None, "success"):
                        text = str(event.get("result") or event.get("subtype") or "erro desconhecido")
                        raise RuntimeError(f"O Claude não conseguiu concluir: {text[:500]}")
                    total = (time.perf_counter() - started) * 1000
                    emit({"type": "metrics", "metrics": {
                        "engine": "claude",
                        "firstDeltaMs": round(first_delta, 1) if first_delta is not None else None,
                        "turnMs": round(total, 1),
                        "recordedAt": time.time(),
                    }})
                    reply = "".join(fragments).strip()
                    return reply or str(event.get("result") or "").strip() or "O Claude concluiu a tarefa sem enviar texto."
        except Exception:
            # Não reenvia a instrução: ela pode já ter mudado arquivos. A próxima retoma a sessão.
            self._stop()
            raise

    def send_message(self, message: str) -> str:
        fragments: list[str] = []
        reply = self.stream_message(message, lambda e: fragments.append(e["text"]) if e.get("type") == "delta" else None)
        return reply or "".join(fragments).strip()

    def get_conversation_history(self) -> list[dict[str, Any]]:
        # O histórico visível fica no PhoneCóde; o Claude guarda o contexto na própria sessão.
        return []

    def delete_conversation(self) -> bool:
        with self._lock:
            self._stop()
            self._session_id = None
            try:
                self.session_file.unlink(missing_ok=True)
            except OSError:
                return False
            return True

    def switch_workspace(self, workspace: Path, thread_file: Path | None = None) -> None:
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("O Claude está executando uma tarefa. Espere terminar para trocar de pasta.")
        try:
            # A sessão continua: o Claude retoma a mesma conversa na pasta nova.
            self._stop()
            self.workspace = Path(workspace)
        finally:
            self._lock.release()

    def close(self) -> None:
        self._closing.set()
        self._stop()
