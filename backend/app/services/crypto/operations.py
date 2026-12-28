"""Il registro dei fatti: operazioni a una o piu' gambe (docs/technical/cripto.md §5).

Un'operazione ha un tipo, un istante in UTC, le gambe (venue, rete, asset,
quantita' con segno, ruolo) e cio' che serve dopo al fisco: controvalore in
euro, rilevanza, trattamenti. Il registro non interpreta: gli strati e le
imposte li calcola il motore dei giri C7 e C8, e qui si conserva soltanto il
fatto con le scelte dell'utente.

Convenzioni delle gambe (le stesse del formato di scambio):

- ``in`` entra (quantita' positiva), ``out`` esce e ``fee`` e' la commissione
  (negative);
- un trasferimento fra venue proprie ha l'uscita e l'entrata dello stesso
  asset, e la commissione a parte: l'entrata non supera mai l'uscita;
- versamento e prelievo da e verso l'esterno sono trasferimenti con una gamba;
- un pagamento in cripto (``sell`` con sottotipo ``payment``) non ha la gamba
  degli euro, che vanno subito al pagamento.
"""

from __future__ import annotations

import calendar
import hashlib
import json
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from app.db import crypto as crypto_db
from app.db import crypto_registry as registry_db
from app.services import fx, identifier_masking
from app.services.crypto import networks
from app.services.crypto.prices import (
    in_use,
    known_usd_closes,
    latest_usd_close,
    utc_today,
)
from app.services.crypto.venues import MAX_DECIMALS, format_quantity
from app.services.errors import NotFoundError, ServiceError

KINDS = (
    "buy",
    "sell",
    "swap",
    "transfer",
    "reward",
    "spend",
    "fee",
    "adjustment",
    "opening",
)
ROLES = ("in", "out", "fee")
#: I sottotipi noti; il formato ne accetta altri, che si mostrano come sono.
SUBTYPES = {
    "reward": ("staking", "interest", "airdrop", "cashback", "pool"),
    "transfer": ("deposit", "withdrawal"),
    "sell": ("payment", "convert"),
    #: Rettifica di costo: cambia il costo degli strati, non le quantita'.
    "adjustment": ("cost",),
    "buy": ("convert",),
    "swap": (
        "convert",
        "dust",
        "pool_deposit",
        "pool_withdrawal",
        "loan_open",
        "loan_close",
        "compound_adjustment",
    ),
}
NETWORKS = networks.ALL_NETWORKS
VALUATIONS = ("daily_close", "month_average")
_MAX_TEXT = 1000
_ROME = ZoneInfo("Europe/Rome")
_MAX_LEGS = 60
#: Due quantita' sono uguali entro questo scarto (relativo, o assoluto sotto 1).
TOLERANCE = Decimal("1e-10")


# ------------------------------------------------------------------ istanti


def parse_instant(value: Any, *, allow_future: bool = False) -> datetime:
    """Un istante ISO in UTC: con «Z», con un fuso, o senza (si intende UTC)."""
    text = str(value or "").strip()
    if not text:
        raise ServiceError("Indica data e ora dell'operazione.")
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ServiceError(f"«{value}» non è una data e ora valida.") from exc
    moment = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    if moment.year < 2009:
        raise ServiceError("La data è anteriore alla prima cripto-attività.")
    if not allow_future and moment > datetime.now(UTC) + timedelta(minutes=5):
        raise ServiceError("La data è nel futuro.")
    return moment.replace(microsecond=0)


def format_instant(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ quantita'


def parse_signed(value: Any) -> Decimal:
    """Una quantita' esatta con segno, da testo decimale col punto o la virgola."""
    text = str(value).strip().replace(" ", "")
    if "," in text and "." in text:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        text = text.replace(thousands, "").replace(decimal, ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        quantity = Decimal(text)
    except InvalidOperation as exc:
        raise ServiceError(f"«{value}» non è una quantità.") from exc
    if not quantity.is_finite():
        raise ServiceError(f"«{value}» non è una quantità.")
    exponent = quantity.normalize().as_tuple().exponent
    if isinstance(exponent, int) and -exponent > MAX_DECIMALS:
        raise ServiceError(f"Al massimo {MAX_DECIMALS} decimali: «{value}».")
    if abs(quantity) >= Decimal(10) ** 15:
        raise ServiceError("Quantità troppo grande.")
    return quantity


def same_quantity(a: Decimal, b: Decimal) -> bool:
    scale = max(abs(a), abs(b), Decimal(1))
    return abs(a - b) <= TOLERANCE * scale


def _money(value: Any, label: str) -> float | None:
    if value is None or value == "":
        return None
    try:
        amount = float(parse_signed(value))
    except ServiceError as exc:
        raise ServiceError(f"{label}: {exc}") from exc
    if amount < 0:
        raise ServiceError(f"{label}: un importo in euro non è negativo.")
    return round(amount, 6)


def _text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:_MAX_TEXT] or None


# ------------------------------------------------------------------ prezzi


def _usd_close_on(asset: dict[str, Any], day: date) -> float | None:
    found = latest_usd_close(asset, day)
    # Una chiusura di piu' di una settimana prima non e' il prezzo del giorno.
    if found is None or (day - found[0]).days > 7:
        return None
    return found[1]


def eur_price_on(asset: dict[str, Any], day: date) -> float | None:
    """Il prezzo in euro alla chiusura del giorno D (le 24:00 UTC), dalla cache."""
    if asset["kind"] == "fiat":
        currency = asset.get("fiat_currency")
        if currency == "EUR":
            return 1.0
        return fx.get_rate_on(currency, day, day) if currency else None
    close = _usd_close_on(asset, day)
    rate = fx.get_rate_on("USD", day, day)
    return close * rate if close is not None and rate else None


def eur_month_average(asset: dict[str, Any], year: int, month: int) -> float | None:
    """La media dei prezzi giornalieri in euro del mese (fino a ieri)."""
    first = date(year, month, 1)
    last = min(
        date(year, month, calendar.monthrange(year, month)[1]),
        utc_today() - timedelta(days=1),
    )
    if last < first:
        return None
    if asset["kind"] == "fiat":
        return eur_price_on(asset, last)
    closes = known_usd_closes(asset, first, last)
    rates = fx.get_rate_series("USD", first, last)
    prices = [closes[day] * rates[day] for day in closes if day in rates]
    return sum(prices) / len(prices) if prices else None


def value_of(
    asset: dict[str, Any], quantity: Decimal, moment: datetime, method: str
) -> float | None:
    """Il controvalore di una quantita' con il metodo dato, o None senza prezzo."""
    if method == "month_average":
        price = eur_month_average(asset, moment.year, moment.month)
    else:
        price = eur_price_on(asset, moment.date())
    return round(float(abs(quantity)) * price, 2) if price is not None else None


def price_hint(asset_id: str, at: Any) -> dict[str, Any]:
    """Il prezzo del giorno di un asset, per i controlli del modulo."""
    asset = crypto_db.get_asset(asset_id)
    if asset is None:
        raise NotFoundError("Asset non trovato nell'anagrafica.")
    moment = parse_instant(at, allow_future=True)
    day = min(moment.date(), utc_today())
    price = eur_price_on(asset, day)
    if price is None and day == utc_today():
        day = day - timedelta(days=1)
        price = eur_price_on(asset, day)
    return {
        "asset_id": asset_id,
        "date": day.isoformat(),
        "price_eur": price,
        "month_average_eur": eur_month_average(asset, moment.year, moment.month),
    }


# ------------------------------------------------------------------ validazione


def _check_structure(
    kind: str, subtype: str | None, legs: list[dict[str, Any]], assets: dict
) -> None:
    """Le gambe che ogni tipo deve avere; il messaggio dice cosa manca."""
    ins = [leg for leg in legs if leg["role"] == "in"]
    outs = [leg for leg in legs if leg["role"] == "out"]

    def fiat(leg: dict[str, Any]) -> bool:
        return assets[leg["asset_id"]]["kind"] == "fiat"

    if not legs:
        raise ServiceError("Un'operazione ha almeno una gamba.")
    if kind == "buy":
        if not outs or not all(fiat(leg) for leg in outs):
            raise ServiceError("Un acquisto spende euro (o un'altra valuta).")
        if not ins:
            raise ServiceError("Un acquisto riceve almeno un asset.")
    elif kind == "sell":
        if not outs:
            raise ServiceError("Una vendita cede almeno un asset.")
        if subtype == "payment":
            if ins:
                raise ServiceError(
                    "Un pagamento in cripto non riceve niente: gli euro vanno "
                    "subito a pagare."
                )
        elif not ins or not all(fiat(leg) for leg in ins):
            raise ServiceError("Una vendita riceve euro (o un'altra valuta).")
    elif kind == "swap":
        if not outs or not ins:
            raise ServiceError("Uno scambio cede e riceve almeno un asset.")
    elif kind == "transfer":
        if subtype == "deposit":
            if outs or not ins:
                raise ServiceError("Un versamento dall'esterno ha solo l'entrata.")
        elif subtype == "withdrawal":
            if ins or not outs:
                raise ServiceError("Un prelievo verso l'esterno ha solo l'uscita.")
        else:
            if not outs or not ins:
                raise ServiceError("Un trasferimento ha un'uscita e un'entrata.")
            moved = {leg["asset_id"] for leg in ins + outs}
            if len(moved) != 1:
                raise ServiceError(
                    "Un trasferimento sposta un asset solo: un cambio di asset è "
                    "uno scambio."
                )
            sent = -sum((leg["_quantity"] for leg in outs), Decimal(0))
            received = sum((leg["_quantity"] for leg in ins), Decimal(0))
            if received > sent and not same_quantity(received, sent):
                symbol = assets[next(iter(moved))]["symbol"]
                raise ServiceError(
                    f"Arriva più di quanto parte: {format_quantity(received - sent)} "
                    f"{symbol} in più. Un trasferimento non crea monete."
                )
    elif kind == "reward":
        if not ins or outs:
            raise ServiceError("Un provento ha solo entrate (e la sua commissione).")
    elif kind == "spend":
        if not outs or ins:
            raise ServiceError("Un'uscita senza contropartita non riceve niente.")
    elif kind == "fee":
        if ins:
            raise ServiceError("Una commissione non riceve niente.")
    elif kind == "adjustment" and subtype == "cost":
        if any(leg["role"] != "in" or fiat(leg) for leg in legs):
            raise ServiceError(
                "Una rettifica di costo tocca il costo di una cripto: gambe in "
                "entrata, senza valute."
            )
        if len({leg["asset_id"] for leg in legs}) != len(legs):
            raise ServiceError("Una rettifica di costo nomina ogni asset una volta.")
    elif kind == "adjustment":
        if len(legs) != 1 or legs[0]["role"] == "fee":
            raise ServiceError(
                "Una rettifica ha una gamba sola: una quantità in più o in meno."
            )
    elif kind == "opening":
        if outs or not ins or any(leg["role"] != "in" for leg in legs):
            raise ServiceError("Un'apertura ha solo entrate: i saldi iniziali.")


def normalize(
    user_id: str,
    payload: dict[str, Any],
    *,
    venues: dict[str, dict[str, Any]] | None = None,
    assets: dict[str, dict[str, Any]] | None = None,
    allow_future: bool = False,
    imported: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Controlla un'operazione e la riscrive nella forma del database.

    Le quantita' arrivano con o senza segno: il ruolo lo decide (in > 0, out e
    fee < 0), e un segno in contrasto con il ruolo e' un errore. Una riga
    importata (`imported`) non deve avere motivo e nota delle scelte forzate:
    le ha decise il file.
    """
    venues = venues if venues is not None else _venues(user_id)
    assets = assets if assets is not None else _assets()
    kind = str(payload.get("kind") or "")
    if kind not in KINDS:
        raise ServiceError("Tipo di operazione non riconosciuto.")
    subtype = _text(payload.get("subtype"))
    if subtype and len(subtype) > 40:
        raise ServiceError("Sottotipo troppo lungo.")
    moment = parse_instant(payload.get("at"), allow_future=allow_future)
    raw_legs = payload.get("legs") or []
    cost_only = kind == "adjustment" and subtype == "cost"
    if len(raw_legs) > _MAX_LEGS:
        raise ServiceError(f"Al massimo {_MAX_LEGS} gambe.")
    legs: list[dict[str, Any]] = []
    for raw in raw_legs:
        venue_id = str(raw.get("venue_id") or "")
        if venue_id not in venues:
            raise ServiceError("Una gamba nomina una venue che non è tua.")
        asset_id = str(raw.get("asset_id") or "")
        if asset_id not in assets:
            raise ServiceError("Una gamba nomina un asset fuori dall'anagrafica.")
        role = raw.get("role")
        if role not in ROLES:
            raise ServiceError("Ruolo della gamba non riconosciuto.")
        quantity = parse_signed(raw.get("quantity"))
        if quantity == 0 and not cost_only:
            raise ServiceError("Una gamba ha una quantità diversa da zero.")
        if cost_only and quantity != 0:
            raise ServiceError(
                "Una rettifica di costo non cambia le quantità: la gamba ha "
                "quantità zero."
            )
        sign_given = str(raw.get("quantity")).strip().startswith(("-", "+"))
        if sign_given and (quantity > 0) != (role == "in"):
            raise ServiceError(
                "Il segno della quantità non corrisponde al ruolo: entra è "
                "positivo, esce e commissione negativi."
            )
        quantity = abs(quantity) if role == "in" else -abs(quantity)
        network = _text(raw.get("network"))
        if network is not None and network not in NETWORKS:
            raise ServiceError(f"Rete non riconosciuta: {network}.")
        cost = raw.get("cost_eur")
        cost_text = None
        if cost not in (None, ""):
            if role != "in":
                raise ServiceError("Un costo si indica solo su una gamba in entrata.")
            cost_value = parse_signed(cost)
            if cost_value < 0 and not cost_only:
                raise ServiceError("Il costo di una gamba non è negativo.")
            cost_text = format_quantity(cost_value)
        if cost_only and (cost_text is None or parse_signed(cost_text) == 0):
            raise ServiceError(
                "Una rettifica di costo indica di quanto cambia il costo, in euro."
            )
        legs.append(
            {
                "venue_id": venue_id,
                "network": network,
                "asset_id": asset_id,
                "quantity": format_quantity(quantity),
                "role": role,
                "cost_eur": cost_text,
                "_quantity": quantity,
            }
        )
    _check_structure(kind, subtype, legs, assets)

    relevance = payload.get("relevance") or "auto"
    if relevance not in ("auto", "yes", "no"):
        raise ServiceError("Rilevanza non riconosciuta.")
    relevance_note = _text(payload.get("relevance_note"))
    if (
        relevance != "auto"
        and not relevance_note
        and kind in ("swap", "sell")
        and not imported
    ):
        raise ServiceError("Forzare la rilevanza chiede una nota.")
    valuation = payload.get("valuation") or None
    if valuation is not None and valuation not in VALUATIONS:
        raise ServiceError("Metodo di valutazione non riconosciuto.")
    adjustment_cost = payload.get("adjustment_cost") or None
    if adjustment_cost not in (None, "keep", "exits"):
        raise ServiceError("Trattamento del costo non riconosciuto.")
    reason = _text(payload.get("reason"))
    if kind in ("adjustment", "spend") and not reason and not imported:
        raise ServiceError("Scrivi il motivo: resta nel registro.")
    exclusion = payload.get("tax_exclusion") or None
    if exclusion is not None and not isinstance(exclusion, dict):
        raise ServiceError("Esclusione non riconosciuta.")
    if exclusion is not None:
        if kind not in ("reward", "sell", "swap"):
            raise ServiceError(
                "Si escludono un provento o una cessione: le altre operazioni non "
                "hanno un risultato fiscale."
            )
        exclusion_reason = _text(exclusion.get("reason"))
        if not exclusion_reason and not imported:
            raise ServiceError("Un'esclusione chiede il motivo: resta nel registro.")
        exclusion = {
            "reason": exclusion_reason or "",
            "effect": "zero_cost" if kind == "reward" else "cost_exits",
        }

    eur_value = _money(payload.get("eur_value"), "Controvalore")
    fields = {
        "kind": kind,
        "subtype": subtype,
        "at": format_instant(moment),
        "eur_value": eur_value,
        "eur_value_source": (
            ("file" if imported else "manual") if eur_value is not None else None
        ),
        "valuation": valuation,
        "relevance": relevance,
        "relevance_note": relevance_note,
        "declared": (
            bool(payload["declared"])
            if kind == "reward" and payload.get("declared") is not None
            else (True if kind == "reward" else None)
        ),
        "as_loss": (
            bool(payload["as_loss"])
            if kind == "spend" and payload.get("as_loss") is not None
            else None
        ),
        "adjustment_cost": adjustment_cost if kind == "adjustment" else None,
        "tax_exclusion": exclusion,
        "reason": reason,
        "note": _text(payload.get("note")),
    }
    for leg in legs:
        leg.pop("_quantity")
    return fields, legs


def _venues(user_id: str) -> dict[str, dict[str, Any]]:
    return {venue["id"]: venue for venue in crypto_db.list_venues(user_id)}


def _assets() -> dict[str, dict[str, Any]]:
    return {asset["id"]: asset for asset in crypto_db.list_assets()}


# ------------------------------------------------------------------ impronta


def digest(fields: dict[str, Any], legs: list[dict[str, Any]]) -> str:
    """L'impronta del contenuto: dice se una riga importata e' cambiata.

    Conta il fatto (tipo, istante, gambe) e le scelte (rilevanza, trattamenti,
    motivo); non conta l'origine ne' un controvalore calcolato dall'app.
    """
    # Un valore calcolato dall'app con un metodo e un valore mancante con lo
    # stesso metodo dicono la stessa cosa: «si valuta cosi'».
    value = fields.get("eur_value")
    if fields.get("eur_value_source") in VALUATIONS or (
        value is None and fields.get("valuation")
    ):
        value_key: Any = ["valuation", fields.get("valuation")]
    elif value is None:
        value_key = ["missing"]
    else:
        value_key = round(float(value), 2)
    content = {
        "kind": fields.get("kind"),
        "subtype": fields.get("subtype"),
        "at": fields.get("at"),
        "value": value_key,
        "relevance": fields.get("relevance") or "auto",
        "relevance_note": fields.get("relevance_note"),
        "declared": fields.get("declared"),
        "as_loss": fields.get("as_loss"),
        "adjustment_cost": fields.get("adjustment_cost"),
        "tax_exclusion": fields.get("tax_exclusion"),
        "reason": fields.get("reason"),
        "note": fields.get("note"),
        "legs": sorted(
            [
                leg["venue_id"],
                leg.get("network") or "",
                leg["asset_id"],
                format_quantity(Decimal(str(leg["quantity"]))),
                leg["role"],
                format_quantity(Decimal(str(leg["cost_eur"])))
                if leg.get("cost_eur") not in (None, "")
                else "",
            ]
            for leg in legs
        ),
    }
    text = json.dumps(content, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


# ------------------------------------------------------------------ scritture


#: I tipi il cui controvalore l'app sa calcolare da un metodo: il provento
#: (l'asset che entra), il pagamento in cripto e l'uscita (l'asset che esce).
VALUED_KINDS = ("reward", "sell", "spend")


def valued_leg(kind: str, legs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """La gamba che da' il controvalore, se e' una sola."""
    if kind not in VALUED_KINDS:
        return None
    wanted = [
        leg for leg in legs if leg["role"] == ("in" if kind == "reward" else "out")
    ]
    return wanted[0] if len(wanted) == 1 else None


def _value_reward(fields: dict[str, Any], legs: list[dict[str, Any]]) -> None:
    """Senza valore e con un metodo: lo valuta l'app, se ha i prezzi."""
    if fields.get("eur_value") is not None or not fields.get("valuation"):
        return
    leg = valued_leg(fields["kind"], legs)
    if leg is None:
        return
    method = fields["valuation"]
    asset = crypto_db.get_asset(leg["asset_id"])
    if asset is None:
        return
    value = value_of(
        asset, Decimal(leg["quantity"]), parse_instant(fields["at"]), method
    )
    if value is not None:
        fields["eur_value"] = value
        fields["eur_value_source"] = method


def options(user_id: str) -> dict[str, Any]:
    """Venue e asset per il modulo, senza valori ne' controlli: leggero."""
    addresses: dict[str, set[str]] = defaultdict(set)
    for address in crypto_db.list_addresses(user_id):
        if address["family"] == "bitcoin":
            addresses[address["venue_id"]].add("bitcoin")
        else:
            addresses[address["venue_id"]].update(address.get("networks") or [])
    return {
        "venues": [
            {
                "id": venue["id"],
                "name": venue["name"],
                "kind": venue["kind"],
                "archived": venue["archived"],
                "networks": sorted(addresses.get(venue["id"], set())),
            }
            for venue in crypto_db.list_venues(user_id)
        ],
        "assets": [
            {
                **_asset_summary(asset, asset["id"]),
                "fiat_currency": asset.get("fiat_currency"),
                "swap_relevant_from": asset.get("swap_relevant_from"),
                "priced": asset["kind"] == "fiat" or in_use(asset) is not None,
            }
            for asset in crypto_db.list_assets()
        ],
        "networks": list(NETWORKS),
        "empty": registry_db.operation_count(user_id) == 0,
        # Gli anni chiusi (dall'Excel o nell'app): il modulo avvisa e chiede
        # conferma per una data che vi cade (giro C8).
        "closed_years": [
            {"year": year["year"], "origin": year["origin"]}
            for year in registry_db.list_tax_years(user_id)
            if year["status"] == "closed"
        ],
    }


def create(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    fields, legs = normalize(user_id, payload)
    _value_reward(fields, legs)
    fields.update(source="manual", source_ref=None)
    with registry_db.transaction() as connection:
        operation_id = registry_db.insert_operation(connection, user_id, fields, legs)
    return describe_one(user_id, operation_id)


def update(user_id: str, operation_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Il fatto e le scelte cambiano; origine e riferimento restano."""
    current = require(user_id, operation_id)
    fields, legs = normalize(user_id, payload)
    for key in ("note", "relevance_note"):
        # Una nota letta con gli identificativi accorciati e rimandata com'era.
        fields[key] = identifier_masking.restore(fields.get(key), current.get(key))
    for key in (
        "source",
        "source_ref",
        "source_local_time",
        "confirmed_by",
        "import_batch_id",
        "import_digest",
    ):
        fields[key] = current.get(key)
    previous = current.get("eur_value")
    if (
        previous is not None
        and fields.get("eur_value") is not None
        and round(float(fields["eur_value"]), 2) == round(float(previous), 2)
    ):
        # Il modulo rimanda il valore che mostrava: non diventa «a mano».
        fields["eur_value"] = previous
        fields["eur_value_source"] = current.get("eur_value_source")
    _value_reward(fields, legs)
    if digest(fields, legs) == digest(current, current["legs"]):
        return describe_one(user_id, operation_id)
    with registry_db.transaction() as connection:
        registry_db.update_operation(connection, user_id, operation_id, fields, legs)
    return describe_one(user_id, operation_id)


def delete(user_id: str, operation_id: str) -> None:
    require(user_id, operation_id)
    with registry_db.transaction() as connection:
        registry_db.delete_operation(connection, user_id, operation_id)


def require(user_id: str, operation_id: str) -> dict[str, Any]:
    operation = registry_db.get_operation(user_id, operation_id)
    if operation is None:
        raise NotFoundError("Operazione non trovata.")
    return operation


# ------------------------------------------------------------------ lettura

_KIND_LABELS = {
    "buy": "Acquisto",
    "sell": "Vendita",
    "swap": "Scambio",
    "transfer": "Trasferimento",
    "reward": "Provento",
    "spend": "Uscita",
    "fee": "Commissione",
    "adjustment": "Rettifica",
    "opening": "Apertura",
}


def relevance_of(
    operation: dict[str, Any], assets: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """La rilevanza fiscale e il perche', solo per scambi e vendite."""
    kind = operation["kind"]
    if kind not in ("swap", "sell"):
        return None
    forced = operation.get("relevance") or "auto"
    if forced != "auto":
        return {
            "relevant": forced == "yes",
            "forced": True,
            "why": operation.get("relevance_note") or "forzata",
        }
    if kind == "sell":
        payment = operation.get("subtype") == "payment"
        return {
            "relevant": True,
            "forced": False,
            "why": "pagamento in cripto" if payment else "cessione contro euro",
        }
    received = [
        assets.get(leg["asset_id"]) for leg in operation["legs"] if leg["role"] == "in"
    ]
    marked = [
        asset
        for asset in received
        if asset and swap_relevant_on(asset, operation["at"])
    ]
    if marked:
        return {
            "relevant": True,
            "forced": False,
            "why": ", ".join(
                f"{asset['symbol']} è «scambio rilevante» dal "
                f"{_italian_day(asset['swap_relevant_from'])}"
                for asset in marked
            ),
        }
    later = [asset for asset in received if asset and asset.get("swap_relevant_from")]
    if later:
        return {
            "relevant": False,
            "forced": False,
            "why": ", ".join(
                f"{asset['symbol']} è «scambio rilevante» solo dal "
                f"{_italian_day(asset['swap_relevant_from'])}"
                for asset in later
            ),
        }
    symbols = ", ".join(asset["symbol"] for asset in received if asset)
    return {
        "relevant": False,
        "forced": False,
        "why": f"{symbols} non è marcato «scambio rilevante»",
    }


def _italian_day(value: str) -> str:
    day = date.fromisoformat(str(value))
    return "sempre" if day.year <= 1970 else day.strftime("%d/%m/%Y")


def local_day(at: Any) -> date:
    """Il giorno in ora italiana di un istante: le date della norma sono italiane."""
    return parse_instant(at, allow_future=True).astimezone(_ROME).date()


def swap_relevant_on(asset: dict[str, Any], at: Any) -> bool:
    """Uno scambio verso l'asset in quell'istante e' rilevante (E8)."""
    start = asset.get("swap_relevant_from")
    return bool(start) and local_day(at) >= date.fromisoformat(str(start))


def attention_of(
    operation: dict[str, Any], assets: dict[str, dict[str, Any]]
) -> list[str]:
    """Cosa chiede una mano: proventi senza valore, trattamenti da decidere."""
    notes = []
    if operation["kind"] == "reward" and operation.get("eur_value") is None:
        if operation.get("valuation") or operation.get("declared") is not False:
            received = [
                assets.get(leg["asset_id"])
                for leg in operation["legs"]
                if leg["role"] == "in"
            ]
            unpriced = [
                asset["symbol"] for asset in received if asset and not in_use(asset)
            ]
            if unpriced:
                notes.append(
                    f"{', '.join(unpriced)} non ha prezzi: completa l'asset con "
                    "l'id CoinGecko o scrivi il valore a mano."
                )
            else:
                notes.append(
                    "Provento senza controvalore: mancano i prezzi di quel giorno, "
                    "scrivi il valore a mano."
                )
    if (
        operation["kind"] == "sell"
        and operation.get("eur_value") is None
        and operation.get("valuation")
    ):
        notes.append(
            "Pagamento senza controvalore: mancano i prezzi di quel giorno, scrivi "
            "il valore a mano."
        )
    if operation["kind"] == "spend" and operation.get("as_loss") is None:
        notes.append(
            "Vale come minusvalenza? Fino alla risposta l'uscita toglie quantità e "
            "costo, senza risultato."
        )
    return notes


def treatment_of(
    operation: dict[str, Any], assets: dict[str, dict[str, Any]]
) -> list[dict[str, str]]:
    """Le pillole del trattamento: cosa e' forzato, non dichiarato, da valutare."""
    pills: list[dict[str, str]] = []
    if operation.get("subtype") == "compound_adjustment":
        pills.append({"tone": "info", "label": "rettifica composta"})
    relevance = relevance_of(operation, assets)
    if relevance:
        label = "rilevante" if relevance["relevant"] else "non rilevante"
        if operation["kind"] == "sell" and operation.get("subtype") == "payment":
            label += " · pagamento"
        else:
            label += " · forzato" if relevance["forced"] else " · auto"
        pills.append({"tone": "neutral", "label": label})
    if operation["kind"] == "reward":
        pills.append(
            {
                "tone": "neutral",
                "label": "dichiarato"
                if operation.get("declared") is not False
                else "non dichiarato",
            }
        )
    if operation["kind"] == "adjustment" and operation.get("subtype") == "cost":
        total = sum(
            (Decimal(str(leg.get("cost_eur") or 0)) for leg in operation["legs"]),
            Decimal(0),
        )
        pills.append(
            {
                "tone": "estimate",
                "label": "rettifica di costo"
                if len(operation["legs"]) > 1 and total == 0
                else ("costo in più" if total > 0 else "costo in meno"),
            }
        )
    elif operation["kind"] == "adjustment":
        leg = operation["legs"][0] if operation["legs"] else None
        if leg and leg["role"] == "in":
            cost = leg.get("cost_eur")
            pills.append(
                {
                    "tone": "estimate",
                    "label": "in più · costo zero"
                    if cost in (None, "") or Decimal(str(cost)) == 0
                    else "in più · con costo",
                }
            )
        else:
            pills.append(
                {
                    "tone": "estimate",
                    "label": "in meno · il costo esce"
                    if operation.get("adjustment_cost") == "exits"
                    else "in meno · il costo resta",
                }
            )
    if operation.get("tax_exclusion"):
        pills.append({"tone": "estimate", "label": "escluso dalla tassazione"})
    if operation["kind"] == "spend":
        if operation.get("as_loss") is None:
            pills.append({"tone": "estimate", "label": "minusvalenza: da decidere"})
        else:
            pills.append(
                {
                    "tone": "neutral",
                    "label": "minusvalenza"
                    if operation["as_loss"]
                    else "senza minusvalenza",
                }
            )
    if attention_of(operation, assets) and operation["kind"] == "reward":
        pills.append({"tone": "estimate", "label": "da valutare"})
    return pills


def _asset_summary(asset: dict[str, Any] | None, asset_id: str) -> dict[str, Any]:
    if asset is None:
        return {
            "id": asset_id,
            "symbol": "?",
            "name": "asset sconosciuto",
            "kind": "token",
            "coingecko_id": None,
            "has_logo": False,
        }
    return {
        "id": asset["id"],
        "symbol": asset["symbol"],
        "name": asset["name"],
        "kind": asset["kind"],
        "coingecko_id": asset.get("coingecko_id"),
        "has_logo": bool(asset.get("has_logo")),
    }


def describe(
    operation: dict[str, Any],
    venues: dict[str, dict[str, Any]],
    assets: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    legs = [
        {
            "venue_id": leg["venue_id"],
            "venue_name": venues.get(leg["venue_id"], {}).get("name", "venue tolta"),
            "network": leg.get("network"),
            "asset": _asset_summary(assets.get(leg["asset_id"]), leg["asset_id"]),
            "quantity": leg["quantity"],
            "role": leg["role"],
            "cost_eur": leg.get("cost_eur"),
        }
        for leg in operation["legs"]
    ]
    return {
        "id": operation["id"],
        "kind": operation["kind"],
        "kind_label": _KIND_LABELS.get(operation["kind"], operation["kind"]),
        "subtype": operation.get("subtype"),
        "at": operation["at"],
        "legs": legs,
        "eur_value": operation.get("eur_value"),
        "eur_value_source": operation.get("eur_value_source"),
        "valuation": operation.get("valuation"),
        "relevance": operation.get("relevance") or "auto",
        "relevance_note": operation.get("relevance_note"),
        "relevance_effective": relevance_of(operation, assets),
        "declared": operation.get("declared"),
        "as_loss": operation.get("as_loss"),
        "adjustment_cost": operation.get("adjustment_cost"),
        "tax_exclusion": operation.get("tax_exclusion"),
        "reason": operation.get("reason"),
        "note": operation.get("note"),
        "source": operation.get("source") or "manual",
        "source_ref": operation.get("source_ref"),
        "source_local_time": operation.get("source_local_time"),
        "confirmed_by": operation.get("confirmed_by") or [],
        "imported": bool(operation.get("import_batch_id")),
        "attention": attention_of(operation, assets),
        "treatment": treatment_of(operation, assets),
        "created_at": operation["created_at"],
        "updated_at": operation["updated_at"],
    }


def describe_one(user_id: str, operation_id: str) -> dict[str, Any]:
    return describe(require(user_id, operation_id), _venues(user_id), _assets())


def _matches(
    view: dict[str, Any], query: str, venues: dict[str, dict[str, Any]]
) -> bool:
    haystack = " ".join(
        str(part or "")
        for part in (
            view["id"],
            view["kind_label"],
            view["subtype"],
            view["reason"],
            view["note"],
            view["source"],
            view["source_ref"],
            *(leg["asset"]["symbol"] for leg in view["legs"]),
            *(leg["asset"]["name"] for leg in view["legs"]),
            *(leg["venue_name"] for leg in view["legs"]),
            *(leg["network"] for leg in view["legs"]),
        )
    ).lower()
    return all(word in haystack for word in query.lower().split())


def list_view(
    user_id: str,
    *,
    query: str = "",
    kind: str | None = None,
    asset_id: str | None = None,
    venue_id: str | None = None,
    year: int | None = None,
    source: str | None = None,
    attention: bool = False,
    offset: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    """Il registro dalla piu' recente, filtrato, a pagine; con i conteggi."""
    venues, assets = _venues(user_id), _assets()
    operations = registry_db.list_operations(user_id)
    views = [describe(operation, venues, assets) for operation in operations]
    views.reverse()
    by_source: dict[str, int] = defaultdict(int)
    years: set[int] = set()
    for view in views:
        by_source[view["source"]] += 1
        years.add(int(view["at"][:4]))
    attention_total = sum(1 for view in views if view["attention"])

    def keep(view: dict[str, Any]) -> bool:
        if kind and view["kind"] != kind:
            return False
        if asset_id and all(leg["asset"]["id"] != asset_id for leg in view["legs"]):
            return False
        if venue_id and all(leg["venue_id"] != venue_id for leg in view["legs"]):
            return False
        if year and not view["at"].startswith(f"{year:04d}-"):
            return False
        if source and view["source"] != source:
            return False
        if attention and not view["attention"]:
            return False
        return not query or _matches(view, query, venues)

    selected = [view for view in views if keep(view)]
    # I mesi dell'ora italiana, come le date che la pagina mostra.
    months: dict[str, int] = defaultdict(int)
    for view in selected:
        months[
            parse_instant(view["at"], allow_future=True)
            .astimezone(_ROME)
            .strftime("%Y-%m")
        ] += 1
    used_assets = {leg["asset"]["id"]: leg["asset"] for v in views for leg in v["legs"]}
    used_venues = {leg["venue_id"] for v in views for leg in v["legs"]}
    return {
        "results": selected[offset : offset + limit],
        "total": len(selected),
        "offset": offset,
        "limit": limit,
        "month_counts": dict(months),
        "summary": {
            "count": len(views),
            "first_at": views[-1]["at"] if views else None,
            "last_at": views[0]["at"] if views else None,
            "by_source": dict(by_source),
            "adjustments": sum(
                1
                for view in views
                if view["kind"] == "adjustment"
                or view["subtype"] == "compound_adjustment"
            ),
            "attention": attention_total,
            "years": sorted(years, reverse=True),
            "assets": sorted(used_assets.values(), key=lambda a: a["symbol"].lower()),
            "venues": [
                {
                    "id": venue["id"],
                    "name": venue["name"],
                    "archived": venue["archived"],
                }
                for venue in venues.values()
                if venue["id"] in used_venues
            ],
        },
    }


# ------------------------------------------------------------------ saldi


def balance_key(leg: dict[str, Any]) -> tuple[str, str | None, str]:
    return (str(leg["venue_id"]), leg.get("network") or None, str(leg["asset_id"]))


def registry_balances(
    user_id: str, until: datetime | None = None
) -> dict[tuple[str, str | None, str], Decimal]:
    """Il saldo del registro per (venue, rete, asset), fino a un istante compreso."""
    totals: dict[tuple[str, str | None, str], Decimal] = defaultdict(Decimal)
    limit = format_instant(until) if until else None
    for leg in registry_db.registry_legs(user_id):
        if limit and str(leg["at"]) > limit:
            break
        totals[balance_key(leg)] += Decimal(str(leg["quantity"]))
    return dict(totals)
