from __future__ import annotations

import http.client
import json
import socket
import ssl
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone import __version__
from codphone.approvals import ApprovalManager
from codphone.config import Settings
from codphone.admin_config import AdminConfigStore
from codphone.conversation import ConversationStore
from codphone.http_server import build_server
from codphone.adapters.registry import AgentRegistry
from codphone.bootstrap_server import build_bootstrap_server
from codphone.tls import TLSCertificateManager
from codphone.security import PairingManager, SessionStore, SESSION_COOKIE, DEVICE_COOKIE


class FakeCodex:
    agent_id = "codex"
    display_name = "OpenAI Codex (teste)"

    def __init__(self):
        self.messages = []
        self.deleted = False
        self.history = []
        self.workspace = None
        self.switches = []
        self.busy = False

    def switch_workspace(self, workspace, thread_file):
        if self.busy:
            raise RuntimeError("O Codex está executando uma tarefa. Espere terminar para trocar de pasta.")
        self.switches.append((workspace, thread_file))
        self.workspace = workspace

    def status(self):
        return {"available": True, "message": None}

    def get_conversation_history(self):
        return list(self.history)

    def delete_conversation(self):
        self.deleted = True
        return True

    def close(self):
        return None

    def send_message(self, message: str) -> str:
        self.messages.append(message)
        return f"Recebi: {message}"

    def stream_message(self, message: str, emit):
        emit({"type": "delta", "text": f"Recebi: {message}"})
        return f"Recebi: {message}"


class FakeSystemPreparationManager:
    def status(self):
        return {"state": "idle", "message": "Ainda não executado.", "busy": False}

    def start(self, *, confirmed):
        if not confirmed:
            raise RuntimeError("confirmation required")
        return {"ok": True, "state": "checking_privileges", "message": "Preparação iniciada."}

    def close(self):
        return None


class FakeSetupManager:
    def status(self):
        return {
            "installed": False, "version": None, "authenticated": False,
            "authMethod": None, "executableAvailable": False,
            "state": "needs_install", "message": "Codex CLI ausente.",
            "operation": None, "verificationUrl": None, "userCode": None,
            "expiresAt": None, "canInstall": True, "canLogin": False,
            "canManage": True, "requiresNonRoot": False,
        }

    def start_install(self, *, confirmed):
        if not confirmed:
            raise RuntimeError("confirmation required")
        return {"ok": True, "state": "installing", "message": "Instalação iniciada."}

    def start_device_login(self, *, confirmed):
        return {"ok": True, "state": "login_starting", "message": "Autenticação iniciada."}

    def cancel_login(self, *, confirmed):
        return {"ok": True, "state": "cancelled"}



class HttpServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.settings = Settings(
            host="127.0.0.1",
            port=port,
            network=__import__("ipaddress").ip_network("127.0.0.0/8"),
            base_dir=base,
            workspace=base / "workspace",
            thread_file=base / "thread_id.txt",
            session_file=base / "sessions.json",
        )
        self.pairing = PairingManager(60)
        self.sessions = SessionStore(self.settings.session_file, 60)
        self.codex = FakeCodex()
        self.codex.workspace = base / "workspace"
        self.approvals = ApprovalManager(timeout_seconds=5)
        self.tls_manager = TLSCertificateManager(self.settings)
        self.material = self.tls_manager.ensure(self.settings.host)
        self.tls_context = self.tls_manager.build_context(self.material)
        self.agents = AgentRegistry([self.codex])
        self.conversation_store = ConversationStore(base / "conversation_history.json")
        self.admin_config_store = AdminConfigStore(base / "server_config.json", base)
        self.shutdown_event = threading.Event()
        self.setup_manager = FakeSetupManager()
        self.server = build_server(
            self.settings, self.pairing, self.sessions, self.agents, self.approvals, self.tls_context,
            conversation_store=self.conversation_store,
            admin_config_store=self.admin_config_store,
            shutdown_event=self.shutdown_event,
            setup_manager=self.setup_manager,
            system_preparation_manager=FakeSystemPreparationManager(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        with socket.socket() as setup_sock:
            setup_sock.bind(("127.0.0.1", 0))
            self.settings = self.settings.__class__(
                **{**self.settings.__dict__, "setup_port": setup_sock.getsockname()[1]}
            )
        self.bootstrap = build_bootstrap_server(self.settings, self.material, self.tls_manager)
        self.bootstrap_thread = threading.Thread(target=self.bootstrap.serve_forever, daemon=True)
        self.bootstrap_thread.start()

    def tearDown(self):
        self.bootstrap.shutdown()
        self.bootstrap.server_close()
        self.bootstrap_thread.join(timeout=2)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.agents.close()
        self.temp.cleanup()

    def request(
        self, method: str, path: str, body: dict | None = None, headers: dict | None = None,
        source_address: tuple[str, int] | None = None, timeout: float = 3,
    ):
        context = ssl.create_default_context(cafile=str(self.material.ca_cert_pem))
        connection = http.client.HTTPSConnection(
            self.settings.host, self.settings.port, timeout=timeout, context=context,
            source_address=source_address,
        )
        encoded = json.dumps(body).encode() if body is not None else None
        request_headers = dict(headers or {})
        if encoded is not None:
            request_headers["Content-Type"] = "application/json"
        connection.request(method, path, body=encoded, headers=request_headers)
        response = connection.getresponse()
        data = response.read()
        result = (response.status, response.getheaders(), data)
        connection.close()
        return result

    def test_codex_setup_endpoints_require_session_and_confirmation(self):
        status, _, _ = self.request("GET", "/api/setup/codex")
        self.assertEqual(status, 401)
        status, _, _ = self.request("POST", "/api/setup/codex/install", {"confirm": True})
        self.assertEqual(status, 401)

        _, _, info_body = self.request("GET", "/api/pairing-info")
        code = json.loads(info_body)["url"].split("#", 1)[1]
        status, headers, _ = self.request("POST", "/api/pair", {"code": code})
        self.assertEqual(status, 200)
        cookie = next(value for key, value in headers if key.lower() == "set-cookie" and value.startswith(SESSION_COOKIE + "=")).split(";", 1)[0]

        status, _, body = self.request("GET", "/api/setup/codex", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"], "needs_install")

        status, _, _ = self.request("POST", "/api/setup/codex/install", {}, {"Cookie": cookie})
        self.assertEqual(status, 400)
        status, _, body = self.request(
            "POST", "/api/setup/codex/install", {"confirm": True}, {"Cookie": cookie}
        )
        self.assertEqual(status, 202)
        self.assertEqual(json.loads(body)["state"], "installing")

    def test_system_diagnostics_and_dependency_status_require_paired_session(self):
        status, _, _ = self.request("GET", "/api/admin/diagnostics")
        self.assertEqual(status, 401)
        status, _, _ = self.request("GET", "/api/admin/dependencies")
        self.assertEqual(status, 401)

        _, _, info_body = self.request("GET", "/api/pairing-info")
        code = json.loads(info_body)["url"].split("#", 1)[1]
        status, headers, _ = self.request("POST", "/api/pair", {"code": code})
        self.assertEqual(status, 200)
        cookie = next(value for key, value in headers if key.lower() == "set-cookie" and value.startswith(SESSION_COOKIE + "=")).split(";", 1)[0]

        status, _, body = self.request("GET", "/api/admin/diagnostics", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        report = json.loads(body)
        self.assertIn("checks", report)
        self.assertIn("packageManager", report)
        self.assertIn("preparation", report)
        status, _, body = self.request("GET", "/api/admin/dependencies", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"], "idle")

    def test_system_dependency_preparation_requires_confirmation_and_session(self):
        status, _, _ = self.request("POST", "/api/admin/dependencies/prepare", {"confirm": True})
        self.assertEqual(status, 401)

        _, _, info_body = self.request("GET", "/api/pairing-info")
        code = json.loads(info_body)["url"].split("#", 1)[1]
        status, headers, _ = self.request("POST", "/api/pair", {"code": code})
        self.assertEqual(status, 200)
        cookie = next(value for key, value in headers if key.lower() == "set-cookie" and value.startswith(SESSION_COOKIE + "=")).split(";", 1)[0]
        status, _, _ = self.request("POST", "/api/admin/dependencies/prepare", {}, {"Cookie": cookie})
        self.assertEqual(status, 400)
        status, _, body = self.request("POST", "/api/admin/dependencies/prepare", {"confirm": True}, {"Cookie": cookie})
        self.assertEqual(status, 202)
        self.assertEqual(json.loads(body)["state"], "checking_privileges")

    def test_http_server_banners_match_package_version(self):
        self.assertEqual(self.server.RequestHandlerClass.server_version, f"PhoneCode/{__version__}")
        self.assertEqual(self.bootstrap.RequestHandlerClass.server_version, f"PhoneCodeSetup/{__version__}")

    def test_bootstrap_certificate_download_rate_limit(self):
        import http.client

        statuses = []
        last_headers = []
        for _ in range(11):
            connection = http.client.HTTPConnection("127.0.0.1", self.settings.setup_port, timeout=3)
            connection.request(
                "GET", "/ca.crt", headers={"Host": f"127.0.0.1:{self.settings.setup_port}"}
            )
            response = connection.getresponse()
            response.read()
            statuses.append(response.status)
            last_headers = response.getheaders()
            connection.close()
        self.assertEqual(statuses[:10], [200] * 10)
        self.assertEqual(statuses[10], 429)
        self.assertEqual(dict(last_headers).get("Retry-After"), "300")

    def test_mobile_page_and_pairing_flow(self):
        status, _, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("PhoneCóde".encode("utf-8"), body)
        self.assertIn(f"v{__version__}".encode("ascii"), body)
        self.assertIn(b"Escanear novo QR", body)
        self.assertIn(b"scannerOverlay", body)
        self.assertNotIn(b"{{APP_VERSION}}", body)
        self.assertIn(b"settingsPanel", body)
        self.assertIn(b"settingsTheme", body)
        self.assertIn(b"settingsCompact", body)
        self.assertIn(b"settingsAnimations", body)
        self.assertIn("Administração do computador".encode("utf-8"), body)
        self.assertIn(b"workspaceChange", body)
        self.assertNotIn(b"folderChip", body)
        self.assertNotIn(b"elegram", body)
        self.assertIn(b"serverShutdown", body)
        self.assertIn(b'id="endConversation"', body)
        self.assertIn(b"/api/conversation/end", body)
        self.assertIn(b"restoreConversation", body)
        self.assertIn(b"ycp_ui_preferences_v1", body)
        self.assertIn(b"localStorage", body)

        for document_path, expected in (
            ("/terms", b"Termos de Uso"),
            ("/privacy", "Política de Privacidade".encode("utf-8")),
            ("/license", "Licença do projeto".encode("utf-8")),
        ):
            doc_status, _, doc_body = self.request("GET", document_path)
            self.assertEqual(doc_status, 200, document_path)
            self.assertIn(expected, doc_body)
            self.assertIn(f"v{__version__}".encode("ascii"), doc_body)
            self.assertNotIn(b"{{APP_VERSION}}", doc_body)

        status, _, _ = self.request("GET", "/api/status")
        self.assertEqual(status, 401)

        status, _, body = self.request("GET", "/api/pairing-info")
        self.assertEqual(status, 200)
        info = json.loads(body)
        code = info["url"].split("#", 1)[1]

        status, headers, body = self.request("POST", "/api/pair", {"code": code, "deviceName": "Samsung pessoal"})
        self.assertEqual(status, 200)
        set_cookies = [value for key, value in headers if key.lower() == "set-cookie"]
        session_set_cookie = next(value for value in set_cookies if value.startswith(SESSION_COOKIE + "="))
        device_set_cookie = next(value for value in set_cookies if value.startswith(DEVICE_COOKIE + "="))
        self.assertIn("Secure", session_set_cookie)
        self.assertIn("HttpOnly", session_set_cookie)
        self.assertIn("Secure", device_set_cookie)
        self.assertIn("HttpOnly", device_set_cookie)
        cookie = session_set_cookie.split(";", 1)[0]
        device_cookie = device_set_cookie.split(";", 1)[0]
        self.assertTrue(json.loads(body)["ok"])

        status, _, body = self.request("GET", "/api/status", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["codex"]["available"])
        self.assertEqual(json.loads(body)["agent"]["id"], "codex")
        self.assertEqual(json.loads(body)["agents"][0]["id"], "codex")
        self.assertIsNone(json.loads(body)["codex"]["message"])

        status, _, _ = self.request("GET", "/api/agents", headers={"Cookie": cookie})
        self.assertEqual(status, 404)

        status, _, body = self.request("GET", "/api/devices", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        devices = json.loads(body)["devices"]
        self.assertEqual(devices[0]["name"], "Samsung pessoal")
        self.assertTrue(devices[0]["current"])

        # Pairing again from the same browser rotates the session and keeps
        # one device entry, with the persistent device cookie unchanged.
        next_code = self.pairing.current_code()
        status, second_headers, second_body = self.request(
            "POST", "/api/pair", {"code": next_code, "deviceName": "Samsung pessoal"},
            {"Cookie": cookie + "; " + device_cookie, "User-Agent": "Test Browser"},
        )
        self.assertEqual(status, 200)
        second_set_cookies = [value for key, value in second_headers if key.lower() == "set-cookie"]
        second_session = next(value for value in second_set_cookies if value.startswith(SESSION_COOKIE + "="))
        second_device = next(value for value in second_set_cookies if value.startswith(DEVICE_COOKIE + "="))
        self.assertEqual(second_device.split(";", 1)[0], device_cookie)
        second_cookie = second_session.split(";", 1)[0]
        self.assertFalse(self.sessions.is_valid(cookie))
        status, _, body = self.request("GET", "/api/devices", headers={"Cookie": second_cookie})
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["devices"]), 1)
        cookie = second_cookie

        approval_id = self.approvals.create(
            kind="command", title="Autorizar comando", command="pwd", cwd="/tmp"
        )
        status, _, body = self.request("GET", "/api/approvals", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["approvals"][0]["id"], approval_id)
        status, _, body = self.request(
            "POST", f"/api/approvals/{approval_id}", {"decision": "allow"}, {"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.approvals.wait(approval_id), "allow")

        status, _, body = self.request(
            "POST", "/api/chat", {"message": "teste"}, {"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["reply"], "Recebi: teste")

        status, headers, body = self.request(
            "POST", "/api/chat/stream", {"message": "stream"}, {"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        self.assertIn("application/x-ndjson", dict(headers).get("Content-Type", ""))
        events = [json.loads(line) for line in body.decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(events[0]["type"], "status")
        self.assertIn({"type": "delta", "text": "Recebi: stream"}, events)
        self.assertEqual(events[-1]["type"], "done")

        # A long silent Codex startup/turn must keep the mobile fetch alive.
        import time
        def delayed_stream(message, emit):
            time.sleep(6)
            emit({"type": "delta", "text": f"Recebi: {message}"})
            return f"Recebi: {message}"
        self.codex.stream_message = delayed_stream
        status, _, body = self.request(
            "POST", "/api/chat/stream", {"message": "demorado"},
            {"Cookie": cookie}, timeout=10,
        )
        self.assertEqual(status, 200)
        delayed_events = [json.loads(line) for line in body.decode("utf-8").splitlines() if line.strip()]
        self.assertTrue(any(event.get("type") == "heartbeat" for event in delayed_events))
        self.assertEqual(delayed_events[-1]["type"], "done")


    def test_conversation_history_is_available_only_to_paired_sessions_and_persists(self):
        status, _, _ = self.request("GET", "/api/conversation")
        self.assertEqual(status, 401)
        token = self.sessions.create("Celular")
        cookie = f"{SESSION_COOKIE}={token}"
        status, _, _ = self.request("POST", "/api/chat", {"message": "lembrar esta conversa"}, {"Cookie": cookie})
        self.assertEqual(status, 200)
        status, _, body = self.request("GET", "/api/conversation", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual([item["role"] for item in payload["messages"]], ["user", "assistant"])
        self.assertEqual(payload["messages"][0]["text"], "lembrar esta conversa")
        self.assertEqual(payload["messages"][1]["text"], "Recebi: lembrar esta conversa")
        self.assertEqual(self.conversation_store.path.stat().st_mode & 0o777, 0o600)

    def test_legacy_codex_thread_is_imported_on_first_history_request(self):
        token = self.sessions.create("Celular")
        cookie = f"{SESSION_COOKIE}={token}"
        self.codex.history = [
            {"role": "user", "text": "histórico da 0.9.0"},
            {"role": "assistant", "text": "resposta anterior"},
        ]
        status, _, body = self.request("GET", "/api/conversation", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual([item["text"] for item in payload["messages"]], ["histórico da 0.9.0", "resposta anterior"])
        self.assertTrue(self.conversation_store.path.exists())

    def test_current_device_revocation_preserves_conversation_history(self):
        token = self.sessions.create("Meu celular")
        cookie = f"{SESSION_COOKIE}={token}"
        self.conversation_store.append("user", "histórico permanece")
        status, _, _ = self.request("POST", "/api/devices/revoke-self", {}, {"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(self.conversation_store.snapshot()["messages"][0]["text"], "histórico permanece")

    def test_definitive_end_deletes_provider_thread_and_revokes_every_session(self):
        first = self.sessions.create("Celular")
        second = self.sessions.create("Computador")
        cookie = f"{SESSION_COOKIE}={first}"
        self.conversation_store.append("user", "apagar esta conversa")
        status, headers, body = self.request(
            "POST", "/api/conversation/end", {"confirm": True}, {"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["conversationDeleted"])
        self.assertTrue(payload["historyCleared"])
        self.assertTrue(self.codex.deleted)
        self.assertEqual(self.conversation_store.snapshot()["messages"], [])
        self.assertFalse(self.sessions.is_valid(f"{SESSION_COOKIE}={first}"))
        self.assertFalse(self.sessions.is_valid(f"{SESSION_COOKIE}={second}"))
        set_cookies = [value for key, value in headers if key.lower() == "set-cookie"]
        self.assertEqual(len(set_cookies), 2)
        self.assertTrue(all("Max-Age=0" in value for value in set_cookies))

    def test_provider_delete_failure_keeps_history_and_sessions(self):
        token = self.sessions.create("Celular")
        cookie = f"{SESSION_COOKIE}={token}"
        self.conversation_store.append("user", "não apagar ainda")
        self.codex.delete_conversation = lambda: (_ for _ in ()).throw(RuntimeError("provider busy"))
        status, _, _ = self.request(
            "POST", "/api/conversation/end", {"confirm": True}, {"Cookie": cookie}
        )
        self.assertEqual(status, 502)
        self.assertTrue(self.sessions.is_valid(cookie))
        self.assertEqual(self.conversation_store.snapshot()["messages"][0]["text"], "não apagar ainda")

    def test_pair_endpoint_rate_limits_repeated_code_attempts(self):
        statuses = []
        for _ in range(9):
            status, headers, body = self.request("POST", "/api/pair", {"code": "invalid-code"})
            statuses.append(status)
        self.assertEqual(statuses[:8], [403] * 8)
        self.assertEqual(statuses[8], 429)
        self.assertGreaterEqual(int(dict(headers).get("Retry-After", "0")), 1)
        self.assertEqual(dict(headers).get("X-RateLimit-Limit"), "8")
        self.assertIn("Muitas solicitações".encode("utf-8"), body)

    def test_chat_endpoint_limits_spam_without_affecting_normal_polling(self):
        token = self.sessions.create("Celular")
        cookie = f"{SESSION_COOKIE}={token}"
        for index in range(10):
            status, _, _ = self.request(
                "POST", "/api/chat", {"message": f"teste {index}"}, {"Cookie": cookie}
            )
            self.assertEqual(status, 200)
        status, headers, body = self.request(
            "POST", "/api/chat", {"message": "mensagem excedente"}, {"Cookie": cookie}
        )
        self.assertEqual(status, 429)
        self.assertEqual(dict(headers).get("X-RateLimit-Limit"), "10")
        self.assertEqual(len(self.codex.messages), 10)

    def test_device_revocation_endpoint_rotates_pairing_qr(self):
        current_token = self.sessions.create("Meu celular")
        other_token = self.sessions.create("Tablet")
        current_cookie = f"ycp_session_secure={current_token}"
        other_id = next(d["id"] for d in self.sessions.list_devices() if d["name"] == "Tablet")
        old_code = self.pairing.current_code()
        status, _, body = self.request(
            "POST", "/api/devices/revoke", {"deviceId": other_id}, {"Cookie": current_cookie}
        )
        self.assertEqual(status, 200)
        self.assertFalse(self.sessions.is_valid(f"ycp_session_secure={other_token}"))
        new_code = self.pairing.current_code()
        self.assertNotEqual(old_code, new_code)
        self.assertFalse(self.pairing.consume(old_code))


    def test_current_device_can_disconnect_its_own_session_and_rotates_qr(self):
        token = self.sessions.create("Meu celular")
        cookie = f"ycp_session_secure={token}"
        old_code = self.pairing.current_code()
        status, headers, body = self.request(
            "POST", "/api/devices/revoke-self", {}, {"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])
        expired_cookie = next(value for key, value in headers if key.lower() == "set-cookie")
        self.assertIn("Max-Age=0", expired_cookie)
        self.assertFalse(self.sessions.is_valid(cookie))
        new_code = self.pairing.current_code()
        self.assertNotEqual(old_code, new_code)
        self.assertFalse(self.pairing.consume(old_code))


    def test_mobile_page_uses_click_to_show_metrics(self):
        status, _, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="metricsToggle"', body)
        self.assertIn(b'class="metrics-inline"', body)
        self.assertNotIn(b'id="metricsPanel" class="panel"', body)
        self.assertGreater(body.index(b'id="metricsPanel"'), body.index(b'id="messages"'))
        self.assertLess(body.index(b'id="metricsPanel"'), body.index(b'id="metricsToggle"'))
        self.assertIn(b'id="metricsRow" class="metrics-row"', body)
        self.assertIn(b'position:static', body)
        self.assertIn(b'Primeira resposta:', body)
        self.assertIn(b'/api/devices/revoke-self', body)


    def test_mobile_page_supports_connection_recovery_and_clear_states(self):
        status, _, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn('id="reconnect"', html)
        self.assertIn('"Sem rede"', html)
        self.assertIn('"Servidor offline"', html)
        self.assertIn('"Parear celular"', html)
        self.assertIn('window.addEventListener("online"', html)
        self.assertIn('window.addEventListener("offline"', html)
        self.assertIn('document.addEventListener("visibilitychange"', html)
        self.assertIn('function scheduleConnectionCheck()', html)
        self.assertIn('RECONNECT_DELAYS = [2000, 4000, 8000, 15000, 30000]', html)

    def test_mobile_page_preserves_interrupted_instruction_without_automatic_retry(self):
        status, _, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn('A instrução original foi preservada no campo.', html)
        self.assertIn('Restaurar instrução no campo', html)
        self.assertIn('não será reenviada automaticamente', html)
        self.assertIn('if (!completed)', html)
        self.assertIn('error.connectionInterrupted = true', html)
        self.assertIn('Detalhe técnico (para diagnóstico):', html)
        self.assertIn('if (recovery) addInstructionRecovery(', html)

    def _admin_cookie(self):
        token = self.sessions.create("Celular administrador")
        return f"{SESSION_COOKIE}={token}", token

    def test_admin_overview_requires_paired_session_and_returns_safe_diagnostics(self):
        status, _, _ = self.request("GET", "/api/admin/overview")
        self.assertEqual(status, 401)
        cookie, _token = self._admin_cookie()
        status, _, body = self.request("GET", "/api/admin/overview", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["version"], __version__)
        self.assertEqual(payload["workspace"]["active"], str(self.settings.workspace))
        self.assertEqual(payload["workspace"]["default"], str(self.settings.base_dir / "workspace"))
        self.assertIn("memory", payload["system"])
        self.assertFalse(payload["automaticStartup"])
        self.assertNotIn("telegram", payload)
        self.assertNotIn("botToken", payload)
        self.assertNotIn("token", payload)

    def test_admin_workspace_is_saved_for_next_manual_start_only(self):
        cookie, _token = self._admin_cookie()
        with tempfile.TemporaryDirectory(prefix="codphone-http-workspace-", dir=Path.home()) as temp_workspace:
            selected = Path(temp_workspace) / "Projetos"
            selected.mkdir()
            status, _, body = self.request(
                "POST", "/api/admin/workspace", {"workspace": str(selected)}, {"Cookie": cookie}
            )
            self.assertEqual(status, 200)
            payload = json.loads(body)
            self.assertTrue(payload["requiresRestart"])
            self.assertEqual(payload["activeWorkspace"], str(self.settings.workspace))
            self.assertEqual(payload["nextStartupWorkspace"], str(selected.resolve()))
            self.assertEqual(self.admin_config_store.workspace(), selected.resolve())
            self.assertEqual(self.admin_config_store.path.stat().st_mode & 0o777, 0o600)

    def test_admin_workspace_can_restore_default_for_next_start(self):
        cookie, _token = self._admin_cookie()
        with tempfile.TemporaryDirectory(prefix="codphone-reset-workspace-", dir=Path.home()) as temp_workspace:
            selected = Path(temp_workspace) / "Projetos"
            selected.mkdir()
            self.admin_config_store.save_workspace(str(selected))
            status, _, body = self.request(
                "POST", "/api/admin/workspace", {"reset": True}, {"Cookie": cookie}
            )
            self.assertEqual(status, 200)
            payload = json.loads(body)
            self.assertEqual(payload["nextStartupWorkspace"], str(self.settings.base_dir / "workspace"))
            self.assertIsNone(self.admin_config_store.workspace())

    def test_admin_workspace_rejects_unauthorized_and_invalid_paths(self):
        status, _, _ = self.request("POST", "/api/admin/workspace", {"workspace": str(self.settings.base_dir)})
        self.assertEqual(status, 401)
        cookie, _token = self._admin_cookie()
        status, _, body = self.request(
            "POST", "/api/admin/workspace", {"workspace": "/"}, {"Cookie": cookie}
        )
        self.assertEqual(status, 400)
        self.assertIn("Por segurança", json.loads(body)["error"])

    def test_admin_directory_browser_returns_directories_not_files(self):
        cookie, _token = self._admin_cookie()
        status, _, body = self.request(
            "GET", f"/api/admin/directories?path={__import__('urllib.parse').parse.quote(str(Path.home()))}",
            headers={"Cookie": cookie},
        )
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("current", payload)
        self.assertIn("roots", payload)
        self.assertTrue(all("path" in item and "name" in item for item in payload["directories"]))

    def test_admin_directory_listing_says_where_a_folder_can_be_chosen(self):
        import urllib.parse
        cookie, _token = self._admin_cookie()
        status, _, body = self.request(
            "GET", f"/api/admin/directories?path={urllib.parse.quote(str(Path.home()))}",
            headers={"Cookie": cookie},
        )
        self.assertEqual(status, 200)
        # a pasta pessoal inteira não pode ser escolhida (o servidor recusaria ao salvar)
        self.assertIs(json.loads(body)["canChoose"], False)
        with tempfile.TemporaryDirectory(prefix="codphone-choose-", dir=Path.home()) as temp:
            project = Path(temp) / "meu-projeto"
            project.mkdir()
            status, _, body = self.request(
                "GET", f"/api/admin/directories?path={urllib.parse.quote(str(project))}",
                headers={"Cookie": cookie},
            )
            self.assertEqual(status, 200)
            self.assertIs(json.loads(body)["canChoose"], True)
            # e o que a interface oferece é exatamente o que o servidor aceita ao salvar
            status, _, _ = self.request(
                "POST", "/api/admin/workspace", {"workspace": str(project)}, {"Cookie": cookie}
            )
            self.assertEqual(status, 200)

    def test_admin_workspace_apply_switches_now_keeps_conversation_and_saves(self):
        from codphone.config import thread_file_for_workspace
        cookie, _token = self._admin_cookie()
        self.conversation_store.append("user", "conversa da pasta antiga")
        with tempfile.TemporaryDirectory(prefix="codphone-apply-", dir=Path.home()) as temp:
            project = Path(temp) / "projeto"
            project.mkdir()
            status, _, body = self.request(
                "POST", "/api/admin/workspace", {"workspace": str(project), "apply": True}, {"Cookie": cookie}
            )
            self.assertEqual(status, 200, body)
            payload = json.loads(body)
            self.assertTrue(payload["applied"])
            self.assertFalse(payload["requiresRestart"])
            self.assertEqual(payload["activeWorkspace"], str(project.resolve()))
            self.assertEqual(self.codex.switches, [(project.resolve(), thread_file_for_workspace(self.settings, project))])
            # A conversa é uma só: trocar de pasta não apaga o histórico.
            self.assertEqual(len(self.conversation_store.snapshot()["messages"]), 1)
            self.assertEqual(self.admin_config_store.workspace(), project.resolve())
            status, _, body = self.request("GET", "/api/status", headers={"Cookie": cookie})
            self.assertEqual(json.loads(body)["workspace"], str(project.resolve()))
            status, _, body = self.request("GET", "/api/admin/overview", headers={"Cookie": cookie})
            self.assertEqual(json.loads(body)["workspace"]["active"], str(project.resolve()))
            self.assertFalse(json.loads(body)["workspace"]["requiresRestart"])
            # voltar para a pasta padrão também vale na hora
            status, _, body = self.request(
                "POST", "/api/admin/workspace", {"reset": True, "apply": True}, {"Cookie": cookie}
            )
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["applied"])
            self.assertEqual(self.codex.workspace, self.settings.base_dir / "workspace")
            self.assertIsNone(self.admin_config_store.workspace())

    def test_admin_workspace_apply_is_refused_while_a_task_runs_and_saves_nothing(self):
        cookie, _token = self._admin_cookie()
        self.conversation_store.append("user", "tarefa em andamento")
        self.codex.busy = True
        with tempfile.TemporaryDirectory(prefix="codphone-busy-", dir=Path.home()) as temp:
            project = Path(temp) / "projeto"
            project.mkdir()
            status, _, body = self.request(
                "POST", "/api/admin/workspace", {"workspace": str(project), "apply": True}, {"Cookie": cookie}
            )
            self.assertEqual(status, 409)
            self.assertIn("executando uma tarefa", json.loads(body)["error"])
            self.assertIsNone(self.admin_config_store.workspace())
            self.assertEqual(self.codex.switches, [])
            self.assertEqual(len(self.conversation_store.snapshot()["messages"]), 1)

    def test_admin_workspace_apply_still_validates_the_path(self):
        cookie, _token = self._admin_cookie()
        status, _, _ = self.request(
            "POST", "/api/admin/workspace", {"workspace": str(Path.home()), "apply": True}, {"Cookie": cookie}
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.codex.switches, [])

    def test_pairing_qr_carries_ca_fingerprint_only_when_known(self):
        import qrcode

        captured: list[str] = []
        original = qrcode.QRCode.add_data

        def spy(qr_self, data, *args, **kwargs):
            captured.append(data)
            return original(qr_self, data, *args, **kwargs)

        with patch.object(qrcode.QRCode, "add_data", spy):
            status, _, _ = self.request("GET", "/api/pairing-qr.svg")
            self.assertEqual(status, 200)
            self.pairing.ca_fingerprint = "ab" * 32
            status, _, _ = self.request("GET", "/api/pairing-qr.svg")
            self.assertEqual(status, 200)
        self.assertEqual(len(captured), 2)
        code = self.pairing.current_code()
        self.assertTrue(captured[0].endswith("/pair#" + code), captured[0])
        self.assertNotIn("fp=", captured[0])
        self.assertTrue(captured[1].endswith("/pair#" + code + "&fp=" + "ab" * 32), captured[1])
        # the plain text link shown on the desktop stays the browser-only one
        status, _, body = self.request("GET", "/api/pairing-info")
        self.assertNotIn("fp=", json.loads(body)["url"])

    def test_pair_page_reads_code_before_extra_options_and_can_auto_connect_for_the_app(self):
        status, _, body = self.request("GET", "/pair")
        html = body.decode("utf-8")
        self.assertIn('split("&")', html)
        self.assertIn('options.get("auto")==="1"', html)

    def test_server_sends_ca_with_leaf_so_the_app_can_pin_the_ca(self):
        chain = self.material.server_chain.read_text(encoding="utf-8")
        self.assertEqual(chain.count("BEGIN CERTIFICATE"), 2)
        ca = self.material.ca_cert_pem.read_text(encoding="utf-8").strip()
        self.assertTrue(chain.strip().endswith(ca))
        import shutil
        import subprocess
        if shutil.which("openssl"):
            shown = subprocess.run(
                ["openssl", "s_client", "-connect", f"{self.settings.host}:{self.settings.port}",
                 "-showcerts", "-CAfile", str(self.material.ca_cert_pem)],
                input="", capture_output=True, text=True, timeout=20,
            ).stdout
            self.assertEqual(shown.count("BEGIN CERTIFICATE"), 2, shown[-400:])

    def test_android_http_client_talks_to_the_real_server_with_the_pinned_ca(self):
        import shutil
        import subprocess
        import tempfile as _tempfile
        from tests.test_android_core import APP_SRC, ROOT as PROJECT_ROOT, _material

        if not (shutil.which("javac") and shutil.which("java")):
            self.skipTest("precisa de JDK")
        cookie, _token = self._admin_cookie()
        with _tempfile.TemporaryDirectory() as temp:
            from pathlib import Path as _Path
            _, other = _material(_Path(temp) / "other")
            classes = _Path(temp) / "classes"
            classes.mkdir()
            sources = [str(APP_SRC / name) for name in (
                "I18n.java", "InvalidLinkException.java", "PairingLink.java", "PinnedCerts.java", "PinnedHttp.java")]
            sources.append(str(PROJECT_ROOT / "android" / "checks" / "HttpChecks.java"))
            compiled = subprocess.run(["javac", "-d", str(classes), *sources], capture_output=True, text=True, timeout=120)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            result = subprocess.run(
                ["java", "-cp", str(classes), "HttpChecks", self.settings.host, str(self.settings.port),
                 str(self.material.ca_cert_pem), str(other.ca_cert_pem), cookie],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("TUDO CERTO", result.stdout)

    def test_events_endpoint_needs_a_session_and_reports_done_approval_and_error(self):
        status, _, _ = self.request("GET", "/api/events?after=-1")
        self.assertEqual(status, 401)
        cookie, _token = self._admin_cookie()
        headers = {"Cookie": cookie}
        status, _, body = self.request("GET", "/api/events?after=-1", headers=headers)
        self.assertEqual(status, 200)
        start = json.loads(body)
        self.assertEqual(start["events"], [])
        # a finished task
        status, _, _ = self.request("POST", "/api/chat/stream", {"message": "frase-confidencial-xyz"}, headers)
        self.assertEqual(status, 200)
        status, _, body = self.request("GET", f"/api/events?after={start['seq']}&wait=2", headers=headers)
        data = json.loads(body)
        self.assertEqual([e["kind"] for e in data["events"]], ["done"])
        self.assertNotIn("confidencial", json.dumps(data))  # no conversation content
        # an approval waiting for the phone
        self.approvals.create(kind="command", title="Rodar comando", command="rm -rf segredo")
        status, _, body = self.request("GET", f"/api/events?after={data['seq']}&wait=2", headers=headers)
        data = json.loads(body)
        self.assertEqual([e["kind"] for e in data["events"]], ["approval"])
        self.assertNotIn("segredo", json.dumps(data))
        # bad parameters
        status, _, _ = self.request("GET", "/api/events?after=abc", headers=headers)
        self.assertEqual(status, 400)

    def test_app_can_be_installed_without_address_bar_manifest_and_icons(self):
        status, headers, body = self.request("GET", "/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertIn("manifest+json", dict(headers).get("Content-Type", ""))
        manifest = json.loads(body)
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["scope"], "/")
        self.assertEqual({icon["sizes"] for icon in manifest["icons"]}, {"192x192", "512x512"})
        for icon in manifest["icons"]:
            status, headers, data = self.request("GET", icon["src"])
            self.assertEqual(status, 200, icon["src"])
            self.assertEqual(dict(headers).get("Content-Type"), "image/png")
            self.assertTrue(data.startswith(b"\x89PNG"))
        status, _, page = self.request("GET", "/")
        page = page.decode("utf-8")
        self.assertIn('rel="manifest" href="/manifest.webmanifest"', page)
        self.assertIn('name="theme-color"', page)

    def test_telegram_endpoint_was_removed_in_0_9_21(self):
        cookie, _token = self._admin_cookie()
        status, _, _ = self.request(
            "POST", "/api/admin/telegram", {"action": "disable"}, {"Cookie": cookie}
        )
        self.assertEqual(status, 404)

    def test_admin_shutdown_requires_confirmation_and_preserves_sessions(self):
        cookie, token = self._admin_cookie()
        status, _, _ = self.request(
            "POST", "/api/admin/shutdown", {"confirm": False}, {"Cookie": cookie}
        )
        self.assertEqual(status, 400)
        self.assertFalse(self.shutdown_event.is_set())
        status, _, body = self.request(
            "POST", "/api/admin/shutdown", {"confirm": True}, {"Cookie": cookie}
        )
        self.assertEqual(status, 202)
        self.assertTrue(self.shutdown_event.is_set())
        self.assertTrue(self.sessions.is_valid(f"{SESSION_COOKIE}={token}"))
        self.assertTrue(json.loads(body)["sessionsPreserved"])

    def test_bootstrap_only_serves_certificate_setup_material(self):
        connection = http.client.HTTPConnection(
            self.settings.host, self.settings.setup_port, timeout=3
        )
        connection.request("GET", "/setup")
        response = connection.getresponse()
        html = response.read()
        self.assertEqual(response.status, 200)
        self.assertIn("Compare a impressão digital abaixo com a que aparece no terminal Linux".encode("utf-8"), html)
        self.assertIn(b"https://127.0.0.1:", html)
        connection.close()

        connection = http.client.HTTPConnection(
            self.settings.host, self.settings.setup_port, timeout=3
        )
        connection.request("GET", "/ca.crt")
        response = connection.getresponse()
        certificate = response.read()
        self.assertEqual(response.status, 200)
        self.assertEqual(certificate[0], 0x30)
        connection.close()

        connection = http.client.HTTPConnection(
            self.settings.host, self.settings.setup_port, timeout=3
        )
        connection.request("GET", "/api/pairing-info")
        response = connection.getresponse()
        response.read()
        self.assertEqual(response.status, 404)
        connection.close()


    def test_desktop_pairing_page_displays_running_version_and_refreshes_qr(self):
        status, _, body = self.request("GET", "/pairing")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn(f"Versão v{__version__}", html)
        self.assertIn("/api/pairing-info", html)
        self.assertIn("/api/pairing-qr.svg", html)
        self.assertNotIn("{{APP_VERSION}}", html)

    def test_pairing_route_accepts_correct_and_camera_typo_paths(self):
        for path in ("/pair", "/paring"):
            status, _, body = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn("Conectar ao PhoneCóde".encode("utf-8"), body)
            self.assertIn(f"Versão v{__version__}".encode("utf-8"), body)
            self.assertNotIn(b"{{APP_VERSION}}", body)


    def test_pairing_secret_endpoints_are_only_available_from_server_host(self):
        # The same-origin server host can obtain the one-time code for its local
        # pairing display. Another host on the configured LAN cannot scrape it.
        status, _, body = self.request("GET", "/api/pairing-info")
        self.assertEqual(status, 200)
        self.assertIn("url", json.loads(body))

        for path in ("/api/pairing-info", "/api/pairing-qr.svg"):
            with self.subTest(path=path):
                status, _, _ = self.request(
                    "GET", path, source_address=("127.0.0.2", 0)
                )
                self.assertEqual(status, 403)

    def test_pairing_secret_endpoints_reject_cross_origin_requests_from_host(self):
        # Even a browser on the server computer must not be tricked by another
        # website into fetching the one-time pairing secret.
        for path in ("/api/pairing-info", "/api/pairing-qr.svg"):
            with self.subTest(path=path):
                status, _, _ = self.request(
                    "GET", path, headers={"Origin": "https://attacker.example"}
                )
                self.assertEqual(status, 403)
                status, _, _ = self.request(
                    "GET", path, headers={"Host": "attacker.example"}
                )
                self.assertEqual(status, 403)

    def test_pairing_code_cannot_be_used_twice(self):
        code = self.pairing.current_code()
        status, _, _ = self.request("POST", "/api/pair", {"code": code})
        self.assertEqual(status, 200)
        status, _, _ = self.request("POST", "/api/pair", {"code": code})
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
