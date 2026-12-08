from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.admin_config import AdminConfigError, AdminConfigStore, list_child_directories
from codphone.config import load_settings


class AdminConfigStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / "home"
        self.home.mkdir()
        self.base = self.home / "chatgpt-local"
        self.base.mkdir()
        self.workspace = self.home / "Projetos"
        self.workspace.mkdir()
        self.store = AdminConfigStore(self.base / "server_config.json", self.base)
        self.home_patch = patch("pathlib.Path.home", return_value=self.home)
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_config_uses_default(self):
        self.assertIsNone(self.store.workspace())

    def test_save_and_load_workspace_with_private_permissions(self):
        saved = self.store.save_workspace(str(self.workspace))
        self.assertEqual(saved, self.workspace.resolve())
        self.assertEqual(self.store.workspace(), self.workspace.resolve())
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        payload = json.loads(self.store.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["workspace"], str(self.workspace.resolve()))

    def test_rejects_relative_missing_and_sensitive_directories(self):
        for value in ("Projetos", str(self.home), str(self.base), "/"):
            with self.subTest(value=value), self.assertRaises(AdminConfigError):
                self.store.save_workspace(value)
        with self.assertRaises(AdminConfigError):
            self.store.save_workspace(str(self.home / "nao-existe"))
        outside = Path(self.temp.name) / "fora-das-raizes"
        outside.mkdir(exist_ok=True)
        with self.assertRaisesRegex(AdminConfigError, "pasta de projeto"):
            self.store.save_workspace(str(outside))

    def test_allows_default_workspace_but_rejects_other_private_app_data(self):
        default = self.base / "workspace"
        default.mkdir()
        tls_dir = self.base / "tls"
        tls_dir.mkdir()
        self.assertEqual(self.store.save_workspace(str(default)), default.resolve())
        with self.assertRaisesRegex(AdminConfigError, "PhoneCóde"):
            self.store.save_workspace(str(tls_dir))

    def test_directory_picker_hides_private_app_data_tree(self):
        project = self.home / "Projetos"
        project.mkdir(exist_ok=True)
        (self.base / "tls").mkdir()
        with patch("codphone.admin_config.allowed_directory_roots", return_value=[("Pasta pessoal", self.home.resolve())]):
            result = list_child_directories(str(self.home), excluded_paths=(self.base,))
            with self.assertRaisesRegex(AdminConfigError, "dados internos"):
                list_child_directories(str(self.base / "tls"), excluded_paths=(self.base,))
        names = {item["name"] for item in result["directories"]}
        self.assertIn("Projetos", names)
        self.assertNotIn("chatgpt-local", names)

    def test_rejects_unwritable_directory(self):
        real_access = os.access
        def selective_access(path, mode):
            if Path(path).resolve() == self.workspace.resolve():
                return False
            return real_access(path, mode)
        with patch("codphone.admin_config.os.access", side_effect=selective_access):
            with self.assertRaisesRegex(AdminConfigError, "permissão"):
                self.store.save_workspace(str(self.workspace))

    def test_rejects_unsafe_config_file_permissions(self):
        self.store.save_workspace(str(self.workspace))
        self.store.path.chmod(0o644)
        with self.assertRaisesRegex(AdminConfigError, "0600"):
            self.store.workspace()

    def test_rejects_symlink_config_file(self):
        target = self.base / "target.json"
        target.write_text('{"version":1}', encoding="utf-8")
        self.store.path.symlink_to(target)
        with self.assertRaisesRegex(AdminConfigError, "não é seguro"):
            self.store.load()

    def test_clear_workspace_removes_saved_override(self):
        self.store.save_workspace(str(self.workspace))
        self.store.clear_workspace()
        self.assertIsNone(self.store.workspace())

    def test_directory_picker_lists_only_visible_directories_within_roots(self):
        sub = self.home / "Projetos" / "App"
        sub.mkdir(parents=True)
        (self.home / "Projetos" / "arquivo.txt").write_text("não listar")
        (self.home / "Projetos" / ".privado").mkdir()
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        try:
            (self.home / "Projetos" / "atalho-fora").symlink_to(outside, target_is_directory=True)
        except OSError:
            pass
        with patch("codphone.admin_config.allowed_directory_roots", return_value=[("Pasta pessoal", self.home.resolve())]):
            result = list_child_directories(str(self.home / "Projetos"))
        names = {item["name"] for item in result["directories"]}
        self.assertEqual(names, {"App"})
        self.assertNotIn("arquivo.txt", names)
        self.assertNotIn(".privado", names)
        self.assertEqual(result["current"], str((self.home / "Projetos").resolve()))

    def test_saved_workspace_is_loaded_on_next_manual_start(self):
        self.store.save_workspace(str(self.workspace))
        with patch("codphone.config.detect_lan_ip", return_value="192.168.10.20"), \
             patch("codphone.config.detect_lan_network", return_value=__import__("ipaddress").ip_network("192.168.10.0/24")):
            settings = load_settings(["--headless", "--host", "192.168.10.20", "--network", "192.168.10.0/24"])
        self.assertEqual(settings.workspace, self.workspace.resolve())
        self.assertEqual(settings.admin_config_file, self.base / "server_config.json")

    def test_cli_workspace_overrides_mobile_saved_workspace(self):
        self.store.save_workspace(str(self.workspace))
        alternate = self.home / "OutroProjeto"
        alternate.mkdir()
        with patch("codphone.config.detect_lan_ip", return_value="192.168.10.20"), \
             patch("codphone.config.detect_lan_network", return_value=__import__("ipaddress").ip_network("192.168.10.0/24")):
            settings = load_settings(["--host", "192.168.10.20", "--network", "192.168.10.0/24", "--workspace", str(alternate)])
        self.assertEqual(settings.workspace, alternate.resolve())


    def test_rejects_hidden_credentials_directories_as_workspace(self):
        for name in (".ssh", ".gnupg", ".codex", ".config", ".aws", ".kube"):
            path = self.home / name
            path.mkdir(exist_ok=True)
            with self.subTest(path=name), self.assertRaisesRegex(AdminConfigError, "Pastas ocultas"):
                self.store.save_workspace(str(path))

    def test_cli_workspace_rejects_sensitive_and_system_paths(self):
        ssh = self.home / ".ssh"
        ssh.mkdir(exist_ok=True)
        with patch("pathlib.Path.home", return_value=self.home):
            for path in (ssh, Path("/etc"), Path("/root")):
                with self.subTest(path=path), self.assertRaises(SystemExit):
                    load_settings([
                        "--host", "192.168.10.20",
                        "--network", "192.168.10.0/24",
                        "--workspace", str(path),
                    ])

    def test_directory_picker_rejects_path_outside_allowed_roots(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        with patch("codphone.admin_config.allowed_directory_roots", return_value=[("Pasta pessoal", self.home.resolve())]):
            with self.assertRaises(AdminConfigError):
                list_child_directories(str(outside))


if __name__ == "__main__":
    unittest.main()
