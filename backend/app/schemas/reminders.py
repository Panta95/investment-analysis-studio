from typing import Literal

from app.schemas.base import BaseModel


class ReminderItem(BaseModel):
    """Una cosa da fare che la app gia' sa, detta dove si apre la app.

    coupon = cedole attese senza un movimento registrato; interest = interessi di conto
    maturati da registrare; stale_prices = i prezzi piu' recenti di un
    portafoglio sono vecchi (soglia condivisa in price_freshness);
    stale_holdings = la composizione di uno o piu' fondi e' ferma da mesi, e le
    distribuzioni raccontano il fondo di allora (soglia in snapshot_freshness);
    backup = l'ultimo backup automatico non e' riuscito e da allora non ce n'e'
    un altro (solo per l'utente principale); crypto = la chiave API di un
    exchange scade entro due settimane, e' scaduta o viene rifiutata.
    """

    kind: Literal[
        "coupon",
        "interest",
        "stale_prices",
        "stale_holdings",
        "tax",
        "backup",
        "crypto",
    ]
    card_id: str | None = None
    #: Quante cose da fare dietro questa voce (1 per i dati fermi: aggiornarli
    #: e' un gesto solo): la somma dei count e' il numero sul pallino in testata.
    count: int
    message: str
    portfolio_id: str | None = None
    portfolio_name: str | None = None
    account_id: str | None = None
    account_name: str | None = None
    #: crypto: la venue (exchange) la cui chiave scade o e' rifiutata.
    venue_id: str | None = None
    venue_name: str | None = None


class ReminderListResponse(BaseModel):
    results: list[ReminderItem]
    #: Somma dei count, non len(results): tre cedole sono tre cose da fare.
    total: int
