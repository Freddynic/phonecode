#!/usr/bin/env bash
# Instalação com clique duplo. Funciona escolhendo "Executar" ou "Executar no terminal":
# se não houver janela de terminal, este arquivo abre uma sozinha.
if [ -z "${BASH_VERSION:-}" ]; then
    exec bash "$0" "$@"
fi
SELF="$(readlink -f "$0")"
cd "$(dirname "$SELF")" || exit 1

if [ ! -t 1 ] && [ -z "${PHONECODE_TERMINAL_OPENED:-}" ]; then
    export PHONECODE_TERMINAL_OPENED=1
    if command -v gnome-terminal >/dev/null 2>&1; then
        exec gnome-terminal -- bash "$SELF"
    elif command -v mate-terminal >/dev/null 2>&1; then
        exec mate-terminal -x bash "$SELF"
    elif command -v xfce4-terminal >/dev/null 2>&1; then
        exec xfce4-terminal -x bash "$SELF"
    elif command -v konsole >/dev/null 2>&1; then
        exec konsole -e bash "$SELF"
    elif command -v lxterminal >/dev/null 2>&1; then
        exec lxterminal -e bash "$SELF"
    elif command -v xterm >/dev/null 2>&1; then
        exec xterm -e bash "$SELF"
    elif command -v x-terminal-emulator >/dev/null 2>&1; then
        exec x-terminal-emulator -e bash "$SELF"
    fi
    MENSAGEM="Não consegui abrir o terminal sozinho. Abra a pasta do PhoneCóde, clique com o botão direito num espaço vazio, escolha Abrir no terminal e digite: bash install.sh"
    printf '%s\n' "$MENSAGEM" >&2
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --title="PhoneCóde" --text="$MENSAGEM" >/dev/null 2>&1 || true
    elif command -v notify-send >/dev/null 2>&1; then
        notify-send "PhoneCóde" "$MENSAGEM" >/dev/null 2>&1 || true
    fi
    exit 1
fi

status=0
bash install.sh || status=$?
printf '\n'
read -r -p "Aperte Enter para fechar esta janela. " _ || true
exit "$status"
