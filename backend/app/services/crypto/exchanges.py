"""Exchange: venue i cui saldi si leggono con una chiave API in sola lettura.

- **Collegare** un exchange chiede all'exchange cosa puo' fare la chiave e la
  rifiuta se non e' in sola lettura (scelta S5): niente si salva, e il
  messaggio dice quali permessi togliere. La chiave accettata si cifra
  (secrets.py) e non si rivede: si mostra solo l'inizio e la fine.
- **Leggere** somma i conti dello spot (unificato o di trading, e Funding) per
  ticker e comparto e scrive la fotografia del giorno, come per un wallet. Un
  exchange che non risponde e' un errore della lettura: la fotografia
  precedente resta e invecchia.
- **Riconoscere un ticker**: gli exchange nominano gli asset con un ticker, che
  non e' un'identita' (esistono piu' «LUNA»). Vale, nell'ordine: l'alias
  (fonte, ticker) scelto da un utente; le valute EUR e USD; il simbolo, se uno
  solo in anagrafica lo porta. Altrimenti il saldo resta fuori dal valore, con
  il ticker come chiave grezza, fra quelli da riconoscere in «Verifiche».
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.core.diagnostics import diagnostics
from app.db import crypto as crypto_db
from app.db.timestamps import utc_now_iso
from app.services.crypto import assets as crypto_assets
from app.services.crypto import secrets
from app.services.crypto.prices import utc_today
from app.services.crypto.readers import exchanges as readers
from app.services.crypto.venues import format_quantity
from app.services.download_activity import download_activity
from app.services.errors import NotFoundError, ServiceError
from app.services.provider_contract import ProviderFailure, provider_error_code

#: Quanti giorni prima della scadenza la chiave entra fra le cose da fare.
EXPIRY_WARNING_DAYS = 14
_FIATS = {"EUR", "USD"}
#: Errori che passano da soli: la lettura si ritenta. Una chiave rifiutata no.
TRANSIENT = {"network", "timeout", "rate_limit", "provider_error"}


def _credentials(payload: dict[str, Any], exchange: readers.Exchange):
    api_key = str(payload.get("api_key") or "").strip()
    api_secret = str(payload.get("api_secret") or "").strip()
    passphrase = str(payload.get("passphrase") or "").strip() or None
    if not api_key or not api_secret:
        raise ServiceError("Incolla la chiave API e il suo segreto.")
    if exchange.needs_passphrase and not passphrase:
        raise ServiceError(
            f"{exchange.label} firma con una passphrase: quella scelta creando la chiave."
        )
    return readers.Credentials(api_key, api_secret, passphrase)


def _exchange(exchange_id: str) -> readers.Exchange:
    if exchange_id not in readers.EXCHANGES:
        raise ServiceError("Exchange non gestito: Bybit EU o OKX EEA.")
    return readers.exchange(exchange_id)


def _checked_key(
    exchange: readers.Exchange, credentials: readers.Credentials
) -> readers.KeyInfo:
    """Cosa dice l'exchange della chiave; rifiutata se non e' in sola lettura."""
    secrets.seal({})  # prima la chiave maestra: senza, inutile chiamare l'exchange
    try:
        info = exchange.key_info(credentials)
    except ProviderFailure as exc:
        if provider_error_code(exc) == "authentication":
            raise ServiceError(
                f"{exchange.label} non riconosce la chiave: {exc} Controlla di aver "
                "copiato chiave, segreto e passphrase della chiave appena creata."
            ) from exc
        raise ServiceError(f"{exchange.label} non ha risposto: {exc}") from exc
    if not info.read_only:
        granted = ", ".join(info.permissions) or "non dichiarati"
        raise ServiceError(
            f"La chiave di {exchange.label} non è in sola lettura (permessi: {granted}). "
            "L'app accetta solo chiavi che non possono fare trading né prelievi: "
            "creane una nuova con il solo permesso di lettura."
        )
    return info


def _store(
    user_id: str,
    venue_id: str,
    exchange: readers.Exchange,
    credentials: readers.Credentials,
    info: readers.KeyInfo,
) -> None:
    crypto_db.save_credential(
        user_id,
        venue_id,
        exchange=exchange.id,
        secret_box=secrets.seal(
            {
                "api_key": credentials.api_key,
                "api_secret": credentials.api_secret,
                "passphrase": credentials.passphrase,
            }
        ),
        key_hint=secrets.hint(credentials.api_key),
        read_only=info.read_only,
        permissions=info.permissions,
        ips=info.ips,
        expires_at=info.expires_at,
        key_label=info.label,
    )


def connect(user_id: str, payload: dict[str, Any], name: str, note: str | None):
    """Crea la venue di un exchange con la sua chiave, se e' in sola lettura."""
    exchange = _exchange(str(payload.get("exchange") or ""))
    credentials = _credentials(payload.get("credentials") or {}, exchange)
    info = _checked_key(exchange, credentials)
    venue = crypto_db.insert_venue(
        user_id,
        {
            "name": name,
            "kind": "exchange",
            "custody": "platform",
            "exchange": exchange.id,
            "note": note,
        },
    )
    try:
        _store(user_id, venue["id"], exchange, credentials, info)
    except Exception:
        crypto_db.delete_venue(user_id, venue["id"])
        raise
    return venue


def replace_key(user_id: str, venue_id: str, payload: dict[str, Any]) -> None:
    """Una chiave nuova per lo stesso exchange: per il rinnovo, o se l'altra si e' persa."""
    venue = crypto_db.get_venue(user_id, venue_id)
    if venue is None:
        raise NotFoundError("Venue non trovata.")
    if venue["kind"] != "exchange":
        raise ServiceError("Solo un exchange ha una chiave API.")
    exchange = _exchange(str(venue["exchange"]))
    credentials = _credentials(payload, exchange)
    info = _checked_key(exchange, credentials)
    _store(user_id, venue_id, exchange, credentials, info)


# ------------------------------------------------------------------ lettura


def read_venue(user_id: str, venue: dict[str, Any]) -> dict[str, Any]:
    """Legge i saldi di un exchange e salva la fotografia del giorno."""
    outcome: dict[str, Any] = {
        "venue_id": venue["id"],
        "address_id": None,
        "network": None,
        "exchange": venue.get("exchange"),
    }
    credential = crypto_db.get_credential(user_id, venue["id"])
    if credential is None:
        message = "Manca la chiave API: collegala da «Wallet ed exchange»."
        return {
            **outcome,
            "status": "error",
            "error_code": "authentication",
            "message": message,
        }
    exchange = _exchange(credential["exchange"])
    try:
        values = secrets.unseal(credential["secret_box"])
    except ServiceError as exc:
        crypto_db.save_exchange_read(
            venue["id"], ok=False, error_code="authentication", message=str(exc)
        )
        return {
            **outcome,
            "status": "error",
            "error_code": "authentication",
            "message": str(exc),
        }
    credentials = readers.Credentials(
        values["api_key"], values["api_secret"], values.get("passphrase")
    )
    try:
        with download_activity.track("crypto_balances", label=venue["name"]):
            read = exchange.balances(credentials)
    except ProviderFailure as exc:
        code = provider_error_code(exc)
        diagnostics.emit(
            "provider.failed",
            level="WARNING",
            provider=exchange.id,
            symbol=venue["name"],
            exc=exc,
        )
        crypto_db.save_exchange_read(
            venue["id"], ok=False, error_code=code, message=str(exc)
        )
        return {**outcome, "status": "error", "error_code": code, "message": str(exc)}
    rows = _rows(user_id, exchange.id, read.holdings)
    _snapshot(user_id, venue, rows)
    detail = {
        "accounts": sorted({h.account for h in read.holdings}),
        "unrecognized": sorted({key for (asset_id, key, _c) in rows if not asset_id}),
        "notes": read.notes,
    }
    crypto_db.save_exchange_read(venue["id"], ok=True, detail=detail)
    return {**outcome, "status": "ok", "provider": exchange.label, "detail": detail}


def _rows(
    user_id: str, exchange_id: str, holdings: list[readers.Holding]
) -> dict[tuple[str | None, str | None, str], Decimal]:
    """(asset, ticker grezzo, comparto) -> quantita', sommando i conti."""
    registry = crypto_db.list_assets()
    aliases = crypto_db.list_aliases()
    rows: dict[tuple[str | None, str | None, str], Decimal] = defaultdict(Decimal)
    for holding in holdings:
        ticker = holding.ticker.strip().upper()
        asset_id = resolve(user_id, exchange_id, ticker, registry, aliases)
        key = (asset_id, None if asset_id else ticker, holding.compartment)
        rows[key] += holding.quantity
    return dict(rows)


def resolve(
    user_id: str,
    exchange_id: str,
    ticker: str,
    registry: list[dict[str, Any]],
    aliases: dict[tuple[str, str], str],
) -> str | None:
    """L'asset dell'anagrafica che il ticker nomina, o None se non e' certo."""
    alias = aliases.get((exchange_id, ticker))
    if alias:
        return alias
    if ticker in _FIATS:
        fiat = next(
            (
                a
                for a in registry
                if a["kind"] == "fiat" and a["fiat_currency"] == ticker
            ),
            None,
        )
        if fiat is None:
            fiat = crypto_assets.add(user_id, coingecko_id=None, fiat_currency=ticker)[
                "asset"
            ]
            registry.append(fiat)
        return str(fiat["id"])
    same = [
        a
        for a in registry
        if a["kind"] != "fiat" and str(a["symbol"]).upper() == ticker
    ]
    return str(same[0]["id"]) if len(same) == 1 else None


def _snapshot(
    user_id: str,
    venue: dict[str, Any],
    rows: dict[tuple[str | None, str | None, str], Decimal],
) -> None:
    """La fotografia di oggi dell'exchange, con gli zeri dei saldi spariti."""
    present = {(asset_id or raw, compartment) for asset_id, raw, compartment in rows}
    clean = [
        {
            "asset_id": asset_id,
            "raw_key": raw,
            "compartment": compartment,
            "quantity": format_quantity(quantity),
        }
        for (asset_id, raw, compartment), quantity in rows.items()
    ]
    for previous in crypto_db.latest_balances(user_id):
        if previous["venue_id"] != venue["id"]:
            continue
        key = (
            previous.get("asset_id") or previous.get("raw_key"),
            previous["compartment"],
        )
        if key in present or Decimal(str(previous["quantity"])) == 0:
            continue
        clean.append(
            {
                "asset_id": previous.get("asset_id"),
                "raw_key": previous.get("raw_key"),
                "compartment": previous["compartment"],
                "quantity": "0",
            }
        )
    crypto_db.write_balances(
        user_id,
        venue["id"],
        clean,
        source="exchange",
        snapshot_day=utc_today().isoformat(),
        observed_at=utc_now_iso(),
    )


# ------------------------------------------------------------------ viste


def describe(credential: dict[str, Any] | None) -> dict[str, Any] | None:
    """La chiave come la mostra la pagina: mai la chiave, mai il segreto."""
    if credential is None:
        return None
    return {
        "exchange": credential["exchange"],
        "exchange_label": readers.EXCHANGE_LABELS.get(
            credential["exchange"], credential["exchange"]
        ),
        "key_hint": credential["key_hint"],
        "key_label": credential.get("key_label"),
        "read_only": credential["read_only"],
        "permissions": credential.get("permissions") or [],
        "ips": credential.get("ips") or [],
        "expires_at": credential.get("expires_at"),
        "expires_in_days": days_left(credential.get("expires_at")),
        "checked_at": credential["checked_at"],
        "status": credential.get("status") or "never",
        "attempted_at": credential.get("attempted_at"),
        "ok_at": credential.get("ok_at"),
        "error_code": credential.get("error_code"),
        "message": credential.get("message"),
        "detail": credential.get("detail"),
    }


def days_left(expires_at: str | None, now: datetime | None = None) -> int | None:
    if not expires_at:
        return None
    try:
        moment = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (moment - (now or datetime.now(UTC))) // timedelta(days=1)


def unrecognized(user_id: str) -> list[dict[str, Any]]:
    """I ticker letti dagli exchange e non riconosciuti, con dove stanno."""
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in crypto_db.latest_balances(user_id):
        venue = venues.get(row["venue_id"])
        ticker = row.get("raw_key")
        if (
            venue is None
            or venue["kind"] != "exchange"
            or venue["archived"]
            or row.get("asset_id")
            or not ticker
        ):
            continue
        quantity = Decimal(str(row["quantity"]))
        if quantity == 0:
            continue
        source = str(venue.get("exchange"))
        entry = grouped.setdefault(
            (source, ticker),
            {
                "source": source,
                "source_label": readers.EXCHANGE_LABELS.get(source, source),
                "ticker": ticker,
                "quantity": Decimal(0),
                "where": [],
            },
        )
        entry["quantity"] += quantity
        entry["where"].append(
            {
                "venue_id": venue["id"],
                "venue_name": venue["name"],
                "observed_at": row["observed_at"],
            }
        )
    items = sorted(grouped.values(), key=lambda t: (t["source"], t["ticker"]))
    for item in items:
        item["quantity"] = format_quantity(item["quantity"])
    return items


def set_alias(
    user_id: str, source: str, ticker: str, asset_id: str, *, admin: bool
) -> None:
    """Il ticker dell'exchange e' l'asset dato. Cambiarne uno gia' scelto: solo
    l'amministratore, perche' l'alias vale per tutti come l'anagrafica."""
    _exchange(source)
    ticker = ticker.strip().upper()
    if not ticker or len(ticker) > 40:
        raise ServiceError("Ticker non valido.")
    asset = crypto_assets.require(asset_id)
    existing = crypto_db.list_aliases().get((source, ticker))
    if existing and existing != asset["id"] and not admin:
        raise ServiceError(
            "Questo ticker è già associato a un altro asset: lo cambia l'amministratore."
        )
    crypto_db.save_alias(source, ticker, asset["id"], user_id)


def alerts(user_id: str) -> list[dict[str, Any]]:
    """Gli avvisi degli exchange per la Panoramica: letture, chiavi, ticker."""
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    found = []
    for credential in crypto_db.list_credentials(user_id):
        venue = venues.get(credential["venue_id"])
        if venue is None or venue["archived"]:
            continue
        if credential.get("status") == "error":
            since = (
                f"resta il saldo letto il {str(credential['ok_at'])[:10]}"
                if credential.get("ok_at")
                else "nessun saldo letto finora"
            )
            found.append(
                {
                    "code": "crypto.read_failed",
                    "level": "warning",
                    "message": f"{venue['name']}: lettura non riuscita "
                    f"({credential.get('message') or credential.get('error_code')}), {since}.",
                    "venue_id": venue["id"],
                }
            )
        left = days_left(credential.get("expires_at"))
        if left is not None and left <= EXPIRY_WARNING_DAYS:
            found.append(
                {
                    "code": "crypto.key_expiring",
                    "level": "warning",
                    "message": key_expiry_message(venue["name"], left),
                    "venue_id": venue["id"],
                }
            )
    tickers = unrecognized(user_id)
    if tickers:
        found.append(
            {
                "code": "crypto.tickers_unrecognized",
                "level": "info",
                "message": f"{len(tickers)} ticker letti dagli exchange non sono "
                "riconosciuti e restano fuori dal valore: associali in «Verifiche».",
            }
        )
    return found


def key_expiry_message(name: str, left: int) -> str:
    if left < 0:
        return f"La chiave di {name} è scaduta: creane una nuova in sola lettura e sostituiscila."
    when = "oggi" if left == 0 else "domani" if left == 1 else f"tra {left} giorni"
    return f"La chiave di {name} scade {when}: creane una nuova in sola lettura e sostituiscila."
