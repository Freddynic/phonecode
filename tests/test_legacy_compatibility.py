from __future__ import annotations

import importlib
import unittest

import codphone
import phonecode
import yourcodexphone


class LegacyCompatibilityTests(unittest.TestCase):
    def test_new_public_package_exports_runtime_version(self):
        self.assertEqual(phonecode.__version__, codphone.__version__)

    def test_new_public_namespace_exposes_documented_modules(self):
        public_app = importlib.import_module("phonecode.app")
        public_diagnostics = importlib.import_module("phonecode.system_diagnostics")
        self.assertIs(public_app, importlib.import_module("codphone.app"))
        self.assertIs(public_diagnostics, importlib.import_module("codphone.system_diagnostics"))
        self.assertTrue(callable(public_app.main))

    def test_old_package_exports_version_and_main(self):
        self.assertEqual(yourcodexphone.__version__, codphone.__version__)
        self.assertTrue(callable(yourcodexphone.main))

    def test_old_module_import_resolves_to_new_codex_adapter(self):
        old_module = importlib.import_module("yourcodexphone.codex")
        new_module = importlib.import_module("codphone.codex")
        self.assertIs(old_module, new_module)
        self.assertIs(old_module.CodexAdapter, new_module.CodexAdapter)


if __name__ == "__main__":
    unittest.main()
