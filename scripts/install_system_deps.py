#!/usr/bin/env python3
"""Install only the missing OS packages required by PhoneCóde."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from codphone.platform_support import (  # noqa: E402
    packages_for,
    parse_os_release,
    select_package_manager,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--needs", nargs="+", choices=("openssl", "iproute", "venv"), required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--os-release-file", default="/etc/os-release")
    parser.add_argument("--path", default=os.environ.get("PATH", ""))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    release_path = Path(args.os_release_file)
    try:
        os_release = parse_os_release(release_path.read_text(encoding="utf-8"))
    except OSError as exc:
        print(f"Erro: não consegui identificar a distribuição Linux: {exc}", file=sys.stderr)
        return 2

    available = {
        "apt-get", "dnf", "yum", "pacman", "zypper"
    }
    available = {name for name in available if shutil.which(name, path=args.path)}
    manager = select_package_manager(os_release, available)
    if manager is None:
        distro = os_release.get("PRETTY_NAME") or os_release.get("ID") or "Linux desconhecido"
        print(
            f"Não reconheci um gerenciador de pacotes compatível em {distro}. "
            "Instale manualmente OpenSSL, iproute2 (com o comando 'ip') e suporte a Python venv.",
            file=sys.stderr,
        )
        return 3

    packages = packages_for(manager, args.needs)
    if not packages:
        print("Nenhum pacote adicional necessário.")
        return 0

    prefix: list[str] = []
    if os.geteuid() != 0:
        sudo = shutil.which("sudo", path=args.path)
        if not sudo:
            print(
                "Erro: preciso de sudo para instalar dependências do sistema. "
                f"Execute manualmente: {manager.executable} "
                f"{' '.join(manager.install_args)} {' '.join(packages)}",
                file=sys.stderr,
            )
            return 4
        prefix.append(sudo)

    if args.dry_run:
        if manager.update_args:
            print("$ " + " ".join(prefix + [manager.executable, *manager.update_args]))
        print("$ " + " ".join(prefix + [manager.executable, *manager.install_args, *packages]))
        return 0

    env = os.environ.copy()
    if manager.update_args:
        update_command = prefix + [manager.executable, *manager.update_args]
        print("Atualizando índices de pacotes...", flush=True)
        update_result = subprocess.run(update_command, check=False, env=env)
        if update_result.returncode != 0:
            print("Erro ao atualizar os índices de pacotes.", file=sys.stderr)
            return update_result.returncode or 1

    install_command = prefix + [manager.executable, *manager.install_args, *packages]
    print("Instalando dependências: " + ", ".join(packages), flush=True)
    result = subprocess.run(install_command, check=False, env=env)
    if result.returncode != 0:
        print("Erro ao instalar dependências do sistema.", file=sys.stderr)
        return result.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
