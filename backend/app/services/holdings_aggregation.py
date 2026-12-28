"""Aggregazione del sottostante di una composizione: paesi, settori, regioni,
valute, classi di attivo, societa' in comune e concentrazione."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from typing import Any

from app.core.application_warnings import diagnostic_warning, warning_entity
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import (
    get_selected_snapshot_exposures,
    get_selected_snapshot_rows,
    get_selected_snapshot_status,
)
from app.schemas.portfolio import (
    AssetClassExposure,
    CompanyOverlapItem,
    ConcentrationSummary,
    OverlapContribution,
    PortfolioCompanyItem,
    PortfolioCompositionPosition,
    PortfolioExposureItem,
)
from app.services.exposure import effective_allocation
from app.services.fx import normalize_currency
from app.services.holding_identity import company_key, is_company, normalized_label

#: Come si chiama, nelle esposizioni, cio' che non e' una societa'. Non "Non
#: classificato", che vuol dire "non lo sappiamo": qui lo sappiamo benissimo.
_CASH_LABEL = "Liquidità e voci tecniche"
_OUTSIDE_BASIS_LABEL = "Altre classi di attivo"


@dataclass(frozen=True)
class HoldingsAggregate:
    countries: list[PortfolioExposureItem]
    sectors: list[PortfolioExposureItem]
    regions: list[PortfolioExposureItem]
    currencies: list[PortfolioExposureItem]
    asset_classes: list[PortfolioExposureItem]
    companies: list[PortfolioCompanyItem]
    overlaps: list[CompanyOverlapItem]
    concentration: ConcentrationSummary
    holdings_coverage_pct: float
    asset_class_coverage_pct: float
    unidentified_weight_pct: float = 0.0
    by_asset_class: list[AssetClassExposure] = field(default_factory=list)
    financing_pct: float = 0.0

    def composition_fields(self) -> dict[str, Any]:
        """I campi omonimi di PortfolioComposition."""
        return {f.name: getattr(self, f.name) for f in fields(self)}


def aggregate_holdings(
    positions: list[PortfolioCompositionPosition],
    companies_limit: int,
) -> HoldingsAggregate:
    """Distribuzioni, societa' e concentrazione del sottostante delle posizioni."""
    buckets = _HoldingsBuckets()
    for position in positions:
        if position.weight_pct > 0:
            buckets.add_position(position)

    asset_classes, asset_class_coverage, class_weights, financing = (
        _aggregate_asset_classes(positions)
    )
    ranked = sorted(
        buckets.companies.values(), key=lambda bucket: bucket["weight"], reverse=True
    )
    companies = [
        PortfolioCompanyItem(
            name=str(bucket["name"]),
            isin=bucket.get("isin"),
            symbol=bucket.get("symbol"),
            sector=bucket.get("sector"),
            country=bucket.get("country"),
            weight_pct=round(bucket["weight"], 4),
            instrument_count=len(bucket["by_card"]),
        )
        for bucket in ranked[:companies_limit]
    ]
    return HoldingsAggregate(
        countries=_exposure_items(buckets.countries),
        sectors=_exposure_items(buckets.sectors),
        regions=_exposure_items(buckets.regions),
        currencies=_exposure_items(buckets.currencies),
        asset_classes=asset_classes,
        by_asset_class=_asset_class_exposures(buckets.per_class, class_weights),
        companies=companies,
        # Concentrazione e overlap sui titoli completi, non sui primi companies_limit.
        overlaps=_company_overlaps(ranked),
        concentration=_concentration_summary(ranked),
        holdings_coverage_pct=round(buckets.covered_weight, 2),
        asset_class_coverage_pct=asset_class_coverage,
        unidentified_weight_pct=round(buckets.unidentified_weight, 4),
        financing_pct=financing,
    )


class _HoldingsBuckets:
    def __init__(self):
        self.countries: dict[str, dict[str, Any]] = {}
        self.sectors: dict[str, dict[str, Any]] = {}
        self.regions: dict[str, dict[str, Any]] = {}
        self.currencies: dict[str, dict[str, Any]] = {}
        self.companies: dict[str, dict[str, Any]] = {}
        # Le stesse distribuzioni, tenute separate per classe di attivo. Si
        # riempiono nello stesso ciclo -- gli snapshot si leggono una volta sola,
        # ed e' quella la parte cara.
        self.per_class: dict[str, dict[str, Any]] = {}
        self.covered_weight = 0.0
        # Peso del sottostante che non e' una societa' identificabile (liquidita',
        # crediti, collaterale): non entra nei conteggi "societa'", ma si dichiara.
        self.unidentified_weight = 0.0

    def add_position(self, position: PortfolioCompositionPosition) -> None:
        rows = get_selected_snapshot_rows(position.card_id)
        exposures = get_selected_snapshot_exposures(position.card_id)
        aggregates = {
            key: _snapshot_exposure_items(exposures, key)
            for key in ("countries", "sectors", "regions")
        }
        if rows is None:
            if position.instrument_type not in SELF_EXPOSING_TYPES:
                position.holdings_available = False
                return
            # La posizione e' essa stessa l'esposizione: si usa la
            # classificazione manuale della scheda.
            rows = [_self_exposure_row(position)]
        else:
            _snapshot_status_warning(position, aggregates)

        basis_share = _exposure_basis_share(position, exposures)
        # La ripartizione aggregata parla di una classe sola, e il fornitore
        # dice quale: e' il caso in cui la vista per classe e' esatta.
        basis_class = _exposure_basis_class(exposures)
        classified_by_aggregates = bool(
            basis_class and (aggregates["countries"] or aggregates["sectors"])
        )
        if classified_by_aggregates:
            class_entry = _class_entry(self.per_class, str(basis_class))
            class_entry["covered"] += position.weight_pct * basis_share / 100
            for key, items in aggregates.items():
                if items:
                    _accumulate_snapshot_exposures(
                        class_entry[key],
                        items,
                        position.weight_pct,
                        basis_share,
                        outside_label=None,
                    )
        # Le macroregioni esistono solo negli aggregati Morningstar: le righe
        # holdings non portano il campo regione, quindi qui niente ripiego
        # per-riga come per paesi e settori. Chi non le espone semplicemente
        # non contribuisce.
        for buckets, items in (
            (self.countries, aggregates["countries"]),
            (self.sectors, aggregates["sectors"]),
            (self.regions, aggregates["regions"]),
        ):
            if items:
                _accumulate_snapshot_exposures(
                    buckets, items, position.weight_pct, basis_share
                )

        position_covered = 0.0
        for row in rows:
            row_weight = row.get("weight_pct")
            if not isinstance(row_weight, (int, float)) or row_weight <= 0:
                continue
            contribution = position.weight_pct * float(row_weight) / 100
            position_covered += contribution
            self.add_row(
                position, row, contribution, aggregates, classified_by_aggregates
            )
        position.holdings_coverage_pct = (
            round(position_covered / position.weight_pct * 100, 2)
            if position.weight_pct
            else None
        )
        self.covered_weight += position_covered

    def add_row(
        self, position, row, contribution, aggregates, classified_by_aggregates
    ):
        # La valuta di una riga di cassa e' vera e conta: dollari in cassa sono
        # esposizione al dollaro. Il *paese* invece no -- Morningstar attribuisce
        # a queste righe il paese del fondo, e cosi' "HKD - Other Payables" e'
        # dichiarata United States. Piuttosto che inventare un paese, si dice
        # cosa sono.
        _accumulate(
            self.currencies,
            _normalized_currency_label(row.get("currency")),
            contribution,
        )

        # Senza una ripartizione aggregata la classe la dice la riga. Sta
        # fuori dal controllo su is_company apposta: qui si chiede di che
        # classe e' il titolo, non se e' una societa'.
        row_class = (
            None if classified_by_aggregates else _row_asset_class(row, position)
        )
        if row_class:
            class_entry = _class_entry(self.per_class, row_class)
            class_entry["covered"] += contribution
            _accumulate(
                class_entry["countries"],
                normalized_label(row.get("country")),
                contribution,
            )
            _accumulate(
                class_entry["sectors"],
                normalized_label(row.get("sector")),
                contribution,
            )

        company = is_company(row)
        if not company:
            # Liquidita', crediti, collaterale: non sono societa', e contarle
            # come tali significa scrivere "USD - Spendable Cash" in cima alle
            # societa' in comune fra due ETF. Il peso non sparisce: si dichiara,
            # e nelle esposizioni compare col suo nome.
            self.unidentified_weight += contribution
        if not aggregates["countries"]:
            _accumulate(
                self.countries,
                normalized_label(row.get("country")) if company else _CASH_LABEL,
                contribution,
            )
        if not aggregates["sectors"]:
            _accumulate(
                self.sectors,
                normalized_label(row.get("sector")) if company else _CASH_LABEL,
                contribution,
            )
        if not company:
            return

        bucket = self.companies.setdefault(
            company_key(row),
            {
                "name": normalized_label(row.get("name")),
                "isin": row.get("isin"),
                "symbol": row.get("symbol"),
                "sector": row.get("sector"),
                "country": row.get("country"),
                "weight": 0.0,
                # Per scheda: serve a dire da quale fondo arriva ogni quota.
                "by_card": {},
            },
        )
        bucket["weight"] += contribution
        card_entry = bucket["by_card"].setdefault(
            position.card_id,
            {"card_name": position.card_name, "weight": 0.0},
        )
        card_entry["weight"] += contribution


def _snapshot_status_warning(position, aggregates):
    status = get_selected_snapshot_status(position.card_id)
    if not status or status == "ok":
        return
    if aggregates["countries"] or aggregates["sectors"]:
        position.warnings.append(
            diagnostic_warning(
                "portfolios.lo_snapshot_holdings_attivo_e.5153fb",
                f"Lo snapshot holdings attivo e' '{status}': titoli, "
                "overlap, concentrazione e valute restano parziali; settori "
                "e paesi usano invece gli aggregati Morningstar.",
                **warning_entity(position),
                status=status,
            )
        )
    else:
        position.warnings.append(
            diagnostic_warning(
                "portfolios.lo_snapshot_holdings_attivo_e.7bc908",
                f"Lo snapshot holdings attivo e' '{status}': i pesi del "
                "sottostante non sommano a 100% e le distribuzioni che ne "
                "derivano sono parziali o inattendibili.",
                **warning_entity(position),
                status=status,
            )
        )


def _class_entry(
    per_class: dict[str, dict[str, Any]], asset_class: str
) -> dict[str, Any]:
    return per_class.setdefault(
        asset_class,
        {"countries": {}, "sectors": {}, "regions": {}, "covered": 0.0},
    )


def _asset_class_exposures(
    per_class: dict[str, dict[str, Any]],
    class_weights: dict[str, float],
) -> list[AssetClassExposure]:
    """Le distribuzioni di ciascuna classe, riportate a 100 su se stesse.

    Rinormalizzare e' il punto: "l'azionario e' per il 68% Stati Uniti" e' la
    domanda posta, e sarebbe irriconoscibile lasciata alla scala del portafoglio,
    dove lo stesso dato vale 41% e si confonde con i Treasury americani.

    La copertura resta invece sulla scala della classe, ed e' la parte scomoda da
    dichiarare: dice quanta parte di quella classe una ripartizione ce l'ha
    davvero. Il resto viene da fondi che non la pubblicano -- manca il dato, non
    l'esposizione -- e senza il numero le percentuali qui sopra sembrerebbero
    calcolate su tutto.
    """
    exposures: list[AssetClassExposure] = []
    for asset_class, entry in per_class.items():
        lists = {
            key: _rescaled_exposure_items(entry[key])
            for key in ("countries", "sectors", "regions")
        }
        if not any(lists.values()):
            continue
        weight = class_weights.get(asset_class, 0.0)
        covered = float(entry["covered"])
        exposures.append(
            AssetClassExposure(
                asset_class=asset_class,
                label=_ASSET_CLASS_LABELS[asset_class],
                weight_pct=round(weight, 4),
                # Il minimo con 100 tiene a bada gli arrotondamenti del fornitore:
                # una ripartizione che somma 100,04 non rende la classe coperta al
                # 100,04%, che non vuol dire niente.
                coverage_pct=round(min(covered / weight * 100, 100), 2)
                if weight > 0
                else 0.0,
                **lists,
            )
        )
    return sorted(exposures, key=lambda item: item.weight_pct, reverse=True)


def _rescaled_exposure_items(
    buckets: dict[str, dict[str, Any]],
) -> list[PortfolioExposureItem]:
    total = sum(bucket["weight"] for bucket in buckets.values())
    if total <= 0:
        return []
    rescaled = {
        label: {"weight": bucket["weight"] / total * 100, "count": bucket["count"]}
        for label, bucket in buckets.items()
    }
    return _exposure_items(rescaled)


def _company_overlaps(ranked_buckets: list[dict[str, Any]]) -> list[CompanyOverlapItem]:
    """Le societa' presenti in piu' di una scheda, con la quota di ciascuna.

    Risponde a 'quanta Apple ho davvero, e da quali fondi': il contributo totale
    e la sua scomposizione per scheda.
    """
    overlaps: list[CompanyOverlapItem] = []
    for bucket in ranked_buckets:
        by_card = bucket["by_card"]
        if len(by_card) < 2:
            continue
        contributions = sorted(
            (
                OverlapContribution(
                    card_id=card_id,
                    card_name=entry.get("card_name"),
                    weight_pct=round(entry["weight"], 4),
                )
                for card_id, entry in by_card.items()
            ),
            key=lambda item: item.weight_pct,
            reverse=True,
        )
        overlaps.append(
            CompanyOverlapItem(
                name=str(bucket["name"]),
                isin=bucket.get("isin"),
                weight_pct=round(bucket["weight"], 4),
                contributions=contributions,
            )
        )
    return overlaps


def _concentration_summary(
    ranked_buckets: list[dict[str, Any]],
) -> ConcentrationSummary:
    weights = [bucket["weight"] for bucket in ranked_buckets if bucket["weight"] > 0]
    if not weights:
        return ConcentrationSummary()
    top10 = sum(weights[:10])
    hhi = sum((weight / 100) ** 2 for weight in weights) * 10000
    return ConcentrationSummary(
        top10_weight_pct=round(top10, 2),
        hhi=round(hhi, 1),
        distinct_holdings=len(weights),
    )


#: I tipi che *sono* la propria esposizione: non hanno un sottostante da
#: sfogliare, quindi non serve -- ne' esiste -- uno snapshot holdings, e nelle
#: distribuzioni contano per se stessi con la classificazione scritta sulla
#: scheda. Un certificato un sottostante ce l'ha, ma non lo possiede: possiede
#: una promessa dell'emittente su quel sottostante, e sfogliarlo come se fosse
#: un fondo direbbe che hai in portafoglio azioni che non hai.
SELF_EXPOSING_TYPES = frozenset({"stock", "bond", "certificate"})


# Etichette italiane dei bucket salvati in instrument_asset_allocation, piu' i
# bucket 'gold' e 'commodity' che non esistono in Morningstar: nascono qui,
# riclassificando la quota 'Altro' dei fondi commodities (vedi
# _reclassify_commodity_residual).
_ASSET_CLASS_LABELS = {
    "equity": "Azionario",
    "bond": "Obbligazionario",
    "cash": "Liquidita'",
    "gold": "Oro",
    "commodity": "Materie prime",
    # Un certificato non e' ne' azionario ne' obbligazionario, ed e' per questo
    # che ha un bucket suo. Dedurlo dal sottostante lo farebbe sparire dentro
    # una classe che non e': un Express su tre titoli automobilistici con
    # barriera al 50% si comporta come un'azione finche' la barriera tiene e
    # come tutt'altro appena cede, e chiamarlo "Azionario" direbbe una cosa
    # falsa proprio nel momento in cui conta saperlo.
    "certificate": "Certificati",
    "other": "Altro",
    "not_classified": "Non classificato",
}

#: La 'base' di una ripartizione aggregata Morningstar dice a quale classe di
#: attivo si riferisce: un fondo bilanciato pubblica la geografia della sola parte
#: azionaria *oppure* della sola parte obbligazionaria, non di entrambe.
_EXPOSURE_BASIS_CLASSES = {"equity": "equity", "fixed_income": "bond"}

#: Il tipo di titolo dichiarato sulla singola riga delle holdings. Si accettano
#: solo i valori che si spiegano da se': 'FE', 'FC' e 'FO' sono codici del
#: fornitore, e indovinarne il significato per attribuire una classe di attivo
#: sarebbe esattamente il genere di supposizione che questo modulo evita. Le
#: righe non riconosciute non spariscono: abbassano la copertura dichiarata.
_SECURITY_TYPE_CLASSES = {"st": "equity", "equity": "equity", "bond": "bond"}

#: Categorie Morningstar dei fondi su materie prime ("EAA Fund Commodities - ...").
_COMMODITY_CATEGORY = re.compile(r"commodit", re.IGNORECASE)
#: L'oro va tenuto separato dalle altre materie prime, ma la categoria da sola
#: non basta: "Precious Metals" copre anche argento e platino. Decide il nome.
_GOLD_NAME = re.compile(r"\b(gold|oro)\b", re.IGNORECASE)


def _aggregate_asset_classes(
    positions: list[PortfolioCompositionPosition],
) -> tuple[list[PortfolioExposureItem], float, dict[str, float], float]:
    """Ripartizione azionario/obbligazionario/liquidita' del portafoglio.

    Per fondi ed ETF usa la ripartizione dichiarata da Morningstar, o quella
    scritta a mano sulla scheda: le righe delle holdings non basterebbero, perche'
    vi classificano la liquidita' come 'Other'. Azioni e obbligazioni singole sono
    per definizione la propria classe.

    Torna anche i pesi per chiave di bucket, e non solo per etichetta: sono il
    denominatore della copertura nelle viste per classe, che ragionano per chiave.
    E torna il finanziamento implicito degli strumenti a leva, in positivo: con
    NTSG le classi sommano oltre il 100%, e la differenza e' questa.
    """
    buckets: dict[str, dict[str, Any]] = {}
    by_key: dict[str, float] = {}
    covered = 0.0
    financing = 0.0

    for position in positions:
        if position.weight_pct <= 0:
            continue
        allocation = _position_asset_allocation(position)
        if not allocation:
            continue
        for bucket, share in allocation.items():
            contribution = position.weight_pct * share / 100
            if contribution < 0:
                # Solo la liquidita' e' negativa, e solo oltre la soglia della
                # leva: e' il nozionale dei futures che lo strumento non paga.
                financing -= contribution
                covered += contribution
                continue
            if contribution == 0:
                continue
            _accumulate(buckets, _ASSET_CLASS_LABELS[bucket], contribution)
            by_key[bucket] = by_key.get(bucket, 0.0) + contribution
            covered += contribution

    return _exposure_items(buckets), round(covered, 2), by_key, round(financing, 4)


def _position_asset_allocation(
    position: PortfolioCompositionPosition,
) -> dict[str, float] | None:
    if position.instrument_type == "stock":
        return {"equity": 100.0}
    if position.instrument_type == "bond":
        return {"bond": 100.0}
    if position.instrument_type == "certificate":
        return {"certificate": 100.0}

    allocation = effective_allocation(position.card_id)
    if allocation is None and position.holdings_download_policy == "not_applicable":
        return None
    if allocation is None:
        position.warnings.append(
            diagnostic_warning(
                "portfolios.nessuna_ripartizione_per_classe_di.108c9d",
                "Nessuna ripartizione per classe di attivo: aggiorna le holdings da "
                "Morningstar per includere la posizione in azionario/obbligazionario/liquidita'.",
                **warning_entity(position),
            )
        )
        return None

    shares = {
        bucket: share
        for bucket, share in allocation.shares.items()
        if bucket in _ASSET_CLASS_LABELS
    }
    if not any(share > 0 for share in shares.values()):
        return None
    if allocation.source == "manual":
        # Chi l'ha scritta a mano ha gia' detto cosa e' oro e cosa no.
        return shares
    return _reclassify_commodity_residual(position.card_id, shares)


def _reclassify_commodity_residual(
    card_id: str, shares: dict[str, float]
) -> dict[str, float]:
    """Su un fondo commodities, la quota 'Altro' e' la materia prima stessa.

    Morningstar non ha un bucket materie prime: un ETC sull'oro esce come
    'Altro' al 100%, e in portafoglio finirebbe indistinguibile da qualunque
    residuo. La categoria del fondo pero' lo dice ("EAA Fund Commodities - ..."),
    quindi la quota non classificata si sposta in 'Oro' o 'Materie prime'.
    Le quote azionarie/obbligazionarie restano dove sono: un fondo di societa'
    minerarie e' azionario, e infatti li' 'Altro' e' ~0.
    """
    residual = shares.get("other", 0.0) + shares.get("not_classified", 0.0)
    if residual <= 0:
        return shares

    card = get_instrument_card(card_id)
    if not card or not _COMMODITY_CATEGORY.search(str(card.get("asset_class") or "")):
        return shares

    bucket = "gold" if _GOLD_NAME.search(str(card.get("name") or "")) else "commodity"
    reclassified = dict(shares)
    reclassified.pop("other", None)
    reclassified.pop("not_classified", None)
    reclassified[bucket] = round(reclassified.get(bucket, 0.0) + residual, 6)
    return reclassified


def _self_exposure_row(position: PortfolioCompositionPosition) -> dict[str, Any]:
    return {
        "name": position.card_name or position.canonical_symbol or position.card_id,
        "isin": position.isin,
        "symbol": position.canonical_symbol,
        "sector": position.sector,
        "country": position.country,
        "currency": position.currency,
        "weight_pct": 100.0,
    }


def _normalized_currency_label(value: Any) -> str:
    currency = normalize_currency(value)
    return currency or "Non classificato"


def _snapshot_exposure_items(
    exposures: dict[str, Any] | None, key: str
) -> list[tuple[str, float]]:
    values = exposures.get(key) if isinstance(exposures, dict) else None
    if not isinstance(values, list):
        return []
    items: list[tuple[str, float]] = []
    for value in values:
        if not isinstance(value, dict):
            continue
        label = str(value.get("label") or "").strip()
        weight = value.get("weight_pct")
        if not label or not isinstance(weight, (int, float)) or weight <= 0:
            continue
        items.append((label, float(weight)))
    return items


def _exposure_basis_class(exposures: dict[str, Any] | None) -> str | None:
    """A quale classe di attivo si riferisce questa ripartizione aggregata."""
    basis = str((exposures or {}).get("basis") or "").lower()
    return _EXPOSURE_BASIS_CLASSES.get(basis)


def _row_asset_class(
    row: dict[str, Any],
    position: PortfolioCompositionPosition,
) -> str | None:
    """La classe di attivo di una riga del sottostante. None = non attribuibile.

    Un titolo singolo *e'* la sua classe, e lo dice il tipo della scheda: la riga
    sintetica di `_self_exposure_row` un security_type non ce l'ha, e non ha senso
    inventarglielo per poi rileggerlo.
    """
    if position.instrument_type == "stock":
        return "equity"
    if position.instrument_type == "bond":
        return "bond"
    if position.instrument_type == "certificate":
        return "certificate"
    return _SECURITY_TYPE_CLASSES.get(
        str(row.get("security_type") or "").strip().lower()
    )


def _exposure_basis_share(
    position: PortfolioCompositionPosition,
    exposures: dict[str, Any] | None,
) -> float:
    allocation_key = _exposure_basis_class(exposures)
    if allocation_key is None:
        return 100.0
    allocation = effective_allocation(position.card_id)
    if allocation is None or allocation_key not in allocation.shares:
        return 100.0
    return max(0.0, min(allocation.shares[allocation_key], 100.0))


def _accumulate_snapshot_exposures(
    buckets: dict[str, dict[str, Any]],
    items: list[tuple[str, float]],
    position_weight: float,
    basis_share: float,
    outside_label: str | None = _OUTSIDE_BASIS_LABEL,
) -> None:
    """Riversa una ripartizione aggregata nei bucket, alla quota della posizione.

    `outside_label` e' la voce che raccoglie cio' che sta *fuori* dalla base della
    ripartizione: nella vista d'insieme e' "Altre classi di attivo", perche' quel
    peso esiste e va dichiarato. Guardando una classe per volta invece non serve --
    e' precisamente la parte che si e' scelto di non guardare -- e passando None
    sparisce.
    """
    reported = sum(weight for _, weight in items)
    # Gli aggregati Morningstar possono sommare 100.0004 per gli arrotondamenti:
    # nel portafoglio li si riporta esattamente alla quota della componente. Se
    # invece manca davvero una parte, non la si spalma sui bucket noti.
    scale = 100 / reported if 98 <= reported <= 102 else 1.0
    for label, exposure_weight in items:
        contribution = (
            position_weight * basis_share / 100 * exposure_weight * scale / 100
        )
        if contribution > 0:
            _accumulate(buckets, label, contribution)
    if reported < 98:
        unclassified = position_weight * basis_share / 100 * (100 - reported) / 100
        if unclassified > 0:
            _accumulate(buckets, "Non classificato", unclassified)
    if outside_label is not None:
        outside_basis = position_weight * (100 - basis_share) / 100
        if outside_basis > 0:
            _accumulate(buckets, outside_label, outside_basis)


def _accumulate(buckets: dict[str, dict[str, Any]], label: str, weight: float) -> None:
    bucket = buckets.setdefault(label, {"weight": 0.0, "count": 0})
    bucket["weight"] += weight
    bucket["count"] += 1


def _exposure_items(buckets: dict[str, dict[str, Any]]) -> list[PortfolioExposureItem]:
    return sorted(
        (
            PortfolioExposureItem(
                label=label,
                weight_pct=round(bucket["weight"], 4),
                count=int(bucket["count"]),
            )
            for label, bucket in buckets.items()
        ),
        key=lambda item: item.weight_pct,
        reverse=True,
    )
