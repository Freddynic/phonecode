"""Loopback-only control endpoint for the desktop pairing window."""
from __future__ import annotations

import hmac
import ipaddress
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .approvals import ApprovalManager
from .security import SessionStore
from .rate_limit import BoundedThreadingHTTPServer, SlidingWindowRateLimiter


class LocalControlServer(BoundedThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def build_control_server(
    token: str,
    sessions: SessionStore,
    approvals: ApprovalManager,
    shutdown_event,
) -> LocalControlServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = f"PhoneCodeLocalControl/{__version__}"

        def log_message(self, _fmt: str, *_args) -> None:
            # Never write the one-time control token or form body to logs.
            return

        def do_GET(self) -> None:
            self.send_error(404)

        def do_POST(self) -> None:
            if urlsplit(self.path).path != "/shutdown":
                self.send_error(404)
                return
            try:
                remote = ipaddress.ip_address(self.client_address[0])
                length = int(self.headers.get("Content-Length", "0"))
            except (ValueError, TypeError):
                self.send_error(400, "Solicitação inválida.")
                return
            expected_host = f"127.0.0.1:{self.server.server_address[1]}"
            if not remote.is_loopback or self.headers.get("Host", "") != expected_host:
                self.send_error(403, "Controle disponível somente no próprio computador.")
                return
            if self.headers.get("Origin") not in (None, "null"):
                self.send_error(403, "Origem não autorizada.")
                return
            decision = self.server.rate_limiter.allow(
                remote.compressed, [("shutdown", 5, 60)]
            )
            if not decision.allowed:
                self.send_error(429, "Muitas tentativas. Aguarde antes de tentar novamente.")
                return
            if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
                self.send_error(415, "Formato de solicitação não suportado.")
                return
            if length < 1 or length > 1000:
                self.send_error(400, "Solicitação de encerramento inválida.")
                return
            body = self.rfile.read(length)
            try:
                fields = parse_qs(body.decode("utf-8"), strict_parsing=True)
            except (UnicodeDecodeError, ValueError):
                fields = {}
            supplied = fields.get("token", [])
            if len(supplied) != 1 or not hmac.compare_digest(supplied[0], token):
                self.send_error(403, "Código de encerramento inválido.")
                return

            sessions.revoke_all()
            approvals.cancel_all()
            payload = (
                "<!doctype html><html lang='pt-BR'><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>Encerrando — PhoneCóde</title>"
                "<body style='font-family:system-ui;background:#10131b;color:#edf0f7;padding:2rem'>"
                "<h2>PhoneCóde está sendo encerrado.</h2>"
                "<p>Os celulares foram desconectados. Você pode fechar esta aba.</p></body></html>"
            ).encode("utf-8")
            self.send_response(202)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(payload)
                self.wfile.flush()
            finally:
                # A browser may close the local page before reading the response;
                # an accepted shutdown request must still stop the application.
                shutdown_event.set()

    server = LocalControlServer(("127.0.0.1", 0), Handler, max_concurrent=4)
    server.rate_limiter = SlidingWindowRateLimiter()
    return server
