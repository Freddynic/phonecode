"""Compatibility namespace for projects importing the former package name."""
from __future__ import annotations

import importlib
import sys

from codphone import __version__
from codphone.app import main

_MODULES = (
    "adapters", "adapters.base", "adapters.codex", "adapters.registry",
    "approvals", "app", "bootstrap_server", "config", "control_server",
    "codex", "http_server", "platform_support", "rate_limit", "security",
    "tls",
)
for _module_name in _MODULES:
    _module = importlib.import_module(f"codphone.{_module_name}")
    sys.modules[f"{__name__}.{_module_name}"] = _module

__all__ = ["__version__", "main"]
