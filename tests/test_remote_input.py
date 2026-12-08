import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.remote_input import RemoteInput, RemoteInputError


class FakeBackend:
    def __init__(self):
        self.calls = []

    def move(self, dx, dy):
        self.calls.append(("move", dx, dy))

    def button(self, number, down):
        self.calls.append(("button", number, down))

    def key(self, name, mods):
        self.calls.append(("key", name, tuple(mods)))

    def text(self, value):
        self.calls.append(("text", value))

    def flush(self):
        self.calls.append(("flush",))


class RemoteInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.backend = FakeBackend()
        self.remote = RemoteInput(Path(self.temp.name) / "remote.json", backend_factory=lambda: self.backend)

    def tearDown(self):
        self.temp.cleanup()

    def test_off_by_default(self):
        self.assertFalse(self.remote.enabled())
        with self.assertRaises(RemoteInputError):
            self.remote.handle([{"t": "move", "dx": 1, "dy": 1}])
        self.assertEqual(self.backend.calls, [])

    def test_translates_events(self):
        self.remote.set_enabled(True)
        self.remote.handle([
            {"t": "move", "dx": 5.4, "dy": -3},
            {"t": "click", "b": "right"},
            {"t": "button", "b": "left", "down": True},
            {"t": "scroll", "dy": -2},
            {"t": "key", "k": "PlayPause"},
            {"t": "key", "k": "w", "mods": ["ctrl"]},
            {"t": "text", "s": "olá"},
        ])
        self.assertEqual(self.backend.calls, [
            ("move", 5, -3),
            ("button", 3, True), ("button", 3, False),
            ("button", 1, True),
            ("button", 4, True), ("button", 4, False), ("button", 4, True), ("button", 4, False),
            ("key", "PlayPause", ()),
            ("key", "w", ("ctrl",)),
            ("text", "olá"),
            ("flush",),
        ])

    def test_rejects_bad_input(self):
        self.remote.set_enabled(True)
        bad = [
            [{"t": "move", "dx": "1"}],
            [{"t": "key", "k": "rm -rf"}],
            [{"t": "key", "k": "a", "mods": ["hyper"]}],
            [{"t": "text", "s": "x" * 501}],
            [{"t": "outra"}],
            "nao-lista",
            [{"t": "move", "dx": 1, "dy": 1}] * 201,
        ]
        for events in bad:
            with self.subTest(events=str(events)[:40]):
                with self.assertRaises(RemoteInputError):
                    self.remote.handle(events)

    def test_huge_moves_are_clamped(self):
        self.remote.set_enabled(True)
        self.remote.handle([{"t": "move", "dx": 10**9, "dy": -10**9}])
        self.assertEqual(self.backend.calls[0], ("move", 2000, -2000))

    def test_status_explains_wayland(self):
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}):
            status = self.remote.status()
        self.assertFalse(status["available"])
        self.assertIn("Wayland", status["message"])
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}):
            self.assertTrue(self.remote.status()["available"])

    def test_turning_off_blocks_again(self):
        self.remote.set_enabled(True)
        self.remote.set_enabled(False)
        with self.assertRaises(RemoteInputError):
            self.remote.handle([{"t": "click"}])


if __name__ == "__main__":
    unittest.main()
