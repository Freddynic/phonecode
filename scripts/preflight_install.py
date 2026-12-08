#!/usr/bin/env python3
"""Read-only, beginner-friendly preflight for the PhoneCóde installer."""
from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from codphone.platform_support import packages_for, parse_os_release, select_package_manager  # noqa: E402
from codphone.system_diagnostics import MIN_PYTHON, _probe_venv  # noqa: E402


def main() -> int:
    print("PhoneCóde — verificação inicial do Linux\n", flush=True)
    if platform.system() != "Linux":
        print("[ERRO] O servidor PhoneCóde requer Linux.")
        return 2
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("[ERRO] Não execute o instalador como root. Use seu usuário normal; o instalador pedirá sudo somente para dependências do sistema.")
        return 2

    try:
        release = parse_os_release(Path("/etc/os-release").read_text(encoding="utf-8"))
    except OSError:
        release = {}
    distro = release.get("PRETTY_NAME") or release.get("NAME") or "Linux não identificado"
    print(f"Sistema: {distro}")
    print(f"Arquitetura: {platform.machine() or 'desconhecida'}")
    print(f"Python: {platform.python_version()}")

    if sys.version_info < MIN_PYTHON:
        print("[ERRO] Python 3.10 ou superior é obrigatório. Atualize o Python pela distribuição e execute novamente.")
        return 2

    needs: list[str] = []
    openssl = shutil.which("openssl")
    ip = shutil.which("ip")
    venv_ok, venv_detail = _probe_venv()
    for label, present, need in (
        ("OpenSSL", bool(openssl), "openssl"),
        ("iproute2 (comando ip)", bool(ip), "iproute"),
        ("Python venv", venv_ok, "venv"),
    ):
        print(f"[{'OK' if present else 'AUSENTE'}] {label}" + (f" — {venv_detail}" if need == "venv" and not present else ""))
        if not present:
            needs.append(need)

    if not needs:
        print("\nTudo pronto para instalar o PhoneCóde.")
        return 0

    available = {name for name in ("apt-get", "dnf", "yum", "pacman", "zypper") if shutil.which(name)}
    manager = select_package_manager(release, available)
    if manager is None:
        print("\n[AVISO] Não reconheci um gerenciador de pacotes seguro para esta distribuição.")
        print("Nenhuma alteração foi feita. Instale manualmente OpenSSL, iproute2 e o pacote venv do Python.")
        return 3

    packages = packages_for(manager, needs)
    print(f"\nGerenciador reconhecido: {manager.executable}")
    print("Dependências de sistema ausentes: " + ", ".join(packages))
    print("O instalador pedirá confirmação e usará sudo somente para esses pacotes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
