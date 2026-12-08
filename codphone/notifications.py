"""Short-lived log of "something happened" events for the Android app.

The app keeps one long-poll request open (``GET /api/events``) and turns these
events into phone notifications. Events carry no conversation content on purpose:
only that a task finished, that approval is needed, or that something failed.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

MAX_EVENTS = 50
MAX_WAIT_SECONDS = 25.0


class NotificationHub:
    def __init__(self, max_events: int = MAX_EVENTS) -> None:
        self._condition = threading.Condition()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._seq = 0

    def publish(self, kind: str, title: str, text: str) -> int:
        with self._condition:
            self._seq += 1
            self._events.append({
                "seq": self._seq,
                "kind": kind,
                "title": title[:80],
                "text": text[:200],
                "at": time.time(),
            })
            self._condition.notify_all()
            return self._seq

    def latest(self) -> int:
        with self._condition:
            return self._seq

    def wait_after(self, after: int, timeout: float) -> tuple[int, list[dict[str, Any]]]:
        """Events newer than ``after``, waiting up to ``timeout`` seconds for one.

        ``after < 0`` means "I just connected": answer at once with the current
        position and no events, so old history is never replayed. If ``after`` is
        ahead of the server (it restarted), the client is told the new position.
        """
        timeout = max(0.0, min(float(timeout), MAX_WAIT_SECONDS))
        with self._condition:
            if after < 0 or after > self._seq:
                return self._seq, []
            deadline = time.monotonic() + timeout
            while self._seq <= after:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return self._seq, []
                self._condition.wait(remaining)
            return self._seq, [dict(event) for event in self._events if event["seq"] > after]
