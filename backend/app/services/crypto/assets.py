"""L'anagrafica degli asset, condivisa fra gli utenti con le cripto.

L'identita' di un asset e' l'id CoinGecko, mai il ticker: esistono piu' «LUNA»,
e l'11/11/2026 CoinGecko dava il simbolo GRAM all'id di TON. Lo aggiunge chi ha
le cripto abilitate; serie in uso e marcature fiscali le cambia solo
l'amministratore, perche' valgono per tutti.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.db import crypto as crypto_db
from app.db.cache import get_current_quote, get_latest_price
from app.services.crypto import checks, coingecko
from app.services.crypto import prices as crypto_prices
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.provider_contract import ProviderFailure

FIATS = {
    "EUR": {"symbol": "EUR", "name": "Euro", "aliases": ("eur", "euro")},
    "USD": {
        "symbol": "USD",
        "name": "Dollaro statunitense",
        "aliases": ("usd", "dollar", "dollaro"),
    },
}
#: Scarto massimo fra l'ultima chiusura Yahoo e il prezzo CoinGecko perche' il
#: ticker Yahoo si consideri lo stesso asset: i ticker si ripetono.
_YAHOO_MATCH = 0.10
#: Scarto entro cui un giorno di Yahoo e uno di CoinGecko sono lo stesso asset.
#: Largo apposta: un omonimo sta a ordini di grandezza (GRAM-USD a 0,003 $ contro
#: TON a 1,3 $), mentre CoinGecko ha sbagliato per mesi fino al 18% (wstETH,
#: CRO, OSMO nella prova del 10/11/2026). Lo scarto fine e' del controllo.
_YAHOO_AGREEMENT = 0.5
#: Reti EVM su cui un token di liquid staking vale ETH.
_ETH_PLATFORMS = {
    "ethereum",
    "arbitrum-one",
    "optimistic-ethereum",
    "base",
    "polygon-pos",
}


def _fiat_matches(query: str) -> list[dict[str, Any]]:
    text = query.strip().lower()
    if not text:
        return []
    return [
        {
            "coingecko_id": None,
            "fiat_currency": code,
            "symbol": fiat["symbol"],
            "name": fiat["name"],
            "market_cap_rank": None,
        }
        for code, fiat in FIATS.items()
        if any(
            alias.startswith(text) or text.startswith(alias)
            for alias in fiat["aliases"]
        )
    ]


def search(query: str) -> dict[str, Any]:
    """Risultati CoinGecko (e le valute), con l'asset gia' in anagrafica segnato."""
    cleaned = query.strip()
    if len(cleaned) < 2:
        return {"results": []}
    try:
        found = coingecko.search(cleaned, limit=10)
    except ProviderFailure as exc:
        raise ServiceError(f"Ricerca su CoinGecko non riuscita: {exc}") from exc
    results = []
    for item in [*_fiat_matches(cleaned), *found]:
        existing = (
            crypto_db.find_asset(coingecko_id=item["coingecko_id"])
            if item["coingecko_id"]
            else crypto_db.find_asset(fiat_currency=item["fiat_currency"])
        )
        results.append({**item, "asset_id": existing["id"] if existing else None})
    return {"results": results}


def _classify(info: dict[str, Any]) -> dict[str, Any]:
    """Tipo, ancoraggio, marcatura fiscale e riferimento, dalle categorie CoinGecko.

    Sono proposte: l'amministratore le corregge. «MiCA-Compliant Stablecoin» in
    euro e' il caso del token di moneta elettronica, tassato al 26% dal 2026.
    """
    categories = {c.lower() for c in info.get("categories") or []}
    platform = info.get("asset_platform_id")
    fields: dict[str, Any] = {"kind": "token" if platform else "coin", "anchor": None}
    if "stablecoins" in categories or any("stablecoin" in c for c in categories):
        fields["kind"] = "stablecoin"
        if "eur stablecoin" in categories:
            fields["anchor"] = "EUR"
        elif "usd stablecoin" in categories:
            fields["anchor"] = "USD"
        fields["emt_euro"] = (
            fields["anchor"] == "EUR" and "mica-compliant stablecoin" in categories
        )
    elif any("liquid staking" in c or "liquid staked" in c for c in categories):
        fields["kind"] = "liquid_staking"
        if platform in _ETH_PLATFORMS or "liquid staked eth" in categories:
            fields["reference_coingecko_id"] = "ethereum"
    return fields


def _yahoo_route(
    symbol: str, coingecko_id: str, reference_price: float | None
) -> str | None:
    """Il ticker Yahoo SYM-USD, se esiste e quota lo stesso asset.

    I ticker si ripetono e cambiano padrone: l'11/11/2026 Yahoo GRAM-USD era
    TON da luglio, e prima un altro token da 0,003 $. Per questo Yahoo diventa
    la serie in uso solo se, su tutto l'anno che CoinGecko concede, quota lo
    stesso asset: stesso ordine di grandezza quasi ogni giorno. Non si chiede
    che coincidano: quando non coincidono puo' sbagliare CoinGecko, ed e' il
    controllo incrociato a dirlo. Nel dubbio sull'identita' vince CoinGecko.
    """
    if reference_price is None:
        return None
    ticker = f"{symbol.upper()}-USD"
    today = crypto_prices.utc_today()
    try:
        payload = crypto_prices.yahoo_history(
            ticker, today - timedelta(days=coingecko.MAX_HISTORY_DAYS + 5), today
        )
    except ProviderFailure:
        return None
    yahoo = {
        str(r["trade_date"]): float(r["close"])
        for r in payload.prices
        if r.get("close")
    }
    if not yahoo:
        return None
    if abs(yahoo[max(yahoo)] / reference_price - 1) > _YAHOO_MATCH:
        return None
    try:
        reference = {
            str(r["trade_date"]): float(r["close"])
            for r in coingecko.daily_closes(coingecko_id)
            if r.get("close")
        }
    except ProviderFailure:
        reference = {}
    common = [day for day in reference if day in yahoo]
    if not common:
        return ticker
    agreeing = sum(
        1 for day in common if abs(yahoo[day] / reference[day] - 1) <= _YAHOO_AGREEMENT
    )
    # Yahoo deve coprire quasi tutto l'anno di CoinGecko, e coincidere.
    covered = len(common) >= 0.9 * len(reference)
    return ticker if covered and agreeing >= 0.95 * len(common) else None


def add(user_id: str, *, coingecko_id: str | None, fiat_currency: str | None) -> dict:
    """Aggiunge un asset e riempie i suoi prezzi; quello gia' presente si rende."""
    if fiat_currency:
        code = fiat_currency.upper()
        if code not in FIATS:
            raise ServiceError("Valute disponibili: euro e dollaro.")
        existing = crypto_db.find_asset(fiat_currency=code)
        if existing:
            return {"asset": existing, "created": False, "prices": None}
        asset = crypto_db.insert_asset(
            {
                "symbol": FIATS[code]["symbol"],
                "name": FIATS[code]["name"],
                "kind": "fiat",
                "fiat_currency": code,
                "anchor": code,
            },
            user_id,
        )
        return {"asset": asset, "created": True, "prices": None}
    if not coingecko_id:
        raise ServiceError("Scegli un asset dalla ricerca.")
    existing = crypto_db.find_asset(coingecko_id=coingecko_id)
    if existing:
        return {"asset": existing, "created": False, "prices": None}
    try:
        info = coingecko.coin(coingecko_id)
        quote = coingecko.current_prices([coingecko_id]).get(coingecko_id)
    except ProviderFailure as exc:
        raise ServiceError(f"CoinGecko non ha dato l'anagrafica: {exc}") from exc
    fields = _classify(info)
    ticker = _yahoo_route(
        info["symbol"], coingecko_id, quote["price"] if quote else None
    )
    if ticker:
        fields.update(price_provider="yahoo", price_symbol=ticker)
    else:
        fields.update(price_provider="coingecko", price_symbol=coingecko_id)
    asset = crypto_db.insert_asset(
        {
            "symbol": info["symbol"],
            "name": info["name"],
            "coingecko_id": coingecko_id,
            **fields,
        },
        user_id,
    )
    crypto_db.save_contracts(
        asset["id"], info.get("platforms") or [], source="coingecko"
    )
    if info.get("logo_url"):
        logo = coingecko.download_logo(str(info["logo_url"]))
        if logo:
            crypto_db.save_logo(asset["id"], *logo)
    report = crypto_prices.refresh([asset["id"]], full=True)
    return {
        "asset": crypto_db.get_asset(asset["id"]),
        "created": True,
        "prices": report,
    }


def require(asset_id: str) -> dict[str, Any]:
    asset = crypto_db.get_asset(asset_id)
    if asset is None:
        raise NotFoundError("Asset non trovato nell'anagrafica.")
    return asset


def update(asset_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Le modifiche dell'amministratore: serie in uso, tipo, marcature."""
    asset = require(asset_id)
    fields: dict[str, Any] = {}
    for key in (
        "name",
        "kind",
        "anchor",
        "emt_euro",
        "reference_coingecko_id",
    ):
        if key in changes:
            fields[key] = changes[key]
    if "swap_relevant_from" in changes:
        day = changes["swap_relevant_from"]
        fields["swap_relevant_from"] = (
            day.isoformat()
            if hasattr(day, "isoformat")
            else (str(day) if day else None)
        )
    if "underlying_asset_id" in changes:
        fields["underlying_asset_id"] = _underlying(
            asset, changes["underlying_asset_id"] or None
        )
    if fields.get("kind") == "fiat" or (asset["kind"] == "fiat" and "kind" in fields):
        raise ServiceError(
            "Una valuta resta una valuta: aggiungi l'asset dalla ricerca."
        )
    if "price_provider" in changes:
        provider = changes["price_provider"]
        if asset["kind"] == "fiat":
            raise ServiceError("Una valuta non ha una serie di prezzi.")
        if provider == "coingecko":
            if not asset.get("coingecko_id"):
                raise ServiceError("L'asset non è su CoinGecko.")
            symbol = asset["coingecko_id"]
        elif provider == "manual":
            symbol = crypto_prices.manual_symbol(asset_id)
        elif provider == "yahoo":
            symbol = (
                (changes.get("price_symbol") or asset.get("price_symbol") or "")
                .strip()
                .upper()
            )
            if asset.get("price_provider") != "yahoo" and not changes.get(
                "price_symbol"
            ):
                symbol = f"{asset['symbol'].upper()}-USD"
            if not symbol:
                raise ServiceError("Indica il ticker Yahoo, per esempio BTC-USD.")
        else:
            raise ServiceError("Serie non riconosciuta.")
        fields.update(price_provider=provider, price_symbol=symbol)
        # Una serie nuova ha un controllo nuovo.
        fields["check_reviewed_through"] = None
    updated = crypto_db.update_asset(asset_id, fields)
    if updated is None:  # pragma: no cover - difesa
        raise NotFoundError("Asset non trovato nell'anagrafica.")
    return updated


def _underlying(asset: dict[str, Any], base_id: str | None) -> str | None:
    """La moneta base con cui l'asset si somma nella Panoramica.

    Un solo livello: la base non si aggrega a sua volta, e un asset che fa da
    base per altri non puo' aggregarsi. Serve solo a raggruppare.
    """
    if base_id is None:
        return None
    if asset["kind"] == "fiat":
        raise ServiceError("Una valuta non si aggrega con altri asset.")
    if base_id == asset["id"]:
        raise ServiceError("Un asset non si aggrega con sé stesso.")
    base = crypto_db.get_asset(base_id)
    if base is None:
        raise NotFoundError("Asset base non trovato nell'anagrafica.")
    if base["kind"] == "fiat":
        raise ServiceError("La base deve essere una cripto, non una valuta.")
    if base.get("underlying_asset_id"):
        raise ServiceError(
            f"{base['symbol']} si aggrega già con un altro asset: scegli quello."
        )
    followers = [
        other["symbol"]
        for other in crypto_db.list_assets()
        if other.get("underlying_asset_id") == asset["id"]
    ]
    if followers:
        raise ServiceError(
            f"{asset['symbol']} fa da base per {', '.join(followers)}:"
            " non può aggregarsi a sua volta."
        )
    return base_id


def delete(asset_id: str) -> None:
    require(asset_id)
    if crypto_db.asset_in_use(asset_id):
        raise ConflictError(
            "L'asset ha dei saldi, anche passati: toglilo prima dalle venue.",
            code="crypto_asset_in_use",
        )
    crypto_db.delete_asset(asset_id)


def review(asset_id: str) -> dict[str, Any]:
    asset = require(asset_id)
    checks.mark_reviewed(asset)
    return require(asset_id)


def describe(asset: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    """L'asset con la sua serie, il controllo e l'ultimo prezzo, per le tabelle."""
    used, checking = crypto_prices.in_use(asset), crypto_prices.control(asset)
    last_close = get_latest_price(used.provider, used.symbol) if used else None
    quote = (
        get_current_quote("coingecko", str(asset["coingecko_id"]))
        if asset.get("coingecko_id")
        else None
    )
    return {
        **asset,
        "contracts": [_contract(r) for r in crypto_db.list_contracts(asset["id"])],
        "series": {
            "provider": used.provider,
            "symbol": used.symbol,
            "label": used.label,
        }
        if used
        else None,
        "control_series": {
            "provider": checking.provider,
            "symbol": checking.symbol,
            "label": checking.label,
        }
        if checking
        else None,
        "last_close": float(last_close["price"]) if last_close else None,
        "last_close_date": str(last_close["trade_date"]) if last_close else None,
        "current_price": float(quote["price"]) if quote else None,
        "current_at": quote.get("quoted_at") if quote else None,
        "check": checks.compare(asset, detail=detail),
        "archive": crypto_prices.archive_summary(asset),
    }


def list_described() -> list[dict[str, Any]]:
    return [describe(asset) for asset in crypto_db.list_assets()]


def _contract(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "network": row["network"],
        "contract": row["contract"],
        "decimals": row["decimals"],
        "source": row["source"],
    }


def ensure_contracts(*, force: bool = False) -> int:
    """I contratti degli asset aggiunti prima che l'app li leggesse (giro C1).

    Una chiamata a CoinGecko per asset, una volta sola: dopo resta la data in
    `contracts_checked_at`. Un errore lascia l'asset da riprovare.
    """
    added = 0
    for asset in crypto_db.list_assets():
        if not asset.get("coingecko_id") or (
            asset.get("contracts_checked_at") and not force
        ):
            continue
        try:
            info = coingecko.coin(str(asset["coingecko_id"]))
        except ProviderFailure:
            continue
        added += crypto_db.save_contracts(
            asset["id"], info.get("platforms") or [], source="coingecko"
        )
    return added
