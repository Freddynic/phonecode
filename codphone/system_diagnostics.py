"""Local, read-only diagnostics for PhoneCóde and its Linux host."""
from __future__ import annotations

import importlib.util
import os
import pwd
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .platform_support import parse_os_release, packages_for, select_package_manager

MIN_PYTHON = (3, 10)
VENV_PROBE_TIMEOUT = 15


def _read_os_release(path: Path = Path('/etc/os-release')) -> dict[str, str]:
    try:
        return parse_os_release(path.read_text(encoding='utf-8'))
    except OSError:
        return {}


def _probe_venv() -> tuple[bool, str]:
    """Actually create a tiny temporary venv; importing venv alone is insufficient."""
    try:
        with tempfile.TemporaryDirectory(prefix='phonecode-venv-check-') as directory:
            target = Path(directory) / 'probe'
            # Match the installer's real command: a usable venv must also
            # bootstrap pip, not merely create pyvenv.cfg.
            result = subprocess.run(
                [sys.executable, '-m', 'venv', str(target)],
                capture_output=True,
                text=True,
                timeout=VENV_PROBE_TIMEOUT,
                check=False,
            )
            if result.returncode == 0 and (target / 'pyvenv.cfg').is_file():
                pip_path = target / ('Scripts/pip.exe' if os.name == 'nt' else 'bin/pip')
                if pip_path.is_file():
                    return True, 'O Python cria ambientes virtuais e inicializa o pip.'
                return False, 'O ambiente virtual foi criado, mas o pip não foi inicializado.'
            detail = (result.stderr or result.stdout or '').strip().splitlines()
            if detail:
                return False, detail[-1][:180]
            return False, 'O comando python -m venv não conseguiu criar um ambiente.'
    except subprocess.TimeoutExpired:
        return False, 'A verificação de ambiente virtual excedeu o tempo limite.'
    except (OSError, RuntimeError) as exc:
        return False, str(exc)[:180]


def _probe_venv_modules() -> tuple[bool, str]:
    """Fast check for interactive/mobile diagnostics; does not create a venv."""
    if importlib.util.find_spec('venv') is None:
        return False, 'Módulo Python venv ausente; instale o pacote de suporte a ambientes virtuais.'
    if importlib.util.find_spec('ensurepip') is None:
        return False, 'Módulo ensurepip ausente; o Python não consegue inicializar pip em um ambiente virtual.'
    return True, 'Módulos venv e ensurepip encontrados. O instalador faz uma criação real de teste.'


def _memory_mb() -> dict[str, int | None]:
    values: dict[str, int] = {}
    try:
        for line in Path('/proc/meminfo').read_text(encoding='ascii').splitlines():
            key, sep, remainder = line.partition(':')
            if sep and key in {'MemTotal', 'MemAvailable'}:
                values[key] = max(0, int(remainder.strip().split()[0]) // 1024)
    except (OSError, ValueError, IndexError):
        return {'totalMb': None, 'availableMb': None}
    return {'totalMb': values.get('MemTotal'), 'availableMb': values.get('MemAvailable')}


def collect_system_diagnostics(
    *, base_dir: Path | None = None, workspace: Path | None = None,
    deep_venv_probe: bool = False,
) -> dict[str, Any]:
    """Return local facts and safe repair hints; never changes the system.

    Mobile HTTP diagnostics use a fast module check. Explicit CLI diagnostics,
    the installer preflight and post-install verification perform a real venv
    creation test, including pip bootstrap.
    """
    base_dir = Path(base_dir or (Path.home() / 'chatgpt-local'))
    workspace = Path(workspace or (base_dir / 'workspace'))
    os_release = _read_os_release()
    available_managers = {
        name for name in ('apt-get', 'dnf', 'yum', 'pacman', 'zypper')
        if shutil.which(name)
    }
    manager = select_package_manager(os_release, available_managers)

    checks: list[dict[str, Any]] = []
    missing_needs: list[str] = []

    python_ok = sys.version_info >= MIN_PYTHON
    checks.append({
        'id': 'python', 'label': 'Python',
        'status': 'ok' if python_ok else 'error', 'required': True,
        'detail': f'{platform.python_version()} (mínimo 3.10)' if python_ok else f'{platform.python_version()} encontrado; é necessário Python 3.10 ou superior.',
        'repairable': False,
    })

    openssl_path = shutil.which('openssl')
    checks.append({
        'id': 'openssl', 'label': 'OpenSSL',
        'status': 'ok' if openssl_path else 'missing', 'required': True,
        'detail': f'Encontrado em {openssl_path}' if openssl_path else 'O comando openssl não foi encontrado.',
        'repairable': not bool(openssl_path),
    })
    if not openssl_path:
        missing_needs.append('openssl')

    ip_path = shutil.which('ip')
    checks.append({
        'id': 'iproute', 'label': 'Ferramentas de rede (iproute2)',
        'status': 'ok' if ip_path else 'missing', 'required': True,
        'detail': f'Comando ip encontrado em {ip_path}' if ip_path else 'O comando ip não foi encontrado.',
        'repairable': not bool(ip_path),
    })
    if not ip_path:
        missing_needs.append('iproute')

    venv_ok, venv_detail = _probe_venv() if deep_venv_probe else _probe_venv_modules()
    checks.append({
        'id': 'venv', 'label': 'Ambientes virtuais Python',
        'status': 'ok' if venv_ok else 'missing', 'required': True,
        'detail': venv_detail, 'repairable': not venv_ok,
    })
    if not venv_ok:
        missing_needs.append('venv')

    qrcode_ok = importlib.util.find_spec('qrcode') is not None
    checks.append({
        'id': 'qrcode', 'label': 'Biblioteca QR',
        'status': 'ok' if qrcode_ok else 'missing', 'required': True,
        'detail': 'Biblioteca Python disponível.' if qrcode_ok else 'Dependência interna ausente; reinstale o pacote PhoneCóde pelo instalador oficial do projeto.',
        'repairable': False,
    })

    is_root = hasattr(os, 'geteuid') and os.geteuid() == 0
    try:
        current_user = pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, OSError, AttributeError):
        current_user = 'usuário atual'
    checks.append({
        'id': 'user', 'label': 'Usuário Linux',
        # Running as root is a blocking security error, not a harmless warning.
        'status': 'error' if is_root else 'ok', 'required': True,
        'detail': 'PhoneCóde foi iniciado como root; encerre e inicie como usuário normal.' if is_root else f'Executando como {current_user}.',
        'repairable': False,
    })

    distro = os_release.get('PRETTY_NAME') or os_release.get('NAME') or platform.system() or 'Linux não identificado'
    manager_key = manager.key if manager else None
    checks.append({
        'id': 'package-manager', 'label': 'Gerenciador de pacotes',
        'status': 'ok' if manager else 'unknown', 'required': False,
        'detail': f'{manager.executable} reconhecido para esta distribuição.' if manager else 'Distribuição ou gerenciador não reconhecido. PhoneCóde não vai adivinhar comandos de instalação.',
        'repairable': False,
    })

    git_path = shutil.which('git')
    git_status = 'warning'
    git_detail = 'Git não encontrado. Ele é opcional para o núcleo e recomendado pelo Codex para recursos auxiliares de PR.'
    if git_path:
        try:
            git_result = subprocess.run(
                [git_path, '--version'], capture_output=True, text=True,
                timeout=3, check=False,
            )
            match = re.search(r'(?<!\d)(\d+)\.(\d+)(?:\.(\d+))?', git_result.stdout or '')
            if git_result.returncode == 0 and match:
                version_tuple = tuple(int(part or 0) for part in match.groups())
                git_status = 'ok' if version_tuple >= (2, 23, 0) else 'warning'
                git_detail = f"Git {'.'.join(str(part) for part in version_tuple)} encontrado." + (
                    '' if git_status == 'ok' else ' A versão 2.23 ou superior é recomendada para recursos auxiliares do Codex.'
                )
            else:
                git_detail = 'Git foi encontrado, mas não foi possível identificar sua versão.'
        except (OSError, subprocess.TimeoutExpired):
            git_detail = 'Git foi encontrado, mas a consulta da versão falhou.'
    checks.append({
        'id': 'git', 'label': 'Git (opcional para o núcleo)',
        'status': git_status, 'required': False, 'detail': git_detail,
        'repairable': False,
    })

    sudo_path = shutil.which('sudo')
    checks.append({
        'id': 'sudo', 'label': 'Autorização administrativa',
        'status': 'ok' if sudo_path else 'warning', 'required': False,
        'detail': 'sudo disponível para preparar dependências após confirmação no terminal.' if sudo_path else 'sudo não encontrado; dependências ausentes precisarão ser instaladas manualmente pelo administrador.',
        'repairable': False,
    })

    machine = platform.machine()[:64] or 'desconhecida'
    normalized_machine = machine.casefold()
    architecture_status = 'ok' if normalized_machine in {'x86_64', 'amd64'} else 'warning'
    checks.append({
        'id': 'architecture', 'label': 'Arquitetura', 'status': architecture_status,
        'required': False,
        'detail': f'{machine}. x86_64 é a referência principal; outras arquiteturas precisam de validação física.',
        'repairable': False,
    })

    try:
        disk_free_mb = shutil.disk_usage(base_dir if base_dir.exists() else Path.home()).free // (1024 * 1024)
    except OSError:
        disk_free_mb = None
    try:
        workspace_access = workspace.is_dir() and os.access(workspace, os.R_OK | os.W_OK | os.X_OK)
    except OSError:
        workspace_access = False
    checks.append({
        'id': 'workspace', 'label': 'Pasta de trabalho',
        'status': 'ok' if workspace_access else 'warning', 'required': True,
        'detail': 'Pasta existente e acessível para leitura e escrita.' if workspace_access else 'A pasta de trabalho não existe ou não permite leitura e escrita ao usuário atual.',
        'repairable': False,
    })

    install_packages = packages_for(manager, missing_needs) if manager else []
    hard_errors = sum(1 for item in checks if item['required'] and item['status'] == 'error')
    missing_required = sum(1 for item in checks if item['required'] and item['status'] == 'missing')
    memory = _memory_mb()
    # Codex CLI's own published system guidance is distinct from PhoneCóde's core.
    if memory['totalMb'] is not None:
        memory_advisory = 'below_codex_documented_minimum' if memory['totalMb'] < 4096 else ('below_codex_recommended' if memory['totalMb'] < 8192 else 'comfortable')
        if memory_advisory == 'below_codex_documented_minimum':
            memory_detail = f"{memory['totalMb']} MB detectados. A documentação do Codex CLI indica 4 GB como mínimo; PhoneCóde Core não declara esse mínimo."
        elif memory_advisory == 'below_codex_recommended':
            memory_detail = f"{memory['totalMb']} MB detectados. O Codex CLI recomenda 8 GB; tarefas grandes podem ficar limitadas."
        else:
            memory_detail = f"{memory['totalMb']} MB detectados; acima da recomendação de 8 GB para o Codex CLI."
    else:
        memory_advisory = 'unknown'
        memory_detail = 'Não foi possível ler a memória total do computador.'
    checks.append({
        'id': 'memory', 'label': 'Memória para o agente Codex',
        'status': 'warning' if memory_advisory in {'below_codex_documented_minimum', 'below_codex_recommended', 'unknown'} else 'ok',
        'required': False, 'detail': memory_detail, 'repairable': False,
    })
    warnings = sum(1 for item in checks if item['status'] in {'warning', 'unknown'})

    return {
        'ok': hard_errors == 0 and missing_required == 0,
        'distribution': distro[:160],
        'distributionId': os_release.get('ID', '')[:64],
        'distributionVersion': os_release.get('VERSION_ID', '')[:64],
        'packageManager': manager_key,
        'packageManagerExecutable': manager.executable if manager else None,
        'architecture': machine,
        'pythonVersion': platform.python_version(),
        'cpuCount': os.cpu_count(),
        'memory': {**memory, 'codexAdvisory': memory_advisory},
        'diskFreeMb': disk_free_mb,
        'workspace': str(workspace),
        'runningAsRoot': is_root,
        'checks': checks,
        'missingNeeds': missing_needs,
        'installPackages': install_packages,
        'canPrepare': bool(missing_needs and manager and not is_root and shutil.which('sudo')),
        'summary': {
            'errors': hard_errors,
            'missing': missing_required,
            'warnings': warnings,
            'ready': hard_errors == 0 and missing_required == 0,
        },
    }
