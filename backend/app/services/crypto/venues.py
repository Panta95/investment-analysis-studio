"""Dove stanno le monete: wallet, exchange e venue manuali, con i loro saldi.

Tre tipi:

- **manuale**: saldi dichiarati con la data, per catene senza lettore (Solana,
  Cosmos, TON) e piattaforme senza API (il conto Nexo);
- **wallet**: indirizzi Bitcoin o EVM i cui saldi si leggono dalle chain
  (wallets.py, balances.py). I saldi di un wallet non si dichiarano;
- **exchange**: saldi letti con una chiave API in sola lettura (exchanges.py).

Un saldo e' una fotografia: «Salva i saldi di oggi» scrive la fotografia del
giorno UTC e sostituisce quella dello stesso giorno; un asset tolto dalla
tabella riceve uno zero, cosi' la sua storia resta e il saldo sparisce.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.db import crypto as crypto_db
from app.db.timestamps import utc_now_iso
from app.services import identifier_masking
from app.services.crypto import wallets
from app.services.crypto.prices import utc_today
from app.services.errors import ConflictError, NotFoundError, ServiceError

COMPARTMENTS = ("available", "staked", "unbonding", "rewards", "earn", "locked")
CUSTODIES = ("self", "platform")
#: 18 decimali: quelli di un token ERC-20, il massimo che una catena usa.
MAX_DECIMALS = 18
_MAX_NAME = 80


def parse_quantity(value: Any) -> Decimal:
    """Una quantita' esatta da testo: «0,5», «1.234,5», «1234.5» o «2e-8»."""
    text = str(value).strip().replace(" ", "").replace(" ", "")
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
    if not quantity.is_finite() or quantity < 0:
        raise ServiceError("Le quantità sono numeri positivi o zero.")
    exponent = quantity.normalize().as_tuple().exponent
    if isinstance(exponent, int) and -exponent > MAX_DECIMALS:
        raise ServiceError(f"Al massimo {MAX_DECIMALS} decimali.")
    if quantity >= Decimal(10) ** 15:
        raise ServiceError("Quantità troppo grande.")
    return quantity


def format_quantity(quantity: Decimal) -> str:
    """Testo decimale senza esponente e senza zeri in coda."""
    if quantity == 0:
        return "0"
    text = format(quantity.normalize(), "f")
    return text


def _clean_name(value: Any) -> str:
    name = str(value or "").strip()
    if not name:
        raise ServiceError("Dai un nome alla venue.")
    return name[:_MAX_NAME]


def require(user_id: str, venue_id: str) -> dict[str, Any]:
    venue = crypto_db.get_venue(user_id, venue_id)
    if venue is None:
        raise NotFoundError("Venue non trovata.")
    return venue


def create(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    custody = payload.get("custody") or "self"
    if custody not in CUSTODIES:
        raise ServiceError(
            "Indica se le monete sono in autocustodia o su una piattaforma."
        )
    kind = payload.get("kind") or "manual"
    addresses = payload.get("addresses") or []
    if kind == "exchange":
        from app.services.crypto import exchanges

        return exchanges.connect(
            user_id,
            payload,
            _clean_name(payload.get("name")),
            str(payload.get("note") or "").strip() or None,
        )
    if kind == "wallet":
        if not addresses:
            raise ServiceError("Inserisci almeno un indirizzo o un xpub.")
        family = payload.get("family")
        # Prima i controlli, poi la venue: un xpub sbagliato non lascia avanzi.
        for address in addresses:
            wallets.clean_address(str(family or ""), address)
    elif kind != "manual" or addresses:
        raise ServiceError("Tipo di venue non riconosciuto.")
    venue = crypto_db.insert_venue(
        user_id,
        {
            "name": _clean_name(payload.get("name")),
            "kind": kind,
            "custody": custody,
            "note": (str(payload.get("note") or "").strip() or None),
        },
    )
    for address in addresses:
        try:
            wallets.add_address(
                user_id, venue, {**address, "family": payload.get("family")}
            )
        except Exception:
            crypto_db.delete_venue(user_id, venue["id"])
            raise
    balances = payload.get("balances") or []
    if balances:
        set_balances(user_id, venue["id"], balances)
    return venue


def update(user_id: str, venue_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    current = require(user_id, venue_id)
    fields: dict[str, Any] = {}
    if "name" in payload:
        fields["name"] = _clean_name(payload["name"])
    if "custody" in payload:
        if payload["custody"] not in CUSTODIES:
            raise ServiceError("Custodia non riconosciuta.")
        fields["custody"] = payload["custody"]
    if "note" in payload:
        fields["note"] = identifier_masking.restore(
            str(payload["note"] or "").strip() or None, current.get("note")
        )
    if "archived" in payload:
        fields["archived"] = bool(payload["archived"])
    if payload.get("stamp_duty_paid") is not None:
        fields["stamp_duty_paid"] = bool(payload["stamp_duty_paid"])
    if "tax_container" in payload:
        fields["tax_container"] = (
            str(payload["tax_container"] or "").strip()[:_MAX_NAME] or None
        )
    updated = crypto_db.update_venue(user_id, venue_id, fields)
    if updated is None:  # pragma: no cover - difesa
        raise NotFoundError("Venue non trovata.")
    return updated


def delete(user_id: str, venue_id: str) -> None:
    require(user_id, venue_id)
    from app.db import crypto_registry

    if crypto_registry.venue_has_legs(venue_id):
        raise ConflictError(
            "La venue compare nel registro delle operazioni: archiviala invece di "
            "cancellarla, o togli prima le sue operazioni.",
            code="crypto_venue_in_registry",
        )
    crypto_db.delete_venue(user_id, venue_id)


def _check_open_from(user_id: str, from_year: int) -> None:
    """Un cambio di contenitore non tocca un anno chiuso (dichiarato)."""
    from app.db import crypto_registry
    from app.services.crypto.prices import utc_today

    if not 2000 <= from_year <= utc_today().year + 1:
        raise ServiceError("Anno non valido per un cambio di contenitore.")
    closed = [
        int(row["year"])
        for row in crypto_registry.list_tax_years(user_id)
        if row["status"] == "closed" and int(row["year"]) >= from_year
    ]
    if closed:
        raise ServiceError(
            f"Il {max(closed)} è chiuso: il cambio può partire al più presto dal "
            f"{max(closed) + 1}, oppure riapri prima l'anno."
        )


def set_container_from(
    user_id: str, venue_id: str, from_year: int, container: str | None
) -> dict[str, Any]:
    """Il contenitore della venue dal 1° gennaio di un anno in poi."""
    require(user_id, venue_id)
    _check_open_from(user_id, from_year)
    name = str(container or "").strip()[:_MAX_NAME] or None
    crypto_db.set_container_change(venue_id, from_year, name)
    return require(user_id, venue_id)


def remove_container_from(
    user_id: str, venue_id: str, from_year: int
) -> dict[str, Any]:
    require(user_id, venue_id)
    _check_open_from(user_id, from_year)
    if not crypto_db.delete_container_change(venue_id, from_year):
        raise NotFoundError("Nessun cambio di contenitore da quell'anno.")
    return require(user_id, venue_id)


def set_balances(user_id: str, venue_id: str, rows: list[dict[str, Any]]) -> None:
    """I saldi dichiarati di oggi: tutta la tabella della venue in un colpo."""
    venue = require(user_id, venue_id)
    if venue["kind"] != "manual":
        raise ServiceError("I saldi di questa venue si leggono, non si dichiarano.")
    seen: set[tuple[str, str]] = set()
    clean: list[dict[str, Any]] = []
    for row in rows:
        asset_id = str(row.get("asset_id") or "")
        compartment = row.get("compartment") or "available"
        if compartment not in COMPARTMENTS:
            raise ServiceError("Comparto non riconosciuto.")
        if crypto_db.get_asset(asset_id) is None:
            raise ServiceError(
                "Un asset non è nell'anagrafica: aggiungilo da «Asset e prezzi»."
            )
        key = (asset_id, compartment)
        if key in seen:
            raise ServiceError(
                "Lo stesso asset compare due volte nello stesso comparto."
            )
        seen.add(key)
        quantity = parse_quantity(row.get("quantity"))
        clean.append(
            {
                "asset_id": asset_id,
                "compartment": compartment,
                "quantity": format_quantity(quantity),
            }
        )
    # Cio' che c'era e ora manca diventa zero: la storia resta, il saldo no.
    for previous in crypto_db.latest_balances(user_id):
        if previous["venue_id"] != venue_id or not previous.get("asset_id"):
            continue
        key = (str(previous["asset_id"]), str(previous["compartment"]))
        if key not in seen and Decimal(str(previous["quantity"])) != 0:
            clean.append({"asset_id": key[0], "compartment": key[1], "quantity": "0"})
    crypto_db.write_balances(
        user_id,
        venue_id,
        clean,
        source="manual",
        snapshot_day=utc_today().isoformat(),
        observed_at=utc_now_iso(),
    )
