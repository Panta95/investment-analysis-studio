"""CoinGecko: anagrafica, prezzo corrente e serie di controllo delle cripto.

Piano Demo (gratuito, con chiave): 365 giorni di storico giornaliero, oltre
risponde con un errore; 10.000 chiamate al mese. Ogni chiamata passa da
`_request`, l'unico punto che tocca la rete: i test e la prova E2E sostituiscono
quello.

Una convenzione sola per il giorno: la chiusura Yahoo del giorno D e' il prezzo
alle 24:00 UTC, cioe' il punto che CoinGecko data alle 00:00 di D+1. Qui i punti
si spostano indietro di un giorno, cosi' le due serie in cache si confrontano
giorno per giorno senza sembrare divergere nei giorni volatili.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import requests

from app.core.config import settings
from app.core.diagnostics import traced
from app.services.crypto.networks import PLATFORM_TO_NETWORK, normalize_contract
from app.services.network_env import provider_network_env
from app.services.provider_contract import ProviderFailure

PROVIDER = "coingecko"
#: Lo storico che il piano Demo concede: oltre risponde con l'errore 10012.
MAX_HISTORY_DAYS = 365
_TIMEOUT = 20
#: Un logo da 64 px pesa pochi KB: oltre e' qualcos'altro.
_MAX_LOGO_BYTES = 200_000
_LOGO_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


class CoinGeckoError(ProviderFailure):
    pass


def _headers() -> dict[str, str]:
    headers = {"accept": "application/json"}
    key = settings.coingecko_api_key
    if key:
        # Il piano a pagamento ha un altro host e un'altra intestazione.
        name = (
            "x-cg-pro-api-key"
            if "pro-api" in settings.coingecko_api_url
            else "x-cg-demo-api-key"
        )
        headers[name] = key
    return headers


def _request(path: str, params: dict[str, Any] | None = None) -> Any:
    """GET su CoinGecko; gli errori diventano ProviderFailure tipizzati."""
    url = f"{settings.coingecko_api_url}{path}"
    try:
        with provider_network_env():
            response = requests.get(
                url, params=params or {}, headers=_headers(), timeout=_TIMEOUT
            )
    except requests.Timeout as exc:
        raise CoinGeckoError(
            "CoinGecko non ha risposto in tempo.", code="timeout"
        ) from exc
    except requests.RequestException as exc:
        raise CoinGeckoError(
            "CoinGecko non raggiungibile: controlla la rete.", code="network"
        ) from exc
    if response.status_code == 429:
        raise CoinGeckoError(
            "CoinGecko: troppe richieste, riprova fra un minuto.", code="rate_limit"
        )
    if response.status_code in (401, 403):
        # Anche la richiesta di uno storico oltre i 365 giorni del piano Demo.
        raise CoinGeckoError(
            "CoinGecko ha rifiutato la richiesta: controlla COINGECKO_API_KEY "
            "e i limiti del piano.",
            code="authentication",
            http_status=response.status_code,
        )
    if response.status_code == 404:
        raise CoinGeckoError(
            "CoinGecko: asset non trovato.",
            code="not_found",
            http_status=response.status_code,
        )
    if response.status_code >= 400:
        raise CoinGeckoError(
            f"CoinGecko ha risposto con l'errore {response.status_code}.",
            code="provider_error",
            http_status=response.status_code,
        )
    try:
        return response.json()
    except ValueError as exc:
        raise CoinGeckoError(
            "CoinGecko ha risposto con dati illeggibili.", code="invalid_data"
        ) from exc


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


@traced(provider=PROVIDER)
def search(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Gli asset che rispondono a una ricerca, nell'ordine di CoinGecko
    (per capitalizzazione)."""
    cleaned = query.strip()
    if not cleaned:
        return []
    payload = _request("/search", {"query": cleaned})
    results: list[dict[str, Any]] = []
    for coin in (payload or {}).get("coins") or []:
        coin_id, name = _text(coin.get("id")), _text(coin.get("name"))
        if not coin_id or not name:
            continue
        rank = coin.get("market_cap_rank")
        results.append(
            {
                "coingecko_id": coin_id,
                "symbol": (_text(coin.get("symbol")) or coin_id).upper(),
                "name": name,
                "market_cap_rank": rank if isinstance(rank, int) else None,
            }
        )
        if len(results) >= limit:
            break
    return results


@traced(provider=PROVIDER)
def coin(coin_id: str) -> dict[str, Any]:
    """L'anagrafica di un asset: nome, simbolo, categorie, logo, catena."""
    payload = _request(
        f"/coins/{coin_id}",
        {
            "localization": "false",
            "tickers": "false",
            "market_data": "false",
            "community_data": "false",
            "developer_data": "false",
            "sparkline": "false",
        },
    )
    if not isinstance(payload, dict) or payload.get("id") != coin_id:
        raise CoinGeckoError(
            "CoinGecko ha restituito un asset diverso da quello chiesto.",
            code="invalid_data",
        )
    image = payload.get("image") or {}
    categories = payload.get("categories") or []
    return {
        "coingecko_id": coin_id,
        "symbol": (_text(payload.get("symbol")) or coin_id).upper(),
        "name": _text(payload.get("name")) or coin_id,
        "asset_platform_id": _text(payload.get("asset_platform_id")),
        "categories": [c for c in categories if isinstance(c, str)],
        "logo_url": _text(image.get("small")) if isinstance(image, dict) else None,
        "platforms": _platforms(payload.get("detail_platforms")),
    }


def _platforms(value: Any) -> list[dict[str, Any]]:
    """Dove vive l'asset, sulle reti che l'app legge: contratto e decimali.

    Il contratto di una rete EVM, il mint di Solana, la denominazione su una
    catena Cosmos (`uatom`, un hash IBC), nella forma in cui si salva.
    """
    rows: list[dict[str, Any]] = []
    if not isinstance(value, dict):
        return rows
    for platform, detail in value.items():
        network = PLATFORM_TO_NETWORK.get(platform)
        if network is None or not isinstance(detail, dict):
            continue
        contract = _text(detail.get("contract_address"))
        decimals = detail.get("decimal_place")
        if (
            not contract
            or not isinstance(decimals, int)
            or isinstance(decimals, bool)
            or not 0 <= decimals <= 36
        ):
            continue
        try:
            key = normalize_contract(network, contract)
        except ValueError:
            continue
        rows.append({"network": network, "contract": key, "decimals": decimals})
    return rows


@traced(provider=PROVIDER)
def coin_by_contract(platform: str, contract: str) -> str | None:
    """L'id CoinGecko di un contratto, o None se CoinGecko non lo conosce."""
    try:
        # Un mint di Solana distingue maiuscole e minuscole; un contratto EVM no.
        key = contract.lower() if contract.startswith("0x") else contract
        payload = _request(f"/coins/{platform}/contract/{key}")
    except CoinGeckoError as exc:
        if exc.error_code == "not_found":
            return None
        raise
    coin_id = _text(payload.get("id")) if isinstance(payload, dict) else None
    return coin_id


@traced(provider=PROVIDER)
def current_prices(coin_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Il prezzo di adesso in dollari, con l'istante a cui si riferisce."""
    if not coin_ids:
        return {}
    payload = _request(
        "/simple/price",
        {
            "ids": ",".join(sorted(set(coin_ids))),
            "vs_currencies": "usd",
            "include_last_updated_at": "true",
        },
    )
    fetched_at = datetime.now(UTC).isoformat()
    quotes: dict[str, dict[str, Any]] = {}
    for coin_id, values in (payload or {}).items():
        if not isinstance(values, dict):
            continue
        price = values.get("usd")
        if not isinstance(price, (int, float)) or isinstance(price, bool) or price <= 0:
            continue
        updated = values.get("last_updated_at")
        quoted_at = (
            datetime.fromtimestamp(updated, UTC).isoformat()
            if isinstance(updated, (int, float)) and not isinstance(updated, bool)
            else fetched_at
        )
        quotes[coin_id] = {
            "price": float(price),
            "currency": "USD",
            "quoted_at": min(quoted_at, fetched_at),
            "fetched_at": fetched_at,
        }
    return quotes


@traced(provider=PROVIDER)
def daily_closes(coin_id: str, days: int = MAX_HISTORY_DAYS) -> list[dict[str, Any]]:
    """Chiusure giornaliere in dollari, nella convenzione di Yahoo.

    Con interval=daily CoinGecko da' un punto alle 00:00 UTC di ogni giorno e,
    in fondo, il prezzo del momento: quello non e' una chiusura e si scarta.
    """
    days = max(1, min(int(days), MAX_HISTORY_DAYS))
    payload = _request(
        f"/coins/{coin_id}/market_chart",
        {"vs_currency": "usd", "days": str(days), "interval": "daily"},
    )
    return closes_from_market_chart(payload)


def closes_from_market_chart(payload: Any) -> list[dict[str, Any]]:
    fetched_at = datetime.now(UTC).isoformat()
    rows: dict[str, dict[str, Any]] = {}
    for point in (payload or {}).get("prices") or []:
        if not isinstance(point, list | tuple) or len(point) != 2:
            continue
        stamp, price = point
        if not isinstance(stamp, (int, float)) or isinstance(stamp, bool):
            continue
        moment = datetime.fromtimestamp(stamp / 1000, UTC)
        # Solo i punti di mezzanotte: il prezzo alle 00:00 di D+1 chiude D.
        if (moment.hour, moment.minute) != (0, 0):
            continue
        day = (moment.date() - timedelta(days=1)).isoformat()
        rows[day] = {"trade_date": day, "close": price, "fetched_at": fetched_at}
    return [rows[day] for day in sorted(rows)]


def download_logo(url: str) -> tuple[str, bytes] | None:
    """Il logo piccolo, scaricato una volta e poi servito dall'app.

    Solo dai server di CoinGecko e solo un'immagine piccola: l'URL arriva da
    una risposta esterna, e l'app non deve diventare un modo per scaricare
    altro. Un logo che non arriva non e' un errore: resta il simbolo.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (
        host == "coingecko.com" or host.endswith(".coingecko.com")
    ):
        return None
    try:
        with provider_network_env():
            response = requests.get(url, timeout=_TIMEOUT, stream=True)
            if response.status_code != 200:
                return None
            content_type = (
                response.headers.get("content-type", "").split(";")[0].strip().lower()
            )
            if content_type not in _LOGO_TYPES:
                return None
            data = b""
            for chunk in response.iter_content(16_384):
                data += chunk
                if len(data) > _MAX_LOGO_BYTES:
                    return None
    except requests.RequestException:
        return None
    return (content_type, data) if data else None
