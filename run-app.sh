#!/usr/bin/env bash
# Avvio locale Linux/macOS/WSL. Non richiede l'attivazione manuale del venv.
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
HOST=127.0.0.1
PORT=8000
RELOAD=false
NO_RELOAD=false
INSTALL=false
BUILD=false
REFRESH=false
usage() {
    cat <<'EOF'
Uso: ./run-app.sh [opzioni]
  --host HOST                       Default: 127.0.0.1
  --port PORT                       Default: 8000
  --reload | --no-reload             Reload disattivato di default
  --install                         Allinea il venv a uv.lock (uv sync)
  --build                           npm ci e build del frontend
  --refresh-morningstar-session      Aggiorna la sessione via browser
  --morningstar-chrome-flags FLAGS   Flag Selenium espliciti
  -h, --help
Variabili: VENV_DIR (default backend/.venv), DATA_DIR, UV (default uv).
Riferimento: Linux x86_64, Python 3.14 (lo procura uv), Node 24 per la build.
Ctrl+C ferma il server.
EOF
}
value() { [[ $# -ge 2 && -n $2 ]] || { echo "Manca il valore per $1" >&2; exit 2; }; }
while (($#)); do
    case "$1" in
        --host) value "$@"; HOST=$2; shift 2 ;;
        --port) value "$@"; PORT=$2; shift 2 ;;
        --reload) RELOAD=true; shift ;;
        --no-reload) NO_RELOAD=true; shift ;;
        --install) INSTALL=true; shift ;;
        --build) BUILD=true; shift ;;
        --refresh-morningstar-session) REFRESH=true; shift ;;
        --morningstar-chrome-flags) value "$@"; export SELENIUM_CHROME_FLAGS=$2; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Opzione sconosciuta: $1" >&2; usage >&2; exit 2 ;;
    esac
done
[[ $PORT =~ ^[0-9]{1,5}$ ]] && ((10#$PORT >= 1 && 10#$PORT <= 65535)) || {
    echo "Porta non valida: $PORT" >&2; exit 2;
}
PORT=$((10#$PORT))
VENV_DIR=${VENV_DIR:-"$ROOT/backend/.venv"}
[[ $VENV_DIR = /* ]] || VENV_DIR="$ROOT/$VENV_DIR"
if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    if [[ -e "$VENV_DIR" ]]; then
        echo "Venv non compatibile in $VENV_DIR. Imposta VENV_DIR=backend/.venv-linux per crearne uno separato." >&2
        exit 1
    fi
    INSTALL=true
fi
export VIRTUAL_ENV="$VENV_DIR" PATH="$VENV_DIR/bin:$PATH" PYTHONNOUSERSITE=1
VENV_PYTHON="$VENV_DIR/bin/python"
if [[ $INSTALL = true ]] || ! "$VENV_PYTHON" -c 'import fastapi, mstarpy, pandas, uvicorn, yfinance, dotenv, requests' >/dev/null 2>&1; then
    # Versioni e hash da uv.lock; comprende il gruppo dev (ruff, httpx2) usato dai controlli.
    (cd "$ROOT" && UV_PROJECT_ENVIRONMENT="$VENV_DIR" "${UV:-uv}" sync --frozen)
fi
if [[ $BUILD = true ]]; then
    (cd "$ROOT/frontend" && npm ci && npm run build)
fi
if [[ ! -f "$ROOT/frontend/dist/index.html" ]]; then
    echo "Frontend non compilato: usa --build oppure avvia Vite in frontend/." >&2
fi
cd "$ROOT/backend"
# Legge anche .env tramite Settings: cache Selenium e database restano nello
# stesso ambiente, anche quando DATA_DIR arriva dal file di configurazione.
APP_DATA_DIR=$("$VENV_PYTHON" -c 'from app.core.config import settings; print(settings.data_dir.resolve())')
export SE_CACHE_PATH="${SE_CACHE_PATH:-$APP_DATA_DIR/selenium-cache}"
mkdir -p -- "$SE_CACHE_PATH"
if [[ $REFRESH = true ]]; then
    "$VENV_PYTHON" -c 'from app.services.morningstar import refresh_morningstar_session_cache; print(refresh_morningstar_session_cache())'
fi
ARGS=(app.main:app --host "$HOST" --port "$PORT")
if [[ $RELOAD = true && $NO_RELOAD = false ]]; then ARGS+=(--reload); fi
echo "Avvio app su http://$HOST:$PORT — dati: $APP_DATA_DIR"
exec "$VENV_PYTHON" -m uvicorn "${ARGS[@]}"
