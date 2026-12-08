"""Thread-safe bridge between Codex approval requests and the mobile UI."""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class PendingApproval:
    id: str
    kind: str
    title: str
    reason: str
    command: str
    cwd: str
    target: str
    changes: list[dict[str, str]] = field(default_factory=list)
    can_allow: bool = True
    created_at: float = field(default_factory=time.time)
    _event: threading.Event = field(default_factory=threading.Event, repr=False)
    _decision: str | None = field(default=None, repr=False)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "reason": self.reason,
            "command": self.command,
            "cwd": self.cwd,
            "target": self.target,
            "changes": self.changes,
            "canAllow": self.can_allow,
            "createdAt": self.created_at,
        }


class ApprovalManager:
    """Holds pending approvals until an authenticated device decides once."""

    def __init__(self, timeout_seconds: int = 300) -> None:
        self.timeout_seconds = timeout_seconds
        self._lock = threading.RLock()
        self._pending: dict[str, PendingApproval] = {}
        # Called (outside the lock) when a new approval starts waiting for the phone.
        self.on_created: Callable[[PendingApproval], None] | None = None

    def create(
        self,
        *,
        kind: str,
        title: str,
        reason: str = "",
        command: str = "",
        cwd: str = "",
        target: str = "",
        changes: list[dict[str, str]] | None = None,
        can_allow: bool = True,
    ) -> str:
        approval_id = secrets.token_urlsafe(18)
        item = PendingApproval(
            id=approval_id,
            kind=kind,
            title=title[:120],
            reason=reason[:1000],
            command=command[:4000],
            cwd=cwd[:1000],
            target=target[:1000],
            changes=(changes or [])[:30],
            can_allow=bool(can_allow),
        )
        with self._lock:
            self._pending[approval_id] = item
        callback = self.on_created
        if callback is not None:
            try:
                callback(item)
            except Exception:
                pass  # a notification problem must never block Codex
        return approval_id

    def wait(self, approval_id: str) -> str:
        with self._lock:
            item = self._pending.get(approval_id)
        if item is None:
            return "decline"
        signalled = item._event.wait(self.timeout_seconds)
        with self._lock:
            current = self._pending.pop(approval_id, None)
            if current is None:
                return "decline"
            if not signalled or current._decision not in {"allow", "deny"}:
                current._decision = "deny"
            return current._decision or "deny"

    def resolve(self, approval_id: str, decision: str) -> bool:
        if decision not in {"allow", "deny"}:
            return False
        with self._lock:
            item = self._pending.get(approval_id)
            if item is None or item._event.is_set():
                return False
            if decision == "allow" and not item.can_allow:
                return False
            item._decision = decision
            item._event.set()
            return True

    def cancel_all(self) -> int:
        """Deny and wake every pending approval during application shutdown."""
        with self._lock:
            pending = list(self._pending.values())
            for item in pending:
                if not item._event.is_set():
                    item._decision = "deny"
                    item._event.set()
            return len(pending)

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(self._pending.values(), key=lambda item: item.created_at)
            return [item.public() for item in items if not item._event.is_set()]
