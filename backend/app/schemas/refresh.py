"""Il contratto dell'aggiornamento: cosa si chiede, e cosa si racconta."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.schemas.base import BaseModel
from app.schemas.market import ProviderLiteral
from app.schemas.price_validation import PriceValidationDetails

#: Le quattro cose che si possono aggiornare. Separate perche' costano cose
#: diverse -- una serie storica e' una richiesta pesante, una quotazione e'
#: istantanea -- e perche' non tutte le pagine le vogliono tutte: in analisi,
#: per esempio, il prezzo di adesso non c'entra (si disegnano chiusure), mentre
#: i cambi si', perche' una serie in dollari misurata in euro si ferma dove si
#: ferma il tasso.
#:
#: 'holdings' e' il sottostante dei fondi, e ha un pulsante suo: cambia una volta
#: al mese, mentre i prezzi cambiano ogni giorno, e legarlo ai prezzi vorrebbe
#: dire riscaricare millecinquecento righe per scoprire che sono le stesse.
RefreshTarget = Literal["history", "quotes", "fx", "holdings"]


class RefreshSymbol(BaseModel):
    """Uno strumento senza scheda, come se ne scrivono a mano nell'analisi."""

    provider: ProviderLiteral
    symbol: str = Field(min_length=1, max_length=80)
    #: Quale listing Morningstar, fra quelli che la ricerca ha restituito. Senza,
    #: si scarica il primo qualunque cosa l'utente abbia scelto -- e per un ISIN
    #: quotato su otto borse il primo e' quasi sempre quello sbagliato. Le schede
    #: non ne hanno bisogno: per loro il securityID lo risolve il backend.
    item_range: int | None = Field(default=None, ge=0, le=50)


class RefreshScope(BaseModel):
    """*Quali* schede aggiornare, detto nel modo in cui la pagina lo sa.

    Un portafoglio, un gruppo, il patrimonio o un elenco di schede sono quattro
    modi di indicare lo stesso insieme, e l'orchestratore li risolve tutti nella
    stessa cosa. Nessuno e' obbligatorio e si possono combinare: l'analisi manda
    portfolio_ids e symbols insieme, ed e' esattamente il suo caso d'uso.
    """

    portfolio_ids: list[str] = Field(default_factory=list, max_length=50)
    group_ids: list[str] = Field(default_factory=list, max_length=20)
    card_ids: list[str] = Field(default_factory=list, max_length=200)
    symbols: list[RefreshSymbol] = Field(default_factory=list, max_length=50)
    #: Tutti i portafogli dell'utente. Non e' un elenco da tenere allineato, e'
    #: una domanda da fare al database al momento giusto.
    wealth: bool = False


class RefreshRequest(BaseModel):
    scope: RefreshScope
    targets: list[RefreshTarget] = Field(
        default_factory=lambda: ["history", "quotes", "fx"]
    )
    #: Scarica anche cio' che risulta gia' all'ultima seduta chiusa.
    force: bool = False


class RefreshItem(PriceValidationDetails):
    """Com'e' andata una riga: una scheda, un simbolo sciolto, o i cambi."""

    error_count: int = 0
    request_id: str | None = None
    operation_id: str | None = None
    kind: Literal["card", "symbol", "fx"]
    #: L'identificativo tecnico (card_id, simbolo, "fx"): serve a chi deve
    #: ritrovare la riga, non a chi legge.
    key: str
    #: Il nome da mostrare.
    label: str
    #: Com'e' andata la SERIE STORICA, e solo quella. 'skipped' vuol dire "non
    #: ho chiesto, era gia' all'ultima seduta"; 'unchanged' vuol dire "ho
    #: chiesto e non c'era niente di nuovo". Sono due fatti diversi e vanno
    #: detti diversi.
    #:
    #: Il prezzo di adesso ha i campi suoi qui sotto, e non si somma a questo:
    #: mescolarli dava righe che si contraddicevano da sole, "aggiornato"
    #: accanto a "gia' aggiornato, nessuna seduta nuova".
    status: Literal["updated", "unchanged", "skipped", "error"]
    rows_received: int = 0
    new_rows: int = 0
    last_date: str | None = None
    #: La serie e' ferma da tanto: forse il titolo non quota piu'.
    dormant: bool = False
    #: Il prezzo di adesso, se la fonte del tipo lo pubblica. 'unavailable' non
    #: e' un guasto: un'obbligazione un prezzo infragiornaliero non ce l'ha.
    quote_status: Literal["updated", "unavailable", "error", "off"] = "off"
    quote_price: float | None = None
    quote_validation: PriceValidationDetails | None = None
    error_code: str | None = None
    message: str | None = None


class RefreshSummary(BaseModel):
    total: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    errors: int = 0
