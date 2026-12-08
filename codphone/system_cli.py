"""Human-friendly terminal commands for PhoneCóde system health."""
from __future__ import annotations

import argparse
import json
import sys

from .system_diagnostics import collect_system_diagnostics
from .system_dependencies import prepare_system_interactive


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='phonecode')
    commands = parser.add_subparsers(dest='command', required=True)
    diagnose = commands.add_parser('diagnose', help='verificar requisitos e recursos do Linux')
    diagnose.add_argument('--json', action='store_true', help='exibir diagnóstico estruturado')
    prepare = commands.add_parser('prepare-system', help='instalar dependências ausentes com confirmação')
    prepare.add_argument('--yes', action='store_true', help='confirmar a instalação sem pergunta adicional')
    doctor = commands.add_parser('doctor', help='testar o Codex de verdade e mostrar o erro original')
    doctor.add_argument('--live', action='store_true', help='faz duas pequenas conversas reais com o Codex (usa um pouco do seu limite)')
    doctor.add_argument('--yes', action='store_true', help='não pedir confirmação antes do teste real')
    return parser


def _print_report(report: dict) -> None:
    print(f"Distribuição: {report['distribution']}")
    print(f"Arquitetura: {report['architecture']}")
    print(f"Python: {report['pythonVersion']}")
    print(f"Gerenciador de pacotes: {report['packageManager'] or 'não reconhecido'}")
    print(f"CPU: {report['cpuCount'] or 'indisponível'} núcleo(s)")
    memory = report.get('memory', {})
    print(f"RAM: {memory.get('totalMb') or 'indisponível'} MB total / {memory.get('availableMb') or 'indisponível'} MB disponível")
    print(f"Espaço livre: {report.get('diskFreeMb') if report.get('diskFreeMb') is not None else 'indisponível'} MB")
    print('\nRequisitos:')
    for check in report.get('checks', []):
        mark = {'ok': '[OK]', 'warning': '[AVISO]', 'missing': '[AUSENTE]', 'error': '[ERRO]', 'unknown': '[NÃO RECONHECIDO]'}.get(check['status'], '[?]')
        print(f"  {mark} {check['label']}: {check['detail']}")
    print('\n' + ('Sistema pronto para iniciar PhoneCóde.' if report['summary']['ready'] else 'Há requisitos pendentes.'))
    if report.get('installPackages'):
        print('Pacotes que podem ser preparados automaticamente: ' + ', '.join(report['installPackages']))
        print('Execute `phonecode prepare-system` para revisar e confirmar a instalação.')
    elif report.get('missingNeeds'):
        print('O gerenciador desta distribuição não é reconhecido; a instalação automática está desativada.')


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == 'doctor':
        from .doctor import run_doctor
        return run_doctor(live=args.live, assume_yes=args.yes)
    if args.command == 'diagnose':
        report = collect_system_diagnostics(deep_venv_probe=True)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_report(report)
        return 0 if report['summary']['ready'] else 1

    report = collect_system_diagnostics(deep_venv_probe=True)
    if report['summary']['ready'] and not report['missingNeeds']:
        print('Todas as dependências obrigatórias já estão disponíveis.')
        return 0
    _print_report(report)
    if not report.get('missingNeeds'):
        print('Há um requisito que não pode ser reparado pela instalação de pacotes do sistema.')
        return 2
    if not args.yes:
        try:
            answer = input('\nDeseja instalar somente os pacotes listados? [s/N] ').strip().casefold()
        except EOFError:
            answer = ''
        if answer not in {'s', 'sim', 'y', 'yes'}:
            print('Operação cancelada. Nenhuma alteração foi feita.')
            return 1
    return prepare_system_interactive(confirmed=True)


if __name__ == '__main__':
    raise SystemExit(main())
