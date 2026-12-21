#!/bin/bash
# Автозапуск моста после входа в систему: ./autostart.sh install | uninstall | status | build <папка>
set -eu
cd "$(dirname "$0")"
DIR=$PWD
APP="$HOME/Applications/PipBridge.app"
AGENT="$HOME/Library/LaunchAgents/com.pip.bridge.plist"
LOG="$HOME/Library/Logs/pip-bridge.log"
JOB="gui/$(id -u)/com.pip.bridge"

build() { # $1: путь к .app
    mkdir -p "$1/Contents/MacOS"
    cp app/Info.plist "$1/Contents/Info.plist"
    clang -O2 -Wall "-DBRIDGE_DIR=\"$DIR\"" -o "$1/Contents/MacOS/PipBridge" app/launcher.c
    codesign --force --sign - "$1"
}
agent() { sed "s|__APP__|$APP|g; s|__HOME__|$HOME|g" com.pip.bridge.plist; }
stop() {
    launchctl bootout "$JOB" 2>/dev/null || return 0
    for _ in 1 2 3 4 5 6 7 8 9 10; do launchctl print "$JOB" >/dev/null 2>&1 || return 0; sleep 0.5; done
}

case "${1:-}" in
build) build "${2:?папка для PipBridge.app}/PipBridge.app"; agent | plutil -lint - ;;
install)
    [ -x .venv/bin/python ] || { echo "Нет .venv: сначала шаг 1 из README.md"; exit 1; }
    stop
    if curl -s -m 2 http://127.0.0.1:8770/status >/dev/null; then
        echo "Мост уже запущен в другом окне. Остановите его там (Ctrl+C) и повторите."; exit 1
    fi
    mkdir -p "$HOME/Applications" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
    build "$APP"
    agent > "$AGENT"
    launchctl bootstrap "gui/$(id -u)" "$AGENT"
    echo "Готово. Если macOS спросит про Bluetooth для PipBridge, разрешите."
    echo "Жду Пипа (до 60 с)…"
    for _ in $(seq 30); do
        s=$(curl -s -m 2 http://127.0.0.1:8770/status || true)
        case "$s" in *'"connected": true'*) echo "Пип на связи: $s"; exit 0 ;; esac
        sleep 2
    done
    echo "Пип пока не подключился. Последние строки $LOG:"; tail -n 15 "$LOG" || true; exit 1 ;;
uninstall) stop; rm -f "$AGENT"; rm -rf "$APP"; echo "Автозапуск убран." ;;
status) launchctl print "$JOB" 2>/dev/null | grep -E "^\s(state|pid|last exit code)" || echo "Автозапуск не установлен"
        curl -s -m 2 http://127.0.0.1:8770/status || echo "Мост не отвечает" ;;
*) sed -n 2p "$0"; exit 2 ;;
esac
