"""Confirmed, allow-listed Linux dependency preparation for PhoneCóde."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from typing import Any

from .platform_support import packages_for, parse_os_release, select_package_manager
from .system_diagnostics import collect_system_diagnostics


class SystemPreparationError(RuntimeError):
    """A safe error that can be shown to the paired mobile administrator."""


class SystemPreparationManager:
    """Install only missing PhoneCóde prerequisites using cached sudo rights.

    The mobile client cannot choose a command, package, URL, path or shell
    fragment. The operation uses fixed package-manager argv and ``sudo -n``;
    it never asks the user to type an administrator password into a web view.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state = 'idle'
        self._message = 'Dependências ainda não verificadas.'
        self._operation = False
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen[Any] | None = None
        self._closed = False
        self._started_at: float | None = None
        self._finished_at: float | None = None

    @staticmethod
    def _manager_and_report() -> tuple[Any, dict[str, Any]]:
        report = collect_system_diagnostics(deep_venv_probe=False)
        try:
            from pathlib import Path
            release = parse_os_release(Path('/etc/os-release').read_text(encoding='utf-8'))
        except OSError:
            return None, report
        available = {
            name for name in ('apt-get', 'dnf', 'yum', 'pacman', 'zypper')
            if shutil.which(name)
        }
        return select_package_manager(release, available), report

    def start(self, *, confirmed: bool) -> dict[str, Any]:
        if confirmed is not True:
            raise SystemPreparationError('Confirme a preparação das dependências.')
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            raise SystemPreparationError('Por segurança, encerre o PhoneCóde e inicie como usuário Linux normal, não como root.')
        with self._lock:
            if self._closed:
                raise SystemPreparationError('O gerenciador de dependências está encerrando.')
            if self._operation:
                raise SystemPreparationError('Já existe uma preparação em andamento.')
            manager, report = self._manager_and_report()
            needs = list(report.get('missingNeeds', []))
            # Do not claim success when an unrepairable requirement (such as an
            # unsupported Python runtime or missing packaged QR module) remains.
            unrepairable = [
                check for check in report.get('checks', [])
                if check.get('required') and check.get('status') in {'error', 'missing'}
                and not check.get('repairable')
            ]
            if not needs and not unrepairable and report.get('summary', {}).get('ready'):
                self._state = 'ready'
                self._message = 'Todas as dependências obrigatórias estão disponíveis.'
                return {'ok': True, 'state': self._state, 'message': self._message}
            if unrepairable:
                self._state = 'blocked'
                self._message = 'Há um requisito que não pode ser corrigido automaticamente. Consulte o diagnóstico antes de continuar.'
                return {'ok': False, 'state': self._state, 'message': self._message}
            if not needs:
                self._state = 'ready'
                self._message = 'Não há pacotes de sistema ausentes para instalar.'
                return {'ok': True, 'state': self._state, 'message': self._message}
            if manager is None:
                self._state = 'unsupported'
                self._message = 'Não reconheci a distribuição e o gerenciador de pacotes. Nenhuma alteração foi feita; consulte as instruções manuais do diagnóstico.'
                return {'ok': False, 'state': self._state, 'message': self._message}
            if not shutil.which('sudo'):
                self._state = 'needs_terminal'
                self._message = 'O sudo não foi encontrado. Instale as dependências pelo gerenciador de pacotes da sua distribuição e execute novamente o diagnóstico.'
                return {'ok': False, 'state': self._state, 'message': self._message}
            self._operation = True
            self._state = 'checking_privileges'
            self._message = 'Verificando autorização administrativa já concedida no terminal...'
            self._started_at = time.time()
            self._finished_at = None
            self._thread = threading.Thread(
                target=self._worker, args=(manager, needs),
                name='phonecode-system-preparation', daemon=True,
            )
            self._thread.start()
            return {'ok': True, 'state': self._state, 'message': self._message}

    def _run(self, argv: list[str], timeout: int) -> bool:
        process: subprocess.Popen[Any] | None = None
        try:
            process = subprocess.Popen(
                argv,
                # Keep the caller's TTY/session identity so sudo's default
                # per-terminal timestamp can be reused after `sudo -v` in the
                # same SSH/TTY session. `sudo -n` below never prompts or reads
                # a password from the web client. Package-manager flags and
                # DEBIAN_FRONTEND keep the operation non-interactive.
                stdin=None,
                # Inherit terminal output so the user can see package-manager
                # progress and actionable errors on the Linux/SSH console.
                # The mobile UI receives only a safe status message.
                stdout=None,
                stderr=None,
                env={**os.environ, 'DEBIAN_FRONTEND': 'noninteractive'},
                start_new_session=False,
            )
            with self._lock:
                if self._closed:
                    self._terminate_process(process)
                    return False
                self._process = process
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._terminate_process(process)
                return False
            return process.returncode == 0
        except OSError:
            return False
        finally:
            with self._lock:
                if self._process is process:
                    self._process = None

    @staticmethod
    def _terminate_process(process: subprocess.Popen[Any]) -> None:
        if process.poll() is not None:
            return
        # The process intentionally remains in the caller's terminal session
        # for sudo timestamp matching. Terminate the sudo/package-manager
        # supervisor directly; sudo forwards termination to its command.
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass

    def _set_state(self, state: str, message: str) -> None:
        with self._lock:
            self._state = state
            self._message = message

    def _worker(self, manager: Any, needs: list[str]) -> None:
        try:
            sudo = shutil.which('sudo')
            if not sudo or not self._run([sudo, '-n', '-v'], timeout=8):
                self._set_state(
                    'needs_terminal',
                    'A autorização administrativa não está ativa. Encerre o PhoneCóde; no mesmo terminal/SSH, execute `sudo -v` e reinicie `phonecode --headless`. Depois tente novamente pelo celular. Alternativamente, execute `phonecode prepare-system` no terminal para autorizar a instalação interativamente. Nenhuma alteração foi feita.',
                )
                return
            packages = packages_for(manager, needs)
            if not packages:
                self._set_state('ready', 'Todas as dependências obrigatórias estão disponíveis.')
                return
            if manager.update_args:
                self._set_state('updating', 'Atualizando a lista de pacotes da distribuição...')
                if not self._run([sudo, '-n', manager.executable, *manager.update_args], timeout=240):
                    self._set_state('failed', 'Não foi possível atualizar a lista de pacotes. Confira a rede e o gerenciador de pacotes no computador.')
                    return
            self._set_state('installing', 'Instalando somente as dependências ausentes...')
            if not self._run([sudo, '-n', manager.executable, *manager.install_args, *packages], timeout=480):
                self._set_state('failed', 'A instalação das dependências falhou. Consulte o terminal do computador e execute o diagnóstico novamente.')
                return
            report = collect_system_diagnostics(deep_venv_probe=True)
            if report['summary']['ready']:
                self._set_state('ready', 'As dependências obrigatórias foram preparadas com sucesso.')
            else:
                self._set_state('failed', 'A instalação terminou, mas ainda há requisitos pendentes. Atualize o diagnóstico para ver quais.')
        finally:
            with self._lock:
                self._operation = False
                self._finished_at = time.time()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                'state': self._state,
                'message': self._message,
                'busy': self._operation,
                'startedAt': self._started_at,
                'finishedAt': self._finished_at,
            }

    def close(self) -> None:
        with self._lock:
            self._closed = True
        with self._lock:
            process = self._process
        if process is not None:
            self._terminate_process(process)
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=2.0)


def prepare_system_interactive(*, confirmed: bool) -> int:
    """Run the same allow-listed package preparation from a real TTY."""
    if not confirmed:
        print('Operação cancelada.')
        return 1
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        print('Por segurança, execute `phonecode prepare-system` como usuário normal, sem sudo.')
        return 2
    manager, report = SystemPreparationManager._manager_and_report()
    needs = list(report.get('missingNeeds', []))
    unrepairable = [
        check for check in report.get('checks', [])
        if check.get('required') and check.get('status') in {'error', 'missing'}
        and not check.get('repairable')
    ]
    if unrepairable:
        print('Há requisitos obrigatórios que não podem ser corrigidos instalando pacotes do sistema. Nenhuma alteração foi feita.')
        for check in unrepairable:
            print(f"- {check.get('label', 'Requisito')}: {check.get('detail', 'verifique o diagnóstico')}")
        return 2
    if not needs:
        print('Não há dependências de sistema ausentes.')
        return 0 if report.get('summary', {}).get('ready') else 2
    if manager is None:
        print('Distribuição não reconhecida. Nenhum comando foi executado; instale openssl, iproute2 e python3-venv pelo gerenciador de pacotes da sua distribuição.')
        return 3
    sudo = shutil.which('sudo')
    if not sudo:
        print('sudo não encontrado. Instale os pacotes manualmente como administrador.')
        return 4
    packages = packages_for(manager, needs)
    print('Serão instalados somente estes pacotes: ' + ', '.join(packages))
    prefix = [sudo]
    if manager.update_args:
        update = prefix + [manager.executable, *manager.update_args]
        print('$ ' + ' '.join(update))
        if subprocess.run(update, check=False).returncode != 0:
            print('Não foi possível atualizar a lista de pacotes.')
            return 5
    install = prefix + [manager.executable, *manager.install_args, *packages]
    print('$ ' + ' '.join(install))
    if subprocess.run(install, check=False).returncode != 0:
        print('A instalação de dependências falhou.')
        return 6
    after = collect_system_diagnostics(deep_venv_probe=True)
    print('Preparação concluída.' if after['summary']['ready'] else 'Ainda existem requisitos pendentes; execute `phonecode diagnose`.')
    return 0 if after['summary']['ready'] else 7
