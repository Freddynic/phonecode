import hashlib
import io
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from codphone.updater import UpdateError, Updater, restart_command


def make_zip(extra: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("phonecode_project/pyproject.toml", "[project]\nname='phonecode'\n")
        archive.writestr("phonecode_project/codphone/__init__.py", "__version__ = '9.9.9'\n")
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


def latest(data: bytes, *, asset_id: int = 7, digest: bool = True) -> dict:
    return {
        "id": asset_id, "name": "phonecode_9.9.9.zip", "version": "9.9.9", "build": 42,
        "size": len(data), "publishedAt": "2026-12-07T12:00:00Z",
        "url": "https://github.com/Freddynic/phonecode/releases/download/android-latest/phonecode_9.9.9.zip",
        "sha256": hashlib.sha256(data).hexdigest() if digest else None,
    }


class UpdaterTests(unittest.TestCase):
    def _updater(self, root: Path, data: bytes, info: dict, installed: list, restarts: list, busy=False):
        return Updater(
            root / "update_state.json",
            request_restart=lambda: restarts.append(True),
            is_busy=lambda: busy,
            fetch=lambda: info,
            download=lambda url: data,
            install=lambda project: installed.append((project / "codphone" / "__init__.py").read_text()),
        )

    def _wait(self, updater: Updater, phases=("restarting", "error")) -> dict:
        for _ in range(100):
            status = updater.status()
            if status["phase"] in phases:
                return status
            time.sleep(0.05)
        self.fail("a atualização não terminou")

    def test_check_reports_new_version_until_installed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = make_zip()
            installed, restarts = [], []
            updater = self._updater(root, data, latest(data), installed, restarts)
            status = updater.check()
            self.assertTrue(status["updateAvailable"])
            self.assertEqual(status["latest"]["build"], 42)
            updater.start()
            status = self._wait(updater)
            self.assertEqual(status["phase"], "restarting", status)
            self.assertEqual(installed, ["__version__ = '9.9.9'\n"])
            self.assertTrue(updater.restart_requested)
            time.sleep(1.8)
            self.assertEqual(restarts, [True])
            self.assertFalse(updater.check()["updateAvailable"])

    def test_corrupted_download_keeps_current_version(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = make_zip()
            info = latest(data)
            info["sha256"] = "0" * 64
            installed, restarts = [], []
            updater = self._updater(root, data, info, installed, restarts)
            updater.start()
            status = self._wait(updater)
            self.assertEqual(status["phase"], "error")
            self.assertIn("continua na versão atual", status["message"])
            self.assertEqual(installed, [])
            self.assertFalse(updater.restart_requested)

    def test_rejects_zip_with_suspicious_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = make_zip({"../fora.txt": "x"})
            installed, restarts = [], []
            updater = self._updater(root, data, latest(data), installed, restarts)
            updater.start()
            status = self._wait(updater)
            self.assertEqual(status["phase"], "error")
            self.assertIn("suspeitos", status["message"])
            self.assertEqual(installed, [])
            self.assertFalse((root.parent / "fora.txt").exists())

    def test_rejects_zip_that_is_not_phonecode(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("outra_coisa/arquivo.txt", "x")
            data = buffer.getvalue()
            installed, restarts = [], []
            updater = self._updater(root, data, latest(data), installed, restarts)
            updater.start()
            self.assertIn("não parece ser o PhoneCóde", self._wait(updater)["message"])

    def test_waits_for_codex_to_finish(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = make_zip()
            updater = self._updater(root, data, latest(data), [], [], busy=True)
            with self.assertRaises(UpdateError):
                updater.start()

    def test_restart_keeps_arguments_and_does_not_reopen_browser(self):
        command = restart_command(["--port", "9000"])
        self.assertEqual(command[1:], ["-m", "phonecode", "--port", "9000", "--no-open"])
        self.assertEqual(restart_command(["--headless"])[-1], "--headless")


if __name__ == "__main__":
    unittest.main()
