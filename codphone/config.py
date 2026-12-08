"""Application configuration and local-network discovery."""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .admin_config import AdminConfigError, AdminConfigStore


# PhoneCóde is a local-LAN product. Do not silently turn an explicit --network
# value into a public or all-addresses listener. VPN/remote access needs a
# separately designed and authenticated transport rather than a wider CIDR.
RFC1918_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
MAX_LAN_PREFIX_LENGTH = 16


def validate_local_network(address: ipaddress.IPv4Address, network: ipaddress.IPv4Network) -> None:
    """Allow only bounded RFC1918 networks that contain the server address."""
    if not any(address in private for private in RFC1918_NETWORKS):
        raise SystemExit(
            "O PhoneCóde aceita somente endereços IPv4 privados RFC1918. "
            "Acesso por IP público ou VPN deve usar uma solução remota própria."
        )
    if not any(network.subnet_of(private) for private in RFC1918_NETWORKS):
        raise SystemExit(
            "A rede autorizada precisa estar inteiramente dentro de uma rede privada RFC1918 "
            "(10/8, 172.16/12 ou 192.168/16)."
        )
    if network.prefixlen < MAX_LAN_PREFIX_LENGTH:
        raise SystemExit(
            "A rede autorizada está ampla demais. Use uma sub-rede /16 ou menor, "
            "por exemplo 192.168.1.0/24; redes mais amplas não são aceitas."
        )
    if address not in network:
        raise SystemExit("A rede --network precisa conter o endereço --host.")


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    network: ipaddress.IPv4Network
    base_dir: Path
    workspace: Path
    thread_file: Path
    session_file: Path
    no_open: bool = False
    setup_port: int = 8764
    headless: bool = False
    admin_config_file: Path | None = None


def thread_file_for_workspace(settings: "Settings", workspace: Path) -> Path:
    """A conversa com o Codex é uma só, qualquer que seja a pasta de trabalho.

    Trocar de pasta muda só onde o Codex trabalha; a conversa continua.
    """
    return settings.thread_file


def detect_lan_ip() -> str:
    """Ask the routing table which IPv4 address is used for an external route."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # This documentation-only destination is not contacted; connect()
            # asks the local kernel to select a route/source address.
            probe.connect(("192.0.2.1", 9))
            candidate = probe.getsockname()[0]
            if candidate and not candidate.startswith("127."):
                return candidate
    except OSError:
        pass

    try:
        result = subprocess.run(
            ["hostname", "-I"], capture_output=True, text=True,
            timeout=3, check=False,
        )
        for item in result.stdout.split():
            try:
                address = ipaddress.ip_address(item)
            except ValueError:
                continue
            if address.version == 4 and not address.is_loopback and not address.is_link_local:
                return str(address)
    except (OSError, subprocess.SubprocessError):
        pass

    raise SystemExit(
        "Não consegui detectar o IPv4 da rede local. Verifique a conexão ou informe "
        "manualmente com --host 192.168.x.x."
    )


def detect_lan_network(host_ip: str) -> ipaddress.IPv4Network:
    """Find the connected IPv4 route containing host_ip."""
    address = ipaddress.ip_address(host_ip)
    if address.version != 4:
        raise SystemExit("O endereço --host precisa ser IPv4.")

    try:
        result = subprocess.run(
            ["ip", "-4", "route", "show"], capture_output=True,
            text=True, timeout=3, check=False,
        )
        matches: list[ipaddress.IPv4Network] = []
        for line in result.stdout.splitlines():
            fields = line.split()
            if not fields or fields[0] == "default":
                continue
            try:
                network = ipaddress.ip_network(fields[0], strict=False)
            except ValueError:
                continue
            if isinstance(network, ipaddress.IPv4Network) and address in network:
                matches.append(network)
        if matches:
            detected = max(matches, key=lambda item: item.prefixlen)
            if detected.prefixlen >= MAX_LAN_PREFIX_LENGTH:
                return detected
    except (OSError, subprocess.SubprocessError):
        pass

    fallback = ipaddress.ip_network(f"{host_ip}/24", strict=False)
    print(
        f"Aviso: não consegui detectar a máscara da rede; usando {fallback}. "
        "Se sua rede não for /24, use --network CIDR."
    )
    return fallback


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phonecode",
        description="PhoneCóde — controle local de agentes de IA no Linux",
    )
    parser.add_argument("--version", action="version", version=f"PhoneCóde {__version__}")
    parser.add_argument("--host", default=None, help="IPv4 local (detectado automaticamente)")
    parser.add_argument("--network", default=None, help="Rede permitida em CIDR, ex.: 192.168.1.0/24")
    parser.add_argument("--port", type=int, default=8765, help="Porta HTTPS local (padrão: 8765)")
    parser.add_argument("--setup-port", type=int, default=8764, help="Porta HTTP temporária para baixar o certificado CA (padrão: 8764)")
    parser.add_argument("--workspace", default=None, help="Pasta de trabalho do agente (sobrepõe a configuração salva)")
    parser.add_argument("--no-open", action="store_true", help="Não abrir a tela de pareamento no computador")
    parser.add_argument("--headless", action="store_true", help="Executar sem interface gráfica; exige terminal interativo e mostra QR/links para pareamento")
    return parser


def load_settings(argv: list[str] | None = None) -> Settings:
    args = build_parser().parse_args(argv)
    host = args.host or detect_lan_ip()
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise SystemExit("O endereço informado em --host não é válido.") from exc
    if address.version != 4 or address.is_loopback or address.is_link_local:
        raise SystemExit("Use um IPv4 válido da rede local, não 127.0.0.1 ou endereço link-local.")
    if not 1 <= args.port <= 65535 or not 1 <= args.setup_port <= 65535:
        raise SystemExit("As portas precisam estar entre 1 e 65535.")
    if args.port == args.setup_port:
        raise SystemExit("As portas HTTPS e de configuração HTTP precisam ser diferentes.")

    if args.network:
        try:
            network = ipaddress.ip_network(args.network, strict=False)
        except ValueError as exc:
            raise SystemExit("A rede informada em --network não é válida.") from exc
    else:
        network = detect_lan_network(str(address))

    if not isinstance(network, ipaddress.IPv4Network):
        raise SystemExit("A rede --network precisa ser IPv4.")
    validate_local_network(address, network)

    # Keep the existing data location. A workspace selected from the phone is
    # saved for the next manual start; an explicit CLI argument takes priority.
    base_dir = Path.home() / "chatgpt-local"
    admin_config_file = base_dir / "server_config.json"
    if args.workspace is not None:
        try:
            workspace = AdminConfigStore(admin_config_file, base_dir)._validate_directory(
                args.workspace
            )
        except AdminConfigError as exc:
            raise SystemExit(f"Pasta de trabalho recusada: {exc}") from exc
    else:
        try:
            saved_workspace = AdminConfigStore(admin_config_file, base_dir).workspace()
        except AdminConfigError as exc:
            raise SystemExit(f"Configuração salva inválida: {exc}") from exc
        workspace = saved_workspace or (base_dir / "workspace")
    return Settings(
        host=str(address),
        port=args.port,
        network=network,
        base_dir=base_dir,
        workspace=workspace,
        thread_file=base_dir / "thread_id.txt",
        session_file=base_dir / "sessions_https.json",
        no_open=args.no_open or args.headless,
        setup_port=args.setup_port,
        headless=args.headless,
        admin_config_file=admin_config_file,
    )
