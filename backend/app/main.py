import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.admin_routes import admin_router
from app.api.api_tokens import api_tokens_router, assistant_access_router
from app.api.auth_routes import auth_router, users_router
from app.api.broker_imports import import_router
from app.api.card_notes import card_notes_router
from app.api.client_diagnostics import router as client_diagnostics_router
from app.api.construction import cma_router
from app.api.construction import router as construction_router
from app.api.diagnostics import router as diagnostics_router
from app.api.equivalents import router as equivalents_router
from app.api.factor_analysis import factor_analysis_router
from app.api.factors import factors_router
from app.api.history import history_router
from app.api.portfolio_states import router as portfolio_states_router
from app.api.routes import public_router, router
from app.api.runtime_checks import router as runtime_checks_router
from app.api.target_models import router as target_models_router
from app.api.tax import instrument_tax_router
from app.api.tax import router as tax_router
from app.core.api_token_audit import ApiTokenAuditMiddleware
from app.core.api_token_masking import ApiTokenMaskingMiddleware
from app.core.body_limit import BodyLimitMiddleware
from app.core.config import settings
from app.core.diagnostic_middleware import DiagnosticMiddleware
from app.core.diagnostics import collection, diagnostics
from app.core.instance_identity import ensure_instance_identity
from app.core.logging_setup import setup_file_logging
from app.core.session_headers import SessionHeadersMiddleware
from app.core.workers import ensure_single_worker
from app.db.connection import optimize as optimize_database
from app.db.schema import init_db
from app.runtime_checks.manager import runtime_checks
from app.services.automation import automation
from app.services.construction_jobs import construction_jobs
from app.services.errors import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ServiceError,
    TooManyAttemptsError,
)
from app.services.morningstar import preload_mstarpy
from app.services.tax.scheduler import tax_scheduler
from app.version import APP_VERSION


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # La guardia per prima: se la configurazione e' sbagliata l'app non deve
    # nemmeno toccare il database. Poi i log su file, cosi' anche un errore
    # di init_db lascia traccia persistente.
    ensure_single_worker()
    setup_file_logging()
    diagnostics.start(settings.data_dir / "logs")
    try:
        init_db()
        optimize_database()
        # Dopo init_db: la sentinella vive dentro lo schema appena garantito.
        ensure_instance_identity()
        preload_mstarpy()
        runtime_checks.startup()
        automation.startup()
        construction_jobs.startup()
        tax_scheduler.startup()
    except Exception as exc:
        diagnostics.emit("app.start_failed", level="ERROR", exc=exc)
        diagnostics.close()
        raise
    try:
        yield
    finally:
        automation.shutdown()
        tax_scheduler.shutdown()
        construction_jobs.shutdown()
        runtime_checks.shutdown()
        optimize_database()
        diagnostics.close()


app = FastAPI(
    title="Investment Analysis API",
    version=APP_VERSION,
    summary="API per analizzare ETF, fondi e strumenti comparabili",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Authenticated-User"],
)

# Aggiunto DOPO CORS = eseguito PRIMA (i middleware Starlette sono una cipolla):
# il limite al body deve scattare prima di qualunque altra elaborazione.
app.add_middleware(BodyLimitMiddleware)
app.add_middleware(SessionHeadersMiddleware)
app.add_middleware(ApiTokenAuditMiddleware)
app.add_middleware(ApiTokenMaskingMiddleware)
app.add_middleware(DiagnosticMiddleware)


def _record_refusal(exc: Exception, error_code: str) -> None:
    """Un rifiuto applicativo (404, 409, 403, 429) nella diagnostica.

    Con il codice dell'errore e la posizione nel codice che l'ha sollevato,
    mai il messaggio. Un 409 atteso dall'operazione (download delle holdings in
    pausa) resta informativo.
    """
    expected = (collection.get() or {}).get("expected_http") == error_code
    diagnostics.emit(
        "request.refused",
        level="INFO" if expected else "WARNING",
        exc=exc,
        error_code=error_code,
    )


@app.exception_handler(NotFoundError)
def not_found_error_handler(_request: Request, exc: NotFoundError) -> JSONResponse:
    _record_refusal(exc, "not_found")
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(ConflictError)
def conflict_error_handler(_request: Request, exc: ConflictError) -> JSONResponse:
    _record_refusal(exc, exc.code or "conflict")
    return JSONResponse(
        status_code=409,
        content={
            "detail": {
                "code": exc.code,
                "message": str(exc),
                **exc.context,
            }
        },
    )


@app.exception_handler(AuthenticationError)
def authentication_error_handler(
    _request: Request, exc: AuthenticationError
) -> JSONResponse:
    return JSONResponse(status_code=401, content={"detail": str(exc)})


@app.exception_handler(AuthorizationError)
def authorization_error_handler(
    _request: Request, exc: AuthorizationError
) -> JSONResponse:
    _record_refusal(exc, exc.code or "forbidden")
    content: dict[str, Any] = {"detail": str(exc)}
    if exc.code:
        content["error_code"] = exc.code
    return JSONResponse(status_code=403, content=content)


@app.exception_handler(TooManyAttemptsError)
def too_many_attempts_handler(
    _request: Request, exc: TooManyAttemptsError
) -> JSONResponse:
    _record_refusal(exc, "too_many_attempts")
    return JSONResponse(status_code=429, content={"detail": str(exc)})


@app.exception_handler(ServiceError)
def service_error_handler(_request: Request, exc: ServiceError) -> JSONResponse:
    from app.services.price_validation import validation_details
    from app.services.provider_contract import ProviderFailure, provider_error_code

    cause, seen, provider_failure = exc, set(), False
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        provider_failure = provider_failure or isinstance(cause, ProviderFailure)
        cause = cause.__cause__
    diagnostics.emit(
        "service.failed",
        level="ERROR" if provider_failure else "WARNING",
        exc=exc,
        error_code=provider_error_code(exc) if provider_failure else "invalid_request",
    )
    return JSONResponse(
        status_code=400,
        content={
            "detail": str(exc),
            "error_code": provider_error_code(exc),
            **validation_details(exc),
            **({"results": exc.results} if hasattr(exc, "results") else {}),
            **(
                {"error_code": exc.error_code}
                if getattr(exc, "error_code", None)
                else {}
            ),
        },
    )


def _finite_or_text(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _finite_or_text(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite_or_text(item) for item in value]
    return value


@app.exception_handler(RequestValidationError)
def request_validation_error_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Il dettaglio del 422 include l'input rifiutato: se quell'input e' NaN o
    # Infinity (proprio il caso che allow_inf_nan=False respinge), la
    # serializzazione JSON della risposta fallirebbe e il client vedrebbe un
    # 500 al posto del 422. I float non finiti diventano testo.
    detail = _finite_or_text(jsonable_encoder(exc.errors()))
    # Quali campi e perche', senza i valori inviati.
    diagnostics.emit(
        "request.invalid",
        level="WARNING",
        error_code="invalid_input",
        invalid_fields=detail,
    )
    return JSONResponse(status_code=422, content={"detail": detail})


app.include_router(public_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(api_tokens_router, prefix="/api")
app.include_router(assistant_access_router, prefix="/api")
app.include_router(users_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(diagnostics_router, prefix="/api")
app.include_router(client_diagnostics_router, prefix="/api")
app.include_router(runtime_checks_router, prefix="/api")
app.include_router(card_notes_router, prefix="/api")
app.include_router(factors_router, prefix="/api")
app.include_router(factor_analysis_router, prefix="/api")
app.include_router(history_router, prefix="/api")
app.include_router(import_router, prefix="/api")
app.include_router(target_models_router, prefix="/api")
app.include_router(equivalents_router, prefix="/api")
app.include_router(portfolio_states_router, prefix="/api")
app.include_router(tax_router, prefix="/api")
app.include_router(instrument_tax_router, prefix="/api")
app.include_router(cma_router, prefix="/api")
app.include_router(construction_router, prefix="/api")
app.include_router(router, prefix="/api")


@app.get("/", include_in_schema=False)
def frontend_index() -> Response:
    return _frontend_index_response()


_FRONTEND_MISSING_PAGE = """<!doctype html>
<html lang="it">
<head><meta charset="utf-8"><title>Frontend non compilato</title></head>
<body style="font-family: system-ui, sans-serif; max-width: 40rem; margin: 4rem auto;">
<h1>Frontend non compilato</h1>
<p>Il backend è attivo ma <code>frontend/dist</code> non esiste, quindi non c'è
niente da servire. Compila il frontend con:</p>
<pre><code>cd frontend
npm install
npm run build</code></pre>
<p>oppure avvia Vite in sviluppo (<code>npm run dev</code>, porta 5173).</p>
</body>
</html>
"""


# index.html si rivalida a ogni apertura (un 304 se non e' cambiato): dopo un
# aggiornamento il browser prende subito i nuovi bundle, senza Ctrl+F5. I file
# in /assets hanno l'impronta del contenuto nel nome: possono restare in cache
# per sempre, una build nuova li chiama con un altro nome.
_INDEX_CACHE = "no-cache"
_HASHED_ASSET_CACHE = "public, max-age=31536000, immutable"
_FONT_CACHE = "public, max-age=604800"


class _HashedAssets(StaticFiles):
    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = _HASHED_ASSET_CACHE
        return response


def _frontend_index_response() -> Response:
    # Senza dist/ l'unico fallback sarebbe l'index.html sorgente, che importa
    # /src/main.tsx: il backend non serve /src e la pagina resterebbe bianca
    # con un errore MIME. Meglio un 503 che dice cosa fare.
    dist_index = settings.frontend_dist_dir / "index.html"
    if dist_index.exists():
        return FileResponse(dist_index, headers={"Cache-Control": _INDEX_CACHE})
    return HTMLResponse(status_code=503, content=_FRONTEND_MISSING_PAGE)


if (settings.frontend_dist_dir / "assets").exists():
    app.mount(
        "/assets",
        _HashedAssets(directory=settings.frontend_dist_dir / "assets"),
        name="frontend-assets",
    )


# Anche senza build un font mancante deve essere 404, mai HTML della SPA.
@app.api_route(
    "/fonts/{font_path:path}", methods=["GET", "HEAD"], include_in_schema=False
)
def frontend_font(font_path: str) -> Response:
    response = _frontend_static_file("fonts", font_path)
    response.headers["Cache-Control"] = _FONT_CACHE
    return response


def _frontend_static_file(directory: str, relative_path: str) -> Response:
    root = (settings.frontend_dist_dir / directory).resolve()
    candidate = (root / relative_path).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise HTTPException(status_code=404, detail="File statico non trovato.")
    return FileResponse(candidate)


@app.get("/{full_path:path}", include_in_schema=False)
def frontend_spa_fallback(full_path: str) -> Response:
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API route non trovata.")
    if full_path in {"assets", "fonts"} or "." in full_path.rsplit("/", 1)[-1]:
        raise HTTPException(status_code=404, detail="File statico non trovato.")
    return _frontend_index_response()
