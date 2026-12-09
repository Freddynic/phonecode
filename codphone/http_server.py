"""Local HTTP application and routes for the mobile and pairing pages."""
from __future__ import annotations

import io
import ipaddress
import json
import os
import platform
import shutil
import ssl
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import threading
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .adapters.registry import AgentRegistry
from .approvals import ApprovalManager
from .notifications import NotificationHub
from .admin_config import AdminConfigError, AdminConfigStore, list_child_directories
from . import quick_actions
from .updater import UpdateError, Updater
from .remote_input import RemoteInput, RemoteInputError
from .config import Settings, thread_file_for_workspace
from .conversation import ConversationStore, ConversationStoreError
from .setup_assistant import CodexSetupManager, CodexSetupError
from .system_diagnostics import collect_system_diagnostics
from .system_dependencies import SystemPreparationManager, SystemPreparationError
from .security import PairingManager, SessionStore, SESSION_COOKIE, DEVICE_COOKIE, DEVICE_COOKIE_TTL
from .rate_limit import BoundedThreadingHTTPServer, SlidingWindowRateLimiter

WEB_DIR = Path(__file__).parent / "web"
MAX_BODY = 12_000
MAX_MESSAGE_CHARS = 8_000

# The global bucket comfortably exceeds normal polling from one phone while
# still putting a ceiling on a single LAN client. Route-specific buckets make
# sensitive operations stricter without slowing ordinary status/approval reads.
GLOBAL_RATE_POLICY = ("global", 180, 60)
RATE_POLICIES = {
    "pair": ("pair", 8, 300),
    "read_api": ("read_api", 90, 60),
    "chat": ("chat", 10, 60),
    "approval": ("approval", 30, 60),
    "device": ("device", 12, 60),
    "admin_read": ("admin_read", 30, 60),
    "admin_change": ("admin_change", 5, 300),
    "agent_setup_read": ("agent_setup_read", 20, 60),
    "agent_setup_change": ("agent_setup_change", 6, 300),
    # Touchpad: o celular manda movimentos várias vezes por segundo.
    "remote": ("remote", 3600, 60),
}




def run_quick_action(message: str) -> str | None:
    """Abre sites e links no computador sem passar pelo Codex. None = não é um pedido desses."""
    action = quick_actions.match(message)
    if action is None:
        return None
    try:
        quick_actions.open_url(action.url)
    except quick_actions.QuickActionError as exc:
        return str(exc)
    return f"Pronto: abri {action.label} no computador."

def _system_memory_mb() -> dict[str, int | None]:
    """Read memory totals from procfs without requiring psutil."""
    values: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            key, separator, remainder = line.partition(":")
            if not separator:
                continue
            first = remainder.strip().split(maxsplit=1)[0]
            if key in {"MemTotal", "MemAvailable"}:
                values[key] = max(0, int(first) // 1024)
    except (OSError, ValueError, IndexError):
        return {"totalMb": None, "availableMb": None}
    return {
        "totalMb": values.get("MemTotal"),
        "availableMb": values.get("MemAvailable"),
    }


def _linux_distribution_name() -> str:
    """Return the friendly OS name without executing shell commands."""
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.partition("=")[2].strip().strip('"')[:120]
    except OSError:
        pass
    return platform.system() or "Linux"


def create_handler(
    settings: Settings,
    pairing: PairingManager,
    sessions: SessionStore,
    agents: AgentRegistry,
    approvals: ApprovalManager,
    conversation_store: ConversationStore | None = None,
    admin_config_store: AdminConfigStore | None = None,
    shutdown_event: threading.Event | None = None,
    started_at: float | None = None,
    setup_manager: CodexSetupManager | None = None,
    system_preparation_manager: SystemPreparationManager | None = None,
    notification_hub: NotificationHub | None = None,
    updater: Updater | None = None,
    remote_input: RemoteInput | None = None,
):
    conversation_store = conversation_store or ConversationStore(settings.base_dir / "conversation_history.json")
    admin_config_store = admin_config_store or AdminConfigStore(
        settings.admin_config_file or settings.base_dir / "server_config.json", settings.base_dir
    )
    def active_workspace() -> Path:
        """Folder the agent is using right now (it can change without a restart)."""
        agent_workspace = getattr(agents.active, "workspace", None)
        return Path(agent_workspace) if agent_workspace else settings.workspace

    hub = notification_hub or NotificationHub()

    def folder_label() -> str:
        name = active_workspace().name
        return f"“{name}”" if name else "a pasta de trabalho"

    approvals.on_created = lambda item: hub.publish(
        "approval", "O Codex pede autorização", "Abra o PhoneCóde para aprovar ou recusar."
    )
    server_started_at = started_at if started_at is not None else time.monotonic()
    setup_manager = setup_manager or CodexSetupManager()
    system_preparation_manager = system_preparation_manager or SystemPreparationManager()
    conversation_lock = threading.RLock()

    def codex_busy() -> bool:
        if conversation_lock.acquire(blocking=False):
            conversation_lock.release()
            return False
        return True

    updater = updater or Updater(settings.base_dir / "update_state.json")
    updater.is_busy = codex_busy
    remote_input = remote_input or RemoteInput(settings.base_dir / "remote_input.json")
    expected_host = f"{settings.host}:{settings.port}"
    expected_origin = f"https://{expected_host}"
    pairing_url_base = f"https://{expected_host}/pair#"

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"PhoneCode/{__version__}"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Deliberately do not log cookies, one-time pairing codes or message bodies.
            print(f"[{self.log_date_time_string()}] {self.client_address[0]} {fmt % args}")

        def log_request(self, code: Any = "-", size: Any = "-") -> None:
            # Pedidos que deram certo não poluem o terminal (o touchpad manda dezenas por segundo).
            # Erros continuam aparecendo. PHONECODE_LOG_REQUESTS=1 mostra tudo.
            try:
                status = int(getattr(code, "value", code))
            except (TypeError, ValueError):
                status = 0
            if status and status < 400 and os.environ.get("PHONECODE_LOG_REQUESTS", "") != "1":
                return
            super().log_request(code, size)

        def _local_and_same_origin(self) -> bool:
            try:
                remote = ipaddress.ip_address(self.client_address[0])
            except ValueError:
                return False
            if remote not in settings.network or self.headers.get("Host", "") != expected_host:
                return False
            origin = self.headers.get("Origin")
            return not origin or origin == expected_origin

        def _server_local_request(self) -> bool:
            """Allow delivery of the pairing secret only to the host itself.

            The actual desktop screen reads a 0600 local SVG file, and the
            headless flow prints the URL only to an interactive TTY. These
            legacy HTTP endpoints are retained for local display compatibility,
            but must never disclose the secret to another LAN client.
            """
            try:
                remote = ipaddress.ip_address(self.client_address[0])
                host = ipaddress.ip_address(settings.host)
            except ValueError:
                return False
            return remote == host

        def _authorized(self) -> bool:
            return sessions.is_valid(self.headers.get("Cookie", ""))

        def _rate_limit(self, method: str, path: str) -> bool:
            policies = [GLOBAL_RATE_POLICY]
            if method == "POST" and path == "/api/remote/events":
                policies = [RATE_POLICIES["remote"]]
            elif method == "POST" and path == "/api/pair":
                policies.append(RATE_POLICIES["pair"])
            elif method == "POST" and path in {"/api/chat", "/api/chat/stream"}:
                policies.append(RATE_POLICIES["chat"])
            elif method == "POST" and path.startswith("/api/approvals/"):
                policies.append(RATE_POLICIES["approval"])
            elif method == "POST" and path in {"/api/devices/revoke", "/api/devices/revoke-self", "/api/conversation/end"}:
                policies.append(RATE_POLICIES["device"])
            elif method == "POST" and path in {"/api/admin/workspace", "/api/admin/shutdown", "/api/admin/dependencies/prepare", "/api/admin/update", "/api/agents/select", "/api/remote/enable"}:
                policies.append(RATE_POLICIES["admin_change"])
            elif method == "POST" and path.startswith("/api/setup/codex/"):
                policies.append(RATE_POLICIES["agent_setup_change"])
            elif method == "GET" and path in {"/api/status", "/api/approvals", "/api/devices", "/api/conversation"}:
                policies.append(RATE_POLICIES["read_api"])
            elif method == "GET" and path == "/api/setup/codex":
                policies.append(RATE_POLICIES["agent_setup_read"])
            elif method == "GET" and path.startswith("/api/admin/"):
                policies.append(RATE_POLICIES["admin_read"])

            try:
                client = ipaddress.ip_address(self.client_address[0]).compressed
            except ValueError:
                client = str(self.client_address[0])[:64]
            decision = self.server.rate_limiter.allow(client, policies)
            if decision.allowed:
                return True
            self._json(
                429,
                {"error": "Muitas solicitações em pouco tempo. Aguarde antes de tentar novamente."},
                {
                    "Retry-After": str(decision.retry_after),
                    "X-RateLimit-Limit": str(decision.limit),
                    "X-RateLimit-Remaining": "0",
                    "Connection": "close",
                },
            )
            # A rejected POST may still have an unread body. Close rather than
            # letting those bytes be interpreted as a subsequent HTTP request.
            self.close_connection = True
            return False

        def _json(
            self,
            status: int,
            data: dict[str, Any],
            headers: dict[str, str] | list[tuple[str, str]] | None = None,
        ) -> None:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            if headers:
                header_items = headers.items() if isinstance(headers, dict) else headers
                for key, value in header_items:
                    self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)

        def _html(self, filename: str) -> None:
            payload = (WEB_DIR / filename).read_bytes()
            payload = payload.replace(b"{{APP_VERSION}}", __version__.encode("ascii"))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(payload)

        def _static(self, filename: str, content_type: str) -> None:
            payload = (WEB_DIR / filename).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def _read_body(self) -> dict[str, Any] | None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > MAX_BODY:
                    self._json(413, {"error": "Tamanho da solicitação inválido."})
                    return None
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    self._json(400, {"error": "Solicitação inválida."})
                    return None
                return data
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "Não foi possível ler a solicitação."})
                return None

        def do_GET(self) -> None:
            if not self._local_and_same_origin():
                self.send_error(403, "Acesso permitido somente pela rede local configurada.")
                return
            path = urlsplit(self.path).path
            if not self._rate_limit("GET", path):
                return
            if path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            elif path in ("/i18n/en.json", "/i18n/es.json"):
                # Traduções da página (públicas, sem dados do usuário).
                self._static(path[1:], "application/json; charset=utf-8")
            elif path == "/manifest.webmanifest":
                self._static("manifest.webmanifest", "application/manifest+json; charset=utf-8")
            elif path in {"/icon-192.png", "/icon-512.png"}:
                self._static(path[1:], "image/png")
            elif path == "/":
                self._html("mobile.html")
            elif path in {"/pair", "/paring"}:
                # Accept the spelling observed from some camera/QR handoffs.
                self._html("pair.html")
            elif path == "/pairing":
                self._html("desktop_pairing.html")
            elif path == "/terms":
                self._html("terms.html")
            elif path == "/privacy":
                self._html("privacy.html")
            elif path == "/license":
                self._html("license.html")
            elif path == "/api/pairing-info":
                if not self._server_local_request():
                    self.send_error(403, "O segredo de pareamento só pode ser consultado no próprio computador.")
                    return
                code = pairing.current_code()
                self._json(200, {"url": pairing_url_base + code, "expiresIn": pairing.ttl_seconds})
            elif path == "/api/pairing-qr.svg":
                if not self._server_local_request():
                    self.send_error(403, "O QR secreto só pode ser consultado no próprio computador.")
                    return
                self._send_qr()
            elif path == "/api/status":
                if not self._authorized():
                    self._json(401, {"error": "Este celular ainda não foi pareado."})
                    return
                active_agent = agents.active
                if active_agent is None:
                    self._json(503, {"error": "Nenhum agente está registrado no PhoneCóde."})
                    return
                active_status = active_agent.status()
                self._json(200, {
                    "ok": True,
                    "workspace": str(active_workspace()),
                    "agent": {
                        "id": active_agent.agent_id,
                        "name": active_agent.display_name,
                        "status": active_status,
                    },
                    "agents": agents.describe(),
                    # Compatibility field consumed by the current mobile UI.
                    # It can be removed only after a client API migration.
                    "codex": active_status,
                })
            elif path == "/api/setup/codex":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                try:
                    self._json(200, setup_manager.status())
                except Exception:
                    self._json(500, {"error": "Não foi possível consultar a configuração do Codex."})
            elif path == "/api/admin/diagnostics":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                try:
                    report = collect_system_diagnostics(
                        base_dir=settings.base_dir, workspace=active_workspace()
                    )
                    report["preparation"] = system_preparation_manager.status()
                    self._json(200, report)
                except Exception:
                    self._json(500, {"error": "Não foi possível concluir o diagnóstico local."})
            elif path == "/api/admin/update":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                self._json(200, updater.status())
            elif path == "/api/remote/status":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                self._json(200, remote_input.status())
            elif path == "/api/admin/dependencies":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                self._json(200, system_preparation_manager.status())
            elif path == "/api/admin/overview":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                active_agent = agents.active
                agent_status = active_agent.status() if active_agent is not None else {"available": False, "message": "Nenhum agente registrado."}
                try:
                    saved_workspace = admin_config_store.workspace()
                    config_error = None
                except AdminConfigError as exc:
                    saved_workspace = None
                    config_error = str(exc)
                try:
                    disk_free_mb = shutil.disk_usage(settings.base_dir).free // (1024 * 1024)
                except OSError:
                    disk_free_mb = None
                memory = _system_memory_mb()
                distro = _linux_distribution_name()
                self._json(200, {
                    "version": __version__,
                    "mode": "headless" if settings.headless else "desktop",
                    "server": {
                        "host": settings.host,
                        "network": str(settings.network),
                        "httpsPort": settings.port,
                        "setupPort": settings.setup_port,
                        "uptimeSeconds": max(0, int(time.monotonic() - server_started_at)),
                    },
                    "system": {
                        "distribution": distro,
                        "release": platform.release()[:120],
                        "architecture": platform.machine()[:64],
                        "python": platform.python_version(),
                        "cpuCount": os.cpu_count(),
                        "memory": memory,
                        "diskFreeMb": disk_free_mb,
                    },
                    "workspace": {
                        "active": str(active_workspace()),
                        "nextStartup": str(saved_workspace or (settings.base_dir / "workspace")),
                        "default": str(settings.base_dir / "workspace"),
                        "requiresRestart": (saved_workspace or (settings.base_dir / "workspace")) != active_workspace(),
                        "configError": config_error,
                    },
                    "agent": {
                        "id": active_agent.agent_id if active_agent is not None else None,
                        "name": active_agent.display_name if active_agent is not None else None,
                        "status": agent_status,
                        "registered": active_agent is not None,
                    },
                    "agents": agents.describe(),
                    "pairedDevices": len(sessions.list_devices(self.headers.get("Cookie", ""))),
                    "automaticStartup": False,
                })
            elif path == "/api/admin/directories":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=False)
                requested_path = query.get("path", [str(Path.home())])[0]
                try:
                    listing = list_child_directories(
                        requested_path, excluded_paths=(settings.base_dir,)
                    )
                except AdminConfigError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                # Lets the phone enable "use this folder" only where saving would succeed.
                try:
                    admin_config_store._validate_directory(listing["current"])
                    listing["canChoose"] = True
                except AdminConfigError:
                    listing["canChoose"] = False
                self._json(200, listing)
            elif path == "/api/events":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                query = parse_qs(urlsplit(self.path).query)
                try:
                    after = int(query.get("after", ["-1"])[0])
                    wait = float(query.get("wait", ["25"])[0])
                except ValueError:
                    self._json(400, {"error": "Parâmetros inválidos."})
                    return
                seq, events = hub.wait_after(after, wait)
                self._json(200, {"seq": seq, "events": events})
            elif path == "/api/approvals":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                self._json(200, {"approvals": approvals.list_pending()})
            elif path == "/api/devices":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                self._json(200, {"devices": sessions.list_devices(self.headers.get("Cookie", ""))})
            elif path == "/api/conversation":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                try:
                    with conversation_lock:
                        snapshot = conversation_store.snapshot()
                        # Import the existing 0.9.0 Codex thread on first use.
                        if not snapshot["messages"]:
                            active_agent = agents.active
                            if active_agent is not None:
                                history = active_agent.get_conversation_history()
                                if history:
                                    snapshot = conversation_store.replace(history)
                        self._json(200, snapshot)
                except ConversationStoreError as exc:
                    self._json(500, {"error": str(exc)})
                except Exception as exc:
                    self._json(502, {"error": "Não foi possível recuperar o histórico do agente.", "detail": str(exc)[:500]})
            else:
                self.send_error(404)

        def _send_qr(self) -> None:
            try:
                import qrcode
                from qrcode.image.svg import SvgPathImage
                code = pairing.current_code()
                qr = qrcode.QRCode(
                    version=None,
                    error_correction=qrcode.constants.ERROR_CORRECT_M,
                    box_size=9,
                    border=4,
                )
                qr.add_data(pairing_url_base + pairing.link_fragment(code))
                qr.make(fit=True)
                image = qr.make_image(image_factory=SvgPathImage)
                output = io.BytesIO()
                image.save(output)
                payload = output.getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(payload)
            except ImportError:
                self._json(503, {"error": "Biblioteca QR ausente. Instale python3-qrcode."})

        def _stream_events(self, message: str) -> None:
            """Stream newline-delimited JSON events over one HTTP response."""
            # Prevent a disconnected or stalled phone from blocking shutdown forever.
            self.connection.settimeout(15.0)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            disconnected = False
            stream_finished = threading.Event()
            write_lock = threading.Lock()

            def emit(event: dict[str, Any]) -> None:
                nonlocal disconnected
                with write_lock:
                    if disconnected or stream_finished.is_set():
                        return
                    payload = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
                    frame = f"{len(payload):X}\r\n".encode("ascii") + payload + b"\r\n"
                    try:
                        self.wfile.write(frame)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        # Let Codex finish even if the phone closes the page.
                        # The next mobile request can continue the same session.
                        disconnected = True

            def keep_stream_alive() -> None:
                # Mobile browsers and intermediaries may drop an otherwise valid
                # fetch stream while Codex is starting or thinking silently.
                while not stream_finished.wait(5.0):
                    emit({"type": "heartbeat"})
                    if disconnected:
                        return

            heartbeat_thread = threading.Thread(
                target=keep_stream_alive,
                name="phonecode-stream-heartbeat",
                daemon=True,
            )
            heartbeat_thread.start()

            try:
                with conversation_lock:
                    quick = run_quick_action(message)
                    if quick is not None:
                        # Pedido simples (abrir site/link): o PhoneCóde faz sozinho, sem o Codex.
                        conversation_store.append("user", message)
                        emit({"type": "delta", "text": quick})
                        conversation_store.append("assistant", quick)
                        emit({"type": "done"})
                        return
                    active_agent = agents.active
                    if active_agent is None:
                        raise RuntimeError("Nenhum agente está registrado no PhoneCóde.")
                    conversation_store.append("user", message)
                    assistant_fragments: list[str] = []

                    def capture(event: dict[str, Any]) -> None:
                        if event.get("type") == "delta" and isinstance(event.get("text"), str):
                            assistant_fragments.append(event["text"])
                        emit(event)

                    emit({"type": "status", "message": f"Preparando {active_agent.display_name}..."})
                    reply = active_agent.stream_message(message, capture)
                    assistant_text = "".join(assistant_fragments).strip()
                    if not assistant_text and isinstance(reply, str):
                        assistant_text = reply.strip()
                    if assistant_text:
                        conversation_store.append("assistant", assistant_text)
                    emit({"type": "done"})
                hub.publish("done", "O Codex terminou", f"A tarefa em {folder_label()} foi concluída.")
            except Exception as exc:
                # Keep a visible partial answer if the adapter emitted text
                # before a failure. The user prompt remains in local history.
                try:
                    if 'assistant_fragments' in locals():
                        partial = "".join(assistant_fragments).strip()
                        if partial:
                            conversation_store.append("assistant", partial, status="partial")
                except ConversationStoreError:
                    pass
                emit({"type": "error", "message": str(exc)[:1000]})
                hub.publish("error", "O Codex parou com um erro", "Abra o PhoneCóde para ver o que aconteceu.")
            finally:
                stream_finished.set()
                heartbeat_thread.join(timeout=1.0)
                if not disconnected:
                    try:
                        with write_lock:
                            self.wfile.write(b"0\r\n\r\n")
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if not self._local_and_same_origin():
                self.send_error(403, "Acesso permitido somente pela rede local configurada.")
                return
            if not self._rate_limit("POST", path):
                return
            data = self._read_body()
            if data is None:
                return

            if path.startswith("/api/setup/codex/"):
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                if data.get("confirm") is not True:
                    self._json(400, {"error": "Confirme esta operação no celular."})
                    return
                try:
                    if path == "/api/setup/codex/install":
                        result = setup_manager.start_install(confirmed=True)
                    elif path == "/api/setup/codex/login":
                        result = setup_manager.start_device_login(confirmed=True)
                    elif path == "/api/setup/codex/login/cancel":
                        result = setup_manager.cancel_login(confirmed=True)
                    else:
                        self._json(404, {"error": "Ação de configuração não encontrada."})
                        return
                    self._json(202, result)
                except CodexSetupError as exc:
                    self._json(409, {"error": str(exc)})
                except Exception:
                    self._json(500, {"error": "Não foi possível executar a configuração do Codex."})
                return

            if path == "/api/admin/dependencies/prepare":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                if data.get("confirm") is not True:
                    self._json(400, {"error": "Confirme a preparação das dependências."})
                    return
                try:
                    result = system_preparation_manager.start(confirmed=True)
                    status = 202 if result.get("state") in {"checking_privileges", "updating", "installing"} else 200
                    self._json(status, result)
                except SystemPreparationError as exc:
                    self._json(409, {"error": str(exc)})
                except Exception:
                    self._json(500, {"error": "Não foi possível preparar as dependências do Linux."})
                return

            if path == "/api/admin/workspace":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                apply_now = data.get("apply") is True
                default_workspace = settings.base_dir / "workspace"
                reset = data.get("reset") is True
                if reset:
                    target = default_workspace
                else:
                    requested_workspace = data.get("workspace")
                    if not isinstance(requested_workspace, str):
                        self._json(400, {"error": "Escolha uma pasta de trabalho."})
                        return
                    try:
                        target = admin_config_store._validate_directory(requested_workspace)
                    except AdminConfigError as exc:
                        self._json(400, {"error": str(exc)})
                        return
                    except OSError:
                        self._json(500, {"error": "Não foi possível verificar essa pasta."})
                        return

                applied = False
                if apply_now:
                    switch = getattr(agents.active, "switch_workspace", None)
                    if switch is None:
                        self._json(409, {"error": "O agente ativo não permite trocar de pasta sem reiniciar."})
                        return
                    try:
                        target.mkdir(parents=True, exist_ok=True)
                        # Switch first: it refuses while a task is running, and then
                        # nothing is saved, so the screen and the config never disagree.
                        switch(target, thread_file_for_workspace(settings, target))
                        # Os outros agentes acompanham a pasta, para trocar de agente sem surpresa.
                        for other in agents.all():
                            if other is not agents.active:
                                other_switch = getattr(other, "switch_workspace", None)
                                if other_switch is not None:
                                    try:
                                        other_switch(target, thread_file_for_workspace(settings, target))
                                    except Exception:
                                        pass
                    except RuntimeError as exc:
                        self._json(409, {"error": str(exc)})
                        return
                    except OSError:
                        self._json(500, {"error": "Não foi possível preparar essa pasta."})
                        return
                    applied = True

                try:
                    if reset:
                        admin_config_store.clear_workspace()
                        saved_workspace = default_workspace
                    else:
                        saved_workspace = admin_config_store.save_workspace(str(target))
                except (AdminConfigError, OSError):
                    message = (
                        "A pasta foi trocada agora, mas não foi possível salvá-la para as próximas inicializações."
                        if applied else "Não foi possível salvar a configuração do servidor."
                    )
                    self._json(500, {"error": message})
                    return
                self._json(200, {
                    "ok": True,
                    "applied": applied,
                    "activeWorkspace": str(active_workspace()),
                    "nextStartupWorkspace": str(saved_workspace),
                    "requiresRestart": saved_workspace != active_workspace(),
                })
                return

            if path == "/api/remote/events":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                try:
                    remote_input.handle(data.get("events"))
                except RemoteInputError as exc:
                    self._json(409, {"error": str(exc)})
                    return
                self._json(200, {"ok": True})
                return

            if path == "/api/remote/enable":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                value = data.get("enabled")
                if not isinstance(value, bool):
                    self._json(400, {"error": "Valor inválido."})
                    return
                remote_input.set_enabled(value)
                print(f"[controle] Mouse e teclado pelo celular: {'ligado' if value else 'desligado'}.", flush=True)
                self._json(200, remote_input.status())
                return

            if path == "/api/agents/select":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                agent_id = data.get("agent")
                chosen = agents.get(agent_id) if isinstance(agent_id, str) else None
                if chosen is None:
                    self._json(400, {"error": "Agente desconhecido."})
                    return
                if codex_busy():
                    self._json(409, {"error": "Espere a tarefa atual terminar para trocar de agente."})
                    return
                chosen_status = chosen.status()
                if not chosen_status.get("available", True):
                    self._json(409, {"error": chosen_status.get("message") or f"O {chosen.display_name} não está disponível."})
                    return
                current = getattr(agents.active, "workspace", None)
                switch = getattr(chosen, "switch_workspace", None)
                if current is not None and switch is not None and getattr(chosen, "workspace", None) != current:
                    try:
                        switch(Path(current), thread_file_for_workspace(settings, Path(current)))
                    except RuntimeError as exc:
                        self._json(409, {"error": str(exc)})
                        return
                agents.select(chosen.agent_id)
                try:
                    (settings.base_dir / "agent.txt").write_text(chosen.agent_id, encoding="utf-8")
                except OSError:
                    pass
                self._json(200, {"ok": True, "agent": chosen.agent_id, "agents": agents.describe()})
                return

            if path == "/api/admin/update":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                action = data.get("action")
                if action == "check":
                    self._json(200, updater.check())
                    return
                if action == "apply":
                    try:
                        updater.start()
                    except UpdateError as exc:
                        self._json(409, {"error": str(exc)})
                        return
                    self._json(202, updater.status())
                    return
                self._json(400, {"error": "Ação de atualização inválida."})
                return

            if path == "/api/admin/shutdown":
                if not self._authorized():
                    self._json(401, {"error": "Sessão não autorizada."})
                    return
                if data.get("confirm") is not True:
                    self._json(400, {"error": "Confirme o encerramento do servidor."})
                    return
                if shutdown_event is None:
                    self._json(503, {"error": "O encerramento remoto não está disponível nesta execução."})
                    return
                approvals.cancel_all()
                self._json(202, {
                    "ok": True,
                    "stopping": True,
                    "sessionsPreserved": True,
                    "message": "O servidor está encerrando. Ele não será iniciado automaticamente.",
                })
                shutdown_event.set()
                return

            if path == "/api/pair":
                candidate = data.get("code", "")
                if not isinstance(candidate, str) or not candidate or len(candidate) > 200:
                    self._json(400, {"error": "Código de pareamento inválido."})
                    return
                one_time_code = pairing.consume(candidate)
                if not one_time_code:
                    self._json(403, {"error": "QR expirado ou já utilizado. Escaneie o código atualizado."})
                    return
                requested_name = data.get("deviceName", "Meu celular")
                if not isinstance(requested_name, str):
                    requested_name = "Meu celular"
                session_token, device_token = sessions.create_paired_device(
                    requested_name,
                    self.headers.get("User-Agent", ""),
                    sessions.parse_device_cookie(self.headers.get("Cookie", "")),
                    sessions.parse_session_cookie(self.headers.get("Cookie", "")),
                )
                session_cookie = (
                    f"{SESSION_COOKIE}={session_token}; Path=/; HttpOnly; "
                    "Secure; SameSite=Strict; Max-Age=2592000"
                )
                device_cookie = (
                    f"{DEVICE_COOKIE}={device_token}; Path=/; HttpOnly; "
                    f"Secure; SameSite=Strict; Max-Age={DEVICE_COOKIE_TTL}"
                )
                self._json(200, {"ok": True}, [
                    ("Set-Cookie", session_cookie),
                    ("Set-Cookie", device_cookie),
                ])
                return

            if path == "/api/conversation/end":
                if not self._authorized():
                    self._json(401, {"error": "Sua sessão expirou. Pareie o celular novamente."})
                    return
                with conversation_lock:
                    active_agent = agents.active
                    if active_agent is None:
                        self._json(503, {"error": "Nenhum agente está registrado para encerrar a conversa."})
                        return
                    try:
                        deleted = active_agent.delete_conversation()
                        if deleted is not True:
                            raise RuntimeError("O agente não confirmou a exclusão da conversa.")
                    except Exception as exc:
                        self._json(502, {
                            "error": "O agente não confirmou a exclusão da conversa. O histórico e as sessões foram mantidos para que você possa tentar novamente.",
                            "detail": str(exc)[:500],
                        })
                        return
                    try:
                        conversation_store.clear()
                    except ConversationStoreError as exc:
                        self._json(500, {
                            "error": "O agente excluiu a conversa, mas o histórico local do PhoneCóde não pôde ser removido. A sessão continua ativa para permitir nova tentativa.",
                            "detail": str(exc)[:500],
                        })
                        return
                    revoked_count = sessions.revoke_all()
                    approvals.cancel_all()
                    pairing.rotate()
                    expired_cookies = [
                        ("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0"),
                        ("Set-Cookie", f"{DEVICE_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0"),
                    ]
                    self._json(200, {
                        "ok": True,
                        "conversationDeleted": True,
                        "historyCleared": True,
                        "sessionsRevoked": revoked_count,
                    }, expired_cookies)
                return

            if path.startswith("/api/approvals/"):
                if not self._authorized():
                    self._json(401, {"error": "Sua sessão expirou. Pareie o celular novamente."})
                    return
                approval_id = path.rsplit("/", 1)[-1]
                decision = data.get("decision")
                if not approval_id or decision not in {"allow", "deny"}:
                    self._json(400, {"error": "Decisão de aprovação inválida."})
                    return
                if not approvals.resolve(approval_id, decision):
                    self._json(404, {"error": "Esta solicitação já expirou ou foi respondida."})
                    return
                self._json(200, {"ok": True})
                return

            if path == "/api/devices/revoke-self":
                if not self._authorized():
                    self._json(401, {"error": "Sua sessão expirou. Pareie o celular novamente."})
                    return
                if not sessions.revoke_cookie(self.headers.get("Cookie", "")):
                    self._json(404, {"error": "Esta sessão já foi desconectada."})
                    return
                pairing.rotate()
                expired_cookie = (
                    f"{SESSION_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0"
                )
                self._json(200, {"ok": True}, {"Set-Cookie": expired_cookie})
                return

            if path == "/api/devices/revoke":
                if not self._authorized():
                    self._json(401, {"error": "Sua sessão expirou. Pareie o celular novamente."})
                    return
                device_id = data.get("deviceId", "")
                if not isinstance(device_id, str) or not device_id:
                    self._json(400, {"error": "Dispositivo inválido."})
                    return
                current_id = sessions.current_device_id(self.headers.get("Cookie", ""))
                if device_id == current_id:
                    self._json(400, {"error": "Use outro dispositivo autorizado para revogar esta sessão."})
                    return
                if not sessions.revoke_device(device_id):
                    self._json(404, {"error": "Dispositivo não encontrado ou já revogado."})
                    return
                pairing.rotate()
                self._json(200, {"ok": True})
                return

            if path in {"/api/chat", "/api/chat/stream"}:
                if not self._authorized():
                    self._json(401, {"error": "Sua sessão expirou. Pareie o celular novamente."})
                    return
                message = data.get("message", "")
                if not isinstance(message, str) or not message.strip():
                    self._json(400, {"error": "Escreva uma instrução."})
                    return
                if len(message) > MAX_MESSAGE_CHARS:
                    self._json(413, {"error": "A instrução é longa demais (limite de 8.000 caracteres)."})
                    return
                if path == "/api/chat/stream":
                    self._stream_events(message.strip())
                    return
                try:
                    with conversation_lock:
                        quick = run_quick_action(message.strip())
                        if quick is not None:
                            conversation_store.append("user", message.strip())
                            conversation_store.append("assistant", quick)
                            self._json(200, {"reply": quick})
                            return
                        active_agent = agents.active
                        if active_agent is None:
                            raise RuntimeError("Nenhum agente está registrado no PhoneCóde.")
                        conversation_store.append("user", message.strip())
                        reply = active_agent.send_message(message.strip())
                        if isinstance(reply, str) and reply.strip():
                            conversation_store.append("assistant", reply.strip())
                    self._json(200, {"reply": reply})
                except Exception as exc:
                    self._json(500, {"error": str(exc)[:1000]})
                return

            self.send_error(404)

    return Handler


def build_server(
    settings: Settings,
    pairing: PairingManager,
    sessions: SessionStore,
    agents: AgentRegistry,
    approvals: ApprovalManager,
    tls_context: ssl.SSLContext,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    conversation_store: ConversationStore | None = None,
    admin_config_store: AdminConfigStore | None = None,
    shutdown_event: threading.Event | None = None,
    started_at: float | None = None,
    setup_manager: CodexSetupManager | None = None,
    system_preparation_manager: SystemPreparationManager | None = None,
    notification_hub: NotificationHub | None = None,
    updater: Updater | None = None,
) -> BoundedThreadingHTTPServer:
    system_preparation_manager = system_preparation_manager or SystemPreparationManager()
    updater = updater or Updater(
        settings.base_dir / "update_state.json",
        request_restart=shutdown_event.set if shutdown_event is not None else None,
    )
    handler = create_handler(
        settings, pairing, sessions, agents, approvals, conversation_store,
        admin_config_store, shutdown_event, started_at,
        setup_manager, system_preparation_manager, notification_hub, updater,
    )
    server = BoundedThreadingHTTPServer((settings.host, settings.port), handler, max_concurrent=32)
    server.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
    server.system_preparation_manager = system_preparation_manager
    server.updater = updater
    server.daemon_threads = True
    server.socket = tls_context.wrap_socket(server.socket, server_side=True)
    return server
