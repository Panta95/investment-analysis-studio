"""Le cripto nel Patrimonio (docs/technical/decisioni.md, Cripto): un blocco in piu', nient'altro.

- La panoramica del Patrimonio, nella vista con la liquidita', guadagna il
  blocco «Cripto» e lo somma al totale; con `include_crypto` spento il blocco
  resta, a parte, e il totale e' quello di prima. Zainetto, gruppi, vista per
  intermediario, TIR e risultato non cambiano: le cripto non hanno ancora un
  costo di carico (arriva con il registro, giro C5).
- Lo storico del Patrimonio porta le cripto come serie distinta, `crypto_eur`,
  dal giorno della prima fotografia. Non si somma a `value_eur`: sommata,
  disegnerebbe nel giorno dell'attivazione un salto che sembra un guadagno, e
  sposterebbe il TWR. Il totale di oggi invece le include subito.
- Chi non ha le cripto abilitate non vede niente: nessun blocco, nessun campo,
  e l'app non legge niente per lui.
"""

from __future__ import annotations

from datetime import date

from app.schemas.auth import UserPublic
from app.schemas.transactions import PortfolioHistory, WealthCrypto, WealthOverview
from app.services.crypto import history as crypto_history
from app.services.crypto import valuation


def applies(user: UserPublic, include_accounts: bool) -> bool:
    """Le cripto stanno nel Patrimonio completo di chi le ha abilitate."""
    return bool(user.crypto_enabled) and include_accounts


def block(user_id: str, *, included: bool = True) -> WealthCrypto:
    """Il blocco «Cripto» dalla Panoramica della sezione: stessi numeri."""
    summary = valuation.compute(user_id)
    days = [
        venue["balances_day"]
        for venue in summary["venues"]
        if not venue["archived"] and venue["balances_day"]
    ]
    return WealthCrypto(
        included=included,
        total_eur=round(summary["total_eur"], 2),
        self_custody_eur=round(summary["custody"]["self"], 2),
        platform_eur=round(summary["custody"]["platform"], 2),
        venues_total=summary["venues_total"],
        assets_total=summary["assets_total"],
        assets_priced=summary["assets_priced"],
        balances_day=max(days) if days else None,
        oldest_balances_day=min(days) if days else None,
        prices_at=summary["prices_at"],
        alerts=len(summary["alerts"]),
    )


def add_to_overview(
    overview: WealthOverview, user: UserPublic, *, include_crypto: bool
) -> WealthOverview:
    if not applies(user, overview.includes_accounts):
        return overview
    crypto = block(user.id, included=include_crypto)
    overview.crypto = crypto
    if include_crypto:
        overview.total_wealth = round(overview.total_wealth + crypto.total_eur, 2)
    return overview


def add_to_history(history: PortfolioHistory, user_id: str) -> PortfolioHistory:
    """La serie delle cripto sui giorni della curva, dalla prima fotografia.

    Un giorno della curva dopo l'ultimo della serie (la mezzanotte italiana
    arriva un'ora prima di quella UTC) riprende l'ultimo valore.
    """
    if not history.points:
        return history
    first = date.fromisoformat(history.points[0].date)
    last = date.fromisoformat(history.points[-1].date)
    curve = crypto_history.build(user_id, start=first, end=last)
    if not curve["points"]:
        return history
    values = {point["date"]: point["value_eur"] for point in curve["points"]}
    since = curve["points"][0]["date"]
    latest: float | None = None
    for point in history.points:
        if point.date < since:
            continue
        latest = values.get(point.date, latest)
        point.crypto_eur = latest
    history.crypto_since = curve["first_day"]
    history.warnings.extend(f"Cripto: {warning}" for warning in curve["warnings"])
    return history
