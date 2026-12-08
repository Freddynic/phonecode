"""Short-lived pairing codes and persistent, hashed browser sessions."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
import tempfile
import threading
import time
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any


SESSION_COOKIE = "ycp_session_secure"
DEVICE_COOKIE = "ycp_device_secure"
DEVICE_COOKIE_TTL = 365 * 24 * 60 * 60


class PairingManager:
    def __init__(self, ttl_seconds: int = 300) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._code: str | None = None
        self._expires_at = 0.0
        # SHA-256 (hex, lowercase) of the local CA certificate. When set, the QR
        # also carries it so the Android app can trust only this computer.
        self.ca_fingerprint: str | None = None

    def link_fragment(self, code: str) -> str:
        """What follows ``#`` in the pairing link/QR: the code, plus the CA fingerprint."""
        if self.ca_fingerprint:
            return f"{code}&fp={self.ca_fingerprint}"
        return code

    def current_code(self) -> str:
        now = time.time()
        with self._lock:
            if not self._code or self._expires_at <= now:
                self._code = secrets.token_urlsafe(24)
                self._expires_at = now + self.ttl_seconds
            return self._code

    def rotate(self) -> str:
        """Invalidate every previously displayed code and issue a fresh one."""
        with self._lock:
            self._code = secrets.token_urlsafe(24)
            self._expires_at = time.time() + self.ttl_seconds
            return self._code

    def consume(self, candidate: str) -> bool:
        now = time.time()
        with self._lock:
            if (
                not self._code
                or self._expires_at <= now
                or not hmac.compare_digest(self._code, candidate)
            ):
                return False
            self._code = None
            self._expires_at = 0.0
        return True


class SessionStore:
    """Stores only token hashes and metadata; understands the 0.4 legacy format."""

    def __init__(self, path: Path, ttl_seconds: int = 30 * 24 * 60 * 60) -> None:
        self.path = path
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self.load()

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _parse_named_cookie(cookie_header: str, name: str) -> str | None:
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header or "")
            morsel = cookies.get(name)
            return morsel.value if morsel else None
        except Exception:
            return None

    @classmethod
    def _parse_cookie(cls, cookie_header: str) -> str | None:
        return cls._parse_named_cookie(cookie_header, SESSION_COOKIE)

    @classmethod
    def parse_session_cookie(cls, cookie_header: str) -> str | None:
        """Return the short-lived session token from the request cookie."""
        return cls._parse_cookie(cookie_header)

    @classmethod
    def parse_device_cookie(cls, cookie_header: str) -> str | None:
        """Return the opaque, browser-persistent device identity token, if any."""
        token = cls._parse_named_cookie(cookie_header, DEVICE_COOKIE)
        if not token or not (32 <= len(token) <= 128):
            return None
        return token

    @staticmethod
    def _clean_name(name: str) -> str:
        cleaned = " ".join(str(name).split())[:48]
        return cleaned or "Dispositivo sem nome"

    def _secure_storage(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory_info = self.path.parent.lstat()
        if stat.S_ISLNK(directory_info.st_mode) or not stat.S_ISDIR(directory_info.st_mode):
            raise RuntimeError("A pasta de sessões do PhoneCóde não é um diretório seguro.")
        if hasattr(os, "getuid") and directory_info.st_uid != os.getuid():
            raise RuntimeError("A pasta de sessões pertence a outro usuário Linux.")
        if directory_info.st_mode & 0o077:
            self.path.parent.chmod(0o700)

        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise RuntimeError("O arquivo de sessões não é um arquivo regular seguro.")
        if hasattr(os, "getuid") and info.st_uid != os.getuid():
            raise RuntimeError("O arquivo de sessões pertence a outro usuário Linux.")
        if info.st_mode & 0o077:
            self.path.chmod(0o600)

    def load(self) -> None:
        self._secure_storage()
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise RuntimeError("O arquivo de sessões não é um arquivo regular seguro.")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            now = time.time()
            is_v2 = isinstance(raw, dict) and raw.get("version") == 2
            records = raw.get("sessions", {}) if is_v2 else raw
            if not isinstance(records, dict):
                return
            with self._lock:
                for digest, value in records.items():
                    if not isinstance(digest, str) or len(digest) != 64:
                        continue
                    if isinstance(value, dict):
                        try:
                            expires = float(value.get("expires_at", 0))
                        except (TypeError, ValueError):
                            continue
                        if expires <= now:
                            continue
                        self._sessions[digest] = {
                            "id": str(value.get("id") or digest[:16]),
                            "name": self._clean_name(value.get("name", "Dispositivo existente")),
                            "user_agent": str(value.get("user_agent", ""))[:240],
                            "created_at": float(value.get("created_at", now)),
                            "last_seen": float(value.get("last_seen", now)),
                            "expires_at": expires,
                            "device_key": (
                                str(value.get("device_key"))
                                if isinstance(value.get("device_key"), str)
                                and len(str(value.get("device_key"))) == 64
                                else ""
                            ),
                        }
                    else:
                        # Legacy 0.4 format: {sha256(token): expiry_timestamp}.
                        try:
                            expires = float(value)
                        except (TypeError, ValueError):
                            continue
                        if expires > now:
                            self._sessions[digest] = {
                                "id": digest[:16],
                                "name": "Dispositivo existente",
                                "user_agent": "",
                                "created_at": min(now, expires - self.ttl_seconds),
                                "last_seen": now,
                                "expires_at": expires,
                            }
                if not is_v2:
                    self._save_locked()
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            print("Aviso: não foi possível ler as sessões; será necessário parear novamente.")

    def _save_locked(self) -> None:
        self._secure_storage()
        payload = json.dumps(
            {"version": 2, "sessions": self._sessions},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        fd, temporary_name = tempfile.mkstemp(prefix=".sessions-", dir=self.path.parent)
        temporary = Path(temporary_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            self.path.chmod(0o600)
            try:
                directory_fd = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            temporary.unlink(missing_ok=True)
            raise

    def create(self, device_name: str = "Meu celular", user_agent: str = "") -> str:
        token = secrets.token_urlsafe(32)
        digest = self._digest(token)
        now = time.time()
        with self._lock:
            self._remove_expired_locked(now)
            self._sessions[digest] = {
                "id": secrets.token_urlsafe(9),
                "name": self._clean_name(device_name),
                "user_agent": str(user_agent)[:240],
                "created_at": now,
                "last_seen": now,
                "expires_at": now + self.ttl_seconds,
            }
            self._save_locked()
        return token

    def create_paired_device(
        self,
        device_name: str = "Meu celular",
        user_agent: str = "",
        device_token: str | None = None,
        current_session_token: str | None = None,
    ) -> tuple[str, str]:
        """Create a session tied to a stable browser identity.

        Re-pairing the same browser rotates its session token instead of adding
        another row to the device inventory. Older records from releases before
        the device cookie existed are matched by the exact normalized device
        name and user-agent, then consolidated on first use.
        """
        if not device_token or not (32 <= len(device_token) <= 128):
            device_token = secrets.token_urlsafe(32)

        device_digest = self._digest(device_token)
        clean_name = self._clean_name(device_name)
        clean_user_agent = str(user_agent)[:240]
        token = secrets.token_urlsafe(32)
        digest = self._digest(token)
        now = time.time()

        with self._lock:
            self._remove_expired_locked(now)
            matching = [
                key for key, record in self._sessions.items()
                if record.get("device_key") == device_digest
            ]
            # A re-pair initiated in the already-authorized browser can safely
            # identify its current record even if the user changes the label.
            if current_session_token:
                current_digest = self._digest(current_session_token)
                if current_digest in self._sessions and current_digest not in matching:
                    matching.append(current_digest)
            # One-time migration for 0.8.3 and earlier: same name + exact
            # browser user-agent is the best available pre-cookie identity.
            if not matching and clean_user_agent:
                matching.extend(
                    key for key, record in self._sessions.items()
                    if key not in matching
                    and not record.get("device_key")
                    and record.get("name") == clean_name
                    and record.get("user_agent") == clean_user_agent
                )

            previous = [self._sessions[key] for key in matching]
            current_digest = (
                self._digest(current_session_token) if current_session_token else None
            )
            prior = (
                self._sessions[current_digest]
                if current_digest in matching
                else max(previous, key=lambda record: float(record.get("last_seen", 0)), default=None)
            )
            for key in matching:
                self._sessions.pop(key, None)

            self._sessions[digest] = {
                "id": str(prior.get("id")) if prior else secrets.token_urlsafe(9),
                "name": clean_name,
                "user_agent": clean_user_agent,
                "created_at": min(
                    [float(record.get("created_at", now)) for record in previous] or [now]
                ),
                "last_seen": now,
                "expires_at": now + self.ttl_seconds,
                "device_key": device_digest,
            }
            self._save_locked()
        return token, device_token

    def _remove_expired_locked(self, now: float) -> bool:
        expired = [
            key for key, record in self._sessions.items()
            if float(record.get("expires_at", 0)) <= now
        ]
        for key in expired:
            self._sessions.pop(key, None)
        return bool(expired)

    def _consolidate_duplicate_devices_locked(self, current_digest: str | None) -> bool:
        """Merge repeated sessions for the same browser/device in old data."""
        groups: dict[tuple[str, str, str], list[str]] = {}
        for digest, record in self._sessions.items():
            device_key = str(record.get("device_key", ""))
            if device_key:
                key = ("key", device_key, "")
            else:
                name = str(record.get("name", ""))
                user_agent = str(record.get("user_agent", ""))
                # Do not merge legacy records with no browser identity metadata.
                if not name or not user_agent:
                    continue
                key = ("legacy", name, user_agent)
            groups.setdefault(key, []).append(digest)

        changed = False
        for digests in groups.values():
            if len(digests) < 2:
                continue
            keep_digest = (
                current_digest if current_digest in digests
                else max(digests, key=lambda item: float(self._sessions[item].get("last_seen", 0)))
            )
            keep = self._sessions[keep_digest]
            keep["created_at"] = min(
                float(self._sessions[item].get("created_at", time.time())) for item in digests
            )
            keep["last_seen"] = max(
                float(self._sessions[item].get("last_seen", 0)) for item in digests
            )
            keep["expires_at"] = max(
                float(self._sessions[item].get("expires_at", 0)) for item in digests
            )
            for item in digests:
                if item != keep_digest:
                    self._sessions.pop(item, None)
                    changed = True
        return changed

    def revoke(self, token: str) -> bool:
        digest = self._digest(token)
        with self._lock:
            existed = self._sessions.pop(digest, None) is not None
            if existed:
                self._save_locked()
            return existed

    def revoke_cookie(self, cookie_header: str) -> bool:
        """Revoke the session identified by a browser Cookie header."""
        token = self._parse_cookie(cookie_header)
        return self.revoke(token) if token else False

    def revoke_all(self) -> int:
        """Revoke every paired device, used by the explicit PC shutdown action."""
        with self._lock:
            count = len(self._sessions)
            if count:
                self._sessions.clear()
                self._save_locked()
            return count

    def revoke_device(self, device_id: str) -> bool:
        with self._lock:
            digest = next(
                (key for key, record in self._sessions.items() if hmac.compare_digest(str(record.get("id", "")), device_id)),
                None,
            )
            if digest is None:
                return False
            self._sessions.pop(digest, None)
            self._save_locked()
            return True

    def _current_digest(self, cookie_header: str) -> str | None:
        token = self._parse_cookie(cookie_header)
        return self._digest(token) if token else None

    def is_valid(self, cookie_header: str) -> bool:
        digest = self._current_digest(cookie_header)
        if not digest:
            return False
        now = time.time()
        with self._lock:
            record = self._sessions.get(digest)
            if not record:
                return False
            if float(record.get("expires_at", 0)) <= now:
                self._sessions.pop(digest, None)
                self._save_locked()
                return False
            if now - float(record.get("last_seen", 0)) >= 60:
                record["last_seen"] = now
                self._save_locked()
            return True

    def current_device_id(self, cookie_header: str = "") -> str | None:
        digest = self._current_digest(cookie_header)
        if not digest:
            return None
        with self._lock:
            record = self._sessions.get(digest)
            return str(record.get("id")) if record else None

    def list_devices(self, cookie_header: str = "") -> list[dict[str, Any]]:
        current_digest = self._current_digest(cookie_header)
        now = time.time()
        with self._lock:
            changed = self._remove_expired_locked(now)
            if self._consolidate_duplicate_devices_locked(current_digest):
                changed = True
            if changed:
                self._save_locked()
            records = []
            for digest, record in self._sessions.items():
                records.append({
                    "id": record["id"],
                    "name": record["name"],
                    "userAgent": record.get("user_agent", ""),
                    "createdAt": record["created_at"],
                    "lastSeenAt": record["last_seen"],
                    "expiresAt": record["expires_at"],
                    "current": digest == current_digest,
                })
            return sorted(records, key=lambda item: (not item["current"], -item["lastSeenAt"]))
