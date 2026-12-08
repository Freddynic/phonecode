"""Public PhoneCóde package namespace with legacy implementation aliases.

The implementation modules remain in ``codphone`` during this 0.9.x
compatibility transition. New integrations can import them through
``phonecode`` without depending on the historical package name.
"""
from __future__ import annotations

import importlib
import sys

from codphone import __version__

_MODULES = (
    "adapters", "adapters.base", "adapters.codex", "adapters.registry",
    "admin_config", "approvals", "app", "bootstrap_server", "config",
    "control_server", "codex", "conversation", "http_server",
    "platform_support", "rate_limit", "security", "setup_assistant",
    "system_cli", "system_dependencies",
    "system_diagnostics", "tls",
)

_package = sys.modules[__name__]
for _module_name in _MODULES:
    _module = importlib.import_module(f"codphone.{_module_name}")
    _alias = f"{__name__}.{_module_name}"
    sys.modules[_alias] = _module
    if "." not in _module_name:
        setattr(_package, _module_name, _module)
    else:
        _parent_name, _child_name = _module_name.rsplit(".", 1)
        _parent = sys.modules[f"{__name__}.{_parent_name}"]
        setattr(_parent, _child_name, _module)

__all__ = ["__version__"] + [name for name in _MODULES if "." not in name]
