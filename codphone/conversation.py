"""Small, private, server-side transcript cache for the active PhoneCóde chat.

The agent remains the source of execution context. This store only lets paired
clients reconstruct the visible transcript after a page reload or a temporary
network/device disconnection. It is explicitly cleared by the end-session flow.
"""
from __future__ import annotations

import json
import os
import secrets
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


MAX_MESSAGES = 400
MAX_MESSAGE_CHARS = 200_000
MAX_TOTAL_CHARS = 2_000_000


class ConversationStoreError(RuntimeError):
    """Raised when local transcript state cannot be safely read or written."""


class ConversationStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._messages: list[dict[str, Any]] = []
        self._revision = 0
        self._updated_at: float | None = None
        self._load()

    def _secure_storage(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory_info = self.path.parent.lstat()
        if stat.S_ISLNK(directory_info.st_mode) or not stat.S_ISDIR(directory_info.st_mode):
            raise ConversationStoreError("A pasta do histórico não é um diretório seguro.")
        if hasattr(os, "getuid") and directory_info.st_uid != os.getuid():
            raise ConversationStoreError("A pasta do histórico pertence a outro usuário Linux.")
        if directory_info.st_mode & 0o077:
            self.path.parent.chmod(0o700)
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise ConversationStoreError("O arquivo de histórico não é um arquivo regular seguro.")
        if hasattr(os, "getuid") and info.st_uid != os.getuid():
            raise ConversationStoreError("O arquivo de histórico pertence a outro usuário Linux.")
        if info.st_mode & 0o077:
            self.path.chmod(0o600)

    def _load(self) -> None:
        with self._lock:
            self._secure_storage()
            try:
                info = self.path.lstat()
            except FileNotFoundError:
                return
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise ConversationStoreError("O arquivo de histórico não é um arquivo regular seguro.")
            try:
                if info.st_size > MAX_TOTAL_CHARS * 4:
                    raise ConversationStoreError("O histórico local excede o limite de segurança.")
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                messages = raw.get("messages", []) if isinstance(raw, dict) else None
                if not isinstance(messages, list):
                    raise ConversationStoreError("O arquivo de histórico está em formato inválido.")
                cleaned: list[dict[str, Any]] = []
                total = 0
                for item in messages[-MAX_MESSAGES:]:
                    if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
                        continue
                    text = item.get("text")
                    if not isinstance(text, str):
                        continue
                    text = text[:MAX_MESSAGE_CHARS]
                    total += len(text)
                    cleaned.append({
                        "id": str(item.get("id") or secrets.token_urlsafe(12))[:64],
                        "role": item["role"],
                        "text": text,
                        "createdAt": float(item.get("createdAt") or time.time()),
                        "status": item.get("status") if item.get("status") in {"completed", "partial"} else "completed",
                    })
                while total > MAX_TOTAL_CHARS and cleaned:
                    total -= len(cleaned.pop(0)["text"])
                self._messages = cleaned
                self._revision = max(0, int(raw.get("revision", 0)))
                self._updated_at = raw.get("updatedAt") if isinstance(raw.get("updatedAt"), (int, float)) else None
            except ConversationStoreError:
                raise
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                raise ConversationStoreError("Não foi possível ler o histórico local com segurança.") from exc

    def _persist(self) -> None:
        self._secure_storage()
        payload = {
            "version": 1,
            "revision": self._revision,
            "updatedAt": self._updated_at,
            "messages": self._messages,
        }
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        fd, name = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent)
        temp_path = Path(name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.path)
            self.path.chmod(0o600)
            try:
                directory_fd = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
        except Exception as exc:
            try:
                os.close(fd)
            except OSError:
                pass
            temp_path.unlink(missing_ok=True)
            raise ConversationStoreError("Não foi possível salvar o histórico local.") from exc

    def append(self, role: str, text: str, *, status: str = "completed") -> dict[str, Any] | None:
        if role not in {"user", "assistant"}:
            raise ValueError("Papel de mensagem inválido.")
        if not isinstance(text, str) or not text:
            return None
        text = text[:MAX_MESSAGE_CHARS]
        if status not in {"completed", "partial"}:
            status = "completed"
        with self._lock:
            self._messages.append({
                "id": secrets.token_urlsafe(12),
                "role": role,
                "text": text,
                "createdAt": time.time(),
                "status": status,
            })
            self._messages = self._messages[-MAX_MESSAGES:]
            total = sum(len(item["text"]) for item in self._messages)
            while total > MAX_TOTAL_CHARS and self._messages:
                total -= len(self._messages.pop(0)["text"])
            self._revision += 1
            self._updated_at = time.time()
            self._persist()
            return dict(self._messages[-1])

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "messages": [dict(item) for item in self._messages],
                "revision": self._revision,
                "updatedAt": self._updated_at,
            }

    def replace(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        """Replace the visible transcript with provider history, oldest first."""
        cleaned: list[dict[str, Any]] = []
        total = 0
        for item in messages[-MAX_MESSAGES:]:
            if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
                continue
            text = item.get("text")
            if not isinstance(text, str) or not text:
                continue
            text = text[:MAX_MESSAGE_CHARS]
            try:
                created_at = float(item.get("createdAt") or time.time())
            except (TypeError, ValueError):
                created_at = time.time()
            status = item.get("status") if item.get("status") in {"completed", "partial"} else "completed"
            cleaned.append({"id": str(item.get("id") or secrets.token_urlsafe(12))[:64],
                            "role": item["role"], "text": text,
                            "createdAt": created_at, "status": status})
            total += len(text)
        while total > MAX_TOTAL_CHARS and cleaned:
            total -= len(cleaned.pop(0)["text"])
        with self._lock:
            self._messages = cleaned
            self._revision += 1
            self._updated_at = time.time()
            self._persist()
            return self.snapshot()

    def clear(self) -> None:
        with self._lock:
            self._messages = []
            self._revision += 1
            self._updated_at = time.time()
            # Replace with an empty, private state first, then unlink it. If
            # unlink fails, the file still contains no conversation content.
            self._persist()
            try:
                self.path.unlink(missing_ok=True)
            except OSError as exc:
                raise ConversationStoreError("O histórico foi esvaziado, mas o arquivo não pôde ser removido.") from exc
