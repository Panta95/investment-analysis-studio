"""Saldo di un conto Bitcoin da un xpub, letto da un server Esplora.

Gli indirizzi si derivano in casa (bip32.py) e si chiedono uno alla volta: il
fornitore non riceve mai l'xpub, che rivelerebbe tutto il conto in una
chiamata. Si leggono il ramo di ricezione e quello di resto finche' non si
trovano 20 indirizzi mai usati di fila (il «gap limit» dei wallet).

Prova dell'11/11/2026 su un conto vero: mempool.space ha rifiutato le
richieste (429, poi nessuna risposta) dopo una trentina di indirizzi letti di
fila; blockstream.info ne ha letti 50 in 19 secondi con una pausa di 0,2 s.
Per questo una pausa fra le chiamate, e al primo errore di un server si passa
al successivo per il resto della lettura. Se nessuno risponde la lettura
fallisce: un saldo non letto non e' un saldo a zero.

Il saldo e' quello confermato; le transazioni ancora in mempool si riportano a
parte e non entrano nel valore.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.core.diagnostics import traced
from app.services.crypto import networks
from app.services.crypto.readers import bip32, http
from app.services.provider_contract import ProviderFailure

GAP_LIMIT = 20
#: Un conto con piu' indirizzi usati di cosi' per ramo non e' un conto personale.
MAX_INDEX = 2000
#: Pausa fra due chiamate allo stesso server.
PAUSE_SECONDS = 0.2
SATOSHI = Decimal("0.00000001")


@dataclass
class BitcoinRead:
    satoshi: int = 0
    pending_satoshi: int = 0
    provider: str = ""
    block: str | None = None
    used: int = 0
    scanned: int = 0
    #: Gli indirizzi con un saldo: percorso, indirizzo, transazioni, satoshi.
    funded: list[dict[str, Any]] = field(default_factory=list)

    @property
    def quantity(self) -> Decimal:
        return Decimal(self.satoshi) * SATOSHI

    def detail(self) -> dict[str, Any]:
        return {
            "used": self.used,
            "scanned": self.scanned,
            "pending": str(Decimal(self.pending_satoshi) * SATOSHI)
            if self.pending_satoshi
            else None,
            "funded": self.funded,
        }


class _Servers:
    """I server Esplora in ordine; chi fallisce cede il posto al successivo."""

    def __init__(self, urls: tuple[str, ...]) -> None:
        if not urls:
            raise http.ReaderError(
                "Nessun server Esplora configurato.", code="unsupported"
            )
        self.urls = list(urls)
        self.index = 0
        self.last_call = 0.0

    @property
    def current(self) -> str:
        return self.urls[self.index]

    def get(self, path: str) -> Any:
        while True:
            url = self.current
            wait = self.last_call + PAUSE_SECONDS - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                return http.request("GET", f"{url}{path}", label=networks.host(url))
            except ProviderFailure as exc:
                if exc.error_code in ("not_found", "invalid_data"):
                    raise
                if self.index + 1 >= len(self.urls):
                    raise
                self.index += 1
            finally:
                self.last_call = time.monotonic()


def _stats(payload: Any, address: str) -> tuple[int, int, int]:
    """(saldo confermato, saldo in mempool, transazioni) di una risposta Esplora."""
    if not isinstance(payload, dict) or payload.get("address") != address:
        raise http.ReaderError(
            "Il server ha risposto per un altro indirizzo.", code="invalid_data"
        )
    totals = []
    for key in ("chain_stats", "mempool_stats"):
        stats = payload.get(key)
        if not isinstance(stats, dict):
            raise http.ReaderError("Risposta Esplora incompleta.", code="invalid_data")
        values = [
            stats.get(name) for name in ("funded_txo_sum", "spent_txo_sum", "tx_count")
        ]
        if not all(
            isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in values
        ):
            raise http.ReaderError("Risposta Esplora illeggibile.", code="invalid_data")
        totals.append(values)
    (funded, spent, count), (m_funded, m_spent, m_count) = totals
    if spent > funded:
        raise http.ReaderError("Risposta Esplora incoerente.", code="invalid_data")
    return funded - spent, m_funded - m_spent, count + m_count


@traced(provider="esplora")
def read_xpub(xpub: str, account_type: str) -> BitcoinRead:
    """Il saldo del conto: tutti gli indirizzi usati, fino al gap limit."""
    key = bip32.parse_xpub(xpub)
    kind = bip32.account_type(key, account_type)
    servers = _Servers(networks.esplora_urls())
    result = BitcoinRead()
    for branch in (0, 1):
        branch_key = key.child(branch)
        gap = 0
        index = 0
        while gap < GAP_LIMIT:
            if index >= MAX_INDEX:
                raise http.ReaderError(
                    "Troppi indirizzi usati: il conto non sembra personale.",
                    code="unsupported",
                )
            address = bip32.address(branch_key.child(index), kind)
            confirmed, pending, count = _stats(
                servers.get(f"/address/{address}"), address
            )
            result.scanned += 1
            if count:
                gap = 0
                result.used += 1
                result.satoshi += confirmed
                result.pending_satoshi += pending
                if confirmed or pending:
                    result.funded.append(
                        {
                            "path": f"{branch}/{index}",
                            "address": address,
                            "transactions": count,
                            "satoshi": confirmed,
                        }
                    )
            else:
                gap += 1
            index += 1
    height = servers.get("/blocks/tip/height")
    if isinstance(height, int) and not isinstance(height, bool):
        result.block = str(height)
    result.provider = networks.host(servers.current)
    return result
