"""La liquidita' del conto come riga del portafoglio.

Non e' uno strumento con operazioni: e' il saldo del conto collegato, letto dove
gia' sta. Uno strumento "cash" da comprare e vendere duplicherebbe il conto, e
prima o poi i due numeri divergerebbero.

Entra nei pesi solo se il conto e' di quel portafoglio soltanto. Un conto che
serve piu' portafogli non dice quanta della sua liquidita' spetti a ciascuno, e
inventarlo falserebbe tutti i pesi; allora la riga si vede, ma resta fuori.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.application_warnings import diagnostic_warning
from app.db.accounts import get_account, section_ids
from app.db.connection import get_connection
from app.schemas.target_models import CASH_CATEGORY, CASH_ID
from app.services.fx import convert_to_eur

CASH_LABEL = "Liquidità del conto"

_CENT = 0.005


@dataclass(frozen=True)
class CashPosition:
    account_id: str
    account_name: str
    #: Il saldo in euro; None se manca il cambio.
    value: float | None
    #: Conta nei pesi: conto dedicato, saldo noto e non negativo.
    included: bool
    warning: str | None = None
    #: Il conto serve anche altri portafogli: il saldo non e' solo di questo.
    shared: bool = False
    #: Il saldo per valuta (conto principale e sezioni): (valuta, saldo, in euro).
    parts: tuple[tuple[str, float, float | None], ...] = ()

    @property
    def label(self) -> str:
        return f"{CASH_LABEL} · {self.account_name}"

    def as_position(self) -> dict:
        """La riga nella forma delle posizioni, per chi calcola i pesi."""
        return {
            "card_id": CASH_ID,
            "card_name": self.label,
            "market_value": self.value,
            "quantity": None,
            "is_cash": True,
        }


def cash_position(user_id: str, portfolio: dict) -> CashPosition | None:
    """Il saldo del conto collegato, e se puo' contare nei pesi del portafoglio."""
    account_id = portfolio.get("account_id")
    if not account_id:
        return None
    account = get_account(str(account_id), user_id=user_id)
    if account is None:
        return None
    name = str(account["name"])
    # Il conto principale con le sue sezioni in valuta, ciascuna al suo cambio:
    # un cambio mancante lascia ignoto il totale.
    parts = [account] + [
        get_account(section, user_id=user_id)
        for section in section_ids(str(account_id))
    ]
    values = [
        convert_to_eur(float(part["balance"]), part.get("currency")) for part in parts
    ]
    value = round(sum(values), 2) if None not in values else None
    by_currency = tuple(
        (
            str(part.get("currency") or "EUR"),
            round(float(part["balance"]), 2),
            round(eur, 2) if eur is not None else None,
        )
        for part, eur in zip(parts, values, strict=True)
    )
    portfolio_id = str(portfolio["id"])

    with get_connection() as connection:
        shared = connection.execute(
            "SELECT COUNT(*) FROM portfolios WHERE account_id = ? AND user_id = ? AND id <> ?",
            (str(account_id), user_id, portfolio_id),
        ).fetchone()[0]

    if shared:
        warning = diagnostic_warning(
            "portfolio_cash.la_liquidita_del_conto_e.3c1d0a",
            f"La liquidità del conto {name} non entra nei pesi: il conto è collegato "
            "anche ad altri portafogli, e non si sa quanta ne spetti a questo.",
            entity_type="portfolio",
            entity_id=portfolio_id,
        )
        return CashPosition(
            str(account_id), name, value, False, warning, shared=True, parts=by_currency
        )
    if value is None:
        warning = diagnostic_warning(
            "portfolio_cash.la_liquidita_del_conto_non.8e2b41",
            f"La liquidità del conto {name} non entra nei pesi: manca il cambio della "
            "sua valuta. Aggiorna i cambi.",
            entity_type="portfolio",
            entity_id=portfolio_id,
        )
        return CashPosition(
            str(account_id), name, value, False, warning, parts=by_currency
        )
    if value < -_CENT:
        warning = diagnostic_warning(
            "portfolio_cash.il_saldo_del_conto_e.5f7c92",
            f"Il saldo del conto {name} è negativo: la liquidità non entra nei pesi. "
            "Di solito manca un movimento: il conto mostra il giorno del primo saldo "
            "negativo.",
            entity_type="portfolio",
            entity_id=portfolio_id,
        )
        return CashPosition(
            str(account_id), name, value, False, warning, parts=by_currency
        )
    return CashPosition(str(account_id), name, max(value, 0.0), True, parts=by_currency)


def with_cash_assignment(organization, cash: CashPosition | None):
    """L'organizzazione del portafoglio con la liquidita' nella sua categoria.

    La riga non si classifica a mano: e' Liquidita' per definizione, e senza
    categoria il target la tratterebbe come uno strumento da classificare.
    """
    if cash is None or not cash.included:
        return organization
    return organization.model_copy(
        update={"assignments": {**organization.assignments, CASH_ID: CASH_CATEGORY}}
    )
