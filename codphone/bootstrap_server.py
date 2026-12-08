"""HTTP-only bootstrap service for downloading the public local CA certificate.

This server intentionally exposes no pairing codes, sessions, chat routes, or
agent controls. The application itself is served only over HTTPS.
"""
from __future__ import annotations

import io
import ipaddress
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import __version__
from .config import Settings
from .tls import TLSMaterial, TLSCertificateManager
from .rate_limit import BoundedThreadingHTTPServer, SlidingWindowRateLimiter

WEB_DIR = Path(__file__).parent / "web"
BOOTSTRAP_GLOBAL_RATE_POLICY = ("global", 90, 60)
BOOTSTRAP_CA_RATE_POLICY = ("ca_download", 10, 300)


def create_bootstrap_handler(
    settings: Settings,
    material: TLSMaterial,
    tls_manager: TLSCertificateManager,
):
    expected_host = f"{settings.host}:{settings.setup_port}"

    class BootstrapHandler(BaseHTTPRequestHandler):
        server_version = f"PhoneCodeSetup/{__version__}"

        def handle(self) -> None:
            # Mobile browsers may close a download connection as soon as the
            # certificate has been saved. This is not a server failure.
            try:
                super().handle()
            except (ConnectionResetError, BrokenPipeError, TimeoutError):
                return

        def log_message(self, fmt: str, *args: Any) -> None:
            print(f"[setup {self.log_date_time_string()}] {self.client_address[0]} {fmt % args}")

        def _allowed(self) -> bool:
            try:
                remote = ipaddress.ip_address(self.client_address[0])
            except ValueError:
                return False
            return remote in settings.network and self.headers.get("Host", "") == expected_host

        def _rate_limit(self, path: str) -> bool:
            policies = [BOOTSTRAP_GLOBAL_RATE_POLICY]
            if path in {"/ca.crt", "/ca.mobileconfig"}:
                policies.append(BOOTSTRAP_CA_RATE_POLICY)
            try:
                client = ipaddress.ip_address(self.client_address[0]).compressed
            except ValueError:
                client = str(self.client_address[0])[:64]
            decision = self.server.rate_limiter.allow(client, policies)
            if decision.allowed:
                return True
            self.send_response(429)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "57")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Retry-After", str(decision.retry_after))
            self.send_header("X-RateLimit-Limit", str(decision.limit))
            self.send_header("X-RateLimit-Remaining", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write("Muitas solicitações. Aguarde antes de tentar novamente.".encode("utf-8"))
            return False

        def _send(self, status: int, content_type: str, body: bytes, filename: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._allowed():
                self.send_error(403, "Configuração disponível somente na rede local autorizada.")
                return
            path = urlsplit(self.path).path
            if not self._rate_limit(path):
                return
            if path == "/favicon.ico":
                self._send(204, "text/plain; charset=utf-8", b"")
            elif path == "/setup":
                template = (WEB_DIR / "setup.html").read_text(encoding="utf-8")
                html = (
                    template.replace("{{BOOTSTRAP_URL}}", f"http://{expected_host}/setup")
                    .replace("{{HTTPS_URL}}", f"https://{settings.host}:{settings.port}/pairing")
                    .replace("{{FINGERPRINT}}", material.fingerprint)
                    .replace("{{NETWORK}}", str(settings.network))
                )
                self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
            elif path == "/ca.crt":
                self._send(
                    200, "application/pkix-cert", material.ca_cert_der.read_bytes(),
                    "PhoneCode-Local-CA.crt",
                )
            elif path == "/ca.mobileconfig":
                profile = tls_manager.build_mobileconfig(material)
                self._send(
                    200, "application/x-apple-aspen-config", profile,
                    "PhoneCode-Local-CA.mobileconfig",
                )
            elif path == "/setup-qr.svg":
                try:
                    import qrcode
                    from qrcode.image.svg import SvgPathImage
                except ImportError:
                    self.send_error(503, "Biblioteca QR ausente.")
                    return
                qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=4)
                qr.add_data(f"http://{expected_host}/setup")
                qr.make(fit=True)
                image = qr.make_image(image_factory=SvgPathImage)
                output = io.BytesIO()
                image.save(output)
                self._send(200, "image/svg+xml; charset=utf-8", output.getvalue())
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            if not self._allowed():
                self.send_error(403, "Configuração disponível somente na rede local autorizada.")
                self.close_connection = True
                return
            if not self._rate_limit(urlsplit(self.path).path):
                return
            self.send_error(405, "O servidor de configuração não aceita comandos.")
            self.close_connection = True

    return BootstrapHandler


def build_bootstrap_server(
    settings: Settings,
    material: TLSMaterial,
    tls_manager: TLSCertificateManager,
    rate_limiter: SlidingWindowRateLimiter | None = None,
) -> BoundedThreadingHTTPServer:
    handler = create_bootstrap_handler(settings, material, tls_manager)
    server = BoundedThreadingHTTPServer(
        (settings.host, settings.setup_port), handler, max_concurrent=12
    )
    server.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
    server.daemon_threads = True
    return server
