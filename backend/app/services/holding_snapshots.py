from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from app.core.diagnostics import diagnostics
from app.db.connection import transaction
from app.db.instrument_cards import (
    find_snapshot_by_content_hash,
    get_holding_snapshot,
    get_instrument_card,
    insert_holding_snapshot,
    list_holding_snapshots,
    require_instrument_card,
    select_holding_snapshot,
    upsert_asset_allocation,
)
from app.db.portfolios import get_selected_snapshot_age
from app.schemas.instrument_card import (
    HoldingRefreshRequest,
    HoldingSnapshot,
    HoldingSnapshotListResponse,
)
from app.services.acquisition_lock import card_operation
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.holding_fingerprint import content_hash as _content_hash
from app.services.holdings_normalization import rows_from_composition_response
from app.services.holdings_policy import download_block
from app.services.manual_composition import (
    CompositionImportError,
    ManualCompositionImportService,
)
from app.services.morningstar import MorningstarDataError, MorningstarDataService

#: I tipi che *sono* la propria esposizione: non hanno un sottostante da
#: scaricare. La definizione vive in portfolios.SELF_EXPOSING_TYPES, dov'e' la
#: ragione per cui un certificato ci sta dentro; qui si legge da li' invece di
#: riscriverla, perche' due elenchi che divergono farebbero chiedere a Morningstar
#: la composizione di un BTP.
from app.services.portfolios import SELF_EXPOSING_TYPES
from app.services.provider_contract import provider_error_code
from app.services.snapshot_freshness import (
    SNAPSHOT_STALE_DAYS,
    is_snapshot_stale,
    snapshot_age_days,
)

HoldingsStatus = Literal["updated", "unchanged", "skipped", "error"]


@dataclass(frozen=True)
class HoldingsOutcome:
    """Com'e' andato l'aggiornamento del sottostante di una scheda.

    'skipped' non e' un mezzo fallimento: la maggior parte delle volte e' la
    risposta giusta. Un ETF pubblica la composizione una volta al mese, e
    richiederla ogni giorno significa riscaricare le stesse millecinquecento
    righe per riscrivere lo stesso file.
    """

    status: HoldingsStatus
    as_of: str | None = None
    rows: int = 0
    message: str = ""
    error_code: str | None = None


class HoldingSnapshotError(ServiceError):
    pass


class HoldingSnapshotService:
    def __init__(
        self,
        manual_import_service: ManualCompositionImportService | None = None,
        morningstar_service: MorningstarDataService | None = None,
    ) -> None:
        self.manual_import_service = (
            manual_import_service or ManualCompositionImportService()
        )
        self.morningstar_service = morningstar_service or MorningstarDataService()

    @card_operation(method=True, activity="holdings")
    def refresh(
        self,
        card_id: str,
        payload: HoldingRefreshRequest,
        *,
        automatic: bool = False,
        reference_date: date | None = None,
    ) -> HoldingSnapshot:
        card = require_instrument_card(card_id)
        if payload.source_type != "manual_csv":
            _require_download_allowed(card, card_id)
        snapshot, rows, allocation = self._download(card, payload)

        today = (reference_date or datetime.now(UTC).date()).isoformat()
        if automatic and (not rows or snapshot["status"] == "error"):
            raise HoldingSnapshotError(
                "Il provider non ha restituito una composizione utilizzabile."
            )
        if automatic and (_snapshot_date(snapshot) or "") > today:
            raise HoldingSnapshotError(
                "Il provider ha restituito una data di portafoglio futura."
            )

        # La rete è già terminata. Deduplica, selezione e allocazione devono
        # essere una sola scrittura, anche contro una selezione manuale concorrente.
        with transaction():
            current = require_instrument_card(card_id)
            selected = current.get("selected_snapshot")
            choose = (
                _automatic_choice(snapshot, rows, selected, today)
                if automatic
                else payload.set_as_selected
            )
            if allocation:
                snapshot["raw_metadata"]["asset_allocation"] = allocation
            twin = _stored_twin(card_id, snapshot)
            if twin is not None:
                # Senza as_of conta il primo download del duplicato, non
                # l'istante della richiesta appena fatta: non retrocedere.
                if automatic and selected:
                    choose = choose and (_snapshot_date(twin) or "") >= (
                        _snapshot_date(selected) or ""
                    )
                if choose:
                    if allocation:
                        upsert_asset_allocation(card_id, allocation)
                    twin = select_holding_snapshot(card_id, twin["id"])
                return HoldingSnapshot(**twin, unchanged=True)
            if choose and allocation:
                upsert_asset_allocation(card_id, allocation)
            stored = insert_holding_snapshot(
                card_id=card_id, snapshot=snapshot, rows=rows, set_as_selected=choose
            )
            if stored is None:
                raise NotFoundError("Scheda strumento non trovata.")
            return HoldingSnapshot(**stored)

    def _download(self, card, payload: HoldingRefreshRequest):
        """La composizione dalla fonte scelta: (snapshot, righe, allocazione)."""
        source_type = payload.source_type
        if source_type == "morningstar":
            return self._refresh_morningstar(card, payload)
        if source_type == "manual_csv":
            snapshot, rows = self._refresh_manual_csv(card, payload)
            return snapshot, rows, None
        if source_type in {"issuer", "sec", "alpha_vantage", "openbb"}:
            # Le implementazioni sono state rimosse, non sospese: restano nel
            # Literal HoldingSourceType perche' gli snapshot gia' salvati con
            # questi valori devono continuare a essere leggibili.
            raise HoldingSnapshotError(
                "Questa fonte holdings non e' piu' supportata. Usa Morningstar/mstarpy "
                "oppure CSV manuale."
            )
        # Il Literal di Pydantic non lascia arrivare qui altre fonti.
        raise HoldingSnapshotError(f"Fonte holdings non supportata: {source_type}.")

    def _refresh_morningstar(
        self,
        card: dict[str, Any],
        payload: HoldingRefreshRequest,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
        identifier = _morningstar_identifier(card, payload)
        try:
            response = self.morningstar_service.fetch_holdings(
                identifier=identifier,
                item_range=_morningstar_item_range(card, payload),
                limit=payload.limit,
                morningstar_identifiers=_morningstar_identifiers_from_card(card),
            )
        except MorningstarDataError as exc:
            raise HoldingSnapshotError(str(exc)) from exc

        snapshot = _snapshot_payload(
            card=card,
            source_type="morningstar",
            provider="mstarpy",
            source_url=None,
            source_label=f"Morningstar {response.fund.get('code') or identifier}",
            as_of=response.as_of,
            rows=response.rows,
            diagnostics=response.diagnostics,
            raw_metadata=response.raw_metadata,
            notes="Snapshot creato da Morningstar tramite mstarpy.",
            exposures=response.exposures,
        )
        return snapshot, response.rows, response.asset_allocation

    def list(self, card_id: str) -> HoldingSnapshotListResponse:
        rows = list_holding_snapshots(card_id)
        if rows is None:
            raise NotFoundError("Scheda strumento non trovata.")
        return HoldingSnapshotListResponse(
            results=[HoldingSnapshot(**row) for row in rows]
        )

    def get(self, card_id: str, snapshot_id: str) -> HoldingSnapshot:
        payload = get_holding_snapshot(card_id, snapshot_id)
        if payload is None:
            raise NotFoundError("Snapshot holdings non trovato.")
        return HoldingSnapshot(**payload)

    def select(self, card_id: str, snapshot_id: str) -> HoldingSnapshot:
        payload = select_holding_snapshot(card_id, snapshot_id)
        if payload is None:
            raise NotFoundError("Snapshot holdings non trovato.")
        return HoldingSnapshot(**payload)

    def _refresh_manual_csv(
        self,
        card: dict[str, Any],
        payload: HoldingRefreshRequest,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not payload.csv_text:
            raise HoldingSnapshotError("Per la fonte CSV manuale serve csv_text.")
        symbol = _symbol_for_source(card, payload)
        try:
            response = self.manual_import_service.import_csv(
                symbol=symbol,
                csv_text=payload.csv_text,
                file_name=payload.file_name,
                limit=payload.limit,
            )
        except CompositionImportError as exc:
            raise HoldingSnapshotError(str(exc)) from exc
        rows, diagnostics = rows_from_composition_response(
            response, limit=payload.limit
        )
        snapshot = _snapshot_payload(
            card=card,
            source_type="manual_csv",
            provider="manual",
            source_url=None,
            source_label=payload.file_name or "CSV manuale",
            as_of=response.as_of,
            rows=rows,
            diagnostics=diagnostics,
            raw_metadata=response.model_dump(mode="json", exclude={"holdings"}),
            notes="Snapshot creato da import CSV manuale.",
        )
        return snapshot, rows


@card_operation(activity="holdings")
def refresh_holdings(
    card_id: str,
    card_like: dict[str, Any],
    *,
    force: bool = False,
) -> HoldingsOutcome:
    """Il sottostante di una scheda, se ha senso chiederlo e se serve chiederlo.

    E' il gemello di `current_quotes.refresh_quote`: decide da se' se la scheda
    e' del tipo giusto e se il dato in cache e' abbastanza vecchio, e restituisce
    com'e' andata invece di sollevare. Un errore su una scheda non deve fermare
    le altre undici del portafoglio.
    """
    # Re-read after acquiring the lock: a caller may hold an older card snapshot.
    current = get_instrument_card(card_id)
    if current is None:
        return HoldingsOutcome(status="skipped", message="Scheda eliminata.")
    card_like = current
    blocked = download_block(current)
    if blocked:
        code, message = blocked
        diagnostics.emit(
            "holdings.download_skipped",
            status="skipped",
            error_code=code,
            activity="holdings",
            card_id=card_id,
            entity_type="card",
            entity_id=card_id,
        )
        return HoldingsOutcome(status="skipped", message=message, error_code=code)
    instrument_type = str(card_like.get("instrument_type") or "").strip()
    if instrument_type in SELF_EXPOSING_TYPES:
        return HoldingsOutcome(
            status="skipped",
            message=(
                "Non ha sottostanti da scaricare: nelle distribuzioni conta per "
                "se stesso."
            ),
        )

    existing = get_selected_snapshot_age(card_id)
    if not force and not is_snapshot_stale(existing):
        return HoldingsOutcome(
            status="skipped",
            as_of=_snapshot_date(existing),
            message=(
                f"Composizione di {snapshot_age_days(_snapshot_date(existing))} "
                f"giorni: sotto i {SNAPSHOT_STALE_DAYS} giorni la fonte non ne "
                "pubblica una nuova."
            ),
        )

    try:
        snapshot = HoldingSnapshotService().refresh(
            card_id, HoldingRefreshRequest(source_type="morningstar")
        )
    except (ServiceError, NotFoundError) as exc:
        diagnostics.emit(
            "refresh.holdings_failed",
            level="ERROR",
            exc=exc,
            activity="holdings",
            provider="morningstar",
            card_id=card_id,
            entity_type="card",
            entity_id=card_id,
        )
        return HoldingsOutcome(
            status="error", message=str(exc), error_code=provider_error_code(exc)
        )

    date_of = _snapshot_date(snapshot.model_dump())
    if snapshot.unchanged:
        # La fonte ha risposto, ma la composizione e' identica a quella che c'era
        # gia': non se ne salva una copia, e dirlo "aggiornato" farebbe credere
        # di aver ottenuto qualcosa di nuovo.
        return HoldingsOutcome(
            status="unchanged",
            as_of=date_of,
            rows=snapshot.rows_count,
            message=f"Composizione invariata ({snapshot.rows_count} titoli).",
        )

    return HoldingsOutcome(
        status="updated",
        as_of=date_of,
        rows=snapshot.rows_count,
        message=(
            f"Composizione nuova al {date_of}: {snapshot.rows_count} titoli."
            if date_of
            else f"Composizione nuova: {snapshot.rows_count} titoli."
        ),
    )


def _snapshot_date(snapshot: dict[str, Any] | None) -> str | None:
    """La data da mostrare per una composizione.

    `as_of` e' la data che la fonte dichiara, e non tutte la dichiarano: quando
    manca vale il giorno in cui l'abbiamo scaricata, che e' la stessa data su cui
    si conta l'eta'. Senza questo ripiego la riga diceva "composizione di 7
    giorni" con la colonna della data vuota: due affermazioni sullo stesso fatto,
    una delle quali finta.
    """
    if not snapshot:
        return None
    return str(snapshot.get("as_of") or snapshot.get("fetched_at") or "")[:10] or None


def _snapshot_payload(
    card: dict[str, Any],
    source_type: str,
    provider: str | None,
    source_url: str | None,
    source_label: str | None,
    as_of: str | None,
    rows: list[dict[str, Any]],
    diagnostics: dict[str, Any],
    raw_metadata: dict[str, Any],
    notes: str | None,
    exposures: dict[str, Any] | None = None,
) -> dict[str, Any]:
    weight_sum = diagnostics.get("weight_sum")
    snapshot = {
        "content_hash": _content_hash(rows, as_of, exposures),
        "source_type": source_type,
        "provider": provider,
        "source_url": source_url,
        "source_label": source_label,
        "as_of": as_of,
        "fetched_at": datetime.now(UTC).isoformat(),
        "rows_count": len(rows),
        "weight_sum": weight_sum,
        "currency": card.get("currency"),
        "status": _snapshot_status(rows, weight_sum),
        "diagnostics": diagnostics,
        "raw_metadata": raw_metadata,
        "normalized_columns": diagnostics.get("normalized_columns") or [],
        "notes": notes,
    }
    return snapshot


def _snapshot_status(rows: list[dict[str, Any]], weight_sum: Any) -> str:
    if not rows:
        return "error"
    if weight_sum is None:
        return "needs_review"
    try:
        numeric = float(weight_sum)
    except (TypeError, ValueError):
        return "needs_review"
    return "ok" if 95 <= numeric <= 105 else "partial"


def _symbol_for_source(
    card: dict[str, Any],
    payload: HoldingRefreshRequest,
) -> str:
    if payload.symbol and payload.symbol.strip():
        return payload.symbol.strip().upper()
    for field in ["canonical_symbol", "isin", "primary_identifier"]:
        value = card.get(field)
        if value:
            return str(value).strip().upper()
    raise HoldingSnapshotError(
        "La scheda non contiene un ticker o identificativo utilizzabile."
    )


def _morningstar_identifier(
    card: dict[str, Any], payload: HoldingRefreshRequest
) -> str:
    if payload.symbol and payload.symbol.strip():
        return payload.symbol.strip().upper()
    for field in ["isin", "primary_identifier"]:
        value = card.get(field)
        if value:
            return str(value).strip().upper()
    raise HoldingSnapshotError(
        "La scheda non contiene un ISIN o identificativo Morningstar."
    )


def _morningstar_item_range(
    card: dict[str, Any], payload: HoldingRefreshRequest
) -> int:
    if payload.item_range is not None:
        return int(payload.item_range)
    value = card.get("morningstar_item_range")
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _morningstar_identifiers_from_card(card: dict[str, Any]) -> dict[str, Any]:
    return {
        key: card.get(key)
        for key in [
            "morningstar_security_id",
            "morningstar_performance_id",
            "morningstar_fund_id",
            "morningstar_master_portfolio_id",
            "morningstar_universe",
        ]
        if card.get(key)
    }


def _require_download_allowed(card: dict[str, Any], card_id: str) -> None:
    blocked = download_block(card)
    if not blocked:
        return
    code, message = blocked
    diagnostics.emit(
        "holdings.download_skipped",
        status="skipped",
        error_code=code,
        activity="holdings",
        card_id=card_id,
        entity_type="card",
        entity_id=card_id,
    )
    raise ConflictError(message, code=code, context={"card_id": card_id})


def _automatic_choice(snapshot, rows, selected, today: str) -> bool:
    """Un download automatico diventa la composizione corrente solo se e' utile,
    non sostituisce un CSV manuale e non e' piu' vecchio di quella che c'e'."""
    choose = bool(rows) and snapshot["status"] != "error"
    if selected:
        selected_date = _snapshot_date(selected) or ""
        choose = choose and selected.get("source_type") != "manual_csv"
        choose = choose and (_snapshot_date(snapshot) or "") >= selected_date
    # Nessun dato futuro deve sostituire la composizione corrente.
    return choose and (_snapshot_date(snapshot) or "") <= today


def _stored_twin(card_id: str, snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """Lo snapshot gia' salvato con lo stesso contenuto, se c'e'."""
    twin_id = find_snapshot_by_content_hash(card_id, str(snapshot["content_hash"]))
    return get_holding_snapshot(card_id, twin_id) if twin_id else None
