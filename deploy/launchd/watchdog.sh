#!/usr/bin/env bash
# ==============================================================================
# GTA VI Hub Spain - Headless Watchdog & Autonomous Daemon Manager
# ==============================================================================
set -e

export PATH="$HOME/.deno/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
export PYTHONUNBUFFERED=1

# Unset variables de certificados residuales que apunten a rutas temporales inexistentes
unset REQUESTS_CA_BUNDLE
unset SSL_CERT_FILE
unset CURL_CA_BUNDLE

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." >/dev/null 2>&1 && pwd )"
PYTHON="$DIR/.venv/bin/python3"
LOG_DIR="$DIR/logs"
HEARTBEAT="$DIR/data/heartbeat.txt"

mkdir -p "$LOG_DIR"

BOT_PATTERN="main\.py.*--telegram"

# 0. Deduplicación estricta: garantizar exactamente 1 único proceso main.py --telegram
PIDS=($(pgrep -f "$BOT_PATTERN" 2>/dev/null || true))
if [ "${#PIDS[@]}" -gt 1 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [Watchdog] Detectados ${#PIDS[@]} procesos duplicados (${PIDS[*]}). Manteniendo el más antiguo (${PIDS[0]}) y terminando extras..." >> "$LOG_DIR/watchdog.log"
    for ((i=1; i<${#PIDS[@]}; i++)); do
        kill -TERM "${PIDS[$i]}" 2>/dev/null || true
    done
    sleep 1
fi

# 1. Comprobación de Heartbeat (detectar si el proceso está congelado/pillado)
NOW=$(date +%s)
if [ -f "$HEARTBEAT" ] && pgrep -f "$BOT_PATTERN" >/dev/null 2>&1; then
    LAST_BEAT=$(cat "$HEARTBEAT" 2>/dev/null || echo 0)
    DIFF=$((NOW - LAST_BEAT))
    # Si han pasado más de 10 minutos (600 s) sin latido, matar proceso colgado
    if [ "$DIFF" -gt 600 ]; then
        echo "[$(date '+%Y-%m-%d %H:%M:%S')] [Watchdog] Heartbeat caducado (${DIFF}s > 600s). Bot pillado. Matando y reiniciando..." >> "$LOG_DIR/watchdog.log"
        pkill -9 -f "$BOT_PATTERN" 2>/dev/null || true
        pkill -9 -f "ffmpeg.*SHORT_" 2>/dev/null || true
        pkill -9 -f "yt_dlp" 2>/dev/null || true
        sleep 1
    fi
fi

# 1b. Auto-higiene de disco: purgar temporales huérfanos (>120 min) en temp/ (evita acumulación de .part tras timeouts)
if [ -d "$DIR/temp" ]; then
    find "$DIR/temp" -type f -mmin +120 -delete 2>/dev/null || true
fi

# 2. Asegurar que el bot de Telegram esté siempre corriendo (Auto-healing 24/7 con prioridad nice 15)
if ! pgrep -f "$BOT_PATTERN" >/dev/null 2>&1; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [Watchdog] Bot de Telegram no detectado o tras reinicio. Arrancando..." >> "$LOG_DIR/watchdog.log"
    nohup /usr/bin/nice -n 15 "$PYTHON" -u "$DIR/main.py" --telegram >> "$LOG_DIR/telegram_bot_stdout.log" 2>> "$LOG_DIR/telegram_bot_stderr.log" &
fi
