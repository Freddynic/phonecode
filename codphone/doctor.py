"""`phonecode doctor`: testa o Codex de verdade e mostra o erro original.

Sem ``--live`` só confere o que é gratuito (Codex instalado, versão e login).
Com ``--live`` conversa com o Codex real usando uma pasta temporária e uma
conversa descartável, em duas etapas:

1. uma pergunta simples (confirma conta, rede e App Server);
2. um comando de shell que grava um arquivo (exercita o sandbox, que é onde o
   erro do Bubblewrap apareceu). O arquivo é conferido no disco, não na palavra
   do modelo.

Nada aqui toca na sua conversa real, na pasta de trabalho real ou nos dados de
``~/chatgpt-local`` (exceto o relatório ``doctor-report.txt``).
"""
from __future__ import annotations

import contextlib
import io
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .adapters.codex import CodexAdapter, resolve_sandbox_mode

REPORT_NAME = "doctor-report.txt"
STDERR_TAIL_LINES = 40
RAW_LIMIT = 3000

Out = Callable[[str], None]


def explain_failure(text: str) -> list[str]:
    """Traduz padrões conhecidos de erro em dicas curtas, sem esconder o erro."""
    value = text.casefold()
    hints: list[str] = []
    if any(key in value for key in ("bwrap", "codex-linux-sandbox", "bubblewrap")):
        hints.append(
            "O sandbox do Codex (Bubblewrap) falhou. Se você definiu PHONECODE_SANDBOX_MODE=strict, "
            "remova essa variável (o modo padrão, compatível, evita este erro conhecido)."
        )
        if any(key in value for key in ("namespace", "uid map", "operation not permitted", "permission denied")):
            hints.append(
                "Parece que o Linux está bloqueando 'user namespaces' sem privilégio (comum no Ubuntu 24.04 e "
                "derivados, como o Mint 22). Para só LER o valor atual, rode: "
                "sysctl kernel.apparmor_restrict_unprivileged_userns  — e mande o resultado para quem está ajudando você."
            )
        hints.append("Atualizar o Codex também costuma ajudar: rode `codex --version` e instale a versão mais nova.")
    if any(key in value for key in ("not logged in", "not authenticated", "unauthorized", "401", "please log in", "codex login")):
        hints.append("O Codex não está logado. Rode `codex login` no terminal e tente de novo.")
    if any(key in value for key in ("usage limit", "rate limit", "quota", "429")):
        hints.append("Parece que o limite de uso da sua conta foi atingido. Aguarde o tempo indicado na mensagem e tente de novo.")
    if any(key in value for key in ("timed out", "timeout", "limite de tempo", "tempo limite")):
        hints.append("Demorou demais. Confira a internet do computador e tente de novo.")
    if any(key in value for key in ("name or service not known", "temporary failure in name resolution", "connection refused", "network is unreachable", "could not resolve")):
        hints.append("O computador parece estar sem acesso à internet (ou o Codex não consegue alcançar os servidores).")
    if "no such file or directory" in value and "codex" in value and "bwrap" not in value:
        hints.append("O comando `codex` não foi encontrado. Reinstale o Codex ou confira se ele está no PATH.")
    return hints


class _DoctorApprovals:
    """Recusa qualquer pedido de autorização e guarda o que foi pedido."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> str:
        self.requests.append({key: kwargs.get(key) for key in ("kind", "title", "command", "cwd", "target")})
        return f"doctor-{len(self.requests)}"

    def wait(self, _approval_id: str) -> str:
        return "deny"

    def cancel_all(self) -> None:
        return None


class _Report:
    def __init__(self, out: Out) -> None:
        self._out = out
        self.lines: list[str] = []
        self.failed = False

    def say(self, text: str = "") -> None:
        self.lines.append(text)
        self._out(text)

    def ok(self, label: str, detail: str = "", seconds: float | None = None) -> None:
        extra = f" ({seconds:.1f}s)" if seconds is not None else ""
        self.say(f"[OK] {label}{extra}" + (f": {detail}" if detail else ""))

    def fail(self, label: str, raw: str = "", seconds: float | None = None) -> None:
        self.failed = True
        extra = f" ({seconds:.1f}s)" if seconds is not None else ""
        self.say(f"[FALHOU] {label}{extra}")
        raw = raw.strip()
        if raw:
            self.say("  Mensagem original:")
            for line in raw[:RAW_LIMIT].splitlines():
                self.say(f"    {line}")
        for hint in explain_failure(raw):
            self.say(f"  Dica: {hint}")

    def info(self, text: str) -> None:
        self.say(f"  {text}")


def _run(executable: str, args: list[str], timeout: float) -> tuple[int | None, str]:
    try:
        result = subprocess.run(
            [executable, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return result.returncode, (result.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return None, f"Tempo esgotado após {timeout:.0f}s."
    except OSError as exc:
        return None, str(exc)


def _tail(path: Path, lines: int = STDERR_TAIL_LINES) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(content.splitlines()[-lines:])


def _anonymize(text: str) -> str:
    home = str(Path.home())
    return text.replace(home, "~") if home and home != "/" else text


def _write_report(base_dir: Path, lines: list[str]) -> Path | None:
    path = base_dir / REPORT_NAME
    try:
        base_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(_anonymize("\n".join(lines)) + "\n")
        path.chmod(0o600)
        return path
    except OSError:
        return None


def _live_checks(report: _Report, base_dir: Path, sandbox_mode: str | None) -> None:
    base_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".doctor-", dir=base_dir))
    work.chmod(0o700)
    workspace = work / "workspace"
    workspace.mkdir()
    thread_file = work / "thread_id.txt"
    approvals = _DoctorApprovals()
    activity = io.StringIO()
    adapter = CodexAdapter(
        workspace, thread_file, approvals=approvals,
        request_timeout=40.0, turn_timeout=150.0, sandbox_mode=sandbox_mode,
    )
    stderr_log = work / "codex-app-server.stderr.log"
    try:
        # O adaptador escreve avisos no terminal; guardamos tudo no relatório.
        with contextlib.redirect_stdout(activity):
            started = time.perf_counter()
            try:
                reply = adapter.stream_message("Responda somente com a palavra: ok", lambda _event: None)
                error = ""
            except Exception as exc:  # noqa: BLE001 - queremos mostrar o erro original
                reply, error = "", f"{type(exc).__name__}: {exc}"
        seconds = time.perf_counter() - started
        if error:
            report.fail("Conversa simples com o Codex", error + _stderr_block(stderr_log), seconds)
            report.info("Sem isso o PhoneCóde não funciona; a etapa do comando foi pulada.")
            return
        if "não enviou uma resposta textual" in reply:
            report.fail("Conversa simples com o Codex", "O Codex terminou, mas não respondeu nada." + _stderr_block(stderr_log), seconds)
            return
        report.ok("Conversa simples com o Codex", f"resposta: {reply[:60]!r}", seconds)

        first, second = random.randint(1000, 9999), random.randint(1000, 9999)
        expected = str(first + second)
        prompt = (
            "Run exactly this one shell command in the current directory and nothing else: "
            f"sh -c 'echo $(({first}+{second})) > phonecode-doctor.txt'. "
            "Then reply with only the word: feito. Do not run any other command."
        )
        with contextlib.redirect_stdout(activity):
            started = time.perf_counter()
            try:
                reply = adapter.stream_message(prompt, lambda _event: None)
                error = ""
            except Exception as exc:  # noqa: BLE001
                reply, error = "", f"{type(exc).__name__}: {exc}"
        seconds = time.perf_counter() - started
        target = workspace / "phonecode-doctor.txt"
        written = ""
        with contextlib.suppress(OSError):
            written = target.read_text(encoding="utf-8").strip()
        if not error and written == expected:
            report.ok("Codex executou um comando e gravou um arquivo na pasta de trabalho", "sandbox funcionando", seconds)
            return
        raw = error or reply
        if approvals.requests:
            asked = approvals.requests[0].get("command") or approvals.requests[0].get("title") or "uma autorização"
            report.fail("Codex executou um comando e gravou um arquivo na pasta de trabalho", f"O Codex pediu autorização para: {asked}\n(O doctor recusa autorizações automaticamente.)\n{raw}", seconds)
            report.info("Isso não é erro do sandbox: no uso normal, essa autorização apareceria no seu celular.")
        else:
            detail = f"O arquivo de teste {'não foi criado' if not written else 'ficou com conteúdo inesperado'}."
            report.fail("Codex executou um comando e gravou um arquivo na pasta de trabalho", f"{detail}\nResposta do Codex: {raw}" + _stderr_block(stderr_log), seconds)
        extra = _command_noise(activity.getvalue())
        if extra:
            report.say("  Saída do comando segundo o Codex:")
            for line in extra.splitlines()[-12:]:
                report.say(f"    {line}")
    finally:
        with contextlib.suppress(Exception):
            adapter.close()
        shutil.rmtree(work, ignore_errors=True)
        if report.failed and activity.getvalue().strip():
            report.lines.append("")
            report.lines.append("--- Atividade registrada do Codex (fim) ---")
            report.lines.extend(activity.getvalue().strip().splitlines()[-30:])


def _stderr_block(path: Path) -> str:
    tail = _tail(path)
    return f"\n\n--- Registro de erros do Codex App Server (últimas linhas) ---\n{tail}" if tail.strip() else ""


def _command_noise(activity: str) -> str:
    marker = "saída:"
    index = activity.rfind(marker)
    return activity[index + len(marker):].strip() if index >= 0 else ""


def run_doctor(
    *,
    live: bool = False,
    assume_yes: bool = False,
    out: Out | None = None,
    ask: Callable[[str], str] = input,
    base_dir: Path | None = None,
    sandbox_mode: str | None = None,
) -> int:
    if out is None:
        stream = sys.stdout

        def out(text: str = "") -> None:  # noqa: E306
            print(text, file=stream, flush=True)

    base = base_dir or (Path.home() / "chatgpt-local")
    report = _Report(out)
    mode = resolve_sandbox_mode(sandbox_mode)
    report.say(f"PhoneCóde {__version__} — verificação do Codex")
    report.say(f"Modo de segurança: {'estrito (experimental)' if mode == 'strict' else 'compatível (padrão)'}")
    report.say("")

    executable = shutil.which("codex")
    if executable is None:
        report.fail("Codex instalado", "O comando `codex` não foi encontrado no PATH.")
        report.info("Instale o Codex (https://developers.openai.com/codex/cli) e rode este comando de novo.")
        return _finish(report, base)
    report.ok("Codex instalado", executable)

    code, version = _run(executable, ["--version"], 15)
    if code == 0:
        report.ok("Versão do Codex", version.splitlines()[0] if version else "?")
    else:
        report.fail("Versão do Codex", version)

    code, status = _run(executable, ["login", "status"], 20)
    if code == 0:
        report.ok("Codex logado", status.splitlines()[0] if status else "autenticado")
    else:
        report.fail("Codex logado", status or "codex login status falhou sem mensagem")
        report.info("Sem login não dá para testar a conversa. Rode `codex login` e tente de novo.")
        return _finish(report, base)

    if not live:
        report.say("")
        report.say("Estas três checagens são gratuitas. Para testar a conversa e o sandbox de verdade, rode:")
        report.say("  phonecode doctor --live")
        return _finish(report, base)

    report.say("")
    if not assume_yes:
        report.say("O teste real faz duas pequenas conversas com o Codex (usa um pouquinho do seu limite).")
        report.say("Ele usa uma pasta temporária e não mexe na sua conversa nem nos seus projetos.")
        try:
            answer = ask("Continuar? [s/N] ").strip().casefold()
        except EOFError:
            answer = ""
        if answer not in {"s", "sim", "y", "yes"}:
            report.say("Cancelado. Nada foi testado.")
            return 1
    report.say("Testando com o Codex de verdade (pode levar até 1-2 minutos)...")
    _live_checks(report, base, sandbox_mode)
    return _finish(report, base)


def _finish(report: _Report, base: Path) -> int:
    report.say("")
    if report.failed:
        report.say("Resultado: há problemas. A mensagem original e as dicas estão acima.")
    else:
        report.say("Resultado: tudo certo.")
    path = _write_report(base, report.lines)
    if path is not None:
        report.say(f"Relatório salvo em {_anonymize(str(path))} (pode ser enviado a quem estiver ajudando).")
    return 1 if report.failed else 0
