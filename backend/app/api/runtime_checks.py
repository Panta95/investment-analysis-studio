"""Admin commands; catalog and polling are passive and never call providers."""

import json

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import ValidationError

from app.api.deps import require_admin
from app.db.instrument_cards import require_instrument_card
from app.runtime_checks.manager import runtime_checks
from app.runtime_checks.models import CATALOG, MESSAGES, RunRequest, Target
from app.services.errors import ServiceError
from app.services.isin import ISIN_SHAPE

router = APIRouter(
    prefix="/admin/diagnostics/runtime-tests", dependencies=[Depends(require_admin)]
)


@router.get("/catalog")
def catalog():
    return {
        "targets": CATALOG,
        "messages": MESSAGES,
        "history_days": 45,
        "retained_runs": 20,
        "total_timeout_seconds": 900,
    }


def resolve_targets(payload):
    targets = []
    for selection in payload.selections:
        identifier, security, currency = selection.identifier, None, None
        if selection.card_id:
            card = require_instrument_card(selection.card_id)
            kind = card.get("instrument_type")
            if selection.kind == "morningstar" and kind not in {"etf", "fund"}:
                raise ServiceError("Scegli un ETF o fondo per Morningstar.")
            if selection.kind == "borsa_bond" and kind != "bond":
                raise ServiceError("Scegli un’obbligazione per questa prova.")
            if selection.kind == "borsa_certificate" and kind != "certificate":
                raise ServiceError("Scegli un certificato per questa prova.")
            identifier = (
                card.get("yahoo_symbol")
                if selection.kind == "yahoo"
                else card.get("isin")
            )
            security = (
                card.get("morningstar_security_id")
                if selection.kind == "morningstar"
                else None
            )
            currency = card.get("currency")
        identifier = str(identifier or "").strip().upper()
        if selection.kind != "yahoo" and not ISIN_SHAPE.fullmatch(identifier):
            raise ServiceError("Inserisci un ISIN valido per questa prova.")
        if not identifier:
            raise ServiceError(
                "La scheda non contiene l’identificativo necessario al provider."
            )
        try:
            targets.append(
                Target(
                    kind=selection.kind,
                    identifier=identifier,
                    security_id=security,
                    currency=currency,
                )
            )
        except ValidationError:
            raise ServiceError(
                "I parametri dello strumento non sono validi per il test."
            ) from None
    return targets


@router.post("", status_code=202)
def start(payload: RunRequest):
    return runtime_checks.start(resolve_targets(payload))


@router.get("")
def list_runs():
    return {"runs": runtime_checks.list()}


@router.get("/{run_id}")
def get_run(run_id: str):
    return runtime_checks.get(run_id)


@router.post("/{run_id}/cancel")
def cancel(run_id: str):
    return runtime_checks.cancel(run_id)


@router.get("/{run_id}/export")
def export(run_id: str):
    report = {
        "schema_version": 1,
        "run": runtime_checks.get(run_id),
        "messages": MESSAGES,
        "notes": [
            "Dati di prova non salvati nel database applicativo.",
            "Le holdings ricevute non garantiscono una composizione completa.",
            "I risultati valgono per le operazioni e gli strumenti provati al momento dell’esecuzione.",
        ],
    }
    return Response(
        json.dumps(report, ensure_ascii=False, allow_nan=False),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="test-provider.json"',
            "Cache-Control": "no-store",
        },
    )
