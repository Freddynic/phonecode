import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_SRC = ROOT / "android" / "app" / "src"


def build_module():
    spec = importlib.util.spec_from_file_location("build_i18n", ROOT / "scripts" / "build_i18n.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class I18nTests(unittest.TestCase):
    def test_generated_files_are_up_to_date(self):
        for path, text in build_module().outputs().items():
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertTrue(path.exists(), "rode python3 scripts/build_i18n.py")
                self.assertEqual(path.read_text(encoding="utf-8"), text, "rode python3 scripts/build_i18n.py")

    def test_every_app_phrase_has_english_and_spanish(self):
        used = set()
        for path in list(APP_SRC.rglob("*.kt")) + list(APP_SRC.rglob("*.java")):
            source = path.read_text(encoding="utf-8")
            for m in re.finditer(r'(?:\btr|\btrf|I18n\.t|I18n\.f)\("((?:[^"\\]|\\.)*)"', source):
                used.add(m.group(1).replace("\\$", "$").replace('\\"', '"').replace("\\n", "\n"))
        self.assertGreater(len(used), 150)
        for lang in ("en", "es"):
            table = json.loads((ROOT / "i18n" / f"app.{lang}.json").read_text(encoding="utf-8"))
            missing = sorted(k for k in used if k not in table)
            self.assertEqual(missing, [], f"faltam traduções em app.{lang}.json")

    def test_translations_keep_placeholders(self):
        for name in ("app", "web", "server"):
            for lang in ("en", "es"):
                table = json.loads((ROOT / "i18n" / f"{name}.{lang}.json").read_text(encoding="utf-8"))
                for key, value in table.items():
                    with self.subTest(file=f"{name}.{lang}", key=key[:40]):
                        self.assertEqual(sorted(re.findall(r"\{\d\}", key)), sorted(re.findall(r"\{\d\}", value)))
                        self.assertTrue(value.strip())

    def test_page_loads_translations_and_server_serves_them(self):
        mobile = (ROOT / "codphone" / "web" / "mobile.html").read_text(encoding="utf-8")
        self.assertIn('fetch("/i18n/" + lang + ".json")', mobile)
        server = (ROOT / "codphone" / "http_server.py").read_text(encoding="utf-8")
        self.assertIn('("/i18n/en.json", "/i18n/es.json")', server)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("web/i18n/*.json", pyproject)


if __name__ == "__main__":
    unittest.main()
