from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from codphone.platform_support import (
    PACKAGE_MANAGERS,
    packages_for,
    parse_os_release,
    select_package_manager,
)


class PlatformSupportTests(unittest.TestCase):
    def test_parse_os_release_with_quotes_and_id_like(self):
        parsed = parse_os_release('''NAME="Linux Mint"\nID=linuxmint\nID_LIKE="ubuntu debian"\nPRETTY_NAME="Linux Mint 22.2"\n''')
        self.assertEqual(parsed['ID'], 'linuxmint')
        self.assertEqual(parsed['ID_LIKE'], 'ubuntu debian')
        self.assertEqual(parsed['PRETTY_NAME'], 'Linux Mint 22.2')

    def test_mint_ubuntu_and_debian_choose_apt(self):
        for distro_id in ('linuxmint', 'ubuntu', 'debian'):
            with self.subTest(distro=distro_id):
                manager = select_package_manager({'ID': distro_id}, {'apt-get', 'dnf'})
                self.assertEqual(manager.key, 'apt')

    def test_fedora_and_rhel_family_choose_dnf_before_yum(self):
        manager = select_package_manager({'ID': 'fedora'}, {'dnf', 'yum'})
        self.assertEqual(manager.key, 'dnf')
        manager = select_package_manager({'ID': 'rocky', 'ID_LIKE': 'rhel centos'}, {'yum'})
        self.assertEqual(manager.key, 'yum')

    def test_arch_family_chooses_pacman(self):
        manager = select_package_manager({'ID': 'manjaro', 'ID_LIKE': 'arch'}, {'pacman', 'apt-get'})
        self.assertEqual(manager.key, 'pacman')

    def test_opensuse_family_chooses_zypper(self):
        manager = select_package_manager({'ID': 'opensuse-tumbleweed'}, {'zypper'})
        self.assertEqual(manager.key, 'zypper')

    def test_package_names_differ_by_distribution(self):
        self.assertEqual(
            packages_for(PACKAGE_MANAGERS['apt'], {'openssl', 'iproute', 'venv'}),
            ['openssl', 'iproute2', 'python3-venv'],
        )
        self.assertEqual(
            packages_for(PACKAGE_MANAGERS['dnf'], {'iproute', 'venv'}),
            ['iproute', 'python3', 'python3-pip'],
        )
        self.assertEqual(
            packages_for(PACKAGE_MANAGERS['pacman'], {'iproute', 'venv'}),
            ['iproute2', 'python', 'python-pip'],
        )
        self.assertEqual(
            packages_for(PACKAGE_MANAGERS['zypper'], {'iproute', 'venv'}),
            ['iproute2', 'python3-base', 'python3-pip'],
        )


    def test_dependency_helper_generates_fedora_install_command(self):
        project_root = Path(__file__).resolve().parents[1]
        helper = project_root / 'scripts' / 'install_system_deps.py'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_bin = root / 'bin'
            fake_bin.mkdir()
            fake_manager = fake_bin / 'dnf'
            fake_manager.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_manager.chmod(0o700)
            os_release = root / 'os-release'
            os_release.write_text('ID=fedora\nPRETTY_NAME="Fedora Linux"\n', encoding='utf-8')
            result = subprocess.run(
                [
                    sys.executable, str(helper), '--dry-run',
                    '--os-release-file', str(os_release), '--path', str(fake_bin),
                    '--needs', 'openssl', 'iproute', 'venv',
                ],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('dnf install -y openssl iproute python3 python3-pip', result.stdout)

    def test_dependency_helper_generates_arch_install_command(self):
        project_root = Path(__file__).resolve().parents[1]
        helper = project_root / 'scripts' / 'install_system_deps.py'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_bin = root / 'bin'
            fake_bin.mkdir()
            fake_manager = fake_bin / 'pacman'
            fake_manager.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_manager.chmod(0o700)
            os_release = root / 'os-release'
            os_release.write_text('ID=arch\nPRETTY_NAME="Arch Linux"\n', encoding='utf-8')
            result = subprocess.run(
                [
                    sys.executable, str(helper), '--dry-run',
                    '--os-release-file', str(os_release), '--path', str(fake_bin),
                    '--needs', 'iproute', 'venv',
                ],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('pacman -S --needed --noconfirm iproute2 python python-pip', result.stdout)

    def test_unknown_distribution_does_not_guess_manager_even_if_apt_exists(self):
        self.assertIsNone(select_package_manager({'ID': 'unknownlinux'}, {'apt-get'}))

    def test_dependency_helper_generates_apt_install_command(self):
        project_root = Path(__file__).resolve().parents[1]
        helper = project_root / 'scripts' / 'install_system_deps.py'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_bin = root / 'bin'
            fake_bin.mkdir()
            fake_manager = fake_bin / 'apt-get'
            fake_manager.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_manager.chmod(0o700)
            os_release = root / 'os-release'
            os_release.write_text('ID=ubuntu\nPRETTY_NAME="Ubuntu"\n', encoding='utf-8')
            result = subprocess.run(
                [sys.executable, str(helper), '--dry-run',
                 '--os-release-file', str(os_release), '--path', str(fake_bin),
                 '--needs', 'openssl', 'iproute', 'venv'],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('apt-get update', result.stdout)
        self.assertIn('apt-get install -y openssl iproute2 python3-venv', result.stdout)

    def test_dependency_helper_generates_zypper_install_command(self):
        project_root = Path(__file__).resolve().parents[1]
        helper = project_root / 'scripts' / 'install_system_deps.py'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_bin = root / 'bin'
            fake_bin.mkdir()
            fake_manager = fake_bin / 'zypper'
            fake_manager.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_manager.chmod(0o700)
            os_release = root / 'os-release'
            os_release.write_text('ID=opensuse-tumbleweed\nPRETTY_NAME="openSUSE Tumbleweed"\n', encoding='utf-8')
            result = subprocess.run(
                [sys.executable, str(helper), '--dry-run',
                 '--os-release-file', str(os_release), '--path', str(fake_bin),
                 '--needs', 'openssl', 'iproute', 'venv'],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('zypper --non-interactive install openssl iproute2 python3-base python3-pip', result.stdout)


if __name__ == '__main__':
    unittest.main()
