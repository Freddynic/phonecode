from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from codphone.security import PairingManager, SessionStore, SESSION_COOKIE, DEVICE_COOKIE


class PairingTests(unittest.TestCase):
    def test_code_is_single_use(self) -> None:
        pairing = PairingManager(ttl_seconds=60)
        code = pairing.current_code()
        self.assertTrue(pairing.consume(code))
        self.assertFalse(pairing.consume(code))

    def test_code_reused_until_expiration_window(self) -> None:
        pairing = PairingManager(ttl_seconds=60)
        self.assertEqual(pairing.current_code(), pairing.current_code())

    def test_rotate_invalidates_old_code_and_issues_a_new_one(self) -> None:
        pairing = PairingManager(ttl_seconds=30)
        old_code = pairing.current_code()
        new_code = pairing.rotate()

        self.assertNotEqual(old_code, new_code)
        self.assertFalse(pairing.consume(old_code))
        self.assertEqual(pairing.current_code(), new_code)
        self.assertTrue(pairing.consume(new_code))


class SessionTests(unittest.TestCase):
    def test_session_is_persisted_as_hash_and_validated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sessions.json"
            store = SessionStore(path, ttl_seconds=60)
            token = store.create()
            self.assertTrue(store.is_valid(f"{SESSION_COOKIE}={token}"))
            self.assertNotIn(token, path.read_text(encoding="utf-8"))
            second_store = SessionStore(path, ttl_seconds=60)
            self.assertTrue(second_store.is_valid(f"{SESSION_COOKIE}={token}"))

    def test_device_names_and_legacy_session_migration(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sessions.json"
            store = SessionStore(path, ttl_seconds=60)
            token = store.create("  Meu   Samsung  ", "Samsung Internet")
            devices = store.list_devices(f"{SESSION_COOKIE}={token}")
            self.assertEqual(devices[0]["name"], "Meu Samsung")
            self.assertTrue(devices[0]["current"])
            reloaded = SessionStore(path, ttl_seconds=60)
            self.assertTrue(reloaded.is_valid(f"{SESSION_COOKIE}={token}"))
            self.assertEqual(reloaded.list_devices()[0]["userAgent"], "Samsung Internet")

    def test_legacy_session_file_is_migrated(self) -> None:
        import time
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sessions.json"
            token = "legacy-token-for-migration"
            digest = SessionStore._digest(token)
            path.write_text(__import__("json").dumps({digest: time.time() + 300}), encoding="utf-8")
            store = SessionStore(path, ttl_seconds=60)
            self.assertTrue(store.is_valid(f"{SESSION_COOKIE}={token}"))
            migrated = __import__("json").loads(path.read_text(encoding="utf-8"))
            self.assertEqual(migrated["version"], 2)
            self.assertEqual(store.list_devices()[0]["name"], "Dispositivo existente")


    def test_repairing_same_browser_rotates_session_and_reuses_device(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sessions.json"
            store = SessionStore(path, ttl_seconds=60)
            first_token, device_token = store.create_paired_device(
                "Meu celular", "Samsung Internet 27"
            )
            first_cookie = f"{SESSION_COOKIE}={first_token}"
            persisted = path.read_text(encoding="utf-8")
            self.assertNotIn(first_token, persisted)
            self.assertNotIn(device_token, persisted)
            self.assertIn(SessionStore._digest(device_token), persisted)
            first_devices = store.list_devices(first_cookie)
            self.assertEqual(len(first_devices), 1)
            first_device_id = first_devices[0]["id"]

            # Reload from disk to ensure the hashed device identity survives restart.
            reloaded = SessionStore(path, ttl_seconds=60)
            second_token, returned_device_token = reloaded.create_paired_device(
                "Meu celular renomeado", "Samsung Internet 27", device_token,
                current_session_token=first_token,
            )
            self.assertEqual(returned_device_token, device_token)
            self.assertFalse(reloaded.is_valid(first_cookie))
            second_cookie = f"{SESSION_COOKIE}={second_token}"
            devices = reloaded.list_devices(second_cookie)
            self.assertEqual(len(devices), 1)
            self.assertEqual(devices[0]["id"], first_device_id)
            self.assertEqual(devices[0]["name"], "Meu celular renomeado")
            self.assertTrue(devices[0]["current"])
            self.assertTrue(reloaded.is_valid(second_cookie))

    def test_legacy_duplicate_sessions_are_consolidated_preserving_current(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = SessionStore(Path(temp) / "sessions.json", ttl_seconds=60)
            old_token = store.create("Meu celular", "Samsung Internet 27")
            current_token = store.create("Meu celular", "Samsung Internet 27")
            current_cookie = f"{SESSION_COOKIE}={current_token}"

            devices = store.list_devices(current_cookie)
            self.assertEqual(len(devices), 1)
            self.assertTrue(devices[0]["current"])
            self.assertFalse(store.is_valid(f"{SESSION_COOKIE}={old_token}"))
            self.assertTrue(store.is_valid(current_cookie))

    def test_different_device_names_or_user_agents_are_not_merged(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = SessionStore(Path(temp) / "sessions.json", ttl_seconds=60)
            first = store.create("Meu celular", "Samsung Internet 27")
            second = store.create("Celular de trabalho", "Samsung Internet 27")
            third = store.create("Meu celular", "Chrome Android 130")
            devices = store.list_devices(f"{SESSION_COOKIE}={third}")
            self.assertEqual(len(devices), 3)
            for token in (first, second, third):
                self.assertTrue(store.is_valid(f"{SESSION_COOKIE}={token}"))

    def test_device_cookie_is_parsed_without_exposing_session_token(self) -> None:
        device_token = "d" * 48
        header = f"{SESSION_COOKIE}=session-secret; {DEVICE_COOKIE}={device_token}"
        self.assertEqual(SessionStore.parse_device_cookie(header), device_token)
        self.assertIsNone(SessionStore.parse_device_cookie(f"{DEVICE_COOKIE}=short"))

    def test_revocation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = SessionStore(Path(temp) / "sessions.json", ttl_seconds=60)
            token = store.create()
            self.assertTrue(store.revoke(token))
            self.assertFalse(store.is_valid(f"{SESSION_COOKIE}={token}"))

    def test_revoke_cookie_and_revoke_all(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = SessionStore(Path(temp) / "sessions.json", ttl_seconds=60)
            first = store.create("Celular")
            second = store.create("Tablet")
            self.assertTrue(store.revoke_cookie(f"{SESSION_COOKIE}={first}"))
            self.assertFalse(store.is_valid(f"{SESSION_COOKIE}={first}"))
            self.assertEqual(store.revoke_all(), 1)
            self.assertFalse(store.is_valid(f"{SESSION_COOKIE}={second}"))
            self.assertEqual(store.list_devices(), [])

    def test_session_file_permissions_are_restricted_on_load(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sessions.json"
            store = SessionStore(path, ttl_seconds=60)
            token = store.create("Meu celular")
            path.chmod(0o644)
            reloaded = SessionStore(path, ttl_seconds=60)
            self.assertTrue(reloaded.is_valid(f"{SESSION_COOKIE}={token}"))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_session_store_refuses_symlink_session_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "outside.json"
            target.write_text("{}", encoding="utf-8")
            path = root / "sessions.json"
            path.symlink_to(target)
            with self.assertRaisesRegex(RuntimeError, "arquivo regular seguro"):
                SessionStore(path, ttl_seconds=60)


if __name__ == "__main__":
    unittest.main()
