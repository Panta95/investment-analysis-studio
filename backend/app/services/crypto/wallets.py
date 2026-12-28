"""Wallet: venue i cui saldi si leggono dalle chain, con i loro indirizzi.

Una venue «wallet» ha una famiglia sola: Bitcoin (uno o piu' xpub, ognuno con
il suo tipo di conto), EVM (uno o piu' indirizzi 0x, ognuno con le reti in cui
l'utente lo usa: ogni rete e' una lettura a se'), Solana, oppure Cosmos (la
catena la dice il prefisso dell'indirizzo: cosmos1, osmo1, cro1).

Un indirizzo si collega anche a una venue manuale che c'e' gia' (giro C2b):
la venue diventa un wallet e tiene le sue operazioni del registro; i saldi
dichiarati restano nella storia e la prima lettura riuscita li azzera. Tolto
l'ultimo indirizzo, la venue torna manuale con i saldi dell'ultima lettura.

Mai chiavi private (scelta S5): un «xprv» si rifiuta con un messaggio chiaro.
Un xpub non muove fondi ma rivela tutta la storia del conto; resta nel
database e non lascia l'app: ai fornitori vanno solo gli indirizzi derivati.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.db import crypto as crypto_db
from app.db.timestamps import utc_now_iso
from app.services import identifier_masking
from app.services.crypto import networks
from app.services.crypto.prices import utc_today
from app.services.crypto.readers import bip32, cosmos, evm, solana
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.provider_contract import ProviderFailure

FAMILIES = ("bitcoin", "evm", "solana", "cosmos")
#: Altri nomi con cui una venue manuale puo' chiamare una catena Cosmos.
_CHAIN_NAMES = {
    "cosmoshub": ("cosmos hub", "cosmos", "atom"),
    "osmosis": ("osmosis",),
    "cryptoorgchain": (
        "crypto org",
        "crypto org chain",
        "cronos pos",
        "crypto com chain",
    ),
}
_MAX_LABEL = 80


def require_address(user_id: str, address_id: str) -> dict[str, Any]:
    address = crypto_db.get_address(user_id, address_id)
    if address is None:
        raise NotFoundError("Indirizzo non trovato.")
    return address


def family_of(user_id: str, venue_id: str) -> str | None:
    families = {
        a["family"]
        for a in crypto_db.list_addresses(user_id)
        if a["venue_id"] == venue_id
    }
    return next(iter(families), None)


def _clean_networks(value: Any) -> list[str]:
    chosen = [str(item) for item in value or []]
    unknown = [item for item in chosen if item not in networks.EVM_NETWORKS]
    if unknown:
        raise ServiceError(f"Rete non gestita: {', '.join(unknown)}.")
    ordered = [n for n in networks.EVM_NETWORKS if n in chosen]
    if not ordered:
        raise ServiceError("Scegli almeno una rete su cui usi l'indirizzo.")
    return ordered


def _clean_label(value: Any) -> str | None:
    return str(value or "").strip()[:_MAX_LABEL] or None


def clean_address(family: str, payload: dict[str, Any]) -> dict[str, Any]:
    """I campi di un indirizzo, controllati: tipo di conto o reti."""
    raw = str(payload.get("value") or "").strip()
    if family == "bitcoin":
        try:
            key = bip32.parse_xpub(raw)
            kind = bip32.account_type(key, payload.get("account_type") or None)
        except bip32.XpubError as exc:
            raise ServiceError(str(exc)) from exc
        # Profondita' 3: il conto (m/84'/0'/0'), come lo esporta Ledger Live.
        # Profondita' 0: il wallet di un seme Electrum, con gli stessi rami 0 e 1.
        if key.depth not in (0, 3):
            raise ServiceError(
                "Serve la chiave pubblica di un conto (xpub del conto in Ledger "
                "Live), non quella di un indirizzo o del portafoglio intero."
            )
        return {
            "family": "bitcoin",
            "value": raw,
            "account_type": kind,
            "label": _clean_label(payload.get("label")),
        }
    if family == "evm":
        try:
            value = evm.normalize_address(raw)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        return {
            "family": "evm",
            "value": value,
            "networks": _clean_networks(payload.get("networks")),
            "label": _clean_label(payload.get("label")),
        }
    if family == "solana":
        try:
            value = solana.normalize_address(raw)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        return {
            "family": "solana",
            "value": value,
            "networks": [networks.SOLANA.id],
            "label": _clean_label(payload.get("label")),
        }
    if family == "cosmos":
        try:
            chain, value = cosmos.parse_address(raw)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        return {
            "family": "cosmos",
            "value": value,
            "networks": [chain.id],
            "label": _clean_label(payload.get("label")),
        }
    raise ServiceError("Scegli la catena: Bitcoin, EVM, Solana o Cosmos.")


def add_address(
    user_id: str, venue: dict[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    if venue["kind"] != "wallet":
        raise ServiceError("Gli indirizzi si aggiungono solo a un wallet.")
    current = family_of(user_id, venue["id"])
    family = str(payload.get("family") or current or "")
    if current and family != current:
        raise ServiceError(
            "Un wallet ha una catena sola: crea un wallet a parte per l'altra."
        )
    fields = clean_address(family, payload)
    existing = {
        a["value"].lower()
        for a in crypto_db.list_addresses(user_id)
        if a["venue_id"] == venue["id"]
    }
    if fields["value"].lower() in existing:
        raise ConflictError(
            "Questo indirizzo è già nel wallet.", code="crypto_address_exists"
        )
    return crypto_db.insert_address(user_id, venue["id"], fields)


def link_venue(
    user_id: str, venue: dict[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    """Collega un indirizzo a una venue manuale in autocustodia: diventa un wallet.

    Le operazioni del registro restano dove sono. I saldi dichiarati non si
    toccano qui: li azzera la prima lettura riuscita, cosi' una lettura che
    fallisce non lascia la venue senza valore.
    """
    if venue["kind"] == "wallet":
        return add_address(user_id, venue, payload)
    if venue["kind"] != "manual" or venue["custody"] != "self":
        raise ServiceError(
            "Un indirizzo si collega solo a una venue manuale in autocustodia."
        )
    fields = clean_address(str(payload.get("family") or ""), payload)
    crypto_db.update_venue(user_id, venue["id"], {"kind": "wallet"})
    try:
        return crypto_db.insert_address(user_id, venue["id"], fields)
    except Exception:
        crypto_db.update_venue(user_id, venue["id"], {"kind": "manual"})
        raise


def _plain(name: str) -> str:
    return re.sub(r"[\s·\-_.()]+", " ", name.casefold()).strip()


def cosmos_siblings(user_id: str, value: str) -> dict[str, Any]:
    """Lo stesso indirizzo sulle altre catene Cosmos, con la venue da proporre.

    Stessi byte, altro prefisso: e' lo stesso conto solo se la chiave usa lo
    stesso coin type (Keplr, Ledger con l'app Cosmos; non l'app Crypto.org del
    Ledger). Per questo si dice se il conto esiste, e la proposta e' spuntata
    solo se esiste e c'e' una venue manuale con il nome della catena.
    """
    try:
        chain, address = cosmos.parse_address(value)
    except ValueError as exc:
        raise ServiceError(str(exc)) from exc
    venues = [
        venue
        for venue in crypto_db.list_venues(user_id)
        if venue["kind"] == "manual"
        and venue["custody"] == "self"
        and not venue["archived"]
    ]
    rows = []
    for other in networks.COSMOS_CHAINS.values():
        if other.id == chain.id:
            continue
        sibling = cosmos.sibling(address, other)
        try:
            exists: bool | None = cosmos.account_exists(sibling)
        except ProviderFailure:
            exists = None
        names = {_plain(other.label), *_CHAIN_NAMES.get(other.id, ())}
        match = next((v for v in venues if _plain(v["name"]) in names), None)
        rows.append(
            {
                "network": other.id,
                "network_label": other.label,
                "address": sibling,
                "exists": exists,
                "venue_id": match["id"] if match else None,
            }
        )
    return {
        "network": chain.id,
        "network_label": chain.label,
        "address": address,
        "siblings": rows,
        "venues": [{"id": v["id"], "name": v["name"]} for v in venues],
    }


def update_address(
    user_id: str, address_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    address = require_address(user_id, address_id)
    fields: dict[str, Any] = {}
    if "label" in payload:
        fields["label"] = identifier_masking.restore(
            _clean_label(payload["label"]), address.get("label")
        )
    if "networks" in payload:
        if address["family"] != "evm":
            raise ServiceError("Le reti si scelgono solo per un indirizzo EVM.")
        fields["networks"] = _clean_networks(payload["networks"])
        removed = [n for n in address["networks"] if n not in fields["networks"]]
        crypto_db.forget_reads(address_id, removed)
    if "account_type" in payload:
        if address["family"] != "bitcoin":
            raise ServiceError("Il tipo di conto vale solo per un xpub Bitcoin.")
        cleaned = clean_address(
            "bitcoin",
            {"value": address["value"], "account_type": payload["account_type"]},
        )
        if cleaned["account_type"] != address["account_type"]:
            # Altri indirizzi, altri saldi: quelli letti col tipo sbagliato vanno via.
            crypto_db.forget_reads(address_id, [networks.BITCOIN])
        fields["account_type"] = cleaned["account_type"]
    updated = crypto_db.update_address(user_id, address_id, fields)
    if updated is None:  # pragma: no cover - difesa
        raise NotFoundError("Indirizzo non trovato.")
    return updated


def delete_address(user_id: str, address_id: str) -> None:
    """Toglie l'indirizzo e i suoi saldi; tolto l'ultimo, la venue torna manuale.

    Una venue che ha solo saldi letti, senza piu' indirizzi, non avrebbe ne'
    lettore ne' saldi: torna manuale e dichiara oggi i saldi dell'ultima
    lettura, cosi' il valore non sparisce e si corregge a mano.
    """
    address = require_address(user_id, address_id)
    venue_id = address["venue_id"]
    others = [
        a
        for a in crypto_db.list_addresses(user_id)
        if a["venue_id"] == venue_id and a["id"] != address_id
    ]
    last: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    if not others:
        for row in crypto_db.latest_balances(user_id):
            if row.get("address_id") == address_id and row.get("asset_id"):
                last[(str(row["asset_id"]), str(row["compartment"]))] += Decimal(
                    str(row["quantity"])
                )
    crypto_db.delete_address(user_id, address_id)
    if others:
        return
    crypto_db.update_venue(user_id, venue_id, {"kind": "manual"})
    declared = [
        {
            "asset_id": asset_id,
            "compartment": compartment,
            "quantity": format(quantity.normalize(), "f"),
        }
        for (asset_id, compartment), quantity in last.items()
        if quantity
    ]
    if declared:
        crypto_db.write_balances(
            user_id,
            venue_id,
            declared,
            source="manual",
            snapshot_day=utc_today().isoformat(),
            observed_at=utc_now_iso(),
        )


def describe(address: dict[str, Any]) -> dict[str, Any]:
    """L'indirizzo per le tabelle: un xpub si mostra accorciato, con l'impronta."""
    public = {
        "id": address["id"],
        "venue_id": address["venue_id"],
        "family": address["family"],
        "account_type": address.get("account_type"),
        "networks": address.get("networks") or [],
        "label": address.get("label"),
        "created_at": address["created_at"],
    }
    value = str(address["value"])
    if address["family"] == "bitcoin":
        try:
            fingerprint = bip32.fingerprint(bip32.parse_xpub(value))
        except bip32.XpubError:  # pragma: no cover - controllato all'inserimento
            fingerprint = None
        public.update(
            display=f"{value[:12]}…{value[-4:]}",
            fingerprint=fingerprint,
            networks=[networks.BITCOIN],
        )
    else:
        public.update(display=value, fingerprint=None)
    return public
