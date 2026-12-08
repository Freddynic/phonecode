"""Linux distribution and system-package-manager compatibility helpers."""
from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import Iterable, Mapping


@dataclass(frozen=True)
class PackageManager:
    key: str
    executable: str
    install_args: tuple[str, ...]
    update_args: tuple[str, ...]
    iproute_package: str
    venv_packages: tuple[str, ...]


PACKAGE_MANAGERS: dict[str, PackageManager] = {
    "apt": PackageManager(
        "apt", "apt-get", ("install", "-y"), ("update",),
        "iproute2", ("python3-venv",),
    ),
    "dnf": PackageManager(
        "dnf", "dnf", ("install", "-y"), (),
        "iproute", ("python3", "python3-pip"),
    ),
    "yum": PackageManager(
        "yum", "yum", ("install", "-y"), (),
        "iproute", ("python3", "python3-pip"),
    ),
    "pacman": PackageManager(
        "pacman", "pacman", ("-S", "--needed", "--noconfirm"), (),
        "iproute2", ("python", "python-pip"),
    ),
    "zypper": PackageManager(
        "zypper", "zypper", ("--non-interactive", "install"), (),
        "iproute2", ("python3-base", "python3-pip"),
    ),
}


def parse_os_release(content: str) -> dict[str, str]:
    """Parse the simple KEY=VALUE format used by /etc/os-release."""
    values: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        try:
            parsed = shlex.split(raw_value, posix=True)
            value = parsed[0] if parsed else ""
        except ValueError:
            value = raw_value.strip().strip('"').strip("'")
        values[key] = value
    return values


def select_package_manager(
    os_release: Mapping[str, str], available_commands: Iterable[str]
) -> PackageManager | None:
    """Choose a package manager using distro identity, then available tools."""
    available = set(available_commands)
    distro_tokens = {
        token.casefold()
        for token in (os_release.get("ID", "") + " " + os_release.get("ID_LIKE", "")).split()
    }

    preferences: list[str] = []
    if distro_tokens & {"linuxmint", "ubuntu", "debian", "pop", "elementary", "zorin"}:
        preferences.extend(("apt",))
    if distro_tokens & {"fedora", "rhel", "centos", "rocky", "almalinux", "ol", "redhat"}:
        preferences.extend(("dnf", "yum"))
    if distro_tokens & {"arch", "manjaro", "endeavouros", "artix"}:
        preferences.append("pacman")
    if any(token.startswith("opensuse") or token in {"suse", "sles", "sled"} for token in distro_tokens):
        preferences.append("zypper")

    # Do not infer a package manager from its mere presence. On an unknown
    # distro (or an immutable image with compatibility tools installed),
    # guessing could modify the wrong package database.
    seen: set[str] = set()
    for key in preferences:
        if key in seen:
            continue
        seen.add(key)
        manager = PACKAGE_MANAGERS[key]
        if manager.executable in available:
            return manager
    return None


def packages_for(manager: PackageManager, needs: Iterable[str]) -> list[str]:
    """Return distro-specific package names for missing runtime capabilities."""
    requested = set(needs)
    packages: list[str] = []
    if "openssl" in requested:
        packages.append("openssl")
    if "iproute" in requested:
        packages.append(manager.iproute_package)
    if "venv" in requested:
        packages.extend(manager.venv_packages)
    # Retain order while avoiding duplicate package arguments.
    return list(dict.fromkeys(packages))
