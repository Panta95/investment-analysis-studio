#!/usr/bin/env bash
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PORT=8001
SANDBOX_DATA="$ROOT/backend/sandbox-data"
RESET=false
EXTRA=()
while (($#)); do
    case "$1" in
        --port|--data-dir)
            [[ $# -ge 2 && -n $2 ]] || { echo "Manca il valore per $1" >&2; exit 2; }
            if [[ $1 = --port ]]; then PORT=$2; else SANDBOX_DATA=$2; fi
            shift 2 ;;
        --reset) RESET=true; shift ;;
        --build|--install|--reload|--no-reload) EXTRA+=("$1"); shift ;;
        -h|--help)
            echo 'Uso: ./run-sandbox.sh [--port 8001] [--data-dir backend/sandbox-data] [--reset] [--build] [--install] [--reload]'
            echo 'Il reset è consentito solo in backend/sandbox-data; la porta deve essere libera.'
            exit 0 ;;
        *) echo "Opzione sconosciuta: $1" >&2; exit 2 ;;
    esac
done
CHECK_PYTHON=${PYTHON:-python3}
# resolve segue anche i symlink. Prima di cancellare, controlla la porta e
# rifiuta i dati reali, i loro antenati e qualunque reset fuori dalla sandbox.
DATA_DIR=$("$CHECK_PYTHON" - "$ROOT" "$SANDBOX_DATA" "$PORT" "$RESET" <<'PY'
from pathlib import Path
import shutil
import socket
import sys

root = Path(sys.argv[1]).resolve()
candidate = Path(sys.argv[2]).expanduser()
candidate = (candidate if candidate.is_absolute() else root / candidate).resolve()
sandbox = root / 'backend' / 'sandbox-data'
real = (root / 'backend' / 'data').resolve()
try:
    if not sys.argv[3].isascii() or not sys.argv[3].isdigit() or len(sys.argv[3]) > 5:
        raise ValueError()
    port = int(sys.argv[3])
    if not 1 <= port <= 65535:
        raise ValueError()
except ValueError:
    sys.exit('Porta non valida.')
if candidate == real or real in candidate.parents or candidate in real.parents:
    sys.exit('La sandbox non può usare i dati reali o una loro directory antenata.')
if candidate == root or candidate in root.parents:
    sys.exit('Percorso sandbox non valido.')
try:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', port))
except OSError as exc:
    sys.exit(f'Porta {port} non disponibile: {exc}. Usa --port con una porta libera.')
if sys.argv[4] == 'true':
    if candidate != sandbox and sandbox not in candidate.parents:
        sys.exit(f'--reset consentito solo dentro {sandbox}, senza symlink verso altre directory.')
    if candidate.exists():
        shutil.rmtree(candidate)
print(candidate)
PY
)
export DATA_DIR
# Anche gli allegati devono restare isolati da qualunque configurazione ordinaria.
export IMPORT_DOCUMENTS_DIR="${DATA_DIR}-import-documents"
exec "$ROOT/run-app.sh" --port "$PORT" "${EXTRA[@]}"
