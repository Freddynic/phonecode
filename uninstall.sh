#!/usr/bin/env bash
set -euo pipefail

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
INSTALL_ROOT="$DATA_HOME/phonecode"
PREVIOUS_INSTALL_ROOT="$DATA_HOME/codphone"
OLDEST_INSTALL_ROOT="$DATA_HOME/yourcodexphone"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"

rm -rf "$INSTALL_ROOT" "$PREVIOUS_INSTALL_ROOT" "$OLDEST_INSTALL_ROOT"
rm -f "$BIN_DIR/phonecode" "$BIN_DIR/phonecode-telegram" \
      "$BIN_DIR/codphone" "$BIN_DIR/codphone-telegram" \
      "$BIN_DIR/yourcodexphone" "$BIN_DIR/yourcodexphone-telegram" \
      "$APP_DIR/phonecode.desktop" "$APP_DIR/codphone.desktop" "$APP_DIR/yourcodexphone.desktop" \
      "$ICON_DIR/phonecode.svg" "$ICON_DIR/codphone.svg" "$ICON_DIR/yourcodexphone.svg"

printf 'PhoneCóde removido. Os dados pessoais em %s foram preservados.\n' "$HOME/chatgpt-local"

if [[ "${1:-}" == "--purge-data" ]]; then
    printf '\nATENÇÃO: isso apagará workspace, conversa, certificados, sessões e métricas em %s\n' "$HOME/chatgpt-local"
    read -r -p 'Digite APAGAR para confirmar: ' confirmation
    if [[ "$confirmation" == "APAGAR" ]]; then
        rm -rf -- "$HOME/chatgpt-local"
        printf 'Dados do PhoneCóde apagados.\n'
    else
        printf 'Dados preservados.\n'
    fi
fi
