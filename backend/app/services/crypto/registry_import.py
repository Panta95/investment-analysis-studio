"""Import del registro nel formato di scambio ``crypto-registry/1``.

Tre passi, come l'import dei portafogli: il file si carica e diventa una bozza;
la pagina di controllo abbina venue e asset a quelli dell'app (o li crea),
mostra le operazioni nuove, quelle cambiate e quelle gia' presenti, e i
proventi da valutare; la conferma registra tutto in una transazione.

- **Venue e asset viaggiano per nome e id CoinGecko**, mai per id del
  database. Un asset senza id CoinGecko e' manuale (senza prezzo); uno con
  l'id che l'anagrafica non ha si aggiunge da CoinGecko prima di confermare.
- **Il riferimento d'origine rende l'import ripetibile**: (origine,
  riferimento) riconosce una riga gia' importata. Se il contenuto e' diverso
  la riga e' «cambiata» e l'utente sceglie fra il file e l'app; se il file e'
  uguale all'ultima volta e l'app no, ha ragione l'app (l'ha modificata
  l'utente) e la riga non si propone di nuovo.
- **Proventi senza controvalore**: il file dice come valutarli (chiusura del
  giorno o media del mese); l'app lo fa con le sue serie. Senza prezzo
  restano «da valutare», o prendono il valore scritto nella bozza.
- **Annullare** un'importazione la toglie in blocco, finche' nessuna delle
  sue operazioni e' stata modificata dopo.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.db import crypto as crypto_db
from app.db import crypto_registry as registry_db
from app.db.cache import get_price_coverage
from app.db.timestamps import utc_now_iso
from app.services import fx, identifier_masking
from app.services.crypto import assets as crypto_assets
from app.services.crypto import lots as lots_engine
from app.services.crypto import operations
from app.services.crypto.prices import in_use, store_archive
from app.services.crypto.venues import format_quantity
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.provider_contract import ProviderFailure

FORMAT = "crypto-registry/1"
#: Le colonne del riepilogo per anno, e i tipi che raccolgono.
YEAR_GROUPS = {
    "buy": "buy",
    "swap": "swap",
    "transfer": "transfer",
    "reward": "reward",
    "fee": "fee",
    "adjustment": "adjustment",
    "sell": "other",
    "spend": "other",
    "opening": "other",
}
_MAX_ROWS_SHOWN = 400


class _Draft:
    """Il file della bozza letto e tradotto nei termini dell'app."""

    def __init__(self, user_id: str, batch: dict[str, Any]) -> None:
        self.user_id = user_id
        self.batch = batch
        self.payload: dict[str, Any] = batch["payload"] or {}
        self.choices: dict[str, Any] = batch.get("choices") or {}
        self.app_venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
        self.app_assets = {a["id"]: a for a in crypto_db.list_assets()}
        self.file_venues = {str(v["name"]): v for v in self.payload.get("venues") or []}
        self.file_assets = {asset_key(a): a for a in self.payload.get("assets") or []}


def asset_key(asset: dict[str, Any]) -> str:
    return str(asset.get("key") or asset.get("symbol") or "")


def _plain(name: str) -> str:
    return re.sub(r"[\s·\-_.()]+", " ", name.casefold()).strip()


# ------------------------------------------------------------------ caricamento


def parse(content: str) -> dict[str, Any]:
    """Il file JSON, con i controlli di forma: formato, elenchi, nomi."""
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ServiceError(f"Il file non è JSON valido (riga {exc.lineno}).") from exc
    if not isinstance(payload, dict) or payload.get("format") != FORMAT:
        raise ServiceError(
            f"Il file non è nel formato di scambio {FORMAT}: lo scrivono lo script "
            "di conversione dell'Excel e l'esportazione dell'app."
        )
    for key in ("venues", "assets", "operations"):
        if not isinstance(payload.get(key) or [], list):
            raise ServiceError(f"«{key}» non è un elenco.")
    names = [str(v.get("name") or "") for v in payload.get("venues") or []]
    if any(not name for name in names) or len(set(names)) != len(names):
        raise ServiceError("Ogni venue del file ha un nome, diverso dalle altre.")
    keys = [asset_key(a) for a in payload.get("assets") or []]
    if any(not key for key in keys) or len(set(keys)) != len(keys):
        raise ServiceError("Ogni asset del file ha un simbolo, diverso dagli altri.")
    for asset in payload.get("assets") or []:
        relevant_from(asset)
    _check_prices(payload.get("prices"), set(keys))
    _check_not_masked(payload)
    return payload


def _check_not_masked(payload: dict[str, Any]) -> None:
    """Un export fatto con gli identificativi accorciati non si reimporta.

    I riferimenti accorciati non riconoscerebbero le operazioni gia' presenti:
    l'import le creerebbe una seconda volta.
    """
    rows = [*(payload.get("operations") or []), *_opening_rows(payload)]
    for row in rows:
        ref = row.get("source_ref") if isinstance(row, dict) else None
        if isinstance(ref, str) and identifier_masking.is_masked(ref):
            raise ServiceError(
                "Il file ha riferimenti accorciati («…»): viene da un export con gli"
                " identificativi mascherati e non si può reimportare."
            )


def _opening_rows(payload: dict[str, Any]) -> list[Any]:
    """Le righe delle sezioni annidate, come i lotti di tax_opening."""
    rows: list[Any] = []
    for value in payload.values():
        if isinstance(value, dict):
            for item in value.values():
                if isinstance(item, list):
                    rows.extend(item)
    return rows


def _check_prices(section: Any, keys: set[str]) -> None:
    """La sezione ``prices``: per asset del file, punti [giorno, prezzo in euro]."""
    if section is None:
        return
    if not isinstance(section, list):
        raise ServiceError("«prices» non è un elenco.")
    seen: set[str] = set()
    for item in section:
        if not isinstance(item, dict) or not isinstance(item.get("points"), list):
            raise ServiceError("Ogni voce di «prices» ha un asset e i suoi punti.")
        key = str(item.get("asset") or "")
        if key not in keys:
            raise ServiceError(f"Prezzi per l'asset «{key}», che non è nel file.")
        if key in seen:
            raise ServiceError(f"Prezzi dell'asset «{key}» ripetuti.")
        seen.add(key)
        if str(item.get("currency") or "EUR").upper() != "EUR":
            raise ServiceError("I prezzi del file sono in euro.")
        for point in item["points"]:
            try:
                day, value = point
                date.fromisoformat(str(day))
                if isinstance(value, bool) or float(value) <= 0:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise ServiceError(
                    f"Prezzo non valido per «{key}»: {point!r}."
                ) from exc


def upload(user_id: str, filename: str | None, content: str) -> dict[str, Any]:
    payload = parse(content)
    batch = registry_db.insert_batch(
        user_id,
        filename=(filename or "registro.json")[:200],
        generator=str(payload.get("generator") or "")[:200] or None,
        source=payload.get("source"),
        payload=payload,
    )
    return preview(user_id, batch["id"])


def require_batch(user_id: str, batch_id: str) -> dict[str, Any]:
    batch = registry_db.get_batch(user_id, batch_id)
    if batch is None:
        raise NotFoundError("Importazione non trovata.")
    return batch


def require_draft(user_id: str, batch_id: str) -> dict[str, Any]:
    batch = require_batch(user_id, batch_id)
    if batch["status"] != "draft":
        raise ConflictError(
            "L'importazione è già registrata.", code="crypto_import_not_draft"
        )
    return batch


def discard(user_id: str, batch_id: str) -> None:
    require_draft(user_id, batch_id)
    registry_db.delete_batch(user_id, batch_id)


# ------------------------------------------------------------------ abbinamenti


def _venue_choice(draft: _Draft, name: str) -> dict[str, Any]:
    """La venue dell'app per una venue del file: scelta, uguale o da creare."""
    chosen = (draft.choices.get("venues") or {}).get(name)
    if chosen:
        if (
            chosen.get("action") == "match"
            and chosen.get("venue_id") in draft.app_venues
        ):
            return {"action": "match", "venue_id": chosen["venue_id"], "chosen": True}
        if chosen.get("action") == "create":
            return {"action": "create", "venue_id": None, "chosen": True}
    exact = [
        v for v in draft.app_venues.values() if v["name"].casefold() == name.casefold()
    ]
    if exact:
        return {"action": "match", "venue_id": exact[0]["id"], "chosen": False}
    similar = [
        v for v in draft.app_venues.values() if _plain(v["name"]) == _plain(name)
    ]
    if len(similar) == 1:
        return {
            "action": "match",
            "venue_id": similar[0]["id"],
            "chosen": False,
            "similar": True,
        }
    return {"action": "create", "venue_id": None, "chosen": False}


def _asset_choice(draft: _Draft, key: str) -> dict[str, Any]:
    """L'asset dell'app per un asset del file.

    ``match`` un asset esistente; ``fiat`` una valuta da creare; ``manual`` un
    asset manuale da creare; ``add`` da aggiungere da CoinGecko prima della
    conferma (blocca finche' non c'e').
    """
    file_asset = draft.file_assets[key]
    chosen = (draft.choices.get("assets") or {}).get(key)
    if chosen:
        if (
            chosen.get("action") == "match"
            and chosen.get("asset_id") in draft.app_assets
        ):
            return {"action": "match", "asset_id": chosen["asset_id"], "chosen": True}
        if chosen.get("action") == "manual":
            return {"action": "manual", "asset_id": None, "chosen": True}
    symbol = str(file_asset.get("symbol") or key)
    if file_asset.get("kind") == "fiat" or symbol.upper() in crypto_assets.FIATS:
        found = crypto_db.find_asset(fiat_currency=symbol.upper())
        if found:
            return {"action": "match", "asset_id": found["id"], "chosen": False}
        if symbol.upper() in crypto_assets.FIATS:
            return {"action": "fiat", "asset_id": None, "chosen": False}
    coingecko_id = file_asset.get("coingecko_id")
    if coingecko_id:
        found = crypto_db.find_asset(coingecko_id=str(coingecko_id))
        if found:
            return {"action": "match", "asset_id": found["id"], "chosen": False}
    # Un asset manuale con lo stesso simbolo: di solito l'ha creato un import
    # precedente, anche quando l'id CoinGecko c'era e si e' scelto di non usarlo.
    manual = [
        a
        for a in draft.app_assets.values()
        if not a.get("coingecko_id")
        and a["kind"] != "fiat"
        and a["symbol"].casefold() == symbol.casefold()
    ]
    if len(manual) == 1:
        return {"action": "match", "asset_id": manual[0]["id"], "chosen": False}
    if coingecko_id:
        return {"action": "add", "asset_id": None, "chosen": False}
    return {"action": "manual", "asset_id": None, "chosen": False}


def _virtual_maps(
    draft: _Draft,
) -> tuple[dict[str, str], dict[str, str], dict[str, dict], dict[str, dict]]:
    """Nome e simbolo del file -> id dell'app, anche provvisori per i nuovi.

    I provvisori («new:…») permettono di controllare ogni riga gia' nella
    bozza, prima che venue e asset esistano.
    """
    venue_ids: dict[str, str] = {}
    venues = dict(draft.app_venues)
    for name, file_venue in draft.file_venues.items():
        choice = _venue_choice(draft, name)
        if choice["action"] == "match":
            venue_ids[name] = choice["venue_id"]
        else:
            venue_ids[name] = f"new-venue:{name}"
            venues[venue_ids[name]] = {
                "id": venue_ids[name],
                "name": name,
                "kind": "manual",
                "archived": bool(file_venue.get("archived")),
            }
    asset_ids: dict[str, str] = {}
    assets = dict(draft.app_assets)
    for key, file_asset in draft.file_assets.items():
        choice = _asset_choice(draft, key)
        if choice["action"] == "match":
            asset_ids[key] = choice["asset_id"]
            matched = assets.get(choice["asset_id"])
            wanted = relevant_from(file_asset)
            if matched is not None and wanted and not matched.get("swap_relevant_from"):
                assets[choice["asset_id"]] = {**matched, "swap_relevant_from": wanted}
        else:
            asset_ids[key] = f"new-asset:{key}"
            assets[asset_ids[key]] = {
                "id": asset_ids[key],
                "symbol": str(file_asset.get("symbol") or key),
                "name": str(file_asset.get("name") or key),
                "kind": "fiat" if choice["action"] == "fiat" else _kind(file_asset),
                "fiat_currency": str(file_asset.get("symbol")).upper()
                if choice["action"] == "fiat"
                else None,
                "coingecko_id": None,
                "price_provider": None,
                "price_symbol": None,
                "swap_relevant_from": relevant_from(file_asset),
                "has_logo": False,
            }
    return venue_ids, asset_ids, venues, assets


def relevant_from(file_asset: dict[str, Any]) -> str | None:
    """«Scambio rilevante dal» di un asset del file (E8); il vecchio sì vale da sempre."""
    value = file_asset.get("swap_relevant_from")
    if value:
        try:
            return date.fromisoformat(str(value)).isoformat()
        except ValueError as exc:
            raise ServiceError(
                f"Data «scambio rilevante dal» non valida: {value}."
            ) from exc
    return "1970-01-01" if file_asset.get("swap_relevant") is True else None


def _kind(file_asset: dict[str, Any]) -> str:
    kind = str(file_asset.get("kind") or "token")
    return (
        kind if kind in ("coin", "token", "liquid_staking", "stablecoin") else "token"
    )


# ------------------------------------------------------------------ righe


def _translate(
    row: dict[str, Any],
    venue_ids: dict[str, str],
    asset_ids: dict[str, str],
    venues: dict[str, dict],
    assets: dict[str, dict],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    legs = []
    for leg in row.get("legs") or []:
        venue = str(leg.get("venue") or "")
        asset = str(leg.get("asset") or "")
        if venue not in venue_ids:
            raise ServiceError(f"La venue «{venue}» non è fra le venue del file.")
        if asset not in asset_ids:
            raise ServiceError(f"L'asset «{asset}» non è fra gli asset del file.")
        legs.append(
            {
                "venue_id": venue_ids[venue],
                "asset_id": asset_ids[asset],
                "network": leg.get("network"),
                "quantity": str(leg.get("quantity")),
                "role": leg.get("role"),
                "cost_eur": leg.get("cost_eur"),
            }
        )
    payload = {**row, "legs": legs}
    fields, clean = operations.normalize(
        "", payload, venues=venues, assets=assets, imported=True
    )
    fields.update(
        source=str(row.get("source") or "manual")[:40],
        source_ref=(str(row["source_ref"])[:300] if row.get("source_ref") else None),
        source_local_time=row.get("source_local_time"),
        confirmed_by=row.get("confirmed_by") or None,
    )
    return fields, clean


def _ref_key(row: dict[str, Any]) -> tuple[str, str] | None:
    if not row.get("source_ref"):
        return None
    return (str(row.get("source") or "manual"), str(row["source_ref"]))


def _existing(user_id: str) -> dict[tuple[str, str], dict[str, Any]]:
    """Le operazioni dell'app per riferimento; quelle a mano anche come «app#id»."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for operation in registry_db.list_operations(user_id):
        if operation.get("source_ref"):
            found[(operation["source"], operation["source_ref"])] = operation
        found[("manual", f"app#{operation['id']}")] = operation
    return found


def _analyse(draft: _Draft) -> dict[str, Any]:
    """Ogni riga del file: tradotta, controllata e confrontata con l'app."""
    venue_ids, asset_ids, venues, assets = _virtual_maps(draft)
    existing = _existing(draft.user_id)
    decisions = draft.choices.get("changed") or {}
    rows = []
    seen: set[tuple[str, str]] = set()
    for index, row in enumerate(draft.payload.get("operations") or []):
        ref = _ref_key(row)
        entry: dict[str, Any] = {"index": index, "row": row, "ref": ref}
        if ref and ref in seen:
            entry.update(status="error", error="Riferimento ripetuto nel file.")
            rows.append(entry)
            continue
        if ref:
            seen.add(ref)
        try:
            fields, legs = _translate(row, venue_ids, asset_ids, venues, assets)
        except ServiceError as exc:
            entry.update(status="error", error=str(exc))
            rows.append(entry)
            continue
        file_digest = operations.digest(fields, legs)
        entry.update(fields=fields, legs=legs, digest=file_digest)
        current = existing.get(ref) if ref else None
        if current is None:
            entry["status"] = "new"
        else:
            entry["operation"] = current
            app_digest = operations.digest(current, current["legs"])
            if app_digest == file_digest:
                entry["status"] = "same"
            elif current.get("import_digest") == file_digest:
                entry["status"] = "kept"
            else:
                entry["status"] = "changed"
                entry["decision"] = (
                    "app" if decisions.get(_ref_text(ref)) == "app" else "file"
                )
        rows.append(entry)
    return {
        "rows": rows,
        "venue_ids": venue_ids,
        "asset_ids": asset_ids,
        "venues": venues,
        "assets": assets,
    }


def _ref_text(ref: tuple[str, str] | None) -> str:
    return f"{ref[0]}#{ref[1]}" if ref else ""


def _writes(entry: dict[str, Any]) -> bool:
    """La riga scrive nel registro: nuova, o cambiata con la scelta «file»."""
    return entry["status"] == "new" or (
        entry["status"] == "changed" and entry.get("decision") == "file"
    )


# ------------------------------------------------------------------ valori


def _value_for(
    draft: _Draft, entry: dict[str, Any], assets: dict[str, dict]
) -> tuple[float | None, str | None, str]:
    """(valore, fonte, stato) di un provento senza controvalore.

    Stato: ``file`` (valore nel file), ``manual`` (scritto nella bozza),
    ``valued`` (calcolato), ``pending`` (l'asset si aggiunge prima), ``unpriced``.
    """
    fields = entry["fields"]
    if fields.get("eur_value") is not None:
        return fields["eur_value"], "file", "file"
    manual = (draft.choices.get("values") or {}).get(
        _ref_text(entry["ref"]) or str(entry["index"])
    )
    if manual not in (None, ""):
        return round(float(manual), 2), "manual", "manual"
    method = fields.get("valuation")
    leg = operations.valued_leg(fields["kind"], entry["legs"])
    if not method or leg is None:
        return None, None, "unpriced"
    asset = assets.get(leg["asset_id"])
    virtual = asset is not None and str(asset["id"]).startswith("new-asset:")
    if asset is None or (virtual and asset["kind"] != "fiat"):
        file_asset = draft.file_assets.get(
            str(asset["id"]).removeprefix("new-asset:") if asset else ""
        )
        if file_asset and file_asset.get("coingecko_id"):
            return None, None, "pending"
        return None, None, "unpriced"
    moment = operations.parse_instant(fields["at"])
    value = operations.value_of(asset, Decimal(leg["quantity"]), moment, method)
    if value is None:
        return None, None, "unpriced"
    return value, method, "valued"


# ------------------------------------------------------------------ anteprima


def preview(user_id: str, batch_id: str) -> dict[str, Any]:
    batch = require_batch(user_id, batch_id)
    if batch["status"] != "draft":
        return {"batch": _batch_view(batch), "draft": None}
    draft = _Draft(user_id, batch)
    analysis = _analyse(draft)
    rows = analysis["rows"]
    assets = analysis["assets"]

    leg_venues: Counter[str] = Counter()
    leg_assets: Counter[str] = Counter()
    for row in draft.payload.get("operations") or []:
        for venue in {str(leg.get("venue")) for leg in row.get("legs") or []}:
            leg_venues[venue] += 1
        for asset in {str(leg.get("asset")) for leg in row.get("legs") or []}:
            leg_assets[asset] += 1

    venue_rows = []
    for name, file_venue in draft.file_venues.items():
        choice = _venue_choice(draft, name)
        app = draft.app_venues.get(choice.get("venue_id") or "")
        venue_rows.append(
            {
                "name": name,
                "kind": file_venue.get("kind"),
                "archived": bool(file_venue.get("archived")),
                "operations": leg_venues.get(name, 0),
                "action": choice["action"],
                "venue_id": choice.get("venue_id"),
                "app_name": app["name"] if app else None,
                "similar": bool(choice.get("similar")),
                "chosen": choice["chosen"],
            }
        )
    asset_rows = []
    for key, file_asset in draft.file_assets.items():
        choice = _asset_choice(draft, key)
        app = draft.app_assets.get(choice.get("asset_id") or "")
        asset_rows.append(
            {
                "key": key,
                "symbol": file_asset.get("symbol") or key,
                "name": file_asset.get("name") or key,
                "kind": file_asset.get("kind"),
                "coingecko_id": file_asset.get("coingecko_id"),
                "operations": leg_assets.get(key, 0),
                "action": choice["action"],
                "asset_id": choice.get("asset_id"),
                "app": operations._asset_summary(app, app["id"]) if app else None,
                "has_prices": bool(app and in_use(app))
                or (app or {}).get("kind") == "fiat",
                "chosen": choice["chosen"],
            }
        )

    # Prima cio' che chiede una scelta: da CoinGecko, da creare, poi gli abbinati.
    order = {"add": 0, "fiat": 1, "manual": 2, "match": 3}
    asset_rows.sort(
        key=lambda row: (
            order[row["action"]],
            -row["operations"],
            row["key"].casefold(),
        )
    )
    venue_rows.sort(
        key=lambda row: (
            row["action"] == "match" and not row["similar"],
            -row["operations"],
        )
    )
    counts = Counter(entry["status"] for entry in rows)
    years: dict[str, Counter[str]] = defaultdict(Counter)
    closed = {
        year["year"]
        for year in registry_db.list_tax_years(draft.user_id)
        if year["status"] == "closed"
    }
    in_closed: Counter[int] = Counter()
    valuation = {
        "daily_close": {"count": 0, "value": 0.0},
        "month_average": {"count": 0, "value": 0.0},
        "manual": {"count": 0, "value": 0.0},
        "pending": 0,
        "unpriced": [],
    }
    row_views = []
    for entry in rows:
        if entry["status"] == "error":
            row_views.append(_row_view(entry, analysis, None))
            continue
        relevant_for_stats = entry["status"] in ("new", "changed")
        if relevant_for_stats:
            years[entry["fields"]["at"][:4]][YEAR_GROUPS[entry["fields"]["kind"]]] += 1
        if _writes(entry):
            year = lots_engine.year_of(str(entry["fields"]["at"]))
            if year in closed:
                in_closed[year] += 1
        value_state = None
        if (
            _writes(entry)
            and entry["fields"]["kind"] in operations.VALUED_KINDS
            and entry["fields"].get("eur_value") is None
            and (
                entry["fields"]["kind"] == "reward" or entry["fields"].get("valuation")
            )
        ):
            value, source, value_state = _value_for(draft, entry, assets)
            if value_state == "valued":
                valuation[source]["count"] += 1
                valuation[source]["value"] += value or 0
            elif value_state == "manual":
                valuation["manual"]["count"] += 1
                valuation["manual"]["value"] += value or 0
            elif value_state == "pending":
                valuation["pending"] += 1
            elif entry["fields"].get("valuation") or entry["fields"].get("declared"):
                valuation["unpriced"].append(_row_view(entry, analysis, value_state))
        row_views.append(_row_view(entry, analysis, value_state))
    for bucket in ("daily_close", "month_average", "manual"):
        valuation[bucket]["value"] = round(valuation[bucket]["value"], 2)

    tax = _tax_preview(draft, analysis)
    prices = _prices_preview(draft, analysis)
    errors = [view for view in row_views if view["status"] == "error"]
    pending_assets = [row for row in asset_rows if row["action"] == "add"]
    blockers = []
    if errors:
        blockers.append(
            f"{len(errors)} {'riga ha' if len(errors) == 1 else 'righe hanno'} un "
            "errore: correggi il file e ricaricalo."
        )
    if pending_assets:
        blockers.append(
            f"{len(pending_assets)} asset da aggiungere da CoinGecko prima di "
            "registrare (o da tenere come manuali)."
        )
    writes = sum(1 for entry in rows if _writes(entry))
    updates = sum(
        1
        for entry in rows
        if entry["status"] == "changed" and entry["decision"] == "file"
    )
    shown = [view for view in row_views if view["status"] != "same"]
    shown += [view for view in row_views if view["status"] == "same"]
    return {
        "batch": _batch_view(batch),
        "draft": {
            "file": {
                "filename": batch["filename"],
                "format": FORMAT,
                "generator": batch.get("generator"),
                "source": batch.get("source"),
                "operations": len(rows),
                "first_at": min(
                    (e["fields"]["at"] for e in rows if "fields" in e), default=None
                ),
            },
            "counts": {
                "new": counts.get("new", 0),
                "changed": counts.get("changed", 0),
                "same": counts.get("same", 0),
                "kept": counts.get("kept", 0),
                "error": counts.get("error", 0),
                "manual_in_app": _manual_only(draft.user_id, rows),
            },
            "venues": venue_rows,
            "assets": asset_rows,
            "years": {year: dict(counter) for year, counter in sorted(years.items())},
            # Righe che cadono in anni chiusi: cambiano strati e ricalcolo, non il
            # dichiarato (giro C8).
            "closed_years": [
                {"year": year, "rows": count}
                for year, count in sorted(in_closed.items())
            ],
            "rows": shown[:_MAX_ROWS_SHOWN],
            "rows_total": len(shown),
            "valuation": valuation,
            "tax": tax,
            "prices": prices,
            "blockers": blockers,
            "ready": not blockers,
            "writes": writes,
            "updates": updates,
            "creates": {
                "venues": sum(1 for row in venue_rows if row["action"] == "create"),
                "assets": sum(
                    1 for row in asset_rows if row["action"] in ("manual", "fiat")
                ),
            },
            "first_import": not registry_db.operation_count(draft.user_id),
        },
    }


def _manual_only(user_id: str, rows: list[dict[str, Any]]) -> int:
    """Le operazioni dell'app che il file non nomina: restano come sono."""
    named = {
        entry["operation"]["id"] for entry in rows if entry.get("operation") is not None
    }
    return registry_db.operation_count(user_id) - len(named)


def _row_view(
    entry: dict[str, Any], analysis: dict[str, Any], value_state: str | None
) -> dict[str, Any]:
    row = entry["row"]
    view: dict[str, Any] = {
        "index": entry["index"],
        "ref": _ref_text(entry["ref"]) or None,
        "source": row.get("source"),
        "source_ref": row.get("source_ref"),
        "status": entry["status"],
        "error": entry.get("error"),
        "decision": entry.get("decision"),
        "value_state": value_state,
        "kind": row.get("kind"),
        "subtype": row.get("subtype"),
        "at": row.get("at"),
        "legs": [
            {
                "venue": leg.get("venue"),
                "network": leg.get("network"),
                "asset": leg.get("asset"),
                "quantity": str(leg.get("quantity")),
                "role": leg.get("role"),
            }
            for leg in row.get("legs") or []
        ],
        "eur_value": row.get("eur_value"),
        "valuation": row.get("valuation"),
        "changes": [],
    }
    if entry["status"] == "changed":
        view["changes"] = _changes(entry, analysis)
    return view


def _changes(entry: dict[str, Any], analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """Che cosa e' diverso fra l'app e il file, campo per campo, in chiaro."""
    current, fields = entry["operation"], entry["fields"]
    venues, assets = analysis["venues"], analysis["assets"]
    changes = []
    labels = {
        "kind": "tipo",
        "subtype": "sottotipo",
        "at": "istante",
        "eur_value": "controvalore",
        "relevance": "rilevanza",
        "relevance_note": "nota della rilevanza",
        "declared": "dichiarato",
        "as_loss": "minusvalenza",
        "adjustment_cost": "costo della rettifica",
        "reason": "motivo",
        "note": "nota",
    }
    for key, label in labels.items():
        before, after = current.get(key), fields.get(key)
        if key == "eur_value" and (
            current.get("eur_value_source") in operations.VALUATIONS
            or (after is None and fields.get("valuation"))
        ):
            continue
        if before != after and not (
            key == "eur_value"
            and before is not None
            and after is not None
            and round(float(before), 2) == round(float(after), 2)
        ):
            changes.append({"field": label, "app": before, "file": after})

    def describe(legs: list[dict[str, Any]]) -> list[str]:
        out = []
        for leg in legs:
            venue = venues.get(leg["venue_id"], {}).get("name", "?")
            asset = assets.get(leg["asset_id"], {}).get("symbol", "?")
            network = f" · {leg['network']}" if leg.get("network") else ""
            out.append(
                f"{leg['role']} {format_quantity(Decimal(str(leg['quantity'])))} "
                f"{asset} · {venue}{network}"
            )
        return sorted(out)

    before_legs, after_legs = describe(current["legs"]), describe(entry["legs"])
    if before_legs != after_legs:
        changes.append(
            {
                "field": "gambe",
                "app": [leg for leg in before_legs if leg not in after_legs],
                "file": [leg for leg in after_legs if leg not in before_legs],
            }
        )
    return changes


def _tax_preview(draft: _Draft, analysis: dict[str, Any]) -> dict[str, Any]:
    opening = draft.payload.get("tax_opening") or None
    years = draft.payload.get("tax_years") or []
    result: dict[str, Any] = {
        "start": opening.get("start") if opening else None,
        "start_local": opening.get("start_local") if opening else None,
        "lots": len(opening.get("lots") or []) if opening else 0,
        "lot_assets": len(
            {lot.get("asset") for lot in (opening or {}).get("lots") or []}
        ),
        "years": [int(year.get("year")) for year in years if year.get("year")],
        "replaces_lots": bool(opening)
        and bool(registry_db.list_opening_lots(draft.user_id)),
        "replaces_years": sorted(
            set(int(y["year"]) for y in years if y.get("year"))
            & {int(y["year"]) for y in registry_db.list_tax_years(draft.user_id)}
        ),
        "check": None,
    }
    if not opening or not opening.get("start"):
        return result
    try:
        start = operations.parse_instant(opening["start"], allow_future=True)
    except ServiceError:
        return result
    limit = operations.format_instant(start)
    balances: dict[str, Decimal] = defaultdict(Decimal)
    for row in draft.payload.get("operations") or []:
        if str(row.get("at") or "") > limit:
            continue
        for leg in row.get("legs") or []:
            try:
                balances[str(leg.get("asset"))] += Decimal(str(leg.get("quantity")))
            except ArithmeticError:
                continue
    lots: dict[str, Decimal] = defaultdict(Decimal)
    for lot in opening.get("lots") or []:
        try:
            lots[str(lot.get("asset"))] += Decimal(str(lot.get("quantity")))
        except ArithmeticError:
            continue
    differing = []
    for asset, quantity in sorted(lots.items()):
        balance = balances.get(asset, Decimal(0))
        if not operations.same_quantity(quantity, balance):
            differing.append(
                {
                    "asset": asset,
                    "lots": format_quantity(quantity),
                    "registry": format_quantity(balance),
                }
            )
    uncovered = sorted(
        asset
        for asset, balance in balances.items()
        if asset not in lots
        and balance > 0
        and (
            analysis["assets"].get(analysis["asset_ids"].get(asset, ""), {}).get("kind")
            != "fiat"
        )
        and not str(asset).startswith("LP ")
    )
    result["check"] = {
        "assets": len(lots),
        "matching": len(lots) - len(differing),
        "differing": differing,
        "uncovered": uncovered,
    }
    return result


def _price_effect(asset: dict[str, Any] | None, first: str) -> tuple[str, str | None]:
    """Cosa fanno i prezzi del file per un asset: (effetto, giorno limite).

    ``series`` diventano la serie in uso (l'asset non ne ha); ``before``
    valgono prima dell'inizio della serie in uso; ``covered`` la serie in uso
    comincia prima di loro; ``unused`` la serie in uso e' Yahoo; ``pending``
    l'asset si aggiunge da CoinGecko e la serie si sceglie allora.
    """
    if asset is None:
        return "pending", None
    if asset["kind"] == "fiat":
        return "fiat", None
    series = in_use(asset)
    if series is None:
        return "series", None
    if series.provider == "yahoo":
        return "unused", None
    start = get_price_coverage(series.provider, series.symbol).get("min_date")
    if not start:
        return "before", None
    if str(start) <= first:
        return "covered", str(start)
    return "before", str(start)


def _prices_preview(draft: _Draft, analysis: dict[str, Any]) -> dict[str, Any] | None:
    section = draft.payload.get("prices") or []
    if not section:
        return None
    assets = []
    for item in section:
        key = str(item["asset"])
        points = item["points"]
        days = sorted(str(day) for day, _ in points)
        asset_id = analysis["asset_ids"].get(key, "")
        asset = analysis["assets"].get(asset_id)
        if asset_id.startswith("new-asset:") and (
            _asset_choice(draft, key)["action"] == "add"
        ):
            asset = None
        effect, until = _price_effect(asset, days[0] if days else "")
        assets.append(
            {
                "asset": key,
                "points": len(points),
                "first_date": days[0] if days else None,
                "last_date": days[-1] if days else None,
                "effect": effect,
                "until": until,
            }
        )
    effects = Counter(row["effect"] for row in assets)
    return {
        "source": str(section[0].get("source") or "excel"),
        "assets": assets,
        "points": sum(row["points"] for row in assets),
        "effects": dict(effects),
    }


def _apply_prices(
    payload: dict[str, Any], real_assets: dict[str, str]
) -> dict[str, Any]:
    """Salva i prezzi del file come archivio degli asset (dopo la conferma).

    I prezzi sono della cache condivisa: li salva solo l'amministratore, e
    annullare l'importazione non li toglie.
    """
    section = payload.get("prices") or []
    wanted = [item for item in section if str(item["asset"]) in real_assets]
    if not wanted:
        return {"assets": 0, "rows": 0, "adopted": 0}
    first = min(
        (str(day) for item in wanted for day, _ in item["points"]), default=None
    )
    if first:
        try:
            # force: vedi _backfill_usd, stesso freno da scavalcare.
            fx.refresh_rates(
                ["USD"],
                start_date=date.fromisoformat(first) - timedelta(days=7),
                force=True,
            )
        except fx.FxError:
            pass
    outcome = Counter()
    missing = []
    for item in wanted:
        asset = crypto_db.get_asset(real_assets[str(item["asset"])])
        if asset is None:
            continue
        try:
            saved = store_archive(
                asset, [(str(day), float(value)) for day, value in item["points"]]
            )
        except ProviderFailure:
            missing.append(str(item["asset"]))
            continue
        if saved["status"] != "saved":
            if saved.get("reason") == "fx_missing":
                missing.append(str(item["asset"]))
            continue
        outcome["assets"] += 1
        outcome["rows"] += saved["rows"]
        outcome["adopted"] += int(saved["adopted"])
        outcome["missing_fx"] += saved.get("missing_fx", 0)
    return {**dict(outcome), "failed": missing}


def _batch_view(batch: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": batch["id"],
        "status": batch["status"],
        "filename": batch.get("filename"),
        "generator": batch.get("generator"),
        "source": batch.get("source"),
        "created_at": batch["created_at"],
        "updated_at": batch["updated_at"],
        "committed_at": batch.get("committed_at"),
        "undone_at": batch.get("undone_at"),
        "summary": batch.get("summary"),
        "operations": batch.get("operations"),
    }


# ------------------------------------------------------------------ scelte


def choose(user_id: str, batch_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Abbinamenti di venue e asset, scelte sulle righe cambiate, valori a mano."""
    batch = require_draft(user_id, batch_id)
    choices = batch.get("choices") or {}
    payload = batch["payload"] or {}
    venue_names = {str(v["name"]) for v in payload.get("venues") or []}
    asset_keys = {asset_key(a) for a in payload.get("assets") or []}
    own_venues = {v["id"] for v in crypto_db.list_venues(user_id)}
    for name, choice in (changes.get("venues") or {}).items():
        if name not in venue_names:
            raise ServiceError(f"La venue «{name}» non è nel file.")
        if choice is None:
            choices.setdefault("venues", {}).pop(name, None)
            continue
        if choice.get("action") == "match" and choice.get("venue_id") not in own_venues:
            raise ServiceError("Scegli una delle tue venue.")
        if choice.get("action") not in ("match", "create"):
            raise ServiceError("Scelta della venue non riconosciuta.")
        choices.setdefault("venues", {})[name] = {
            "action": choice["action"],
            "venue_id": choice.get("venue_id"),
        }
    for key, choice in (changes.get("assets") or {}).items():
        if key not in asset_keys:
            raise ServiceError(f"L'asset «{key}» non è nel file.")
        if choice is None:
            choices.setdefault("assets", {}).pop(key, None)
            continue
        if (
            choice.get("action") == "match"
            and crypto_db.get_asset(str(choice.get("asset_id") or "")) is None
        ):
            raise ServiceError("Scegli un asset dell'anagrafica.")
        if choice.get("action") not in ("match", "manual"):
            raise ServiceError("Scelta dell'asset non riconosciuta.")
        choices.setdefault("assets", {})[key] = {
            "action": choice["action"],
            "asset_id": choice.get("asset_id"),
        }
    for ref, decision in (changes.get("changed") or {}).items():
        if decision not in ("file", "app"):
            raise ServiceError("Per una riga cambiata si tiene il file o l'app.")
        choices.setdefault("changed", {})[str(ref)] = decision
    for ref, value in (changes.get("values") or {}).items():
        if value in (None, ""):
            choices.setdefault("values", {}).pop(str(ref), None)
            continue
        amount = float(operations.parse_signed(value))
        if amount < 0:
            raise ServiceError("Un valore in euro non è negativo.")
        choices.setdefault("values", {})[str(ref)] = round(amount, 2)
    registry_db.save_choices(user_id, batch_id, choices)
    return preview(user_id, batch_id)


def add_asset(
    user_id: str, batch_id: str, key: str, coingecko_id: str | None
) -> dict[str, Any]:
    """Aggiunge da CoinGecko l'asset del file (o con l'id scritto) e lo abbina."""
    batch = require_draft(user_id, batch_id)
    file_assets = {
        asset_key(a): a for a in (batch["payload"] or {}).get("assets") or []
    }
    if key not in file_assets:
        raise ServiceError(f"L'asset «{key}» non è nel file.")
    wanted = (coingecko_id or file_assets[key].get("coingecko_id") or "").strip()
    if not wanted:
        raise ServiceError("Scrivi l'id CoinGecko dell'asset.")
    outcome = crypto_assets.add(user_id, coingecko_id=wanted, fiat_currency=None)
    choices = batch.get("choices") or {}
    choices.setdefault("assets", {})[key] = {
        "action": "match",
        "asset_id": outcome["asset"]["id"],
    }
    registry_db.save_choices(user_id, batch_id, choices)
    return preview(user_id, batch_id)


# ------------------------------------------------------------------ conferma


def _backfill_usd(rows: list[dict[str, Any]]) -> None:
    """Il cambio del dollaro dal primo provento da valutare: un download solo."""
    wanted = [
        entry["fields"]["at"][:10]
        for entry in rows
        if _writes(entry)
        and entry["fields"]["kind"] in operations.VALUED_KINDS
        and entry["fields"].get("eur_value") is None
        and entry["fields"].get("valuation")
    ]
    if not wanted:
        return
    start = date.fromisoformat(min(wanted)).replace(day=1) - timedelta(days=7)
    try:
        # force: «Aggiungi da CoinGecko», appena prima, ha chiesto il cambio dei
        # soli ultimi giorni, e il freno dei 15 minuti salterebbe la testa che
        # serve qui. Con la testa gia' in cache scarica solo la coda.
        fx.refresh_rates(["USD"], start_date=start, force=True)
    except fx.FxError:
        return


def commit(user_id: str, batch_id: str, *, admin: bool = False) -> dict[str, Any]:
    batch = require_draft(user_id, batch_id)
    draft = _Draft(user_id, batch)
    analysis = _analyse(draft)
    _backfill_usd(analysis["rows"])
    state = preview(user_id, batch_id)["draft"]
    if not state["ready"]:
        raise ServiceError(" ".join(state["blockers"]))
    analysis = _analyse(draft)
    rows = analysis["rows"]
    stamp = utc_now_iso()
    undo: dict[str, Any] = {
        "created": [],
        "updated": [],
        "venues": [],
        "assets": [],
        "asset_relevance": [],
        "tax_settings": registry_db.get_tax_settings(user_id),
        "tax_lots": None,
        "tax_years": [],
        "stamp": stamp,
    }
    summary = Counter()
    with registry_db.transaction() as connection:
        real_venues: dict[str, str] = {}
        for name, file_venue in draft.file_venues.items():
            choice = _venue_choice(draft, name)
            if choice["action"] == "match":
                real_venues[name] = choice["venue_id"]
                continue
            venue = crypto_db.insert_venue(
                user_id,
                {
                    "name": name[:80],
                    "kind": "manual",
                    "custody": file_venue.get("custody")
                    if file_venue.get("custody") in ("self", "platform")
                    else "self",
                    "note": (str(file_venue.get("note") or "").strip()[:500] or None),
                    "archived": bool(file_venue.get("archived")),
                    "tax_container": (
                        str(file_venue.get("tax_container") or "").strip()[:80] or None
                    ),
                    "stamp_duty_paid": bool(file_venue.get("stamp_duty_withheld")),
                },
            )
            real_venues[name] = venue["id"]
            undo["venues"].append(venue["id"])
            summary["venues"] += 1
        real_assets: dict[str, str] = {}
        for key, file_asset in draft.file_assets.items():
            choice = _asset_choice(draft, key)
            if choice["action"] == "match":
                real_assets[key] = choice["asset_id"]
                # «Scambio rilevante dal» del file vale anche per l'asset che
                # c'era già o che si è aggiunto da CoinGecko nella bozza (USDC),
                # se non ne ha una sua: una data scelta nell'app non si tocca.
                wanted = relevant_from(file_asset)
                current = crypto_db.get_asset(choice["asset_id"])
                if wanted and current and not current.get("swap_relevant_from"):
                    crypto_db.update_asset(
                        choice["asset_id"], {"swap_relevant_from": wanted}
                    )
                    undo["asset_relevance"].append(choice["asset_id"])
                    summary["relevance"] += 1
                continue
            symbol = str(file_asset.get("symbol") or key)
            if choice["action"] == "fiat":
                fields = {
                    "symbol": crypto_assets.FIATS[symbol.upper()]["symbol"],
                    "name": crypto_assets.FIATS[symbol.upper()]["name"],
                    "kind": "fiat",
                    "fiat_currency": symbol.upper(),
                    "anchor": symbol.upper(),
                }
            else:
                fields = {
                    "symbol": symbol[:40],
                    "name": str(file_asset.get("name") or symbol)[:120],
                    "kind": _kind(file_asset),
                    "swap_relevant_from": relevant_from(file_asset),
                }
            asset = crypto_db.insert_asset(fields, user_id)
            real_assets[key] = asset["id"]
            undo["assets"].append(asset["id"])
            summary["assets"] += 1

        def real(legs: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out = []
            for leg in legs:
                venue_id, asset_id = leg["venue_id"], leg["asset_id"]
                if venue_id.startswith("new-venue:"):
                    venue_id = real_venues[venue_id.removeprefix("new-venue:")]
                if asset_id.startswith("new-asset:"):
                    asset_id = real_assets[asset_id.removeprefix("new-asset:")]
                out.append({**leg, "venue_id": venue_id, "asset_id": asset_id})
            return out

        assets_now = {a["id"]: a for a in crypto_db.list_assets()}
        for entry in rows:
            status = entry["status"]
            if status in ("same", "kept"):
                if status == "same":
                    registry_db.set_import_digest(
                        connection, entry["operation"]["id"], entry["digest"]
                    )
                summary["same"] += 1
                continue
            if status == "changed" and entry["decision"] == "app":
                registry_db.set_import_digest(
                    connection, entry["operation"]["id"], entry["digest"]
                )
                summary["kept_app"] += 1
                continue
            fields = dict(entry["fields"])
            legs = real(entry["legs"])
            if (
                fields["kind"] in operations.VALUED_KINDS
                and fields.get("eur_value") is None
            ):
                value, source, _ = _value_for(
                    draft, {**entry, "legs": legs}, assets_now
                )
                if value is not None:
                    fields["eur_value"] = value
                    fields["eur_value_source"] = source
                    summary["valued"] += 1
            fields.update(import_batch_id=batch_id, import_digest=entry["digest"])
            if status == "new":
                operation_id = registry_db.insert_operation(
                    connection, user_id, fields, legs, stamp=stamp
                )
                undo["created"].append(operation_id)
                summary["created"] += 1
            else:
                current = entry["operation"]
                undo["updated"].append(_snapshot(current))
                registry_db.update_operation(
                    connection, user_id, current["id"], fields, legs, stamp=stamp
                )
                summary["updated"] += 1

        opening = draft.payload.get("tax_opening")
        if opening and opening.get("start"):
            undo["tax_lots"] = registry_db.list_opening_lots(user_id)
            start = operations.parse_instant(opening["start"], allow_future=True)
            registry_db.save_tax_settings(
                connection,
                user_id,
                tax_start=operations.format_instant(start),
                tax_start_local=opening.get("start_local"),
                import_batch_id=batch_id,
            )
            lots = []
            for lot in opening.get("lots") or []:
                key = str(lot.get("asset"))
                if key not in real_assets:
                    raise ServiceError(
                        f"Strato di apertura con l'asset «{key}» fuori dal file."
                    )
                lots.append(
                    {
                        "asset_id": real_assets[key],
                        "quantity": format_quantity(
                            operations.parse_signed(lot["quantity"])
                        ),
                        "cost_eur": format_quantity(
                            operations.parse_signed(lot["cost_eur"])
                        ),
                        "acquired_at": operations.format_instant(
                            operations.parse_instant(lot["acquired_at"])
                        ),
                        "source_ref": lot.get("source_ref"),
                        "note": lot.get("note"),
                    }
                )
            registry_db.replace_opening_lots(connection, user_id, lots, batch_id)
            summary["lots"] = len(lots)
        existing_years = {y["year"]: y for y in registry_db.list_tax_years(user_id)}
        for year in draft.payload.get("tax_years") or []:
            number = int(year["year"])
            undo["tax_years"].append(
                {"year": number, "before": existing_years.get(number)}
            )
            data = {
                key: value
                for key, value in year.items()
                if key not in ("year", "status", "origin")
            }
            registry_db.save_tax_year(
                connection,
                user_id,
                number,
                status="closed" if year.get("status") == "closed" else "open",
                origin=str(year.get("origin") or "file")[:40],
                data=data,
                import_batch_id=batch_id,
            )
            summary["years"] += 1
        registry_db.mark_committed(
            connection, batch_id, summary=dict(summary), undo=undo, stamp=stamp
        )
    if draft.payload.get("prices"):
        # Dopo la transazione: i prezzi vanno nella cache con le sue scritture.
        if admin:
            prices = _apply_prices(draft.payload, real_assets)
            summary["prices_assets"] = prices.get("assets", 0)
            summary["prices_rows"] = prices.get("rows", 0)
            summary["prices_series"] = prices.get("adopted", 0)
            if prices.get("failed"):
                summary["prices_failed"] = len(prices["failed"])
        else:
            summary["prices_skipped"] = len(draft.payload["prices"])
        registry_db.save_summary(batch_id, dict(summary))
    return {
        "summary": dict(summary),
        "batch": _batch_view(require_batch(user_id, batch_id)),
    }


def _snapshot(operation: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": operation["id"],
        "fields": {
            column: operation.get(column) for column in registry_db.OPERATION_COLUMNS
        },
        "legs": [
            {
                "venue_id": leg["venue_id"],
                "network": leg.get("network"),
                "asset_id": leg["asset_id"],
                "quantity": leg["quantity"],
                "role": leg["role"],
                "cost_eur": leg.get("cost_eur"),
            }
            for leg in operation["legs"]
        ],
        "updated_at": operation["updated_at"],
    }


# ------------------------------------------------------------------ elenco e annullamento


def undo_blocker(user_id: str, batch: dict[str, Any]) -> str | None:
    """Perche' l'importazione non si annulla, o None se si puo'."""
    if batch["status"] != "committed":
        return "Solo un'importazione registrata si annulla."
    undo = batch.get("undo") or {}
    stamp = undo.get("stamp")
    ids = list(undo.get("created") or []) + [
        item["id"] for item in undo.get("updated") or []
    ]
    current = {
        op["id"]: op for op in registry_db.list_operations(user_id, operation_ids=ids)
    }
    for operation_id in ids:
        operation = current.get(operation_id)
        if operation is None:
            return "Un'operazione importata è stata tolta: l'importazione non si annulla più in blocco."
        if operation["updated_at"] != stamp:
            return "Un'operazione importata è stata modificata: l'importazione non si annulla più in blocco."
    return None


def list_batches(user_id: str) -> list[dict[str, Any]]:
    views = []
    for batch in registry_db.list_batches(user_id):
        view = _batch_view(batch)
        if batch["status"] == "committed":
            full = registry_db.get_batch(user_id, batch["id"]) or batch
            view["undo_blocker"] = undo_blocker(user_id, full)
        views.append(view)
    return views


def undo(user_id: str, batch_id: str) -> dict[str, Any]:
    batch = require_batch(user_id, batch_id)
    blocker = undo_blocker(user_id, batch)
    if blocker:
        raise ConflictError(blocker, code="crypto_import_locked")
    plan = batch["undo"] or {}
    with registry_db.transaction() as connection:
        for operation_id in plan.get("created") or []:
            registry_db.delete_operation(connection, user_id, operation_id)
        for item in plan.get("updated") or []:
            registry_db.update_operation(
                connection,
                user_id,
                item["id"],
                item["fields"],
                item["legs"],
                stamp=item["updated_at"],
            )
        if plan.get("tax_lots") is not None:
            registry_db.replace_opening_lots(
                connection,
                user_id,
                plan["tax_lots"],
                None,
            )
            before = plan.get("tax_settings")
            if before:
                registry_db.save_tax_settings(
                    connection,
                    user_id,
                    tax_start=before.get("tax_start"),
                    tax_start_local=before.get("tax_start_local"),
                    import_batch_id=before.get("import_batch_id"),
                )
            else:
                registry_db.delete_tax_settings(connection, user_id)
        for item in plan.get("tax_years") or []:
            before = item.get("before")
            if before:
                registry_db.save_tax_year(
                    connection,
                    user_id,
                    int(item["year"]),
                    status=before["status"],
                    origin=before["origin"],
                    data=before["data"],
                    import_batch_id=before.get("import_batch_id"),
                )
            else:
                registry_db.delete_tax_year(connection, user_id, int(item["year"]))
        for venue_id in plan.get("venues") or []:
            if not registry_db.venue_has_legs(venue_id):
                crypto_db.delete_venue(user_id, venue_id)
        for asset_id in plan.get("asset_relevance") or []:
            if crypto_db.get_asset(asset_id):
                crypto_db.update_asset(asset_id, {"swap_relevant_from": None})
        for asset_id in plan.get("assets") or []:
            if not crypto_db.asset_in_use(asset_id):
                crypto_db.delete_asset(asset_id)
        registry_db.mark_undone(connection, batch_id)
    return {"batch": _batch_view(require_batch(user_id, batch_id))}
