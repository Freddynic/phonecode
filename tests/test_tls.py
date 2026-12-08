from __future__ import annotations

import ipaddress
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from codphone.config import Settings
from codphone.tls import TLSCertificateManager


class TLSCertificateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.settings = Settings(
            host="127.0.0.1",
            port=8765,
            network=ipaddress.ip_network("127.0.0.0/8"),
            base_dir=self.base,
            workspace=self.base / "workspace",
            thread_file=self.base / "thread_id.txt",
            session_file=self.base / "sessions.json",
        )
        self.manager = TLSCertificateManager(self.settings)

    def tearDown(self):
        self.temp.cleanup()

    def test_issues_trusted_server_certificate_with_ip_san(self):
        material = self.manager.ensure(self.settings.host)
        verify = subprocess.run(
            ["openssl", "verify", "-CAfile", str(material.ca_cert_pem), str(material.server_cert)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(verify.returncode, 0, verify.stderr)

        san = subprocess.run(
            ["openssl", "x509", "-in", str(material.server_cert), "-noout", "-ext", "subjectAltName"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("IP Address:127.0.0.1", san.stdout)
        self.assertEqual(self.manager.ca_key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(material.server_key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(material.ca_cert_pem.parent.stat().st_mode & 0o777, 0o700)

    def test_mobileconfig_contains_root_ca_payload(self):
        material = self.manager.ensure(self.settings.host)
        profile = plistlib.loads(self.manager.build_mobileconfig(material))
        self.assertEqual(profile["PayloadType"], "Configuration")
        self.assertEqual(profile["PayloadContent"][0]["PayloadType"], "com.apple.security.root")
        self.assertTrue(profile["PayloadContent"][0]["PayloadContent"])

    def test_server_certificate_is_regenerated_when_lan_ip_changes(self):
        first = self.manager.ensure("127.0.0.1")
        first_serial = subprocess.run(
            ["openssl", "x509", "-in", str(first.server_cert), "-noout", "-serial"],
            capture_output=True, text=True, check=True,
        ).stdout
        second = self.manager.ensure("127.0.0.2")
        second_serial = subprocess.run(
            ["openssl", "x509", "-in", str(second.server_cert), "-noout", "-serial"],
            capture_output=True, text=True, check=True,
        ).stdout
        self.assertNotEqual(first_serial, second_serial)
        self.assertEqual(first.fingerprint, second.fingerprint)


if __name__ == "__main__":
    unittest.main()
