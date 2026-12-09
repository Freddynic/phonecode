"""0.10.0: o núcleo do app Android (Java puro) funciona com o certificado real do PhoneCóde."""
from __future__ import annotations

import ipaddress
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from codphone.config import Settings
from codphone.tls import TLSCertificateManager

ROOT = Path(__file__).resolve().parents[1]
APP_SRC = ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "phonecode" / "app"
CORE_FILES = ["I18n.java", "InvalidLinkException.java", "PairingLink.java", "PinnedCerts.java"]


def _material(base: Path):
    settings = Settings(
        host="127.0.0.1", port=1, network=ipaddress.ip_network("127.0.0.0/8"),
        base_dir=base, workspace=base / "workspace", thread_file=base / "thread_id.txt",
        session_file=base / "sessions.json",
    )
    manager = TLSCertificateManager(settings)
    return manager, manager.ensure("127.0.0.1")


@unittest.skipUnless(shutil.which("javac") and shutil.which("java") and shutil.which("openssl"), "precisa de JDK e OpenSSL")
class AndroidCoreTests(unittest.TestCase):
    def test_core_classes_against_real_phonecode_certificates(self):
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            manager, material = _material(temp_path / "a")
            _, other = _material(temp_path / "b")
            classes = temp_path / "classes"
            classes.mkdir()
            sources = [str(APP_SRC / name) for name in CORE_FILES] + [str(ROOT / "android" / "checks" / "CoreChecks.java")]
            compiled = subprocess.run(
                ["javac", "-Xlint:all", "-d", str(classes), *sources], capture_output=True, text=True, timeout=120
            )
            self.assertEqual(compiled.returncode, 0, compiled.stderr)

            context = manager.build_context(material)
            server = socket.socket()
            server.bind(("127.0.0.1", 0))
            server.listen(8)
            port = server.getsockname()[1]
            stop = threading.Event()

            def serve():
                server.settimeout(0.3)
                while not stop.is_set():
                    try:
                        raw, _ = server.accept()
                    except (socket.timeout, OSError):
                        continue
                    try:
                        with context.wrap_socket(raw, server_side=True) as tls:
                            tls.settimeout(2)
                            try:
                                tls.recv(1)
                            except (OSError, ssl.SSLError):
                                pass
                    except (OSError, ssl.SSLError):
                        pass

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                closed_port = probe.getsockname()[1]
            try:
                result = subprocess.run(
                    ["java", "-cp", str(classes), "CoreChecks", "127.0.0.1", str(port),
                     material.fingerprint.replace(":", "").lower(),
                     str(material.ca_cert_pem), str(material.server_cert), str(other.ca_cert_pem), str(closed_port)],
                    capture_output=True, text=True, timeout=120,
                )
            finally:
                stop.set()
                server.close()
                thread.join(timeout=3)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("TUDO CERTO", result.stdout)
            self.assertNotIn("FALHOU", result.stdout)


if __name__ == "__main__":
    unittest.main()
