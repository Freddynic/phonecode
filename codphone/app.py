"""Application entry point for the HTTPS-enabled local host."""
from __future__ import annotations

import os
import secrets
import shutil
import signal
import stat
import sys
import threading
import time
from html import escape
from io import BytesIO
from pathlib import Path

from . import __version__
from .adapters import AgentRegistry, CodexAdapter
from .adapters.claude import ClaudeAdapter
from .approvals import ApprovalManager
from .admin_config import AdminConfigStore
from .bootstrap_server import build_bootstrap_server
from .config import load_settings, thread_file_for_workspace
from .control_server import build_control_server
from .http_server import build_server
from .security import PairingManager, SessionStore
from .setup_assistant import CodexSetupManager
from .tls import TLSCertificateManager


def _ensure_private_data_dir(path: Path) -> None:
    """Create and validate PhoneCóde's private state directory without following symlinks."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise RuntimeError("A pasta de dados do PhoneCóde não é um diretório seguro.")
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise RuntimeError("A pasta de dados do PhoneCóde pertence a outro usuário Linux.")
    if info.st_mode & 0o077:
        path.chmod(0o700)


def _start_server_thread(server, name: str) -> threading.Thread:
    """Start serve_forever and wait until its polling loop is active."""
    ready = threading.Event()
    original_service_actions = server.service_actions

    def mark_ready() -> None:
        ready.set()
        original_service_actions()

    server.service_actions = mark_ready
    thread = threading.Thread(
        target=lambda: server.serve_forever(poll_interval=0.25),
        name=name,
        daemon=True,
    )
    thread.start()
    if not ready.wait(timeout=3):
        raise RuntimeError(f"O servidor {name} não iniciou dentro do prazo esperado.")
    return thread


def _schedule_pairing_display_open(pairing_display: Path) -> threading.Timer:
    """Open the private pairing screen once; desktop-only helper."""
    import webbrowser

    timer = threading.Timer(
        1.0,
        webbrowser.open,
        args=(pairing_display.as_uri(),),
        kwargs={"new": 2},
    )
    timer.daemon = True
    timer.start()
    return timer


def _build_pairing_qr(settings, pairing, code: str | None = None):
    import qrcode

    active_code = code or pairing.current_code()
    pairing_url = f"https://{settings.host}:{settings.port}/pair#{pairing.link_fragment(active_code)}"
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_Q,
        box_size=12,
        border=5,
    )
    qr.add_data(pairing_url)
    qr.make(fit=True)
    return qr


def _print_pairing_qr(
    settings, pairing, code: str | None = None, output=None, *, include_setup: bool = True
) -> bool:
    """Show a one-time QR and copyable URLs in an interactive terminal.

    The URLs make first pairing possible when the SSH terminal is open on the
    same smartphone that will use PhoneCóde: install/trust the CA first, then
    open the one-time HTTPS URL. Pairing secrets are never printed to pipes or
    redirected logs.
    """
    output = output or sys.stdout
    if not getattr(output, "isatty", lambda: False)():
        print(
            "[headless] QR e links de pareamento não foram exibidos porque a saída "
            "não é um terminal interativo. Inicie com `ssh -t` ou em um terminal TTY.",
            file=output,
        )
        return False

    active_code = code or pairing.current_code()
    setup_url = f"http://{settings.host}:{settings.setup_port}/setup"
    pairing_url = f"https://{settings.host}:{settings.port}/pair#{active_code}"

    print("\nPhoneCóde — pareamento headless", file=output)
    if include_setup:
        print(
            "Caminho rápido: se preferir não instalar o certificado, abra o link HTTPS de pareamento "
            "mais abaixo e, no aviso do navegador, toque em Avançado e depois em Continuar "
            "(somente na rede da sua casa).",
            file=output,
        )
        print("1. Primeiro acesso: abra no navegador do celular e confira a impressão digital da CA:", file=output)
        print(setup_url, file=output)
        print("2. Depois de confiar no certificado, abra o link temporário abaixo:", file=output)
    else:
        print("Novo código de pareamento gerado. Use o link temporário abaixo:", file=output)
    print("Link HTTPS de pareamento (segredo temporário; válido por até 15 minutos):", file=output)
    print(pairing_url, file=output)

    qr = _build_pairing_qr(settings, pairing, active_code)
    terminal_columns = shutil.get_terminal_size(fallback=(80, 24)).columns
    qr_columns = qr.modules_count + 2 * qr.border
    if qr_columns > terminal_columns:
        print(
            f"[headless] O QR exige {qr_columns} colunas, mas o terminal tem "
            f"{terminal_columns}. Use o link HTTPS acima ou aumente a largura do terminal.",
            file=output,
        )
        return True

    print("QR de pareamento — escaneie com outro dispositivo:", file=output)
    qr.print_ascii(out=output, invert=True)
    output.flush()
    return True


def _require_headless_terminal(settings, output=None) -> None:
    """Fail before binding network ports if headless output cannot be shown safely."""
    output = output or sys.stdout
    if settings.headless and not getattr(output, "isatty", lambda: False)():
        raise SystemExit(
            "O modo --headless precisa de um terminal interativo para mostrar o QR "
            "e os links temporários sem expor o segredo em logs. Use `ssh -t usuario@servidor` "
            "e execute `phonecode --headless` dentro da sessão."
        )


def _prepare_pairing_display(settings, pairing, setup_url, shutdown_url, shutdown_token):
    """Create the local HTML pairing page only when a desktop browser is used."""
    if settings.headless:
        return None
    return _write_pairing_display(settings, pairing, setup_url, shutdown_url, shutdown_token)


def _write_pairing_qr(settings, pairing, code: str | None = None) -> Path:
    """Atomically write the current one-time QR as a private local SVG file."""
    from qrcode.image.svg import SvgPathImage

    qr = _build_pairing_qr(settings, pairing, code)
    image = qr.make_image(image_factory=SvgPathImage)
    output = BytesIO()
    image.save(output)

    qr_path = settings.base_dir / "pairing-qr.svg"
    temp_path = settings.base_dir / f".pairing-qr-{secrets.token_hex(6)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(temp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(output.getvalue())
        temp_path.chmod(0o600)
        os.replace(temp_path, qr_path)
        qr_path.chmod(0o600)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
    return qr_path


def _write_pairing_display(
    settings, pairing, setup_url: str, shutdown_url: str, shutdown_token: str
) -> Path:
    """Create a private desktop page whose local QR asset can rotate without reloads."""
    _write_pairing_qr(settings, pairing)
    safe_url = escape(f"https://{settings.host}:{settings.port}/pair")
    safe_setup_url = escape(setup_url)
    safe_shutdown_url = escape(shutdown_url)
    safe_shutdown_token = escape(shutdown_token)
    html = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Conectar — PhoneCóde</title>
<style>
:root{{font-family:system-ui,sans-serif;color-scheme:dark;background:#10131b;color:#edf0f7}}
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:22px;background:radial-gradient(ellipse at top,#20283a 0,#10131b 60%)}}
main{{width:min(560px,100%);text-align:center;background:#1b2230;border:1px solid #354157;border-radius:24px;padding:30px 26px;box-shadow:0 18px 60px #0005}}
.brand{{display:flex;align-items:center;justify-content:center;gap:10px;margin-bottom:12px}}.mark{{width:42px;height:42px;display:grid;place-items:center;border-radius:13px;background:linear-gradient(145deg,#5479f5,#8359d9);font-weight:800}}
h1{{font-size:1.45rem;margin:0}}.version{{font-size:.78rem;color:#91a0ba;margin-top:5px}}p{{color:#aab5ca;line-height:1.5}}.qr{{width:min(360px,82vw);height:auto;background:#fff;padding:14px;border-radius:16px;margin:16px auto;display:block}}
.url{{font: .86rem ui-monospace,monospace;overflow-wrap:anywhere;background:#111827;border:1px solid #374151;border-radius:10px;padding:11px;color:#cbd5e1}}.hint{{font-size:.84rem;color:#aab5ca}}.setup-link{{display:inline-flex;align-items:center;justify-content:center;margin-top:8px;padding:9px 13px;border:1px solid #465777;border-radius:10px;color:#dbe6ff;text-decoration:none;font-size:.9rem}}.stop{{margin-top:20px;border-top:1px solid #354157;padding-top:16px}}.stop button{{background:#6b303b;color:#fff;border:1px solid #8a4652;border-radius:10px;padding:11px 16px;font:inherit;font-weight:650;cursor:pointer}}
</style></head>
<body><main>
<div class="brand"><span class="mark">PC</span><div><h1>PhoneCóde</h1><div class="version">Versão v{__version__}</div></div></div>
<p>Escaneie este QR Code com a câmera do celular para conectar ao computador.</p>
<img id="qr" class="qr" alt="QR Code de conexão segura" src="pairing-qr.svg">
<p class="url">{safe_url}</p>
<p class="hint">O código é temporário e pode ser usado uma única vez. Se o celular avisar “Sua conexão não é particular”, toque em <strong>Avançado</strong> e depois em <strong>Continuar</strong> (caminho rápido, somente na rede da sua casa) ou use o botão abaixo para instalar o certificado (caminho seguro). Se a câmera perguntar qual navegador usar, escolha o Chrome.</p>
<a class="setup-link" href="{safe_setup_url}" target="_blank" rel="noopener">Configurar HTTPS / instalar certificado (primeiro acesso)</a>
<p class="hint">A configuração do certificado só precisa ser feita uma vez neste celular. O QR é atualizado automaticamente quando um código é usado, vence ou um celular é desconectado.</p>
<div class="stop"><form method="post" action="{safe_shutdown_url}" onsubmit="return confirm('Encerrar o PhoneCóde e desconectar todos os celulares?')"><input type="hidden" name="token" value="{safe_shutdown_token}"><button type="submit">Desconectar celulares e encerrar</button></form><p class="hint">Encerra o servidor e o processo do Codex. Não desliga o Linux nem apaga seus dados.</p></div>
</main><script>
const qrImage=document.getElementById("qr");
let qrFailures=0;
qrImage.onload=()=>{{qrFailures=0}};
// Quando o PhoneCóde fecha, o QR é apagado: avisa que esta aba já pode ser fechada.
qrImage.onerror=()=>{{if(++qrFailures>=2){{document.querySelector("main").innerHTML='<div class="brand"><span class="mark">PC</span><h1>PhoneCóde fechado</h1></div><p>Pode fechar esta aba. Para usar de novo, abra o PhoneCóde pelo ícone.</p>'}}}};
setInterval(()=>{{if(qrFailures<2)qrImage.src="pairing-qr.svg?t="+Date.now()}},1500);
</script></body></html>"""

    display_path = settings.base_dir / "pairing-display.html"
    temp_path = settings.base_dir / f".pairing-display-{secrets.token_hex(6)}.tmp"
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(html)
        temp_path.chmod(0o600)
        os.replace(temp_path, display_path)
        display_path.chmod(0o600)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
    return display_path


def _start_pairing_qr_refresh(
    settings, pairing, stop_event: threading.Event, *,
    render_terminal: bool = False, write_asset: bool = True
) -> threading.Thread:
    """Keep the QR display in sync without creating desktop assets in headless mode."""
    def refresh() -> None:
        last_code = pairing.current_code()
        while not stop_event.wait(0.35):
            try:
                current_code = pairing.current_code()
                if current_code != last_code:
                    if write_asset:
                        _write_pairing_qr(settings, pairing, current_code)
                    if render_terminal and getattr(sys.stdout, "isatty", lambda: False)():
                        print("\n[pareamento] O código anterior foi renovado.")
                        _print_pairing_qr(settings, pairing, current_code, include_setup=False)
                    last_code = current_code
            except Exception as exc:
                # A QR refresh failure must not interrupt the Codex server.
                print(f"[pareamento] Não foi possível atualizar o QR: {exc}")

    thread = threading.Thread(target=refresh, name="phonecode-pairing-qr", daemon=True)
    thread.start()
    return thread

def main() -> None:
    # Maintenance commands do not start a server and are safe to run from a TTY.
    if len(sys.argv) > 1 and sys.argv[1] in {"diagnose", "prepare-system", "doctor"}:
        from .system_cli import main as system_cli_main
        raise SystemExit(system_cli_main(sys.argv[1:]))
    settings = load_settings()
    _require_headless_terminal(settings)
    try:
        import qrcode  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "Dependência ausente. No Linux Mint/Ubuntu/Debian, instale com: "
            "sudo apt install python3-qrcode openssl"
        ) from exc

    try:
        _ensure_private_data_dir(settings.base_dir)
    except (OSError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    settings.workspace.mkdir(parents=True, exist_ok=True)

    tls_manager = TLSCertificateManager(settings)
    try:
        material = tls_manager.ensure(settings.host)
        tls_context = tls_manager.build_context(material)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc

    pairing = PairingManager(ttl_seconds=900)
    pairing.ca_fingerprint = material.fingerprint.replace(":", "").lower()
    sessions = SessionStore(settings.session_file)
    approvals = ApprovalManager(timeout_seconds=300)
    admin_config_store = AdminConfigStore(
        settings.admin_config_file or settings.base_dir / "server_config.json",
        settings.base_dir,
    )
    codex = CodexAdapter(
        settings.workspace,
        thread_file_for_workspace(settings, settings.workspace),
        approvals,
        settings.base_dir / "performance.jsonl",
    )
    claude = ClaudeAdapter(settings.workspace, settings.base_dir / "claude_session.txt", approvals)
    agents = AgentRegistry([codex, claude])
    try:
        saved_agent = (settings.base_dir / "agent.txt").read_text(encoding="utf-8").strip()
    except OSError:
        saved_agent = ""
    if saved_agent == "claude" and claude.status().get("available"):
        agents.select("claude")

    shutdown_requested = threading.Event()
    shutdown_token = secrets.token_urlsafe(32)
    secure_server = None
    setup_server = None
    control_server = None
    setup_thread = None
    control_thread = None
    secure_thread = None
    setup_started = False
    control_started = False
    secure_started = False
    pairing_display = None
    setup_manager = CodexSetupManager()
    pairing_qr_stop = threading.Event()
    pairing_qr_thread = None
    previous_sigterm = signal.getsignal(signal.SIGTERM)
    previous_sighup = signal.getsignal(signal.SIGHUP) if hasattr(signal, "SIGHUP") else None

    try:
        try:
            secure_server = build_server(
                settings, pairing, sessions, agents, approvals, tls_context,
                admin_config_store=admin_config_store,
                shutdown_event=shutdown_requested,
                started_at=time.monotonic(),
                setup_manager=setup_manager,
            )
            setup_server = build_bootstrap_server(settings, material, tls_manager)
            if not settings.headless:
                control_server = build_control_server(
                    shutdown_token, sessions, approvals, shutdown_requested
                )
        except OSError as exc:
            raise SystemExit(f"Não consegui abrir as portas locais: {exc}") from exc

        setup_url = f"http://{settings.host}:{settings.setup_port}/setup"
        if not settings.headless and control_server is not None:
            control_url = f"http://127.0.0.1:{control_server.server_address[1]}/shutdown"
            pairing_display = _prepare_pairing_display(
                settings, pairing, setup_url, control_url, shutdown_token
            )
        else:
            pairing_display = None

        pairing_qr_thread = _start_pairing_qr_refresh(
            settings, pairing, pairing_qr_stop,
            render_terminal=settings.headless, write_asset=not settings.headless,
        )

        setup_thread = _start_server_thread(setup_server, "phonecode-bootstrap")
        setup_started = True
        if control_server is not None:
            control_thread = _start_server_thread(control_server, "phonecode-local-control")
            control_started = True

        def stop_on_signal(_signum, _frame) -> None:
            shutdown_requested.set()

        signal.signal(signal.SIGTERM, stop_on_signal)
        if hasattr(signal, "SIGHUP"):
            # When an SSH terminal disappears, stop the host and child agent cleanly.
            signal.signal(signal.SIGHUP, stop_on_signal)

        print(f"PhoneCóde {__version__} iniciado.")
        print(f"Versão em execução: {__version__}")
        print(f"Configuração do certificado (HTTP local): {setup_url}")
        print(f"Conexão segura: https://{settings.host}:{settings.port}")
        print(f"Rede autorizada: {settings.network}")
        print(f"Pasta de trabalho: {settings.workspace}")
        print(f"\nImpressão digital SHA-256 da CA: {material.fingerprint}")
        if settings.headless:
            print("Modo headless: sem navegador, desktop, X11 ou Wayland neste computador.")
            print("Mantenha esta sessão de terminal/SSH aberta; Ctrl+C encerra o servidor.")
            print("Se estiver usando SSH no próprio celular, copie/abra os links exibidos abaixo no navegador.")
        else:
            print("Escaneie o QR da única página aberta para conectar o celular.")
            print("No primeiro acesso, use o link Configurar HTTPS dessa página para instalar o certificado CA.")
            print(f"Tela de conexão: {pairing_display}")
        print("O código de pareamento expira em 15 minutos e só pode ser usado uma vez.")
        print(f"\nPorta HTTPS: {settings.port} | Porta HTTP de configuração: {settings.setup_port}")
        print("Não configure redirecionamento de portas no roteador. Não compartilhe os arquivos *-key.pem.")
        if settings.headless:
            print("Para encerrar, pressione Ctrl+C nesta sessão de terminal/SSH.")
        else:
            print("Para encerrar, pressione Ctrl+C ou use o botão na tela de pareamento.")

        if not settings.no_open:
            # Open only the private pairing page. HTTPS setup remains available
            # through its explicit link, so normal starts create a single tab.
            _schedule_pairing_display_open(pairing_display)

        secure_thread = _start_server_thread(secure_server, "phonecode-https")
        secure_started = True
        if settings.headless:
            _print_pairing_qr(settings, pairing)
        try:
            while secure_thread.is_alive():
                secure_thread.join(timeout=0.25)
                if shutdown_requested.is_set() and secure_thread.is_alive():
                    secure_server.shutdown()
                    break
        except KeyboardInterrupt:
            print("\nEncerrando o PhoneCóde...")
            secure_server.shutdown()
        if secure_thread is not None:
            secure_thread.join(timeout=3)
    finally:
        # Stop the local QR refresher and remove its private artifacts on shutdown.
        pairing_qr_stop.set()
        if pairing_qr_thread is not None:
            pairing_qr_thread.join(timeout=2)
        for private_page in (
            settings.base_dir / "pairing-qr.svg",
            settings.base_dir / "pairing-qr.svg.tmp",
        ):
            try:
                private_page.unlink(missing_ok=True)
            except OSError:
                pass
        # Stop accepting requests first, then wake approvals and terminate Codex.
        if secure_server is not None:
            if secure_started:
                try:
                    secure_server.shutdown()
                except Exception:
                    pass
            secure_server.server_close()
        if setup_server is not None:
            if setup_started:
                try:
                    setup_server.shutdown()
                except Exception:
                    pass
            setup_server.server_close()
        if control_server is not None:
            if control_started:
                try:
                    control_server.shutdown()
                except Exception:
                    pass
            control_server.server_close()
        for server_thread in (secure_thread, setup_thread, control_thread):
            if server_thread is not None:
                server_thread.join(timeout=3)
        approvals.cancel_all()
        setup_manager.close()
        if secure_server is not None:
            try:
                secure_server.system_preparation_manager.close()
            except Exception:
                pass
        agents.close()
        if pairing_display is not None:
            try:
                pairing_display.unlink(missing_ok=True)
            except OSError:
                pass
        signal.signal(signal.SIGTERM, previous_sigterm)
        if previous_sighup is not None:
            signal.signal(signal.SIGHUP, previous_sighup)

    # Atualizado pelo celular: o PhoneCóde fecha por completo; o usuário abre de novo quando quiser.
    if secure_server is not None and getattr(getattr(secure_server, "updater", None), "close_requested", False):
        print("\nPhoneCóde atualizado e fechado. Abra de novo pelo ícone para usar a versão nova.")
