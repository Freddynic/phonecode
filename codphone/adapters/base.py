"""Provider-neutral contract implemented by every PhoneCóde agent adapter."""
from __future__ import annotations

from typing import Any, Callable, Protocol, runtime_checkable


AgentEventEmitter = Callable[[dict[str, Any]], None]


@runtime_checkable
class AgentAdapter(Protocol):
    """Minimum interface the PhoneCóde server expects from an AI agent.

    Implementations own provider-specific authentication, process lifecycle,
    conversation state and protocol translation. The core only sees this
    interface and never imports a provider SDK directly.
    """

    agent_id: str
    display_name: str

    def status(self) -> dict[str, Any]:
        """Return a safe, non-secret status description for the client."""
        ...

    def stream_message(self, message: str, emit: AgentEventEmitter) -> str:
        """Send one user turn and emit provider-neutral events while streaming."""
        ...

    def send_message(self, message: str) -> str:
        """Send one user turn and return the completed response."""
        ...

    def get_conversation_history(self) -> list[dict[str, Any]]:
        """Return user-facing history for the active conversation, oldest first."""
        ...

    def delete_conversation(self) -> bool:
        """Permanently delete the active provider conversation, if supported.

        Return True only after the provider confirms deletion (or confirms that
        no persisted conversation exists). Do not silently fall back to merely
        clearing a local display cache.
        """
        ...

    def close(self) -> None:
        """Release provider processes and other resources owned by the adapter."""
        ...
