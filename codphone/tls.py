"""Local TLS certificate authority and HTTPS server certificate management.

The CA private key never leaves the Linux host. Only the CA certificate is
exported so mobile browsers can trust the HTTPS certificate for the host's
private LAN IP.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import shutil
import ssl
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from .config import Settings


@dataclass(frozen=True)
class TLSMaterial:
    ca_cert_pem: Path
    ca_cert_der: Path
    server_cert: Path
    server_key: Path
    fingerprint: str
    host: str
    # Leaf + CA in one file, so clients that pin the CA (the Android app) can read
    # it during the TLS handshake. Both certificates are public.
    server_chain: Path | None = None


class TLSCertificateManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.directory = settings.base_dir / "tls"
        self.ca_key = self.directory / "ca-key.pem"
        self.ca_cert = self.directory / "ca-cert.pem"
        self.ca_der = self.directory / "ca-cert.der"
        self.server_key = self.directory / "server-key.pem"
        self.server_cert = self.directory / "server-cert.pem"
        self.server_chain = self.directory / "server-chain.pem"
        self.server_ip_file = self.directory / "server-ip.txt"
        self._openssl = shutil.which("openssl")

    def _run(self, args: list[str], *, timeout: int = 30) -> None:
        if not self._openssl:
            raise RuntimeError(
                "O OpenSSL não foi encontrado. Instale-o com o gerenciador de pacotes da sua distribuição."
            )
        command = [self._openssl, *args]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"Não foi possível executar o OpenSSL: {exc}") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "erro desconhecido").strip()
            raise RuntimeError(f"Falha ao preparar o HTTPS: {detail[:1200]}")

    @staticmethod
    def _secure_permissions(path: Path, mode: int) -> None:
        try:
            path.chmod(mode)
        except OSError as exc:
            raise RuntimeError(f"Não foi possível proteger as permissões de {path}: {exc}") from exc

    def _generate_ca(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self.directory.chmod(0o700)
        config = self.directory / "ca-openssl.cnf"
        config.write_text(
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = v3_ca\n"
            "prompt = no\n"
            "[dn]\n"
            "CN = CodPhone Local Root CA\n"
            "[v3_ca]\n"
            "subjectKeyIdentifier = hash\n"
            "authorityKeyIdentifier = keyid:always,issuer\n"
            "basicConstraints = critical,CA:TRUE,pathlen:0\n"
            "keyUsage = critical,keyCertSign,cRLSign\n",
            encoding="utf-8",
        )
        self._run([
            "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-out", str(self.ca_key),
        ])
        self._run([
            "req", "-new", "-x509", "-key", str(self.ca_key),
            "-out", str(self.ca_cert), "-days", "3650", "-sha256",
            "-config", str(config), "-extensions", "v3_ca",
        ])
        self._secure_permissions(self.ca_key, 0o600)
        self._secure_permissions(self.ca_cert, 0o644)
        config.unlink(missing_ok=True)
        # A new CA invalidates any leaf certificate issued by an older CA.
        self.server_cert.unlink(missing_ok=True)
        self.server_key.unlink(missing_ok=True)
        self.server_ip_file.unlink(missing_ok=True)

    def _ca_is_usable(self) -> bool:
        if not self.ca_key.is_file() or not self.ca_cert.is_file():
            return False
        try:
            self._run(["x509", "-in", str(self.ca_cert), "-checkend", str(30 * 86400), "-noout"])
            self._run(["pkey", "-in", str(self.ca_key), "-noout", "-check"])
            return True
        except RuntimeError:
            return False

    def _server_is_usable(self, host: str) -> bool:
        if not (self.server_key.is_file() and self.server_cert.is_file() and self.server_ip_file.is_file()):
            return False
        try:
            if self.server_ip_file.read_text(encoding="utf-8").strip() != host:
                return False
            self._run(["x509", "-in", str(self.server_cert), "-checkend", str(7 * 86400), "-noout"])
            self._run(["pkey", "-in", str(self.server_key), "-noout", "-check"])
            return True
        except (OSError, RuntimeError):
            return False

    def _generate_server_certificate(self, host: str) -> None:
        ip = ipaddress.ip_address(host)
        if ip.version != 4:
            raise RuntimeError("Por enquanto, o HTTPS local aceita somente endereços IPv4.")
        extensions = self.directory / "server-openssl.cnf"
        extensions.write_text(
            "[server_ext]\n"
            "basicConstraints = critical,CA:FALSE\n"
            "keyUsage = critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage = serverAuth\n"
            f"subjectAltName = IP:{host}\n",
            encoding="utf-8",
        )
        csr = self.directory / "server.csr"
        self._run([
            "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-out", str(self.server_key),
        ])
        self._run([
            "req", "-new", "-key", str(self.server_key), "-out", str(csr),
            "-subj", f"/CN={host}",
        ])
        self._run([
            "x509", "-req", "-in", str(csr), "-CA", str(self.ca_cert),
            "-CAkey", str(self.ca_key), "-CAcreateserial", "-out", str(self.server_cert),
            "-days", "397", "-sha256", "-extfile", str(extensions),
            "-extensions", "server_ext",
        ])
        self.server_ip_file.write_text(host + "\n", encoding="utf-8")
        self._secure_permissions(self.server_key, 0o600)
        self._secure_permissions(self.server_cert, 0o644)
        self._secure_permissions(self.server_ip_file, 0o600)
        csr.unlink(missing_ok=True)
        extensions.unlink(missing_ok=True)
        self._run(["x509", "-in", str(self.server_cert), "-checkend", "86400", "-noout"])

    def ensure(self, host: str) -> TLSMaterial:
        ipaddress.IPv4Address(host)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.directory.chmod(0o700)

        if not self._ca_is_usable():
            self._generate_ca()
        if not self._server_is_usable(host):
            self._generate_server_certificate(host)

        # Re-enforce private-key permissions on every start, not only on creation.
        self._secure_permissions(self.ca_key, 0o600)
        self._secure_permissions(self.server_key, 0o600)
        self._secure_permissions(self.ca_cert, 0o644)
        self._secure_permissions(self.server_cert, 0o644)

        self.server_chain.write_bytes(
            self.server_cert.read_bytes().rstrip(b"\n") + b"\n" + self.ca_cert.read_bytes().rstrip(b"\n") + b"\n"
        )
        self._secure_permissions(self.server_chain, 0o644)
        self._run([
            "x509", "-in", str(self.ca_cert), "-outform", "DER", "-out", str(self.ca_der)
        ])
        self._secure_permissions(self.ca_der, 0o644)
        der = self.ca_der.read_bytes()
        fingerprint_hex = hashlib.sha256(der).hexdigest().upper()
        fingerprint = ":".join(fingerprint_hex[i:i + 2] for i in range(0, len(fingerprint_hex), 2))
        return TLSMaterial(
            ca_cert_pem=self.ca_cert,
            ca_cert_der=self.ca_der,
            server_cert=self.server_cert,
            server_key=self.server_key,
            fingerprint=fingerprint,
            host=host,
            server_chain=self.server_chain,
        )

    @staticmethod
    def build_context(material: TLSMaterial) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(material.server_chain or material.server_cert), str(material.server_key))
        return context

    @staticmethod
    def build_mobileconfig(material: TLSMaterial) -> bytes:
        certificate = base64.b64encode(material.ca_cert_der.read_bytes()).decode("ascii")
        profile_uuid = str(uuid.uuid4()).upper()
        cert_uuid = str(uuid.uuid4()).upper()
        # Apple configuration profiles are XML property lists.
        profile = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>PayloadContent</key><array><dict>
<key>PayloadContent</key><data>{certificate}</data>
<key>PayloadDescription</key><string>Certificado local do PhoneCóde</string>
<key>PayloadDisplayName</key><string>PhoneCóde Local CA</string>
<key>PayloadIdentifier</key><string>com.codphone.localca.certificate</string>
<key>PayloadType</key><string>com.apple.security.root</string>
<key>PayloadUUID</key><string>{cert_uuid}</string>
<key>PayloadVersion</key><integer>1</integer>
</dict></array>
<key>PayloadDescription</key><string>Permite conexões HTTPS locais ao seu computador PhoneCóde.</string>
<key>PayloadDisplayName</key><string>PhoneCóde Local CA</string>
<key>PayloadIdentifier</key><string>com.codphone.localca.profile</string>
<key>PayloadRemovalDisallowed</key><false/>
<key>PayloadType</key><string>Configuration</string>
<key>PayloadUUID</key><string>{profile_uuid}</string>
<key>PayloadVersion</key><integer>1</integer>
</dict></plist>'''
        return profile.encode("utf-8")
