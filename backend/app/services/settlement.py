"""Dove e in che valuta un'operazione muove la liquidità.

Un'operazione si regola in euro (il caso normale: il broker converte e addebita
il conto in euro) oppure nella valuta del titolo, sulla sezione in quella valuta
del conto collegato: è il conto multivaluta. Il controvalore in euro
(amount_eur) esiste comunque, al cambio del giorno, e serve a rendimento e
fisco; il saldo della sezione invece si muove nella sua valuta.
"""

from __future__ import annotations

from typing import Any

from app.db.accounts import get_account, section_for
from app.services.fx import BASE_CURRENCY, normalize_currency

#: Le operazioni che toccano la liquidità del conto (vedi _sync_movement).
CASH_TYPES = {"buy", "sell", "redemption", "dividend"}


def settlement_currency(transaction: dict[str, Any]) -> str:
    return normalize_currency(transaction.get("settlement_currency")) or BASE_CURRENCY


def settled_cash(transaction: dict[str, Any]) -> float:
    """Il flusso firmato nella valuta di regolamento: quanto si muove il saldo."""
    if settlement_currency(transaction) == BASE_CURRENCY:
        return float(transaction.get("amount_eur") or 0)
    return float(transaction.get("settlement_amount") or 0)


def settlement_account(
    account_id: str, transaction: dict[str, Any], user_id: str
) -> dict[str, Any]:
    """Il conto (o la sezione) su cui si regola l'operazione.

    Senza la sezione nella valuta dell'operazione non c'è dove metterla:
    meglio dirlo che addebitare dollari sul conto in euro.
    """
    from app.services.position_replay import RealPortfolioError  # ciclo con portfolios

    currency = settlement_currency(transaction)
    found = section_for(account_id, currency)
    if found is None:
        account = get_account(account_id, user_id=user_id)
        name = account["name"] if account else "collegato"
        raise RealPortfolioError(
            f"Operazione regolata in {currency}: il conto {name} non ha una sezione "
            f"in {currency}. Aggiungila dalla pagina del conto, poi registra "
            "l'operazione."
        )
    return found


def expected_movement(
    account_id: str | None, transaction: dict[str, Any]
) -> tuple[str, float] | None:
    """Conto e importo del movimento che l'operazione deve avere, per i
    controlli di annulla/ripristina; None se non ne ha uno."""
    if not account_id or transaction.get("type") not in CASH_TYPES:
        return None
    found = section_for(account_id, settlement_currency(transaction))
    if found is None:
        return None
    return str(found["id"]), settled_cash(transaction)
