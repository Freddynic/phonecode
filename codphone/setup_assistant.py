"""Guided, least-privilege setup for the first Codex adapter.

Only fixed, allow-listed Codex commands are executed. No command, URL, path,
credential, or shell fragment supplied by the mobile client is ever executed.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from typing import Any


CODEX_INSTALLER_URL = "https://chatgpt.com/codex/install.sh"
MAX_INSTALLER_BYTES = 1_500_000
INSTALL_TIMEOUT_SECONDS = 300
LOGIN_TIMEOUT_SECONDS = 15 * 60
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
DEVICE_URL_RE = re.compile(r"https://[^\s\x1b<>\"']+", re.IGNORECASE)
DEVICE_CODE_RE = re.compile(r"(?<![A-Z0-9])([A-Z0-9]{4,6}-[A-Z0-9]{3,8}|[A-Z0-9]{8,12})(?![A-Z0-9])")


class CodexSetupError(RuntimeError):
    """A safe, user-displayable setup error."""


class CodexSetupManager:
    """Manage the fixed Codex installer and the headless device-code login.

    Installation and login are run as the current unprivileged Linux user.
    Device codes exist in memory only, are exposed only to paired clients, and
    are never written to logs or disk by this manager.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state = "idle"
        self._message = ""
        self._operation: str | None = None
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen[Any] | None = None
        self._verification_url: str | None = None
        self._user_code: str | None = None
        self._login_expires_at: int | None = None
        self._expecting_device_code = False
        self._cancel_requested = False
        self._expired_requested = False
        self._closed = False

    @staticmethod
    def _is_root() -> bool:
        return hasattr(os, "geteuid") and os.geteuid() == 0

    @staticmethod
    def _environment() -> dict[str, str]:
        env = os.environ.copy()
        home = str(Path.home())
        extra = [
            str(Path(home) / ".local" / "bin"),
            str(Path(home) / ".npm-global" / "bin"),
            str(Path(home) / ".local" / "share" / "npm" / "bin"),
            "/usr/local/bin", "/usr/bin", "/bin",
        ]
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
        env["HOME"] = home
        return env

    @classmethod
    def _codex_executable(cls) -> str | None:
        return shutil.which("codex", path=cls._environment().get("PATH"))

    @staticmethod
    def _run_status_command(executable: str, args: list[str], timeout: float = 12.0) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                [executable, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                env=CodexSetupManager._environment(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    @staticmethod
    def _auth_method(output: str) -> str | None:
        value = output.casefold()
        if "workload identity" in value:
            return "Identidade de carga de trabalho"
        if "api key configured" in value or "api key" in value and "logged in" in value:
            return "Chave de API"
        if "logged in using chatgpt" in value or "logged in using chatgpt auth tokens" in value:
            return "Conta ChatGPT"
        return "Autenticação confirmada" if output.strip() else None

    def _inspect(self) -> dict[str, Any]:
        executable = self._codex_executable()
        if executable is None:
            return {
                "installed": False,
                "version": None,
                "authenticated": False,
                "authMethod": None,
                "executableAvailable": False,
            }

        version_result = self._run_status_command(executable, ["--version"], timeout=10)
        version = None
        if version_result is not None and version_result.returncode == 0:
            version = (version_result.stdout or "").strip().splitlines()[0][:100] or None

        auth_result = self._run_status_command(executable, ["login", "status"], timeout=15)
        authenticated = bool(auth_result is not None and auth_result.returncode == 0)
        method = self._auth_method(auth_result.stdout or "") if authenticated and auth_result else None
        return {
            "installed": True,
            "version": version,
            "authenticated": authenticated,
            "authMethod": method,
            "executableAvailable": True,
        }

    @staticmethod
    def _download_installer() -> bytes:
        request = Request(
            CODEX_INSTALLER_URL,
            headers={"User-Agent": "PhoneCode-Setup/0.9.x", "Accept": "text/plain,*/*"},
        )
        try:
            with urlopen(request, timeout=30) as response:
                final_url = urlparse(response.geturl())
                if final_url.scheme != "https" or final_url.hostname != "chatgpt.com":
                    raise CodexSetupError("O endereço do instalador oficial mudou de origem. Por segurança, a instalação automática foi interrompida.")
                script = response.read(MAX_INSTALLER_BYTES + 1)
        except CodexSetupError:
            raise
        except Exception as exc:
            raise CodexSetupError("Não consegui baixar o instalador oficial do Codex. Verifique a conexão do computador e tente novamente.") from exc
        if not script or len(script) > MAX_INSTALLER_BYTES:
            raise CodexSetupError("O instalador recebido está vazio ou excede o limite de segurança.")
        if b"\x00" in script:
            raise CodexSetupError("O instalador recebido não é um script válido.")
        return script

    def status(self) -> dict[str, Any]:
        with self._lock:
            operation = self._operation
            state = self._state
            message = self._message
            verification_url = self._verification_url
            user_code = self._user_code
            expires_at = self._login_expires_at
            process = self._process

        # Don't run a second auth-status process while the login CLI is changing
        # the credential store; it could report a misleading intermediate state.
        if operation == "login" and process is not None and process.poll() is None:
            details = self._inspect_cli_only()
            authenticated = False
        else:
            details = self._inspect()
            authenticated = bool(details["authenticated"])

        expired_process = None
        with self._lock:
            if self._state == "awaiting_device_code" and expires_at and int(time.time()) >= expires_at:
                self._expired_requested = True
                self._cancel_requested = False
                expired_process = self._process
                self._state = "expired"
                self._message = "O código expirou. Inicie uma nova tentativa de autenticação."
                self._user_code = None
                self._verification_url = None
                state = self._state
                message = self._message
                user_code = None
                verification_url = None
            elif self._state in {"login_succeeded", "install_succeeded"}:
                state = self._state
                message = self._message
            elif self._state in {"installing", "login_starting", "awaiting_device_code", "failed", "cancelled", "expired"}:
                state = self._state
                message = self._message
                verification_url = self._verification_url
                user_code = self._user_code
                expires_at = self._login_expires_at

        if expired_process is not None:
            self._terminate_process(expired_process)

        if state == "login_succeeded" or (state not in {"installing", "login_starting", "awaiting_device_code", "failed", "cancelled", "expired"} and authenticated):
            state = "ready"
            message = ("Codex já está autenticado neste Linux. Não é necessário gerar código de uso único; "
                        "o código só é criado quando um novo login é iniciado.")
        elif state == "install_succeeded":
            state = "needs_auth" if details["installed"] else "failed"
            message = "Codex instalado. O próximo passo é conectar sua conta." if details["installed"] else "O instalador terminou, mas não encontrei o comando codex no PATH."
        elif state == "idle":
            if not details["installed"]:
                state = "needs_install"
                message = "O Codex CLI ainda não foi encontrado neste computador."
            elif not authenticated:
                state = "needs_auth"
                message = "O Codex está instalado, mas ainda não há uma autenticação válida."
            else:
                state = "ready"
                message = ("Codex já está autenticado neste Linux. Não é necessário gerar código de uso único; "
                        "o código só é criado quando um novo login é iniciado.")

        can_manage = not self._is_root()
        busy = operation is not None or state in {"installing", "login_starting", "awaiting_device_code"}
        return {
            **details,
            "state": state,
            "message": message,
            "operation": operation,
            "verificationUrl": verification_url if state == "awaiting_device_code" else None,
            "userCode": user_code if state == "awaiting_device_code" else None,
            "expiresAt": expires_at if state == "awaiting_device_code" else None,
            "canInstall": can_manage and not details["installed"] and not busy,
            "canLogin": can_manage and details["installed"] and not authenticated and not busy,
            "canManage": can_manage,
            "requiresNonRoot": not can_manage,
        }

    def _inspect_cli_only(self) -> dict[str, Any]:
        executable = self._codex_executable()
        if executable is None:
            return {"installed": False, "version": None, "authenticated": False, "authMethod": None, "executableAvailable": False}
        version_result = self._run_status_command(executable, ["--version"], timeout=10)
        version = (version_result.stdout or "").strip().splitlines()[0][:100] if version_result and version_result.returncode == 0 else None
        return {"installed": True, "version": version, "authenticated": False, "authMethod": None, "executableAvailable": True}

    def start_install(self, *, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise CodexSetupError("Confirme a instalação do Codex.")
        if self._is_root():
            raise CodexSetupError("Por segurança, inicie o PhoneCóde com seu usuário Linux normal, não como root.")
        if self._codex_executable() is not None:
            raise CodexSetupError("O Codex já está instalado. Atualize o status em vez de reinstalar.")
        with self._lock:
            if self._closed:
                raise CodexSetupError("O assistente de configuração está encerrando.")
            if self._operation is not None:
                raise CodexSetupError("Já existe uma operação de configuração em andamento.")
            self._operation = "install"
            self._state = "installing"
            self._message = "Baixando e executando o instalador oficial do Codex como seu usuário Linux, sem sudo..."
            self._verification_url = None
            self._user_code = None
            self._login_expires_at = None
            self._thread = threading.Thread(target=self._install_worker, name="codphone-codex-install", daemon=True)
            self._thread.start()
        return {"ok": True, "state": "installing", "message": "Instalação iniciada no computador."}

    def _install_worker(self) -> None:
        process: subprocess.Popen[Any] | None = None
        try:
            script = self._download_installer()
            process = subprocess.Popen(
                ["/bin/sh"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self._environment(),
                start_new_session=True,
            )
            with self._lock:
                self._process = process
            try:
                process.communicate(input=script, timeout=INSTALL_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                self._terminate_process(process)
                raise CodexSetupError("A instalação demorou mais que o limite. Confira a conexão e tente novamente.")
            if process.returncode != 0:
                raise CodexSetupError("O instalador oficial do Codex terminou com erro. Verifique a conexão e tente novamente pelo painel.")
            if self._codex_executable() is None:
                raise CodexSetupError("A instalação terminou, mas o comando codex não foi encontrado no PATH do usuário.")
            with self._lock:
                self._state = "install_succeeded"
                self._message = "Codex instalado. Verifique a autenticação para concluir a configuração."
        except CodexSetupError as exc:
            with self._lock:
                self._state = "failed"
                self._message = str(exc)
        except Exception:
            with self._lock:
                self._state = "failed"
                self._message = "Não foi possível concluir a instalação do Codex. Nenhuma credencial foi solicitada ao celular."
        finally:
            with self._lock:
                self._process = None
                self._operation = None

    def start_device_login(self, *, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise CodexSetupError("Confirme o início da autenticação.")
        if self._is_root():
            raise CodexSetupError("Por segurança, inicie o PhoneCóde com seu usuário Linux normal, não como root.")
        executable = self._codex_executable()
        if executable is None:
            raise CodexSetupError("Instale primeiro o Codex CLI.")
        auth_result = self._run_status_command(executable, ["login", "status"], timeout=15)
        if auth_result is not None and auth_result.returncode == 0:
            raise CodexSetupError(
                "O Codex já informa uma autenticação válida. Não iniciarei outro login: o comando de login pode limpar a credencial atual antes de concluir."
            )
        with self._lock:
            if self._closed:
                raise CodexSetupError("O assistente de configuração está encerrando.")
            if self._operation is not None:
                raise CodexSetupError("Já existe uma operação de configuração em andamento.")
            self._operation = "login"
            self._cancel_requested = False
            self._expired_requested = False
            self._state = "login_starting"
            self._message = "Solicitando um código de autorização ao Codex..."
            self._verification_url = None
            self._user_code = None
            self._login_expires_at = None
            self._thread = threading.Thread(
                target=self._login_worker,
                args=(executable,),
                name="codphone-codex-device-login",
                daemon=True,
            )
            self._thread.start()
        return {"ok": True, "state": "login_starting", "message": "Solicitação de autenticação iniciada."}

    @staticmethod
    def _safe_device_url(line: str) -> str | None:
        for match in DEVICE_URL_RE.findall(line):
            candidate = match.rstrip(".,);]}")
            parsed = urlparse(candidate)
            if parsed.scheme == "https" and parsed.hostname == "auth.openai.com" and parsed.path.rstrip("/") == "/codex/device":
                return "https://auth.openai.com/codex/device"
        return None

    def _consume_login_line(self, line: str) -> None:
        clean = ANSI_ESCAPE_RE.sub("", line).strip()
        if not clean:
            return
        lower = clean.casefold()
        with self._lock:
            url = self._safe_device_url(clean)
            if url:
                self._verification_url = url
            if "one-time code" in lower or "enter code" in lower:
                self._expecting_device_code = True
                after_marker = re.split(r"one-time code|enter code", clean, flags=re.IGNORECASE, maxsplit=1)[-1]
                code = self._extract_device_code(after_marker)
                if code:
                    self._user_code = code
            elif self._expecting_device_code and self._user_code is None:
                code = self._extract_device_code(clean)
                if code:
                    self._user_code = code
                    self._expecting_device_code = False
            if self._verification_url and self._user_code:
                self._state = "awaiting_device_code"
                self._message = "Abra a página oficial no celular e digite o código de uso único."
                self._login_expires_at = int(time.time()) + LOGIN_TIMEOUT_SECONDS

    @staticmethod
    def _extract_device_code(value: str) -> str | None:
        match = DEVICE_CODE_RE.search(value.upper())
        if not match:
            return None
        code = match.group(1)
        # Device codes are opaque and may be alphanumeric or alphabetic-only.
        # The marker and bounded format prevent unrelated CLI text being shown.
        if len(code.replace("-", "")) < 8:
            return None
        return code

    @staticmethod
    def _login_failure_message(output_hint: str) -> str:
        lower = output_hint.casefold()
        if "not enabled" in lower or "not found" in lower or "device code login is not enabled" in lower:
            return "A autenticação por código não está habilitada para esta conta ou workspace. Ative 'Device code authorization' em ChatGPT → Configurações → Segurança e tente novamente."
        if "chatgpt login is disabled" in lower or "forced_login_method" in lower:
            return "A política deste ambiente não permite login com ChatGPT. Peça ao administrador para verificar a política de autenticação do Codex."
        return "A autenticação não foi concluída. Confira a conexão do computador e tente novamente; detalhes técnicos podem estar no log privado do Codex."

    def _login_worker(self, executable: str) -> None:
        process: subprocess.Popen[str] | None = None
        safe_hint = ""
        try:
            process = subprocess.Popen(
                [executable, "login", "--device-auth"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self._environment(),
                start_new_session=True,
            )
            with self._lock:
                self._process = process
            assert process.stdout is not None
            deadline = time.monotonic() + LOGIN_TIMEOUT_SECONDS
            for line in process.stdout:
                # Never persist or print raw login output: it contains the
                # one-time user code and must stay inside this in-memory flow.
                lower = ANSI_ESCAPE_RE.sub("", line).casefold()
                if "not enabled" in lower or "chatgpt login is disabled" in lower or "forced_login_method" in lower:
                    safe_hint = lower[:500]
                self._consume_login_line(line)
                if time.monotonic() > deadline:
                    self._terminate_process(process)
                    raise CodexSetupError("O código de autorização expirou. Inicie uma nova tentativa.")
            return_code = process.wait(timeout=5)
            auth = self._inspect()
            with self._lock:
                self._user_code = None
                self._verification_url = None
                self._login_expires_at = None
                if self._cancel_requested:
                    self._state = "cancelled"
                    self._message = "Autenticação cancelada. Nenhum código permanece disponível."
                elif self._expired_requested:
                    self._state = "expired"
                    self._message = "O código expirou. Inicie uma nova tentativa de autenticação."
                elif return_code == 0 and auth["authenticated"]:
                    self._state = "login_succeeded"
                    self._message = "Conta conectada com sucesso ao Codex neste computador."
                else:
                    self._state = "failed"
                    self._message = self._login_failure_message(safe_hint)
        except CodexSetupError as exc:
            with self._lock:
                if self._cancel_requested:
                    self._state = "cancelled"
                    self._message = "Autenticação cancelada. Nenhum código permanece disponível."
                elif self._expired_requested:
                    self._state = "expired"
                    self._message = "O código expirou. Inicie uma nova tentativa de autenticação."
                else:
                    self._state = "expired" if "expirou" in str(exc).casefold() else "failed"
                    self._message = str(exc)
                self._user_code = None
                self._verification_url = None
                self._login_expires_at = None
        except Exception:
            with self._lock:
                if self._cancel_requested:
                    self._state = "cancelled"
                    self._message = "Autenticação cancelada. Nenhum código permanece disponível."
                elif self._expired_requested:
                    self._state = "expired"
                    self._message = "O código expirou. Inicie uma nova tentativa de autenticação."
                else:
                    self._state = "failed"
                    self._message = self._login_failure_message(safe_hint)
                self._user_code = None
                self._verification_url = None
                self._login_expires_at = None
        finally:
            if process is not None:
                try:
                    if process.poll() is None:
                        self._terminate_process(process)
                except Exception:
                    pass
            with self._lock:
                self._process = None
                self._operation = None
                self._expecting_device_code = False

    @staticmethod
    def _terminate_process(process: subprocess.Popen[Any]) -> None:
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            try:
                process.terminate()
            except OSError:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass

    def cancel_login(self, *, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise CodexSetupError("Confirme o cancelamento da autenticação.")
        with self._lock:
            if self._operation != "login" or self._process is None:
                raise CodexSetupError("Não existe uma autenticação em andamento.")
            process = self._process
            self._cancel_requested = True
            self._expired_requested = False
            self._state = "cancelled"
            self._message = "Autenticação cancelada. Nenhum código permanece disponível."
            self._verification_url = None
            self._user_code = None
            self._login_expires_at = None
        self._terminate_process(process)
        with self._lock:
            worker = self._thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=3)
        with self._lock:
            self._state = "cancelled"
            self._message = "Autenticação cancelada. Nenhum código permanece disponível."
            self._verification_url = None
            self._user_code = None
            self._login_expires_at = None
        return {"ok": True, "state": "cancelled"}

    def close(self) -> None:
        with self._lock:
            self._closed = True
            process = self._process
        if process is not None:
            self._terminate_process(process)
        with self._lock:
            self._verification_url = None
            self._user_code = None
            self._login_expires_at = None
