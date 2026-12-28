"""I prezzi di un asset: la serie in uso, quella di controllo, il prezzo di adesso.

Tutto in dollari, nella cache prezzi esistente sotto (fornitore, simbolo):

- serie in uso: Yahoo (BTC-USD) per predefinito, CoinGecko se Yahoo non copre
  l'asset, oppure un CSV caricato a mano (fornitore 'manual', simbolo
  'crypto:<id>');
- serie di controllo: CoinGecko, gli ultimi 365 giorni, quando la serie in uso
  e' un'altra;
- prezzo corrente: CoinGecko, una chiamata per tutti gli asset;
- prezzi d'archivio: quelli dell'Excel (fornitore 'excel', simbolo
  'crypto:<id>'), caricati con l'import del registro. Valgono solo per il
  valore di un giorno e solo prima dell'inizio della serie in uso, mai sopra
  Yahoo e mai per un rendimento (docs/technical/cripto.md §8.4).

Si scarica solo su richiesta esplicita (S10): il resto legge la cache.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.core.diagnostics import diagnostics
from app.db import crypto as crypto_db
from app.db.cache import get_latest_price, get_price_coverage, get_valuation_prices
from app.services import fx
from app.services.crypto import coingecko
from app.services.download_activity import download_activity
from app.services.errors import NotFoundError, ServiceError
from app.services.network_env import provider_network_env
from app.services.price_csv import parse_price_csv
from app.services.price_ingestion import persist_history, persist_quote, price_attempt
from app.services.price_validation import validation_details
from app.services.provider_contract import ProviderFailure, provider_error_code
from app.services.providers import YahooCryptoProvider

MANUAL_PREFIX = "crypto:"
#: I prezzi dell'Excel, conservati per intero e usati solo dove manca la serie.
ARCHIVE_PROVIDER = "excel"
#: Yahoo quota le cripto dal 2014; prima non c'e' niente da chiedere.
_YAHOO_START = date(2010, 1, 1)
#: Quanto si riscarica all'indietro in un aggiornamento: l'ultima chiusura puo'
#: essere stata scritta mentre la fonte la correggeva ancora.
_OVERLAP_DAYS = 3


@dataclass(frozen=True)
class Series:
    provider: str
    symbol: str

    @property
    def label(self) -> str:
        return {
            "yahoo": "Yahoo",
            "coingecko": "CoinGecko",
            "manual": "CSV",
            ARCHIVE_PROVIDER: "Excel",
        }.get(self.provider, self.provider)


def utc_today() -> date:
    return datetime.now(UTC).date()


def manual_symbol(asset_id: str) -> str:
    return f"{MANUAL_PREFIX}{asset_id}"


def in_use(asset: dict[str, Any]) -> Series | None:
    """La serie che valorizza l'asset; None per le valute e per chi non ne ha."""
    provider, symbol = asset.get("price_provider"), asset.get("price_symbol")
    if not provider or not symbol:
        return None
    return Series(str(provider), str(symbol))


def control(asset: dict[str, Any]) -> Series | None:
    """CoinGecko, quando la serie in uso e' un'altra."""
    coingecko_id = asset.get("coingecko_id")
    current = in_use(asset)
    if not coingecko_id or (current and current.provider == "coingecko"):
        return None
    return Series("coingecko", str(coingecko_id))


def archive(asset: dict[str, Any]) -> Series:
    """I prezzi dell'Excel dell'asset, che ci siano o no."""
    return Series(ARCHIVE_PROVIDER, manual_symbol(str(asset["id"])))


def _archive_until(asset: dict[str, Any]) -> date | None:
    """Fino a che giorno (escluso) valgono i prezzi d'archivio; None se mai.

    Prima del primo prezzo della serie in uso, o sempre se la serie non c'e'
    o e' vuota. Mai sopra Yahoo, che ha tutta la storia e una qualita' che
    l'Excel (CoinGecko) non ha.
    """
    if asset.get("kind") == "fiat":
        return None
    series = in_use(asset)
    if series is not None and series.provider == "yahoo":
        return None
    if series is None:
        return date.max
    first = get_price_coverage(series.provider, series.symbol).get("min_date")
    return date.fromisoformat(str(first)) if first else date.max


#: Quanti giorni un prezzo d'archivio vale anche per i giorni seguenti senza
#: prezzo: l'Excel smette di quotare una moneta quando la si vende, e il suo
#: ultimo prezzo non e' quello di mesi dopo.
ARCHIVE_CARRY_DAYS = 7


def _closes(
    asset: dict[str, Any], start: date, end: date
) -> dict[date, tuple[float, bool]]:
    """Giorno -> (chiusura in dollari, d'archivio), solo i giorni con un prezzo."""
    closes: dict[date, tuple[float, bool]] = {}
    until = _archive_until(asset)
    if until is not None and start < until:
        old = archive(asset)
        for row in get_valuation_prices(
            old.provider, old.symbol, start, min(end, until - timedelta(days=1))
        ):
            if row.get("price"):
                closes[date.fromisoformat(str(row["date"]))] = (
                    float(row["price"]),
                    True,
                )
    series = in_use(asset)
    if series is not None:
        for row in get_valuation_prices(series.provider, series.symbol, start, end):
            if row.get("price"):
                closes[date.fromisoformat(str(row["date"]))] = (
                    float(row["price"]),
                    False,
                )
    return dict(sorted(closes.items()))


def known_usd_closes(
    asset: dict[str, Any], start: date, end: date
) -> dict[date, float]:
    """Le chiusure in dollari note fra due giorni: serie in uso, poi archivio.

    Solo i giorni con un prezzo, senza riportare in avanti.
    """
    return {day: price for day, (price, _) in _closes(asset, start, end).items()}


def _latest(asset: dict[str, Any], until: date) -> tuple[date, float, bool] | None:
    series = in_use(asset)
    if series is not None:
        row = get_latest_price(series.provider, series.symbol, until=until)
        if row and row.get("price"):
            return (
                date.fromisoformat(str(row["trade_date"])),
                float(row["price"]),
                False,
            )
    limit = _archive_until(asset)
    if limit is None:
        return None
    old = archive(asset)
    row = get_latest_price(
        old.provider, old.symbol, until=min(until, limit - timedelta(days=1))
    )
    if row and row.get("price"):
        return date.fromisoformat(str(row["trade_date"])), float(row["price"]), True
    return None


def latest_usd_close(asset: dict[str, Any], until: date) -> tuple[date, float] | None:
    """L'ultima chiusura in dollari fino a un giorno, d'archivio se serve."""
    found = _latest(asset, until)
    if found is None:
        return None
    day, price, from_archive = found
    if from_archive and (until - day).days > ARCHIVE_CARRY_DAYS:
        return None
    return day, price


def daily_usd_closes(
    asset: dict[str, Any], start: date, end: date
) -> dict[date, float]:
    """La chiusura in dollari di ogni giorno, riportata in avanti se manca.

    L'ultima nota vale per i giorni senza chiusura, anche prima di `start`; un
    prezzo d'archivio solo per ARCHIVE_CARRY_DAYS giorni. Prima della prima
    chiusura il giorno manca.
    """
    seed = _latest(asset, start - timedelta(days=1))
    known = _closes(asset, start, end)
    last = seed
    out: dict[date, float] = {}
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day in known:
            last = (day, *known[day])
        if last is None:
            continue
        if last[2] and (day - last[0]).days > ARCHIVE_CARRY_DAYS:
            continue
        out[day] = last[1]
    return out


def _same_coverage(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return all(
        left.get(k) == right.get(k) for k in ("min_date", "max_date", "row_count")
    )


def archive_summary(asset: dict[str, Any]) -> dict[str, Any] | None:
    """Copertura dei prezzi dell'Excel e dove valgono, per la pagina dell'asset."""
    if asset.get("kind") == "fiat":
        return None
    old = archive(asset)
    coverage = get_price_coverage(old.provider, old.symbol)
    if not coverage.get("row_count"):
        return None
    until = _archive_until(asset)
    series = in_use(asset)
    if until is None:
        use = "unused"
    elif until == date.max:
        use = "all"
    elif (
        series is not None
        and series.provider == "manual"
        and _same_coverage(coverage, get_price_coverage(series.provider, series.symbol))
    ):
        # La serie in uso e' la copia dei prezzi dell'Excel fatta all'import.
        use = "series"
    else:
        use = "before"
    return {
        "first_date": coverage.get("min_date"),
        "last_date": coverage.get("max_date"),
        "rows": int(coverage.get("row_count") or 0),
        "use": use,
        "until": until.isoformat() if until not in (None, date.max) else None,
    }


def yahoo_history(symbol: str, start: date, end: date):
    """Lo storico Yahoo di una cripto; la prova E2E sostituisce questa funzione."""
    with provider_network_env():
        return YahooCryptoProvider().download_history(symbol, start, end, 0)


# ------------------------------------------------------------------ download


def _up_to_date(series: Series, force: bool) -> bool:
    """La serie arriva gia' a ieri, l'ultimo giorno UTC chiuso."""
    if force:
        return False
    last = get_price_coverage(series.provider, series.symbol).get("max_date")
    return bool(last) and str(last) >= (utc_today() - timedelta(days=1)).isoformat()


def _download_yahoo(asset: dict[str, Any], series: Series, full: bool) -> dict:
    coverage = get_price_coverage(series.provider, series.symbol)
    end = utc_today()
    start = _YAHOO_START
    if coverage.get("max_date") and not full:
        start = date.fromisoformat(str(coverage["max_date"])) - timedelta(
            days=_OVERLAP_DAYS
        )
    payload = yahoo_history(series.symbol, start, end)
    return _persist(series, payload.metadata, list(payload.prices), coverage)


def _download_coingecko(asset: dict[str, Any], series: Series, full: bool) -> dict:
    coverage = get_price_coverage(series.provider, series.symbol)
    days = coingecko.MAX_HISTORY_DAYS
    if coverage.get("max_date") and not full:
        missing = (utc_today() - date.fromisoformat(str(coverage["max_date"]))).days
        days = min(days, missing + _OVERLAP_DAYS)
    rows = coingecko.daily_closes(series.symbol, days)
    metadata = {
        "provider": "coingecko",
        "symbol": series.symbol,
        "display_name": asset.get("name"),
        "currency": "USD",
        "quote_type": "CRYPTOCURRENCY",
        "source_timezone": "UTC",
    }
    return _persist(series, metadata, rows, coverage)


def _persist(series: Series, metadata: dict, rows: list, before: dict) -> dict:
    validation = persist_history(
        series.provider, series.symbol, metadata, rows, expected={"currency": "USD"}
    )
    after = get_price_coverage(series.provider, series.symbol)
    new_rows = max(
        int(after.get("row_count") or 0) - int(before.get("row_count") or 0), 0
    )
    return {
        "status": "updated"
        if new_rows or after.get("max_date") != before.get("max_date")
        else "unchanged",
        "new_rows": new_rows,
        "first_date": after.get("min_date"),
        "last_date": after.get("max_date"),
        "warnings": validation.warnings,
    }


def _refresh_series(
    asset: dict[str, Any], series: Series, role: str, *, full: bool, force: bool
) -> dict:
    result = {"provider": series.provider, "symbol": series.symbol, "role": role}
    if series.provider == "manual":
        coverage = get_price_coverage(series.provider, series.symbol)
        return {
            **result,
            "status": "skipped",
            "last_date": coverage.get("max_date"),
            "message": "Prezzi da CSV: si aggiornano caricando un file.",
        }
    if not full and _up_to_date(series, force):
        coverage = get_price_coverage(series.provider, series.symbol)
        return {
            **result,
            "status": "skipped",
            "last_date": coverage.get("max_date"),
            "message": f"Già aggiornata al {coverage.get('max_date')}.",
        }
    try:
        with (
            download_activity.track("crypto", label=asset["symbol"]),
            price_attempt(series.provider, series.symbol),
        ):
            if series.provider == "yahoo":
                outcome = _download_yahoo(asset, series, full)
            else:
                outcome = _download_coingecko(asset, series, full)
    except ProviderFailure as exc:
        diagnostics.emit(
            "provider.failed",
            level="WARNING",
            provider=series.provider,
            symbol=series.symbol,
            exc=exc,
        )
        return {
            **result,
            "status": "error",
            "error_code": provider_error_code(exc),
            "message": str(exc),
            **{k: v for k, v in validation_details(exc).items() if k == "validation"},
        }
    return {**result, **outcome}


def refresh_quotes(assets: list[dict[str, Any]]) -> dict:
    """Il prezzo di adesso di tutti gli asset con un id CoinGecko, in una chiamata."""
    ids = sorted({str(a["coingecko_id"]) for a in assets if a.get("coingecko_id")})
    if not ids:
        return {"status": "skipped", "count": 0}
    try:
        with download_activity.track("quotes", label="CoinGecko"):
            quotes = coingecko.current_prices(ids)
    except ProviderFailure as exc:
        return {
            "status": "error",
            "error_code": provider_error_code(exc),
            "message": str(exc),
            "count": 0,
        }
    saved = 0
    for coin_id, quote in quotes.items():
        try:
            persist_quote("coingecko", coin_id, quote, expected={"currency": "USD"})
            saved += 1
        except ProviderFailure:
            continue
    missing = [coin_id for coin_id in ids if coin_id not in quotes]
    return {
        "status": "updated" if saved else "error",
        "count": saved,
        "missing": missing,
        "message": None
        if not missing
        else f"Nessun prezzo corrente per {len(missing)} asset.",
    }


def refresh(
    asset_ids: list[str] | None = None, *, full: bool = False, force: bool = False
) -> dict:
    """Aggiorna serie in uso, serie di controllo, prezzi correnti e cambio USD.

    `full` riscarica tutta la storia disponibile (primo riempimento); `force`
    richiede anche le serie gia' arrivate a ieri.
    """
    registry = crypto_db.list_assets()
    if asset_ids is not None:
        wanted = set(asset_ids)
        unknown = wanted - {a["id"] for a in registry}
        if unknown:
            raise NotFoundError("Asset non trovato nell'anagrafica.")
        assets = [a for a in registry if a["id"] in wanted]
    else:
        assets = registry
    priced = [a for a in assets if a["kind"] != "fiat"]
    plans = [
        (asset, series, role)
        for asset in priced
        for series, role in ((in_use(asset), "in_use"), (control(asset), "control"))
        if series is not None
    ]
    results: dict[str, dict[str, Any]] = {
        asset["id"]: {"asset_id": asset["id"], "symbol": asset["symbol"], "series": []}
        for asset in priced
    }
    with download_activity.batch(len(plans) + 2) as step:
        for asset, series, role in plans:
            results[asset["id"]]["series"].append(
                _refresh_series(asset, series, role, full=full, force=force)
            )
            step()
        quotes = refresh_quotes(priced)
        step()
        fx_result = _refresh_usd()
        step()
    return {
        "assets": list(results.values()),
        "quotes": quotes,
        "fx": fx_result,
    }


def _refresh_usd() -> dict:
    try:
        rows = fx.refresh_rates(["USD"])
    except fx.FxError as exc:
        return {"status": "error", "message": str(exc)}
    row = rows[0] if rows else {}
    return {
        "status": row.get("status", "skipped"),
        "rate": row.get("rate"),
        "rate_date": row.get("rate_date"),
        "message": row.get("message"),
    }


# ------------------------------------------------------------------ CSV


def import_csv(asset_id: str, text: str, *, apply: bool) -> dict:
    """Prezzi in dollari da un CSV, come serie 'manual' dell'asset.

    Senza `apply` e' solo l'anteprima. Un asset senza serie in uso riceve
    questa; altrimenti la serie resta quella scelta, e il CSV si attiva
    cambiandola.
    """
    asset = crypto_db.get_asset(asset_id)
    if asset is None:
        raise NotFoundError("Asset non trovato nell'anagrafica.")
    if asset["kind"] == "fiat":
        raise ServiceError("Una valuta non ha bisogno di prezzi.")
    parsed = parse_price_csv(text, today=utc_today())
    summary = {
        "rows": len(parsed.rows),
        "first_date": parsed.first_date,
        "last_date": parsed.last_date,
        "last_price": parsed.rows[-1]["close"] if parsed.rows else None,
        "errors": parsed.errors[:20],
        "error_count": len(parsed.errors),
        "skipped_header": parsed.skipped_header,
        "applied": False,
    }
    if not apply:
        return summary
    if parsed.errors or not parsed.rows:
        raise ServiceError(
            "Il file ha righe non valide: correggile e ricaricalo. "
            + "; ".join(parsed.errors[:3])
        )
    symbol = manual_symbol(asset_id)
    now = datetime.now(UTC).isoformat()
    with price_attempt("manual", symbol):
        persist_history(
            "manual",
            symbol,
            {
                "provider": "manual",
                "symbol": symbol,
                "display_name": asset["name"],
                "currency": "USD",
                "quote_type": "CRYPTOCURRENCY",
            },
            [{**row, "fetched_at": now} for row in parsed.rows],
            expected={"currency": "USD"},
        )
    if in_use(asset) is None:
        crypto_db.update_asset(
            asset_id, {"price_provider": "manual", "price_symbol": symbol}
        )
    return {**summary, "applied": True}


# ------------------------------------------------------------------ archivio


def store_archive(asset: dict[str, Any], points: list[tuple[str, float]]) -> dict:
    """Salva i prezzi dell'Excel (in euro) come archivio dell'asset, in dollari.

    Il cambio e' quello dello stesso giorno, lo stesso che li rilegge in euro:
    il giro torna all'euro di partenza. Un giorno senza cambio resta fuori.
    Un asset senza serie in uso prende come serie una copia dell'archivio,
    di fonte 'manual' come i prezzi da CSV; una serie che c'e' non si tocca.
    """
    if asset["kind"] == "fiat":
        return {"status": "skipped", "rows": 0, "reason": "fiat"}
    clean = sorted(
        (date.fromisoformat(day), float(value))
        for day, value in points
        if value is not None and float(value) > 0
    )
    if not clean:
        return {"status": "skipped", "rows": 0, "reason": "empty"}
    today = utc_today()
    clean = [(day, value) for day, value in clean if day < today]
    rates = fx.get_rate_series("USD", clean[0][0], clean[-1][0]) if clean else {}
    now = datetime.now(UTC).isoformat()
    rows = [
        {"trade_date": day.isoformat(), "close": value / rates[day], "fetched_at": now}
        for day, value in clean
        if rates.get(day)
    ]
    missing_fx = len(clean) - len(rows)
    if not rows:
        return {"status": "skipped", "rows": 0, "reason": "fx_missing"}
    target = archive(asset)
    metadata = {
        "provider": target.provider,
        "symbol": target.symbol,
        "display_name": f"{asset['name']} · prezzi dell'Excel",
        "currency": "USD",
        "quote_type": "CRYPTOCURRENCY",
    }
    with price_attempt(target.provider, target.symbol):
        persist_history(
            target.provider, target.symbol, metadata, rows, expected={"currency": "USD"}
        )
    adopted = False
    if in_use(asset) is None:
        series = Series("manual", manual_symbol(str(asset["id"])))
        with price_attempt(series.provider, series.symbol):
            persist_history(
                series.provider,
                series.symbol,
                {**metadata, "provider": series.provider, "symbol": series.symbol},
                rows,
                expected={"currency": "USD"},
            )
        crypto_db.update_asset(
            str(asset["id"]),
            {"price_provider": series.provider, "price_symbol": series.symbol},
        )
        adopted = True
    return {
        "status": "saved",
        "rows": len(rows),
        "missing_fx": missing_fx,
        "first_date": rows[0]["trade_date"],
        "last_date": rows[-1]["trade_date"],
        "adopted": adopted,
    }


def archive_points_eur(asset: dict[str, Any]) -> list[tuple[str, float]]:
    """L'archivio riportato in euro con il cambio del giorno, per l'esportazione."""
    old = archive(asset)
    coverage = get_price_coverage(old.provider, old.symbol)
    if not coverage.get("row_count"):
        return []
    start = date.fromisoformat(str(coverage["min_date"]))
    end = date.fromisoformat(str(coverage["max_date"]))
    rates = fx.get_rate_series("USD", start, end)
    return [
        (str(row["date"]), float(f"{float(row['price']) * rates[day]:.12g}"))
        for row in get_valuation_prices(old.provider, old.symbol, start, end)
        if row.get("price") and rates.get(day := date.fromisoformat(str(row["date"])))
    ]
