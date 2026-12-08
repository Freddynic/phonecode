"""In-memory rate limiting and bounded request concurrency for local servers."""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from typing import Iterable


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int = 0
    limit: int = 0
    remaining: int = 0


class SlidingWindowRateLimiter:
    """Thread-safe per-client sliding-window limiter with bounded memory.

    A policy is a tuple of ``(scope, maximum_requests, window_seconds)``.
    Multiple policies are checked atomically so a rejected request does not
    consume capacity from the other buckets.
    """

    def __init__(self, max_buckets: int = 4096) -> None:
        if max_buckets < 1:
            raise ValueError("max_buckets precisa ser positivo")
        self.max_buckets = max_buckets
        self._events: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(
        self,
        client: str,
        policies: Iterable[tuple[str, int, float]],
        now: float | None = None,
    ) -> RateLimitDecision:
        policies = tuple(policies)
        if not client or not policies:
            raise ValueError("cliente e políticas são obrigatórios")
        for scope, limit, window in policies:
            if not scope or limit < 1 or window <= 0:
                raise ValueError("política de limite inválida")

        current = time.monotonic() if now is None else float(now)
        keys = [(str(client), scope) for scope, _, _ in policies]

        with self._lock:
            queues: list[tuple[tuple[str, str], deque[float], int, float]] = []
            for (scope, limit, window), key in zip(policies, keys):
                events = self._events.get(key)
                if events is None:
                    events = deque()
                else:
                    while events and events[0] <= current - window:
                        events.popleft()
                    self._events.move_to_end(key)
                queues.append((key, events, limit, window))

            denied: tuple[int, float] | None = None
            for _key, events, limit, window in queues:
                if len(events) >= limit:
                    retry = max(1, math.ceil(events[0] + window - current))
                    if denied is None or retry > denied[1]:
                        denied = (limit, retry)

            if denied is not None:
                return RateLimitDecision(False, denied[1], denied[0], 0)

            remaining = []
            for key, events, limit, _window in queues:
                events.append(current)
                self._events[key] = events
                self._events.move_to_end(key)
                remaining.append(limit - len(events))

            while len(self._events) > self.max_buckets:
                self._events.popitem(last=False)

            return RateLimitDecision(True, 0, min(item[2] for item in queues), min(remaining))


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that caps concurrently handled client connections."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(
        self,
        server_address,
        RequestHandlerClass,
        *,
        max_concurrent: int = 32,
        idle_timeout: float = 30.0,
    ):
        if max_concurrent < 1 or idle_timeout <= 0:
            raise ValueError("limites do servidor precisam ser positivos")
        self.max_concurrent = max_concurrent
        self.idle_timeout = idle_timeout
        self._request_slots = threading.BoundedSemaphore(max_concurrent)
        super().__init__(server_address, RequestHandlerClass)

    def process_request(self, request, client_address) -> None:
        if not self._request_slots.acquire(blocking=False):
            try:
                request.settimeout(1.0)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: text/plain; charset=utf-8\r\n"
                    b"Content-Length: 47\r\n"
                    b"Connection: close\r\n"
                    b"Retry-After: 2\r\n\r\n"
                    b"Servidor ocupado. Tente novamente em instantes."
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            # Bound idle keep-alive connections and slow/incomplete request bodies.
            request.settimeout(self.idle_timeout)
            super().process_request(request, client_address)
        except Exception:
            self._request_slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()
