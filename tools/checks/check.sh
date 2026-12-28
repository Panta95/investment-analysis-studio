#!/usr/bin/env bash
# Stesso quality gate in locale e CI. Provider live esclusi.
#
# Fasi, nell'ordine: statici, backend, frontend, deploy, e2e.
#   --from FASE  riparte da quella fase (dopo un errore, le precedenti sono già
#                passate e non serve ripeterle)
#   --quick      tutto tranne il collaudo nel browser: invarianti sì, E2E no.
#                Per le verifiche durante il lavoro; prima del commit il gate
#                completo.
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$ROOT"
PHASES=(statici backend frontend deploy e2e)
FROM=statici
QUICK=false
while (($#)); do
    case "$1" in
        --from) [[ $# -ge 2 ]] || exit 2; FROM=$2; shift 2 ;;
        --quick) QUICK=true; shift ;;
        -h|--help) echo "Uso: ./tools/checks/check.sh [--from statici|backend|frontend|deploy|e2e] [--quick]"; exit 0 ;;
        *) echo "Opzione sconosciuta: $1" >&2; exit 2 ;;
    esac
done
[[ " ${PHASES[*]} " == *" $FROM "* ]] || { echo "Fase sconosciuta: $FROM (${PHASES[*]})" >&2; exit 2; }
VENV_DIR=${VENV_DIR:-"$ROOT/backend/.venv"}
[[ $VENV_DIR = /* ]] || VENV_DIR="$ROOT/$VENV_DIR"
export VENV_DIR

STARTED=false
BUILT=false
# Vero per le fasi da eseguire: da --from in poi. Stampa l'intestazione con il
# tempo trascorso, così si vede dove va la durata del gate.
phase() {
    [[ $1 == "$FROM" ]] && STARTED=true
    [[ $STARTED == true ]] || return 1
    echo "== $1 ($SECONDS s)"
}

if phase statici; then
    # Lock coerente con pyproject.toml e venv coerente con il lock.
    "${UV:-uv}" lock --check
    "${UV:-uv}" pip check --python "$VENV_DIR/bin/python"
    PYTHON_SOURCES=(backend/app backend/tests backend/run_tests.py tools deploy)
    "$VENV_DIR/bin/ruff" check "${PYTHON_SOURCES[@]}"
    "$VENV_DIR/bin/ruff" format --check "${PYTHON_SOURCES[@]}"
    for script in run-app.sh run-sandbox.sh tools/checks/*.sh; do bash -n "$script"; done
    for script in tools/screenshots/*.mjs; do node --check "$script"; done
fi
if phase backend; then
    "$VENV_DIR/bin/python" backend/run_tests.py
fi
if phase frontend; then
    npm test --prefix frontend
    npm run build --prefix frontend
    BUILT=true
fi
if phase deploy; then
    "$VENV_DIR/bin/python" tools/checks/test_deploy.py
    if [[ -f tools/publish/test_prepare.py ]]; then
        "$VENV_DIR/bin/python" tools/publish/test_prepare.py
    fi
fi
if phase e2e; then
    # FastAPI serve la dist: ripartendo da qui va ricostruita, o il collaudo
    # proverebbe il frontend dell'ultima build.
    [[ $BUILT == true ]] || npm run build --prefix frontend
    INVARIANT_ARGS=(--port "${CHECK_PORT:-8003}" --restore-test)
    [[ $QUICK == true ]] || INVARIANT_ARGS+=(--e2e)
    ./tools/checks/run-invariants.sh "${INVARIANT_ARGS[@]}"
fi
echo "== fine ($SECONDS s)$([[ $QUICK == true ]] && echo ', E2E nel browser escluso (--quick)')"
