from __future__ import annotations

import io
import json
import unittest
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codphone.system_cli import main as system_cli_main
from codphone.system_diagnostics import collect_system_diagnostics
from codphone.system_dependencies import SystemPreparationError, SystemPreparationManager


class SystemDiagnosticsTests(unittest.TestCase):
    def test_report_contains_safe_system_checks_and_no_credentials(self):
        report = collect_system_diagnostics(
            base_dir=Path.home() / 'chatgpt-local',
            workspace=Path.home() / 'chatgpt-local' / 'workspace',
        )
        self.assertIn('distribution', report)
        self.assertIn('architecture', report)
        self.assertIn('memory', report)
        self.assertIn('checks', report)
        check_ids = {item['id'] for item in report['checks']}
        self.assertTrue({'python', 'openssl', 'iproute', 'venv', 'qrcode', 'user', 'package-manager', 'memory'} <= check_ids)
        memory_check = next(item for item in report['checks'] if item['id'] == 'memory')
        self.assertFalse(memory_check['required'], 'RAM do Codex não pode virar requisito obrigatório do PhoneCóde Core')
        self.assertIn(report['memory']['codexAdvisory'], {'below_codex_documented_minimum', 'below_codex_recommended', 'comfortable', 'unknown'})
        self.assertNotIn('auth.json', json.dumps(report))
        self.assertNotIn('token', json.dumps(report).casefold())


    def test_low_ram_is_advisory_and_does_not_block_core_readiness(self):
        from codphone import system_diagnostics as diagnostics
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / 'phonecode-data'
            workspace = base / 'workspace'
            workspace.mkdir(parents=True)
            which = {'openssl': '/usr/bin/openssl', 'ip': '/usr/sbin/ip', 'apt-get': '/usr/bin/apt-get'}
            with (
                patch.object(diagnostics, '_read_os_release', return_value={'ID': 'debian', 'PRETTY_NAME': 'Debian Test'}),
                patch.object(diagnostics, '_probe_venv', return_value=(True, 'venv OK')),
                patch.object(diagnostics, '_memory_mb', return_value={'totalMb': 2048, 'availableMb': 1024}),
                patch.object(diagnostics.importlib.util, 'find_spec', return_value=object()),
                patch.object(diagnostics.shutil, 'which', side_effect=lambda name: which.get(name)),
                patch.object(diagnostics.os, 'geteuid', return_value=1000),
                patch.object(diagnostics.os, 'getuid', return_value=1000),
            ):
                report = diagnostics.collect_system_diagnostics(base_dir=base, workspace=workspace)
            memory_check = next(item for item in report['checks'] if item['id'] == 'memory')
            self.assertEqual(report['memory']['codexAdvisory'], 'below_codex_documented_minimum')
            self.assertEqual(memory_check['status'], 'warning')
            self.assertFalse(memory_check['required'])
            for optional_id in ('git', 'sudo'):
                optional_check = next(item for item in report['checks'] if item['id'] == optional_id)
                self.assertFalse(optional_check['required'], f'{optional_id} não é requisito do núcleo PhoneCóde')
            self.assertTrue(report['summary']['ready'], 'RAM baixa para o Codex e ferramentas opcionais não devem impedir o núcleo PhoneCóde de estar pronto')


    def test_collect_mobile_diagnostics_does_not_run_slow_venv_creation(self):
        from codphone import system_diagnostics as diagnostics
        with patch.object(diagnostics, '_probe_venv', side_effect=AssertionError('slow probe must not run')):
            report = diagnostics.collect_system_diagnostics()
        venv_check = next(item for item in report['checks'] if item['id'] == 'venv')
        self.assertIn('venv', venv_check['detail'].casefold())

    def test_mobile_diagnostics_use_fast_venv_module_check(self):
        from codphone import system_diagnostics as diagnostics
        with (
            patch.object(diagnostics, '_probe_venv', side_effect=AssertionError('deep probe must not run in HTTP diagnostics')),
            patch.object(diagnostics.importlib.util, 'find_spec', side_effect=lambda name: object() if name in {'venv', 'ensurepip', 'qrcode'} else None),
        ):
            ok, detail = diagnostics._probe_venv_modules()
        self.assertTrue(ok)
        self.assertIn('instalador', detail)

    def test_cli_diagnose_json_outputs_structured_report(self):
        sample = {
            'summary': {'ready': True}, 'distribution': 'Test Linux',
            'checks': [], 'missingNeeds': [], 'installPackages': [],
        }
        output = io.StringIO()
        with patch('codphone.system_cli.collect_system_diagnostics', return_value=sample), redirect_stdout(output):
            code = system_cli_main(['diagnose', '--json'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['distribution'], 'Test Linux')

    def test_mobile_preparation_requires_explicit_confirmation(self):
        manager = SystemPreparationManager()
        with self.assertRaises(SystemPreparationError):
            manager.start(confirmed=False)
        manager.close()

    def test_mobile_preparation_refuses_root_execution(self):
        manager = SystemPreparationManager()
        with patch('codphone.system_dependencies.os.geteuid', return_value=0):
            with self.assertRaisesRegex(SystemPreparationError, 'root'):
                manager.start(confirmed=True)
        manager.close()

    def test_root_execution_is_a_blocking_diagnostic_error(self):
        from codphone import system_diagnostics as diagnostics
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / 'phonecode-data'
            workspace = base / 'workspace'
            workspace.mkdir(parents=True)
            which = {'openssl': '/usr/bin/openssl', 'ip': '/usr/sbin/ip', 'apt-get': '/usr/bin/apt-get'}
            with (
                patch.object(diagnostics, '_read_os_release', return_value={'ID': 'debian', 'PRETTY_NAME': 'Debian Test'}),
                patch.object(diagnostics, '_probe_venv', return_value=(True, 'venv OK')),
                patch.object(diagnostics, '_memory_mb', return_value={'totalMb': 8192, 'availableMb': 4096}),
                patch.object(diagnostics.importlib.util, 'find_spec', return_value=object()),
                patch.object(diagnostics.shutil, 'which', side_effect=lambda name: which.get(name)),
                patch.object(diagnostics.os, 'geteuid', return_value=0),
                patch.object(diagnostics.os, 'getuid', return_value=0),
            ):
                report = diagnostics.collect_system_diagnostics(base_dir=base, workspace=workspace)
            user_check = next(item for item in report['checks'] if item['id'] == 'user')
            self.assertEqual(user_check['status'], 'error')
            self.assertFalse(report['summary']['ready'])

    def test_mobile_package_runner_keeps_the_callers_terminal_session(self):
        from unittest.mock import Mock
        manager = SystemPreparationManager()
        process = Mock()
        process.pid = 4321
        process.returncode = 0
        process.wait.return_value = None
        with patch('codphone.system_dependencies.subprocess.Popen', return_value=process) as popen:
            self.assertTrue(manager._run(['/usr/bin/sudo', '-n', '-v'], timeout=3))
        kwargs = popen.call_args.kwargs
        self.assertIsNone(kwargs['stdin'], 'herda o TTY para casar o timestamp sudo por terminal')
        self.assertIsNone(kwargs['stdout'], 'mostra progresso do gerenciador de pacotes no terminal')
        self.assertIsNone(kwargs['stderr'], 'mostra erros do gerenciador de pacotes no terminal')
        self.assertFalse(kwargs['start_new_session'], 'não pode criar uma nova sessão e invalidar o sudo -v do TTY')
        manager.close()

    def test_missing_dependency_mapping_is_allowlisted(self):
        from codphone.platform_support import PACKAGE_MANAGERS, packages_for
        self.assertEqual(
            packages_for(PACKAGE_MANAGERS['apt'], ['openssl', 'iproute', 'venv']),
            ['openssl', 'iproute2', 'python3-venv'],
        )
        self.assertEqual(
            packages_for(PACKAGE_MANAGERS['dnf'], ['iproute']),
            ['iproute'],
        )


if __name__ == '__main__':
    unittest.main()
