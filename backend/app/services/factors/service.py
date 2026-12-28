"""Validate first, then publish one atomic batch of immutable revisions."""

import hashlib
from uuid import uuid4

from app.core.application_warnings import diagnostic_warning
from app.db import factors as db
from app.db.cache import get_price_coverage
from app.db.connection import transaction
from app.db.factor_configurations import list_all_configurations
from app.schemas.factors import (
    FactorDataOverview,
    FactorImportPreview,
    FactorImportRequest,
    FactorRefreshResult,
    FactorSeries,
    FactorSeriesUse,
    FxCoverage,
)
from app.services.errors import ServiceError
from app.services.factors.data import (
    parse_csv,
    parse_ecb,
    parse_french,
    validate_observations,
)
from app.services.factors.sources import (
    FRENCH_RISK_FREE,
    builtin_series,
    download_source,
    french_model_series,
)
from app.services.fx import FX_PROVIDER, fx_symbol


def series_read_by(config: dict) -> dict[str, str | None]:
    """Serie del catalogo lette da una configurazione salvata, con la revisione fissata.

    Il modello French senza fattori scelti legge il gruppo predefinito e RF USA.
    """
    used: dict[str, str | None] = {}
    for factor in config.get("factors") or []:
        if isinstance(factor, dict) and factor.get("source") == "series":
            used[str(factor.get("id"))] = factor.get("revision_id")
    french = config.get("model") == "french"
    if french and not config.get("factors"):
        momentum = config.get("include_momentum", True) is not False
        used.update(dict.fromkeys(french_model_series(momentum)))
    risk_free = config.get("risk_free_series_id") or (
        FRENCH_RISK_FREE if french else None
    )
    if risk_free:
        used[str(risk_free)] = config.get("risk_free_revision_id")
    return used


class FactorService:
    def catalog(self) -> list[FactorSeries]:
        entries = {series.id: series for series in builtin_series()}
        entries.update({series.id: series for series in db.list_series()})
        return sorted(entries.values(), key=lambda s: (s.provider, s.metadata.name))

    def overview(self, user_id: str) -> FactorDataOverview:
        uses: list[FactorSeriesUse] = []
        others: dict[str, int] = {}
        for owner, identifier, name, configuration in list_all_configurations():
            for series_id, revision_id in series_read_by(configuration).items():
                if owner != user_id:
                    others[series_id] = others.get(series_id, 0) + 1
                    continue
                uses.append(
                    FactorSeriesUse(
                        series_id=series_id,
                        configuration_id=identifier,
                        name=name,
                        revision_id=revision_id,
                    )
                )
        coverage = get_price_coverage(FX_PROVIDER, fx_symbol("USD"))
        return FactorDataOverview(
            uses=uses,
            other_uses=others,
            usd_eur=FxCoverage(
                currency="USD",
                first_date=coverage.get("min_date") or None,
                last_date=coverage.get("last_valid_date") or None,
                updated_at=coverage.get("last_success_at")
                or coverage.get("last_fetched_at")
                or None,
            ),
        )

    def delete(self, series_id: str) -> None:
        current = db.get_series(series_id)
        if current.provider != "csv":
            raise ServiceError(
                "Le serie delle fonti pubbliche non si eliminano: si aggiornano dalla fonte."
            )
        users = sum(
            1
            for *_, configuration in list_all_configurations()
            if series_id in series_read_by(configuration)
        )
        if users:
            raise ServiceError(
                f"La serie è usata in {users} configurazion{'e' if users == 1 else 'i'} "
                "dell'analisi fattoriale: toglila da lì prima di eliminarla."
            )
        db.delete_series(series_id)

    def preview(self, request: FactorImportRequest) -> FactorImportPreview:
        if request.series_id:
            current = db.get_series(request.series_id)
            if current.provider != "csv":
                raise ServiceError(
                    "Le serie ufficiali si aggiornano dalla loro fonte; importa una nuova serie per un CSV personale."
                )
            for field in (
                "kind",
                "frequency",
                "unit",
                "currency",
                "quotation_currency",
                "hedging",
                "hedge_currency",
            ):
                if getattr(current.metadata, field) != getattr(request.metadata, field):
                    raise ServiceError(
                        "La definizione finanziaria di una serie esistente non può cambiare. Crea una nuova serie."
                    )
        source: dict = {}
        points = parse_csv(request, source)
        valid = [p for p in points if p.value is not None]
        digest = hashlib.sha256(
            request.model_dump_json(exclude={"preview_digest"}).encode()
        ).hexdigest()
        missing = len(points) - len(valid)
        warnings = (
            [
                diagnostic_warning(
                    "factors.la_nuova_revisione_sostituisce_l.e1b1e2",
                    "La nuova revisione sostituisce l'intera serie corrente; le revisioni precedenti restano consultabili.",
                )
            ]
            if request.series_id
            else []
        )
        if missing:
            warnings.append(
                diagnostic_warning(
                    "factors.valori_mancanti_conservati_come_tali.83c14e",
                    f"{missing} valori mancanti conservati come tali, mai sostituiti con zero.",
                )
            )
        if request.metadata.currency != "EUR":
            warnings.append(
                diagnostic_warning(
                    "factors.serie_conservata_nella_valuta_dichiarata.454c60",
                    "Serie conservata nella valuta dichiarata. Nessuna conversione automatica in EUR.",
                )
            )
        if request.metadata.unit == "percent":
            warnings.append(
                diagnostic_warning(
                    "factors.percentuali_convertite_in_decimali_viene.bad7b4",
                    "Percentuali convertite in decimali: 1,5% viene conservato come 0,015.",
                )
            )
        sample = points[:5] + points[-5:] if len(points) > 10 else points
        return FactorImportPreview(
            digest=digest,
            metadata=request.metadata,
            stored_unit=request.metadata.stored_unit,
            observations=len(valid),
            missing=missing,
            start_date=valid[0].date.isoformat(),
            end_date=valid[-1].date.isoformat(),
            sample=sample,
            sample_source=[source.get(p.date) for p in sample],
            warnings=warnings,
        )

    def import_csv(self, actor_id: str, request: FactorImportRequest) -> FactorSeries:
        preview = self.preview(request)
        if request.preview_digest != preview.digest:
            raise ServiceError(
                "Genera una nuova anteprima prima di importare: contenuto o parametri sono cambiati."
            )
        series, _ = db.save_revision(
            request.series_id or f"csv-{uuid4()}",
            "csv",
            request.metadata,
            parse_csv(request),
            hashlib.sha256(request.csv_text.encode()).hexdigest(),
            actor_id,
            request.expected_revision,
        )
        return series

    def refresh(self, actor_id: str, provider: str) -> FactorRefreshResult:
        definitions = [s for s in builtin_series() if s.provider == provider]
        if not definitions:
            raise ServiceError("Fonte non supportata.")
        catalog = self.catalog()
        current = {
            s.id: s.current_revision.id if s.current_revision else None for s in catalog
        }
        payload = download_source(provider)
        parsed = (
            {"ecb-estr": parse_ecb(payload)}
            if provider == "ecb_estr"
            else {
                f"french-developed-{key.lower()}": points
                for key, points in parse_french(
                    payload, provider == "french_momentum"
                ).items()
            }
        )
        batch = [
            (s, validate_observations(s.metadata, parsed[s.id])) for s in definitions
        ]
        revisions = {s.id: s.current_revision for s in catalog}
        for definition, points in batch:
            previous = revisions.get(definition.id)
            valid = [point for point in points if point.value is not None]
            if previous and (
                valid[0].date.isoformat() > previous.start_date
                or valid[-1].date.isoformat() < previous.end_date
            ):
                raise ServiceError(
                    "La risposta della fonte riduce la copertura storica: aggiornamento annullato. La revisione precedente resta disponibile."
                )
        checksum = hashlib.sha256(payload).hexdigest()
        saved, updated = [], 0
        with transaction():
            for definition, points in batch:
                series, changed = db.save_revision(
                    definition.id,
                    definition.provider,
                    definition.metadata,
                    points,
                    checksum,
                    actor_id,
                    current.get(definition.id),
                )
                saved.append(series)
                updated += changed
        return FactorRefreshResult(series=saved, updated=updated)
