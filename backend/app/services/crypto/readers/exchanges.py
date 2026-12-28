"""Saldi degli exchange con una chiave API in sola lettura: Bybit EU e OKX EEA.

Client scritti a mano, non CCXT (docs/technical/cripto.md §3): poche chiamate firmate con
HMAC-SHA256 e `requests`, dietro l'interfaccia `Exchange`. Ogni exchange sa:

- `key_info`: cosa dice di se' la chiave (sola lettura, permessi, IP, scadenza).
  L'app rifiuta una chiave che non e' in sola lettura (scelta S5);
- `balances`: i saldi dei conti dello spot, sommati per ticker e comparto.
  L'utente usa solo lo spot: conto unificato o di trading piu' Funding, dove
  arrivano i depositi. Earn si legge dove la chiave lo permette.

Prova dell'11/11/2026 con le chiavi vere dell'utente: Bybit EU risponde solo da
api.bybit.eu (l'host globale dice «API key is invalid»), la chiave senza IP
scade dopo 91 giorni e non legge Earn se non ha quel permesso; OKX EEA risponde
da eea.okx.com e da my.okx.com, mentre www.okx.com dice «API key doesn't
exist». OKX non dichiara una scadenza.

Le quantita' restano Decimal dal testo della risposta: niente float.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.config import settings
from app.services.crypto.readers import http


@dataclass(frozen=True)
class Credentials:
    api_key: str
    api_secret: str
    passphrase: str | None = None


@dataclass
class KeyInfo:
    read_only: bool
    #: I permessi come li nomina l'exchange, per mostrarli.
    permissions: list[str]
    ips: list[str]
    expires_at: str | None
    label: str | None


@dataclass
class Holding:
    ticker: str
    compartment: str
    quantity: Decimal
    #: Il conto dell'exchange da cui viene (unified, funding, trading, earn…).
    account: str


@dataclass
class ExchangeRead:
    holdings: list[Holding]
    #: Cio' che non si e' potuto leggere o che esce dallo spot: si mostra.
    notes: list[str] = field(default_factory=list)


#: Bybit ripete nel messaggio della firma sbagliata il testo firmato, che
#: contiene la chiave API: non deve finire in un messaggio salvato o mostrato.
_ECHO = re.compile(r"origin_string\[[^\]]*\]")


def _clean_message(message: str, credentials: Credentials) -> str:
    text = _ECHO.sub("", message).rstrip(" :")
    for secret in (credentials.api_key, credentials.api_secret, credentials.passphrase):
        if secret:
            text = text.replace(secret, "…")
    return text[:300]


def _decimal(value: Any) -> Decimal:
    try:
        quantity = Decimal(str(value or "0"))
    except InvalidOperation as exc:
        raise http.ReaderError(
            f"Quantità illeggibile: {value!r}.", code="invalid_data"
        ) from exc
    return quantity if quantity.is_finite() else Decimal(0)


class Exchange:
    id: str
    label: str
    needs_passphrase = False

    def base_url(self) -> str:  # pragma: no cover - astratto
        raise NotImplementedError

    def key_info(self, credentials: Credentials) -> KeyInfo:  # pragma: no cover
        raise NotImplementedError

    def balances(self, credentials: Credentials) -> ExchangeRead:  # pragma: no cover
        raise NotImplementedError

    def server_time(self) -> str:  # pragma: no cover
        """Una chiamata pubblica, per la Diagnostica: nessuna chiave."""
        raise NotImplementedError


# ------------------------------------------------------------------ Bybit EU

#: Codici di Bybit che dicono «la chiave non va»: scaduta, sbagliata, firma.
_BYBIT_AUTH = {10003, 10004, 10007, 10009, 10010, 33004}
_BYBIT_RATE = {10006, 10018}
_BYBIT_DENIED = 10005


class BybitError(http.ReaderError):
    def __init__(self, message: str, *, code: str, ret_code: int | None):
        super().__init__(message, code=code)  # type: ignore[arg-type]
        self.ret_code = ret_code


class Bybit(Exchange):
    id = "bybit_eu"
    label = "Bybit EU"

    def base_url(self) -> str:
        return settings.bybit_api_url

    def _get(
        self, credentials: Credentials, path: str, params: dict[str, Any] | None = None
    ) -> Any:
        query = urllib.parse.urlencode(params or {})
        stamp = str(int(time.time() * 1000))
        window = "10000"
        signature = hmac.new(
            credentials.api_secret.encode(),
            (stamp + credentials.api_key + window + query).encode(),
            hashlib.sha256,
        ).hexdigest()
        payload = http.request(
            "GET",
            f"{self.base_url()}{path}" + (f"?{query}" if query else ""),
            label=self.label,
            headers={
                "X-BAPI-API-KEY": credentials.api_key,
                "X-BAPI-TIMESTAMP": stamp,
                "X-BAPI-RECV-WINDOW": window,
                "X-BAPI-SIGN": signature,
            },
        )
        if not isinstance(payload, dict):
            raise http.ReaderError(
                f"{self.label} ha risposto con dati illeggibili.", code="invalid_data"
            )
        ret_code = payload.get("retCode")
        if ret_code not in (0, "0"):
            message = _clean_message(
                str(payload.get("retMsg") or "errore senza messaggio"), credentials
            )
            try:
                number = int(ret_code)
            except (TypeError, ValueError):
                number = None
            code = (
                "authentication"
                if number in _BYBIT_AUTH or number == _BYBIT_DENIED
                else "rate_limit"
                if number in _BYBIT_RATE
                else "provider_error"
            )
            raise BybitError(
                f"{self.label}: {message} (codice {ret_code}).",
                code=code,
                ret_code=number,
            )
        return payload.get("result") or {}

    def key_info(self, credentials: Credentials) -> KeyInfo:
        result = self._get(credentials, "/v5/user/query-api")
        # Con readOnly=1 i permessi elencati sono gli ambiti che la chiave legge
        # («SpotTrade» compare anche cosi'): si mostrano solo i gruppi.
        granted = result.get("permissions") or {}
        permissions = sorted(
            str(group)
            for group, items in granted.items()
            if isinstance(items, list) and items
        )
        ips = [str(ip) for ip in result.get("ips") or [] if str(ip) not in ("*", "")]
        expires = result.get("expiredAt") or None
        return KeyInfo(
            read_only=str(result.get("readOnly")) == "1",
            permissions=permissions,
            ips=ips,
            expires_at=_iso(expires) if expires else None,
            label=result.get("note") or None,
        )

    def balances(self, credentials: Credentials) -> ExchangeRead:
        info = self._get(credentials, "/v5/user/query-api")
        # Il conto unificato (UTA) e' quello dei conti europei; il vecchio
        # conto classico ha lo spot in SPOT.
        trading = "UNIFIED" if str(info.get("uta")) == "1" else "SPOT"
        holdings: list[Holding] = []
        notes: list[str] = []
        wallet = self._get(
            credentials, "/v5/account/wallet-balance", {"accountType": trading}
        )
        for account in wallet.get("list") or []:
            for coin in account.get("coin") or []:
                quantity = _decimal(coin.get("walletBalance"))
                if _decimal(coin.get("borrowAmount")) or _decimal(
                    coin.get("unrealisedPnl")
                ):
                    notes.append(
                        f"{coin.get('coin')}: prestiti o posizioni aperte nel conto "
                        "di trading, fuori dallo spot e non contati."
                    )
                if quantity:
                    holdings.append(
                        Holding(
                            str(coin.get("coin")),
                            "available",
                            quantity,
                            trading.lower(),
                        )
                    )
        funding = self._get(
            credentials,
            "/v5/asset/transfer/query-account-coins-balance",
            {"accountType": "FUND"},
        )
        for coin in funding.get("balance") or []:
            quantity = _decimal(coin.get("walletBalance"))
            if quantity:
                holdings.append(
                    Holding(str(coin.get("coin")), "available", quantity, "funding")
                )
        try:
            earn = self._get(
                credentials, "/v5/earn/position", {"category": "FlexibleSaving"}
            )
        except BybitError as exc:
            if exc.ret_code != _BYBIT_DENIED:
                raise
            notes.append(
                "Earn non letto: la chiave non ha il permesso Earn in lettura. "
                "Se usi Earn, crea una chiave che lo includa."
            )
        else:
            for position in earn.get("list") or []:
                quantity = _decimal(position.get("amount"))
                if quantity:
                    holdings.append(
                        Holding(str(position.get("coin")), "earn", quantity, "earn")
                    )
        return ExchangeRead(holdings=holdings, notes=notes)

    def server_time(self) -> str:
        payload = http.request(
            "GET", f"{self.base_url()}/v5/market/time", label=self.label
        )
        if not isinstance(payload, dict) or payload.get("retCode") not in (0, "0"):
            raise http.ReaderError(
                f"{self.label}: risposta inattesa.", code="invalid_data"
            )
        return "risponde"


# ------------------------------------------------------------------ OKX EEA

#: Codici di OKX sulla chiave: inesistente (anche se e' dell'host sbagliato),
#: firma, passphrase, permessi.
_OKX_AUTH = {"50100", "50101", "50102", "50103", "50104", "50105", "50111",
             "50112", "50113", "50114", "50119", "50120", "50121"}  # fmt: skip
_OKX_RATE = {"50011", "50061"}


class Okx(Exchange):
    id = "okx_eea"
    label = "OKX EEA"
    needs_passphrase = True

    def base_url(self) -> str:
        return settings.okx_api_url

    def _get(
        self, credentials: Credentials, path: str, params: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode(params or {})
        request_path = path + (f"?{query}" if query else "")
        now = datetime.now(UTC)
        stamp = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
        signature = base64.b64encode(
            hmac.new(
                credentials.api_secret.encode(),
                (stamp + "GET" + request_path).encode(),
                hashlib.sha256,
            ).digest()
        ).decode()
        payload = http.request(
            "GET",
            f"{self.base_url()}{request_path}",
            label=self.label,
            headers={
                "OK-ACCESS-KEY": credentials.api_key,
                "OK-ACCESS-SIGN": signature,
                "OK-ACCESS-TIMESTAMP": stamp,
                "OK-ACCESS-PASSPHRASE": credentials.passphrase or "",
            },
        )
        if not isinstance(payload, dict):
            raise http.ReaderError(
                f"{self.label} ha risposto con dati illeggibili.", code="invalid_data"
            )
        code = str(payload.get("code"))
        if code != "0":
            message = _clean_message(
                str(payload.get("msg") or "errore senza messaggio"), credentials
            )
            raise http.ReaderError(
                f"{self.label}: {message} (codice {code}).",
                code="authentication"
                if code in _OKX_AUTH
                else "rate_limit"
                if code in _OKX_RATE
                else "provider_error",
            )
        data = payload.get("data") or []
        return [row for row in data if isinstance(row, dict)]

    def key_info(self, credentials: Credentials) -> KeyInfo:
        rows = self._get(credentials, "/api/v5/account/config")
        if not rows:
            raise http.ReaderError(f"{self.label}: risposta vuota.", code="empty_data")
        config = rows[0]
        permissions = [p for p in str(config.get("perm") or "").split(",") if p]
        ips = [ip for ip in str(config.get("ip") or "").split(",") if ip]
        return KeyInfo(
            read_only=permissions == ["read_only"],
            permissions=permissions,
            ips=ips,
            # OKX non dichiara una scadenza: la chiave in sola lettura non scade.
            expires_at=None,
            label=config.get("label") or None,
        )

    def balances(self, credentials: Credentials) -> ExchangeRead:
        holdings: list[Holding] = []
        notes: list[str] = []
        for account in self._get(credentials, "/api/v5/account/balance"):
            for row in account.get("details") or []:
                quantity = _decimal(row.get("cashBal"))
                if _decimal(row.get("liab")) or _decimal(row.get("upl")):
                    notes.append(
                        f"{row.get('ccy')}: prestiti o posizioni aperte nel conto "
                        "di trading, fuori dallo spot e non contati."
                    )
                if quantity:
                    holdings.append(
                        Holding(str(row.get("ccy")), "available", quantity, "trading")
                    )
        for row in self._get(credentials, "/api/v5/asset/balances"):
            quantity = _decimal(row.get("bal"))
            if quantity:
                holdings.append(
                    Holding(str(row.get("ccy")), "available", quantity, "funding")
                )
        for row in self._get(credentials, "/api/v5/finance/savings/balance"):
            quantity = _decimal(row.get("amt"))
            if quantity:
                holdings.append(Holding(str(row.get("ccy")), "earn", quantity, "earn"))
        for order in self._get(
            credentials, "/api/v5/finance/staking-defi/orders-active"
        ):
            for row in order.get("investData") or []:
                quantity = _decimal(row.get("amt"))
                if quantity:
                    holdings.append(
                        Holding(str(row.get("ccy")), "locked", quantity, "staking")
                    )
        return ExchangeRead(holdings=holdings, notes=notes)

    def server_time(self) -> str:
        payload = http.request(
            "GET", f"{self.base_url()}/api/v5/public/time", label=self.label
        )
        if not isinstance(payload, dict) or str(payload.get("code")) != "0":
            raise http.ReaderError(
                f"{self.label}: risposta inattesa.", code="invalid_data"
            )
        return "risponde"


def _iso(value: Any) -> str:
    text = str(value)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    return moment.astimezone(UTC).isoformat()


EXCHANGES: dict[str, Exchange] = {e.id: e for e in (Bybit(), Okx())}
EXCHANGE_LABELS = {key: value.label for key, value in EXCHANGES.items()}


def exchange(exchange_id: str) -> Exchange:
    return EXCHANGES[exchange_id]
