#!/usr/bin/env bash
# Instalador do PhoneCóde. Funciona com "bash install.sh" e também com "sh install.sh".
if [ -z "${BASH_VERSION:-}" ]; then
    exec bash "$0" "$@"
fi
set -euo pipefail

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
INSTALL_ROOT="$DATA_HOME/phonecode"
PREVIOUS_INSTALL_ROOT="$DATA_HOME/codphone"
OLDEST_INSTALL_ROOT="$DATA_HOME/yourcodexphone"
VENV_DIR="$INSTALL_ROOT/venv"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
LOG_FILE="$INSTALL_ROOT/install.log"

mkdir -p "$INSTALL_ROOT"
: > "$LOG_FILE"

log() { printf '%s\n' "$*" >> "$LOG_FILE"; }
step() { printf '\n[%s/4] %s\n' "$1" "$2"; log "== passo $1: $2"; }
info() { printf '      %s\n' "$1"; }

fail() {
    printf '\nNão foi possível terminar a instalação.\n' >&2
    printf 'Motivo: %s\n' "$1" >&2
    printf 'Se precisar de ajuda, envie o arquivo com os detalhes técnicos:\n  %s\n' "$LOG_FILE" >&2
    exit 1
}

printf '\n=== Instalação do PhoneCóde ===\n'
printf 'Isso leva de 1 a 3 minutos. Você não precisa digitar nada, exceto se pedirmos a senha do seu usuário.\n'

[[ "$(uname -s)" == "Linux" ]] || fail "O instalador do PhoneCóde funciona apenas no Linux."
[[ "$EUID" -ne 0 ]] || fail "Não use sudo nem root para instalar. Abra o terminal com seu usuário normal e rode de novo; a senha só será pedida quando for necessária."
command -v "$PYTHON" >/dev/null 2>&1 || fail "O Python 3.10 ou mais novo não foi encontrado. No Linux Mint ele já vem instalado; em outras versões instale o pacote python3."
"$PYTHON" - <<'PY' || fail "Seu Python é antigo demais. O PhoneCóde precisa do Python 3.10 ou mais novo."
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY

step 1 "Verificando o seu computador..."
PREFLIGHT_OUTPUT="$("$PYTHON" "$SOURCE_DIR/scripts/preflight_install.py" 2>&1)" && PREFLIGHT_OK=1 || PREFLIGHT_OK=0
log "$PREFLIGHT_OUTPUT"
if (( ! PREFLIGHT_OK )); then
    printf '%s\n' "$PREFLIGHT_OUTPUT" >&2
    fail "Seu computador precisa de algo que o instalador não conseguiu resolver sozinho (veja as linhas acima)."
fi
info "Computador compatível."

SYSTEM_NEEDS=()
command -v openssl >/dev/null 2>&1 || SYSTEM_NEEDS+=(openssl)
command -v ip >/dev/null 2>&1 || SYSTEM_NEEDS+=(iproute)
if (( ${#SYSTEM_NEEDS[@]} )); then
    info "Preciso instalar alguns itens do sistema. O Linux vai pedir a sua senha."
    info "(a senha não aparece enquanto você digita; é normal. Depois, aperte Enter.)"
    "$PYTHON" "$SOURCE_DIR/scripts/install_system_deps.py" --needs "${SYSTEM_NEEDS[@]}" \
        || fail "Não consegui instalar os itens do sistema que faltam."
fi

mkdir -p "$BIN_DIR"
HAS_GRAPHICAL_SESSION=0
if [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then
    HAS_GRAPHICAL_SESSION=1
    mkdir -p "$APP_DIR" "$ICON_DIR"
fi

VENV_PROBE="$INSTALL_ROOT/.venv-probe"
if ! "$PYTHON" -m venv "$VENV_PROBE" >>"$LOG_FILE" 2>&1; then
    rm -rf "$VENV_PROBE"
    info "Falta um componente do Python; vou instalar. O Linux pode pedir a sua senha."
    "$PYTHON" "$SOURCE_DIR/scripts/install_system_deps.py" --needs venv \
        || fail "Não consegui instalar o suporte a ambientes virtuais do Python."
    "$PYTHON" -m venv "$VENV_PROBE" >>"$LOG_FILE" 2>&1 || fail "Não consegui preparar o ambiente do Python."
fi
rm -rf "$VENV_PROBE"

step 2 "Instalando o programa (aguarde, não feche esta janela)..."
STAGE_DIR="$INSTALL_ROOT/.source-staging"
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"
tar \
    --exclude='.git' --exclude='.venv' --exclude='__pycache__' --exclude='*.pyc' \
    --exclude='build' --exclude='dist' --exclude='*.egg-info' --exclude='.pytest_cache' \
    --exclude='tests' -cf - -C "$SOURCE_DIR" . | tar -xf - -C "$STAGE_DIR"

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    "$PYTHON" -m venv "$VENV_DIR" >>"$LOG_FILE" 2>&1 || fail "Não consegui criar o ambiente do programa."
fi
"$VENV_DIR/bin/python" -m pip install --disable-pip-version-check --quiet --upgrade "$STAGE_DIR" >>"$LOG_FILE" 2>&1 \
    || fail "A instalação do programa falhou. Verifique se o computador está conectado à internet e tente de novo."
rm -rf "$STAGE_DIR"
info "Programa instalado."

step 3 "Criando os atalhos..."
write_wrapper() {
    local wrapper_path="$1"
    local command_name="$2"
    cat > "$wrapper_path" <<EOF_WRAPPER
#!/usr/bin/env bash
set -euo pipefail
export PATH="\$HOME/.local/bin:\$HOME/.npm-global/bin:\$HOME/.local/share/npm/bin:\$HOME/.local/share/pnpm:/usr/local/bin:/usr/bin:/bin:\$PATH"
for node_bin in "\$HOME"/.nvm/versions/node/*/bin; do
    if [[ -d "\$node_bin" ]]; then PATH="\$node_bin:\$PATH"; fi
done
export PATH
exec "$VENV_DIR/bin/$command_name" "\$@"
EOF_WRAPPER
    chmod 700 "$wrapper_path"
}

write_wrapper "$BIN_DIR/phonecode" "phonecode"
# Transitional aliases preserve scripts and shortcuts from both previous names.
write_wrapper "$BIN_DIR/codphone" "codphone"
write_wrapper "$BIN_DIR/yourcodexphone" "yourcodexphone"
# 0.9.21 removeu a integração com o Telegram: apaga atalhos antigos que ficariam quebrados.
rm -f "$BIN_DIR/phonecode-telegram" "$BIN_DIR/codphone-telegram" "$BIN_DIR/yourcodexphone-telegram"

if (( HAS_GRAPHICAL_SESSION )); then
    ICON_FILE="$ICON_DIR/phonecode.svg"
    cat > "$ICON_FILE" <<'EOF_ICON'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#5479f5"/><stop offset="1" stop-color="#8359d9"/></linearGradient></defs>
  <rect x="4" y="4" width="120" height="120" rx="28" fill="url(#g)"/>
  <path d="M28 30h27c25 0 42 15 42 34S80 98 55 98H28V30zm25 15H45v38h10c15 0 26-7 26-19s-11-19-28-19z" fill="#fff"/>
</svg>
EOF_ICON
    DESKTOP_FILE="$APP_DIR/phonecode.desktop"
    "$PYTHON" - "$BIN_DIR/phonecode" "$ICON_FILE" "$DESKTOP_FILE" <<'PY_DESKTOP'
from pathlib import Path
import sys
wrapper, icon, desktop = map(str, sys.argv[1:])
def quote_exec(value: str) -> str:
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
content = "\n".join([
    "[Desktop Entry]", "Type=Application", "Name=PhoneCóde",
    "Comment=Controle agentes de IA do seu computador Linux pelo celular",
    f"Exec={quote_exec(wrapper)}", f"Icon={icon}", "Terminal=true",
    "Categories=Development;Utility;", "StartupNotify=false", "",
])
Path(desktop).write_text(content, encoding="utf-8")
PY_DESKTOP
    chmod 644 "$DESKTOP_FILE" "$ICON_FILE"
else
    log 'Sessão sem ambiente gráfico detectada; atalhos de desktop foram ignorados.'
    printf '      Sessão sem ambiente gráfico detectada; atalhos de desktop foram ignorados.\n'
fi


rm -rf "$PREVIOUS_INSTALL_ROOT" "$OLDEST_INSTALL_ROOT"
if (( HAS_GRAPHICAL_SESSION )); then
    rm -f "$APP_DIR/codphone.desktop" "$APP_DIR/yourcodexphone.desktop" \
          "$DATA_HOME/icons/hicolor/scalable/apps/codphone.svg" \
          "$DATA_HOME/icons/hicolor/scalable/apps/yourcodexphone.svg"
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
    fi
    info "Atalho \"PhoneCóde\" criado no menu de aplicativos."
fi

step 4 "Pronto!"
if command -v phonecode >/dev/null 2>&1; then
    RUN_NAME="phonecode"
else
    RUN_NAME="$BIN_DIR/phonecode"
fi
if (( HAS_GRAPHICAL_SESSION )); then
    RUN_COMMAND="$RUN_NAME"
else
    RUN_COMMAND="$RUN_NAME --headless"
fi

printf '\n============================================\n'
printf '  PhoneCóde instalado com sucesso!\n'
printf '============================================\n\n'
printf 'Como usar:\n'
if (( HAS_GRAPHICAL_SESSION )); then
    printf '  1. Abra "PhoneCóde" no menu de aplicativos (ou rode: %s)\n' "$RUN_COMMAND"
else
    printf '  1. Rode no terminal: %s\n' "$RUN_COMMAND"
fi
printf '  2. Aponte a câmera do celular para o QR Code que aparecer\n'
printf '  3. Siga o assistente que abrir no celular\n\n'
if ! command -v codex >/dev/null 2>&1; then
    printf 'O Codex ainda não está instalado neste computador. O assistente no celular ajuda a instalar e entrar na sua conta.\n\n'
fi
if [[ -d "$HOME/chatgpt-local" ]]; then
    printf 'Seus dados e conversas anteriores foram mantidos.\n'
fi
printf 'Para remover o programa depois: bash "%s/uninstall.sh"\n' "$SOURCE_DIR"
printf 'Detalhes técnicos da instalação: %s\n' "$LOG_FILE"

if [[ -t 0 && -t 1 ]]; then
    printf '\nAbrir o PhoneCóde agora? Deixe esta janela aberta enquanto usar o app.\n'
    read -r -p "Digite S e Enter para abrir, ou só Enter para sair: " ANSWER || ANSWER=""
    case "${ANSWER:-}" in
        s|S|sim|Sim|SIM)
            if (( HAS_GRAPHICAL_SESSION )); then
                exec "$BIN_DIR/phonecode"
            else
                exec "$BIN_DIR/phonecode" --headless
            fi
            ;;
    esac
fi
