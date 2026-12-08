from __future__ import annotations

import ipaddress
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.config import load_settings, validate_local_network


class LocalNetworkPolicyTests(unittest.TestCase):
    def test_accepts_bounded_private_lan_subnets(self):
        cases = (
            ("192.168.1.50", "192.168.1.0/24"),
            ("10.20.4.5", "10.20.4.0/24"),
            ("172.20.10.8", "172.20.10.0/24"),
            ("192.168.1.50", "192.168.0.0/16"),
        )
        for host, cidr in cases:
            with self.subTest(host=host, cidr=cidr):
                validate_local_network(ipaddress.ip_address(host), ipaddress.ip_network(cidr))

    def test_rejects_public_loopback_link_local_and_cgnat_hosts(self):
        cases = (
            ("8.8.8.8", "8.8.8.0/24"),
            ("127.0.0.1", "127.0.0.0/8"),
            ("169.254.10.2", "169.254.0.0/16"),
            ("100.64.1.2", "100.64.0.0/16"),
        )
        for host, cidr in cases:
            with self.subTest(host=host, cidr=cidr), self.assertRaises(SystemExit):
                validate_local_network(ipaddress.ip_address(host), ipaddress.ip_network(cidr))

    def test_rejects_public_or_cross_private_networks(self):
        cases = (
            ("192.168.1.50", "0.0.0.0/0"),
            ("192.168.1.50", "10.0.0.0/24"),
            ("10.20.4.5", "10.0.0.0/8"),
            ("172.20.10.8", "172.16.0.0/12"),
        )
        for host, cidr in cases:
            with self.subTest(host=host, cidr=cidr), self.assertRaises(SystemExit):
                validate_local_network(ipaddress.ip_address(host), ipaddress.ip_network(cidr))

    def test_load_settings_rejects_public_and_overbroad_networks(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            with patch("pathlib.Path.home", return_value=home):
                for cidr in ("0.0.0.0/0", "10.0.0.0/8", "10.0.0.0/16"):

                    with self.subTest(cidr=cidr), self.assertRaises(SystemExit):
                        load_settings(["--host", "192.168.1.50", "--network", cidr])


if __name__ == "__main__":
    unittest.main()
