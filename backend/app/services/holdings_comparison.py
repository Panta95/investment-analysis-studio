"""Confronto diretto fra ETF: quali societa' e settori hanno in comune.

Risponde a "questi due ETF quanto si sovrappongono", senza doverli mettere in un
portafoglio. Legge solo gli snapshot holdings gia' in cache; i pesi mostrati sono
quelli grezzi dentro ciascun ETF, non contributi di portafoglio.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any

from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_selected_snapshot_dates, get_selected_snapshot_rows
from app.schemas.comparison import (
    ComparedEtf,
    ComparedHolding,
    EtfOverlapPair,
    EtfWeight,
    HoldingsComparison,
    SectorComparisonRow,
)
from app.services.errors import NotFoundError
from app.services.holding_identity import company_key, is_company, normalized_label

# Gli snapshot veri sommano 99,4 o 100,3 per arrotondamento: pretendere 100 esatto
# significherebbe non dichiarare mai esatta una sovrapposizione.
_FULL_COVERAGE_PCT = 99.0

_UNCLASSIFIED = "Non classificato"


class HoldingsComparisonService:
    def compare(self, card_ids: list[str]) -> HoldingsComparison:
        seen: set[str] = set()
        etfs: list[ComparedEtf] = []
        notes: list[str] = []
        # {chiave societa': {name, isin, sector, by_etf: {card_id: EtfWeight}}}
        company_buckets: dict[str, dict[str, Any]] = {}
        # {settore: {card_id: peso}}
        sector_buckets: dict[str, dict[str, float]] = {}
        names: dict[str, str] = {}
        # Solo gli ETF di cui sappiamo *quanto* copriamo: senza pesi non si misura niente.
        coverage: dict[str, float] = {}

        for card_id in card_ids:
            if card_id in seen:
                continue
            seen.add(card_id)
            card = get_instrument_card(card_id)
            if card is None:
                raise NotFoundError(f"Scheda strumento non trovata: {card_id}.")
            name = str(card.get("name") or card_id)
            names[card_id] = name

            rows = get_selected_snapshot_rows(card_id)
            if not rows:
                etfs.append(ComparedEtf(card_id=card_id, name=name, has_holdings=False))
                notes.append(
                    f"{name}: nessuno snapshot holdings selezionato, escluso dal confronto. "
                    "Aggiorna le holdings da Morningstar o importa un CSV."
                )
                continue

            dates = get_selected_snapshot_dates(card_id) or {}
            weight_sum = 0.0
            unidentified = 0.0
            for row in rows:
                weight = row.get("weight_pct")
                if not isinstance(weight, (int, float)) or weight <= 0:
                    continue
                weight = float(weight)
                weight_sum += weight
                self._add_sector(sector_buckets, card_id, row.get("sector"), weight)
                if not is_company(row):
                    # Liquidita', crediti, collaterale. Senza questo filtro due ETF che
                    # non hanno un'azione in comune si ritrovavano "USD - Spendable Cash"
                    # in cima alle societa' condivise, e una sovrapposizione dello 0,22%
                    # che di azionario non aveva niente.
                    unidentified += weight
                    continue
                self._add_company(company_buckets, card_id, name, row, weight)

            etfs.append(
                ComparedEtf(
                    card_id=card_id,
                    name=name,
                    has_holdings=True,
                    holdings_count=len(rows),
                    weight_sum=round(weight_sum, 2),
                    unidentified_weight_pct=round(unidentified, 4),
                    snapshot_as_of=dates.get("as_of"),
                    snapshot_fetched_at=dates.get("fetched_at"),
                )
            )
            if weight_sum > 0:
                coverage[card_id] = round(weight_sum, 2)
            else:
                # Righe senza pesi: la sovrapposizione uscirebbe 0, che si legge "non
                # hanno niente in comune", mentre la verita' e' che non lo sappiamo.
                notes.append(
                    f"{name}: lo snapshot non ha pesi, sovrapposizione non calcolabile."
                )

        return HoldingsComparison(
            etfs=etfs,
            companies=self._companies(company_buckets),
            sectors=self._sector_rows(sector_buckets, names),
            overlaps=self._overlap_pairs(
                company_buckets, sector_buckets, coverage, names
            ),
            notes=notes,
        )

    def _add_company(
        self,
        buckets: dict[str, dict[str, Any]],
        card_id: str,
        card_name: str,
        row: dict[str, Any],
        weight: float,
    ) -> None:
        key = company_key(row)
        bucket = buckets.setdefault(
            key,
            {
                "name": str(row.get("name") or key),
                "isin": row.get("isin"),
                "sector": row.get("sector"),
                "by_etf": {},
            },
        )
        entry = bucket["by_etf"].setdefault(
            card_id, {"card_name": card_name, "weight": 0.0}
        )
        entry["weight"] += weight

    def _add_sector(
        self,
        buckets: dict[str, dict[str, float]],
        card_id: str,
        sector: Any,
        weight: float,
    ) -> None:
        # Stessa normalizzazione della composizione: senza, "n.d." e "-" resterebbero
        # settori distinti, e finirebbero *dentro* la sovrapposizione settoriale proprio
        # mentre crede di escluderli.
        label = normalized_label(sector)
        bucket = buckets.setdefault(label, {})
        bucket[card_id] = bucket.get(card_id, 0.0) + weight

    def _overlap_pairs(
        self,
        company_buckets: dict[str, dict[str, Any]],
        sector_buckets: dict[str, dict[str, float]],
        coverage: dict[str, float],
        names: dict[str, str],
    ) -> list[EtfOverlapPair]:
        """Quanto due ETF si sovrappongono: somma dei min(peso_a, peso_b).

        Con pesi che sommano a 100 vale l'identita'

            somma_i min(a_i, b_i) = 100 - 1/2 * somma_i |a_i - b_i|

        cioe' la sovrapposizione e' il complemento della distanza in variazione totale
        fra le due composizioni: simmetrica, fra 0 e 100, e vale 100 solo se i due fondi
        contengono le stesse cose con gli stessi pesi. Non e' una misura inventata qui,
        ed e' additiva: ogni societa' in comune contribuisce esattamente min(a, b),
        quindi la tabella delle societa' in comune *spiega* il numero.

        Il risultato e' un **limite inferiore** della sovrapposizione vera. Uno snapshot
        troncato al top-50 non elenca la coda, e una societa' presente in A e nella coda
        invisibile di B qui conta 0; lo stesso vale quando la stessa societa' compare coi
        due ISIN di due classi di azioni e le chiavi non si uniscono. Per questo non si
        rinormalizzano i pesi a 100 (fingerebbe che la coda invisibile somigli alla parte
        visibile: sarebbe una stima spacciata per una misura) e per questo le due
        coperture viaggiano insieme al numero: vale anche
        overlap <= min(copertura_a, copertura_b).
        """
        pairs: dict[tuple[str, str], dict[str, float]] = {
            (a, b): {
                "overlap": 0.0,
                "sector": 0.0,
                "shared": 0,
                "weight_a": 0.0,
                "weight_b": 0.0,
            }
            for a, b in combinations(coverage, 2)
        }
        if not pairs:
            return []

        for bucket in company_buckets.values():
            by_etf = bucket["by_etf"]
            present = [card_id for card_id in coverage if card_id in by_etf]
            for pair in combinations(present, 2):
                totals = pairs[pair]
                weight_a = by_etf[pair[0]]["weight"]
                weight_b = by_etf[pair[1]]["weight"]
                totals["overlap"] += min(weight_a, weight_b)
                totals["weight_a"] += weight_a
                totals["weight_b"] += weight_b
                totals["shared"] += 1

        # Massa di ciascun ETF che ha un settore dichiarato: se e' zero (tipico degli
        # obbligazionari) la sovrapposizione settoriale non e' zero, e' non misurabile.
        classified: dict[str, float] = dict.fromkeys(coverage, 0.0)
        for label, by_etf in sector_buckets.items():
            if label == _UNCLASSIFIED:
                continue
            for card_id, weight in by_etf.items():
                if card_id in classified:
                    classified[card_id] += weight
            present = [card_id for card_id in coverage if card_id in by_etf]
            for pair in combinations(present, 2):
                pairs[pair]["sector"] += min(by_etf[pair[0]], by_etf[pair[1]])

        overlaps = [
            EtfOverlapPair(
                card_a_id=a,
                card_a_name=names.get(a, a),
                card_b_id=b,
                card_b_name=names.get(b, b),
                overlap_pct=round(totals["overlap"], 2),
                sector_overlap_pct=(
                    round(totals["sector"], 2)
                    if classified[a] > 0 and classified[b] > 0
                    else None
                ),
                shared_count=int(totals["shared"]),
                shared_weight_a_pct=round(totals["weight_a"], 2),
                shared_weight_b_pct=round(totals["weight_b"], 2),
                coverage_a_pct=coverage[a],
                coverage_b_pct=coverage[b],
                exact=(
                    coverage[a] >= _FULL_COVERAGE_PCT
                    and coverage[b] >= _FULL_COVERAGE_PCT
                ),
            )
            for (a, b), totals in pairs.items()
        ]
        # In cima le coppie piu' sovrapposte: e' la domanda con cui si apre il pannello
        # ("quale sto comprando due volte?").
        overlaps.sort(key=lambda item: item.overlap_pct, reverse=True)
        return overlaps

    def _companies(self, buckets: dict[str, dict[str, Any]]) -> list[ComparedHolding]:
        # Anche le societa' in un solo ETF: "tutte le partecipazioni di A, e quanto
        # pesano in B se ci sono" e "A senza B" non si ricostruiscono dalle sole
        # condivise. Il filtro per zone lo fa il pannello, senza tornare qui.
        companies: list[ComparedHolding] = []
        for bucket in buckets.values():
            by_etf = bucket["by_etf"]
            per_etf = sorted(
                (
                    EtfWeight(
                        card_id=card_id,
                        card_name=entry["card_name"],
                        weight_pct=round(entry["weight"], 4),
                    )
                    for card_id, entry in by_etf.items()
                ),
                key=lambda item: item.weight_pct,
                reverse=True,
            )
            companies.append(
                ComparedHolding(
                    name=str(bucket["name"]),
                    isin=bucket.get("isin"),
                    sector=bucket.get("sector"),
                    etf_count=len(by_etf),
                    per_etf=per_etf,
                )
            )
        # In cima le societa' col peso piu' alto in un qualsiasi ETF.
        companies.sort(
            key=lambda item: max(w.weight_pct for w in item.per_etf), reverse=True
        )
        return companies

    def _sector_rows(
        self,
        buckets: dict[str, dict[str, float]],
        names: dict[str, str],
    ) -> list[SectorComparisonRow]:
        rows: list[SectorComparisonRow] = []
        for label, by_etf in buckets.items():
            per_etf = sorted(
                (
                    EtfWeight(
                        card_id=card_id,
                        card_name=names.get(card_id),
                        weight_pct=round(weight, 4),
                    )
                    for card_id, weight in by_etf.items()
                ),
                key=lambda item: item.weight_pct,
                reverse=True,
            )
            rows.append(
                SectorComparisonRow(
                    label=label,
                    shared=len(by_etf) >= 2,
                    per_etf=per_etf,
                )
            )
        rows.sort(
            key=lambda item: sum(w.weight_pct for w in item.per_etf), reverse=True
        )
        return rows
