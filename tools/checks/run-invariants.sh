#!/usr/bin/env bash
# Prova offline su una copia temporanea o su dati sintetici generati al momento.
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
PORT=8002
RESTORE_TEST=false
E2E=false
while (($#)); do
    case "$1" in
        --port) [[ $# -ge 2 ]] || exit 2; PORT=$2; shift 2 ;;
        --e2e) E2E=true; shift ;;
        --restore-test) RESTORE_TEST=true; shift ;;
        -h|--help) echo 'Uso: ./tools/checks/run-invariants.sh [--port 8002] [--restore-test] [--e2e]'; exit 0 ;;
        *) echo "Opzione sconosciuta: $1" >&2; exit 2 ;;
    esac
done
VENV_DIR=${VENV_DIR:-"$ROOT/backend/.venv"}
[[ $VENV_DIR = /* ]] || VENV_DIR="$ROOT/$VENV_DIR"
VENV_PYTHON="$VENV_DIR/bin/python"
[[ -x $VENV_PYTHON ]] || { echo 'Crea il venv con ./run-app.sh --install.' >&2; exit 1; }
FIXTURE="$ROOT/tools/checks/fixture/market_cache.sqlite3"
"$VENV_PYTHON" -c 'import httpx2' || {
    echo 'Servono le dipendenze di sviluppo: ./run-app.sh --install (uv sync, gruppo dev).' >&2; exit 1;
}
# Con l'E2E in parallelo ogni parte ha il suo server, sulle porte successive.
# Un collaudo mirato (*_E2E_ONLY=1) è già un sottoinsieme: in parallelo
# girerebbe identico in ogni parte, quindi resta su un solo server.
E2E_PARTS=(base)
if [[ $E2E == true && ${E2E_PARALLEL:-1} != 0 ]] && ! env | grep -q '^[A-Z_]*_E2E_ONLY=1$'; then
    E2E_PARTS=(base analisi registri)
fi
PORTS=()
for ((index=0; index<${#E2E_PARTS[@]}; index++)); do PORTS+=($((PORT + index))); done
"$VENV_PYTHON" - "${PORTS[@]}" <<'PY'
import socket, sys
for value in sys.argv[1:]:
    try:
        port = int(value)
        if not 1 <= port <= 65535:
            raise ValueError('Porta fuori intervallo')
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(('127.0.0.1', port))
    except (ValueError, OSError) as exc:
        sys.exit(f'Porta {value} non disponibile: {exc}')
PY
WORK=$(mktemp -d "${TMPDIR:-/tmp}/investment-invariants.XXXXXXXX")
SERVER_PIDS=()
DATA_DIRS=()
E2E_PIDS=()
stop_process() {
    kill "$1" 2>/dev/null || true
    # Alcune dipendenze possono intercettare SIGTERM: il processo di
    # prova non deve lasciare bloccato il runner e la sua cartella dati.
    for ((attempt=0; attempt<50; attempt++)); do
        kill -0 "$1" 2>/dev/null || break
        sleep 0.1
    done
    if kill -0 "$1" 2>/dev/null; then
        echo 'Il backend di prova non risponde a SIGTERM: arresto forzato del solo processo temporaneo.' >&2
        kill -KILL "$1" 2>/dev/null || true
    fi
    wait "$1" 2>/dev/null || true
}
cleanup() {
    for pid in "${E2E_PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
    for pid in "${SERVER_PIDS[@]}"; do stop_process "$pid"; done
    rm -rf -- "$WORK"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [[ ! -f $FIXTURE || ${SYNTHETIC_FIXTURE:-0} == 1 ]]; then
    "$VENV_PYTHON" "$ROOT/tools/checks/synthetic_fixture.py" "$WORK/synthetic"
    FIXTURE="$WORK/synthetic/market_cache.sqlite3"
fi
if [[ $RESTORE_TEST == true ]]; then
    "$VENV_PYTHON" "$ROOT/tools/checks/restore_rehearsal.py" "$WORK/rehearsal" "$FIXTURE"
    BASE_DATA="$WORK/rehearsal/restored"
else
    mkdir -p -- "$WORK/data"
    cp -- "$FIXTURE" "$WORK/data/market_cache.sqlite3"
    BASE_DATA="$WORK/data"
fi
export SANDBOX_USER=invarianti SANDBOX_PASS=invarianti-2026
cd "$ROOT/backend"
export APP_TEST_INSTANCE=1 APP_OFFLINE_VIOLATIONS="$WORK/network-attempts.log"
SERVER_ARGS=()
if [[ $E2E == true ]]; then SERVER_ARGS+=(--simulate-failure); fi

# Un server per parte, ciascuno con la sua copia della fixture, i suoi allegati
# e la sua cache del browser: le parti non condividono niente se non il codice.
for ((index=0; index<${#E2E_PARTS[@]}; index++)); do
    part=${E2E_PARTS[index]}
    data_dir=$BASE_DATA
    if ((index > 0)); then
        data_dir="$WORK/data-$part"
        mkdir -p -- "$data_dir"
        cp -- "$FIXTURE" "$data_dir/market_cache.sqlite3"
    fi
    DATA_DIRS+=("$data_dir")
    DATA_DIR=$data_dir IMPORT_DOCUMENTS_DIR="$WORK/import-documents-$part" SE_CACHE_PATH="$WORK/selenium-cache-$part" \
        "$VENV_PYTHON" "$ROOT/tools/testing/serve_fixture.py" --port "${PORTS[index]}" "${SERVER_ARGS[@]}" \
        >"$WORK/server-$part.log" 2>&1 &
    SERVER_PIDS+=($!)
done
for ((index=0; index<${#E2E_PARTS[@]}; index++)); do
    READY=false
    for ((attempt=0; attempt<60; attempt++)); do
        if ! kill -0 "${SERVER_PIDS[index]}" 2>/dev/null; then break; fi
        if "$VENV_PYTHON" -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1]+"/api/health", timeout=1)' "http://127.0.0.1:${PORTS[index]}" 2>/dev/null; then
            READY=true; break
        fi
        sleep 1
    done
    if [[ $READY != true ]]; then
        cat "$WORK/server-${E2E_PARTS[index]}.log" >&2
        echo "Il backend di verifica sulla porta ${PORTS[index]} non è partito." >&2
        exit 1
    fi
done
export SANDBOX_URL="http://127.0.0.1:$PORT"

# Alcuni controlli preparano i dati scrivendo direttamente nel database del
# server (import-checks): ogni parte riceve le cartelle del proprio.
run_e2e_part() {
    local part=${E2E_PARTS[$1]}
    local env=(SANDBOX_URL="http://127.0.0.1:${PORTS[$1]}" DATA_DIR="${DATA_DIRS[$1]}"
        IMPORT_DOCUMENTS_DIR="$WORK/import-documents-$part")
    if [[ ${#E2E_PARTS[@]} -eq 1 ]]; then
        env "${env[@]}" node "$ROOT/tools/screenshots/e2e.mjs"
    else
        env "${env[@]}" E2E_PART="$part" node "$ROOT/tools/screenshots/e2e.mjs" >"$WORK/e2e-$part.log" 2>&1
    fi
}
if [[ $E2E == true ]]; then
    # Le catture sono solo di questa esecuzione: quelle vecchie (altre varianti,
    # controlli rinominati) si accumulerebbero senza dire più niente.
    rm -rf -- "$ROOT/tools/screenshots/output-check"
    # Le parti oltre la prima partono subito; la prima aspetta gli invarianti,
    # che leggono la sua stessa base dati.
    for ((index=1; index<${#E2E_PARTS[@]}; index++)); do
        run_e2e_part "$index" &
        E2E_PIDS+=($!)
    done
fi
"$VENV_PYTHON" "$ROOT/tools/checks/invariants.py" --strict

if [[ $E2E == true ]]; then
    FAILED=()
    run_e2e_part 0 || FAILED+=(base)
    for ((index=1; index<${#E2E_PARTS[@]}; index++)); do
        wait "${E2E_PIDS[index-1]}" || FAILED+=("${E2E_PARTS[index]}")
    done
    E2E_PIDS=()
    if [[ ${#E2E_PARTS[@]} -gt 1 ]]; then
        for part in "${E2E_PARTS[@]}"; do
            echo "== E2E parte $part"
            cat "$WORK/e2e-$part.log"
        done
    fi
    if [[ ${#FAILED[@]} -gt 0 ]]; then
        echo "E2E fallito nelle parti: ${FAILED[*]}" >&2
        exit 1
    fi
fi

if [[ -s $APP_OFFLINE_VIOLATIONS ]]; then
    cat "$APP_OFFLINE_VIOLATIONS" >&2
    exit 1
fi
