"""Backward-compatible import for the original Codex adapter module.

New code should import :class:`CodexAdapter` from ``codphone.adapters``.
"""
from .adapters.codex import CodexAdapter

__all__ = ["CodexAdapter"]
