"""Small in-process registry for provider adapters.

Codex and Claude are registered; the phone picks the active one through
/api/agents/select (authorized sessions only, never during a running task).
"""
from __future__ import annotations

import threading
from typing import Any, Iterable

from .base import AgentAdapter


class AgentRegistry:
    def __init__(self, adapters: Iterable[AgentAdapter] = ()) -> None:
        self._lock = threading.RLock()
        self._adapters: dict[str, AgentAdapter] = {}
        self._active_id: str | None = None
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: AgentAdapter, *, activate: bool = False) -> None:
        if not isinstance(adapter, AgentAdapter):
            raise TypeError("O adaptador não implementa o contrato AgentAdapter.")
        identifier = adapter.agent_id.strip()
        if not identifier or len(identifier) > 64:
            raise ValueError("O identificador do agente é inválido.")
        with self._lock:
            if identifier in self._adapters:
                raise ValueError(f"Já existe um adaptador registrado para '{identifier}'.")
            self._adapters[identifier] = adapter
            if self._active_id is None or activate:
                self._active_id = identifier

    @property
    def active(self) -> AgentAdapter | None:
        with self._lock:
            if self._active_id is None:
                return None
            return self._adapters.get(self._active_id)

    def get(self, agent_id: str) -> AgentAdapter | None:
        with self._lock:
            return self._adapters.get(agent_id)

    def all(self) -> list[AgentAdapter]:
        with self._lock:
            return list(self._adapters.values())

    def select(self, agent_id: str) -> bool:
        """Select the agent that answers the next messages."""
        with self._lock:
            if agent_id not in self._adapters:
                return False
            self._active_id = agent_id
            return True

    def describe(self) -> list[dict[str, Any]]:
        with self._lock:
            active_id = self._active_id
            adapters = list(self._adapters.items())
        result = []
        for identifier, adapter in adapters:
            result.append({
                "id": identifier,
                "name": adapter.display_name,
                "active": identifier == active_id,
                "status": adapter.status(),
            })
        return result

    def close(self) -> None:
        with self._lock:
            adapters = list(self._adapters.values())
        for adapter in reversed(adapters):
            try:
                adapter.close()
            except Exception:
                # Shutdown must continue even if one provider fails to close.
                pass
