"""Gli avvisi sull'eta' dei dati di un portafoglio reale.

Un prezzo vecchio e un prezzo morto sono due cose diverse e vanno dette diverse; una
composizione ferma da mesi e' un terzo caso ancora. Le soglie stanno in
price_freshness e snapshot_freshness, perche' le usano anche gli aggiornamenti: qui
c'e' come si applicano alle posizioni, e il riepilogo "a che prezzi" della pagina.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

from app.core.application_warnings import diagnostic_warning, warning_entity
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_selected_snapshot_age
from app.schemas.transactions import (
    LaggingPrice,
    PositionPerformance,
    PricesAsOf,
    PriceSourceCount,
)
from app.services.fx import normalize_currency
from app.services.holdings_aggregation import SELF_EXPOSING_TYPES
from app.services.holdings_policy import not_applicable_note
from app.services.price_freshness import PEER_LAG_DAYS, STALE_DAYS, days_between
from app.services.snapshot_freshness import alarming_age


def _source_counts(priced: list[PositionPerformance]) -> list[PriceSourceCount]:
    counts: Counter[tuple[str, str, bool]] = Counter(
        (p.price_provider, p.price_kind, p.price_is_live)
        for p in priced
        if p.price_provider and p.price_kind
    )
    return [
        PriceSourceCount(provider=provider, kind=kind, is_live=live, count=count)
        for (provider, kind, live), count in sorted(
            counts.items(), key=lambda item: (-item[1], item[0])
        )
    ]


def prices_as_of(positions: list[PositionPerformance]) -> PricesAsOf | None:
    """A che prezzi sono valorizzate le posizioni aperte: il piu' recente, il
    piu' vecchio, e quante sono quotazioni di oggi. None se nessuna ha prezzo."""
    priced = [p for p in positions if p.price_date and p.market_value is not None]
    if not priced:
        return None
    latest_date = max(str(p.price_date) for p in priced)
    latest = [p for p in priced if p.price_date == latest_date]
    market_times = [p.price_quoted_at for p in latest if p.price_quoted_at]
    read_times = [p.price_fetched_at for p in latest if p.price_fetched_at]
    live = sum(1 for p in priced if p.price_is_live)
    checked = [p.price_checked_at for p in priced if p.price_checked_at]
    # Lo stesso strumento in piu' portafogli (Patrimonio) si elenca una volta.
    lagging = list(
        {p.card_id: p for p in priced if p.price_lag_days is not None}.values()
    )
    fx_dates: dict[str, str] = {}
    for p in priced:
        currency = normalize_currency(p.currency)
        if p.fx_rate_date and currency:
            fx_dates[currency] = min(
                fx_dates.get(currency, p.fx_rate_date), p.fx_rate_date
            )
    return PricesAsOf(
        latest_date=latest_date,
        oldest_date=min(str(p.price_date) for p in priced),
        latest_time=max(market_times or read_times, default=None),
        latest_is_read_time=not market_times and bool(read_times),
        live_count=live,
        close_count=len(priced) - live,
        lagging_count=sum(1 for p in priced if p.price_lag_days is not None),
        holdings_stale_count=sum(
            1 for p in positions if p.holdings_age_days is not None
        ),
        fx_dates=dict(sorted(fx_dates.items())),
        sources=_source_counts(priced),
        checked_at=max(checked, default=None),
        oldest_checked_at=min(checked, default=None),
        lagging=[
            LaggingPrice(
                card_id=p.card_id,
                name=p.card_name,
                price_date=str(p.price_date),
                provider=p.price_provider,
            )
            for p in sorted(
                lagging, key=lambda p: (str(p.price_date), p.card_name or "")
            )
        ],
    )


def flag_stale_prices(
    positions: list[PositionPerformance], warnings: list[str]
) -> None:
    """Un prezzo vecchio e un prezzo morto sono due cose diverse, e vanno dette diverse.

    La app non aveva alcun concetto di "prezzo vecchio": l'ultima riga in cache valeva
    come se fosse di ieri, e un titolo delistato restava valorizzato per sempre --
    dentro il controvalore, dentro il TIR, dentro la curva -- senza un avviso.

    Ma i due casi non si curano allo stesso modo:

    - **Questo titolo e' rimasto indietro rispetto agli altri.** Gli altri hanno prezzi di
      ieri, lui di sei mesi fa: ha smesso di quotare. E' un avviso sulla POSIZIONE, e dice
      cosa fare (registrare il rimborso).
    - **Sono vecchi tutti.** Non hai aggiornato i prezzi. Un avviso solo, sul PORTAFOGLIO:
      accenderne uno per riga sarebbe rumore, e coprirebbe il segnale di sopra.

    Il confronto con gli altri titoli e' la parte che vale: non fa rumore quando
    semplicemente non aggiorni, e resta acceso quando un titolo muore davvero.
    """
    dated = [p for p in positions if p.price_date]
    if not dated:
        return

    newest = max(str(p.price_date) for p in dated)
    for position in dated:
        lag = days_between(str(position.price_date), newest)
        if lag <= PEER_LAG_DAYS:
            continue
        position.price_lag_days = lag
        position.warnings.append(
            diagnostic_warning(
                "real_portfolios.prezzo_fermo_al_mentre_gli.b6aef2",
                f"Prezzo fermo al {position.price_date}, mentre gli altri titoli arrivano al "
                f"{newest}: {lag} giorni indietro. Se non quota piu' (delisting, scadenza), "
                "registra l'operazione di rimborso per chiudere la posizione.",
                **warning_entity(position),
                last_date=position.price_date,
                age_days=lag,
            )
        )

    today = date.today().isoformat()
    age = days_between(newest, today)
    if age > STALE_DAYS:
        warnings.append(
            diagnostic_warning(
                "real_portfolios.i_prezzi_piu_recenti_risalgono.11bf90",
                f"I prezzi piu' recenti risalgono al {newest} ({age} giorni fa): il "
                "controvalore, la plusvalenza latente e il TIR sono fermi a quella data. "
                "Aggiorna i prezzi.",
                last_date=newest,
                age_days=age,
            )
        )


def flag_stale_holdings(positions: list[PositionPerformance]) -> None:
    """Una composizione di otto mesi fa continua a raccontare il fondo di allora.

    Il prezzo di un ETF fermo si vede: il controvalore non si muove. La sua
    composizione ferma no -- le distribuzioni per settore, paese e valuta
    continuano a disegnare una torta che sembra di oggi, ed e' di otto mesi fa.
    Era l'unico dato vecchio che la app non sapeva dire.

    E' un avviso di POSIZIONE e non di portafoglio, al contrario dei prezzi:
    ogni fondo pubblica con i suoi tempi, e il fatto che uno sia indietro non
    dice niente degli altri. La soglia e' alta apposta (SNAPSHOT_ALARM_DAYS,
    non SNAPSHOT_STALE_DAYS): sotto i quattro mesi e' ritardo di pubblicazione,
    e accendere un avviso a ogni ciclo mensile sarebbe rumore.
    """
    for position in positions:
        if (position.instrument_type or "") in SELF_EXPOSING_TYPES:
            continue
        card = get_instrument_card(position.card_id)
        if (card or {}).get("holdings_download_policy") == "not_applicable":
            position.warnings.append(not_applicable_note(position.card_id))
            continue
        snapshot = get_selected_snapshot_age(position.card_id)
        age = alarming_age(snapshot)
        if age is None:
            continue
        as_of = str(snapshot.get("as_of") or snapshot.get("fetched_at") or "")[:10]
        position.holdings_age_days = age
        position.warnings.append(
            diagnostic_warning(
                "real_portfolios.composizione_ferma_al_giorni_le.3d1908",
                f"Composizione ferma al {as_of} ({age} giorni): le distribuzioni per "
                "settore, paese e valuta di questa posizione sono quelle di allora. "
                "Aggiorna i sottostanti.",
                **warning_entity(position),
                last_date=as_of,
                age_days=age,
            )
        )
