"""Richieste della sezione Cripto.

Le risposte sono composte dai servizi (services/crypto) e descritte, campo per
campo, in frontend/src/types/crypto.ts. Le quantita' viaggiano come testo
decimale: 18 decimali non stanno in un numero JSON senza perdere cifre.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from app.schemas.base import BaseModel

Compartment = Literal["available", "staked", "unbonding", "rewards", "earn", "locked"]
Custody = Literal["self", "platform"]
AssetKind = Literal["coin", "token", "liquid_staking", "stablecoin"]


class AssetCreate(BaseModel):
    coingecko_id: str | None = Field(default=None, max_length=120)
    fiat_currency: Literal["EUR", "USD"] | None = None


class AssetUpdate(BaseModel):
    """Solo l'amministratore: valgono per tutti gli utenti."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: AssetKind | None = None
    anchor: Literal["EUR", "USD"] | None = None
    emt_euro: bool | None = None
    reference_coingecko_id: str | None = Field(default=None, max_length=120)
    price_provider: Literal["yahoo", "coingecko", "manual"] | None = None
    price_symbol: str | None = Field(default=None, max_length=40)
    #: Da questo giorno uno scambio verso l'asset e' fiscalmente rilevante (E8);
    #: null: mai.
    swap_relevant_from: date | None = None
    #: L'asset con cui sommarlo nella Panoramica (wstETH con ETH); null: da solo.
    underlying_asset_id: str | None = Field(default=None, max_length=64)


class PriceRefreshRequest(BaseModel):
    asset_ids: list[str] | None = None
    #: Tutta la storia disponibile, non solo i giorni mancanti.
    full: bool = False
    #: Anche le serie gia' arrivate a ieri.
    force: bool = False


class PriceCsvRequest(BaseModel):
    content: str = Field(max_length=2_000_000)
    #: False: solo anteprima; True: salva.
    apply: bool = False


class BalanceInput(BaseModel):
    asset_id: str = Field(max_length=64)
    compartment: Compartment = "available"
    quantity: str = Field(max_length=60)


Network = Literal["ethereum", "base", "optimism", "arbitrum", "bsc", "cronos"]
#: Le reti su cui si legge un token: EVM, Solana e catene Cosmos.
TokenNetwork = Literal[
    "ethereum",
    "base",
    "optimism",
    "arbitrum",
    "bsc",
    "cronos",
    "solana",
    "cosmoshub",
    "osmosis",
    "cryptoorgchain",
]
Family = Literal["bitcoin", "evm", "solana", "cosmos"]
AccountType = Literal["native", "taproot", "segwit", "legacy"]


class AddressInput(BaseModel):
    """Un xpub Bitcoin (con il tipo di conto), un indirizzo EVM (con le reti),
    un indirizzo Solana o Cosmos (la catena la dice il prefisso)."""

    value: str = Field(min_length=1, max_length=200)
    account_type: AccountType | None = None
    networks: list[Network] = Field(default_factory=list, max_length=10)
    label: str | None = Field(default=None, max_length=80)


class AddressCreate(AddressInput):
    family: Family | None = None


class AddressUpdate(BaseModel):
    account_type: AccountType | None = None
    networks: list[Network] | None = Field(default=None, max_length=10)
    label: str | None = Field(default=None, max_length=80)


ExchangeId = Literal["bybit_eu", "okx_eea"]


class ExchangeKey(BaseModel):
    """Una chiave API in sola lettura: cifrata al salvataggio, mai restituita."""

    api_key: str = Field(min_length=1, max_length=200)
    api_secret: str = Field(min_length=1, max_length=300)
    #: Solo OKX: la passphrase scelta creando la chiave.
    passphrase: str | None = Field(default=None, max_length=200)


class VenueCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["manual", "wallet", "exchange"] = "manual"
    custody: Custody = "self"
    note: str | None = Field(default=None, max_length=500)
    balances: list[BalanceInput] = Field(default_factory=list, max_length=200)
    #: Solo per un wallet: la catena e i suoi indirizzi.
    family: Family | None = None
    addresses: list[AddressInput] = Field(default_factory=list, max_length=20)
    #: Solo per un exchange: quale, e la sua chiave.
    exchange: ExchangeId | None = None
    credentials: ExchangeKey | None = None


class ContainerChange(BaseModel):
    """Dal 1° gennaio di from_year la venue sta in questo contenitore (vuoto: da sola)."""

    from_year: int = Field(ge=2000, le=2200)
    container: str | None = Field(default=None, max_length=80)


class ReadRequest(BaseModel):
    #: Un wallet solo; senza, tutti.
    venue_id: str | None = Field(default=None, max_length=64)


class TokenKey(BaseModel):
    network: TokenNetwork
    #: Contratto EVM, mint Solana o denominazione Cosmos: lo controlla il servizio.
    contract: str = Field(min_length=3, max_length=200)


class TokenIgnore(TokenKey):
    ignored: bool = True


class TokenLink(TokenKey):
    asset_id: str = Field(max_length=64)


class VenueUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    custody: Custody | None = None
    note: str | None = Field(default=None, max_length=500)
    archived: bool | None = None
    #: Il contenitore della dichiarazione (docs/technical/cripto.md §6).
    tax_container: str | None = Field(default=None, max_length=80)
    #: Il bollo lo trattiene l'intermediario: niente da versare (giro C8).
    stamp_duty_paid: bool | None = None


class BalancesUpdate(BaseModel):
    balances: list[BalanceInput] = Field(max_length=200)


class AliasInput(BaseModel):
    """Il ticker di un exchange e' questo asset dell'anagrafica."""

    source: ExchangeId
    ticker: str = Field(min_length=1, max_length=40)
    asset_id: str = Field(max_length=64)


# ------------------------------------------------------------------ registro

OperationKind = Literal[
    "buy", "sell", "swap", "transfer", "reward", "spend", "fee", "adjustment", "opening"
]


class OperationLeg(BaseModel):
    venue_id: str = Field(max_length=64)
    network: str | None = Field(default=None, max_length=20)
    asset_id: str = Field(max_length=64)
    #: Testo decimale; il segno lo decide il ruolo.
    quantity: str = Field(min_length=1, max_length=60)
    role: Literal["in", "out", "fee"]
    cost_eur: str | None = Field(default=None, max_length=40)


class TaxExclusionInput(BaseModel):
    #: Perche' l'operazione non si tassa: obbligatorio, resta nel registro.
    reason: str = Field(default="", max_length=1000)


class OperationInput(BaseModel):
    kind: OperationKind
    subtype: str | None = Field(default=None, max_length=40)
    #: Istante ISO; senza fuso si intende UTC.
    at: str = Field(min_length=10, max_length=40)
    legs: list[OperationLeg] = Field(min_length=1, max_length=60)
    eur_value: str | None = Field(default=None, max_length=40)
    valuation: Literal["daily_close", "month_average"] | None = None
    relevance: Literal["auto", "yes", "no"] = "auto"
    relevance_note: str | None = Field(default=None, max_length=1000)
    declared: bool | None = None
    as_loss: bool | None = None
    adjustment_cost: Literal["keep", "exits"] | None = None
    tax_exclusion: TaxExclusionInput | None = None
    reason: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=1000)


class TaxImpactInput(BaseModel):
    """Il modulo da provare (None per una cancellazione) e l'operazione che cambia."""

    operation: OperationInput | None = None
    operation_id: str | None = Field(default=None, max_length=64)


class ImportUpload(BaseModel):
    filename: str | None = Field(default=None, max_length=200)
    #: Il file crypto-registry/1, come testo.
    content: str = Field(min_length=2, max_length=40_000_000)


class ImportChoices(BaseModel):
    #: Nome della venue nel file -> {action: match|create, venue_id}; null toglie la scelta.
    venues: dict[str, dict | None] = Field(default_factory=dict)
    #: Chiave dell'asset nel file -> {action: match|manual, asset_id}.
    assets: dict[str, dict | None] = Field(default_factory=dict)
    #: Riferimento «origine#rif» di una riga cambiata -> quale tenere.
    changed: dict[str, Literal["file", "app"]] = Field(default_factory=dict)
    #: Riferimento di un provento senza prezzo -> valore in euro scritto a mano.
    values: dict[str, str | float | None] = Field(default_factory=dict)


class ImportAsset(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    coingecko_id: str | None = Field(default=None, max_length=120)


class BalanceKey(BaseModel):
    network: str | None = Field(default=None, max_length=20)
    asset_id: str = Field(max_length=64)


class ExplainInput(BalanceKey):
    venue_id: str = Field(max_length=64)
    note: str = Field(default="", max_length=500)


class ReopenInput(BalanceKey):
    venue_id: str = Field(max_length=64)


class CompoundInput(BaseModel):
    venue_id: str = Field(max_length=64)
    rows: list[BalanceKey] = Field(min_length=2, max_length=40)
    at: str = Field(min_length=10, max_length=40)
    reason: str = Field(default="", max_length=1000)
