"""La scheda di uno strumento che il broker chiama soltanto per nome.

Zurich non riporta l'ISIN. La prima volta l'utente sceglie la scheda per la
denominazione del broker; da allora le righe con quel nome la ricevono da sole,
in questa bozza, nelle altre ancora aperte e negli import successivi. Sulla
riga restano la scheda (``alias_card_id``) e il suo ISIN, con cui si
riconoscono anche le operazioni gia' registrate a mano.
"""

from __future__ import annotations

from app.db import broker_imports as db
from app.db.history import encode, timestamp, utc_now
from app.services.errors import ServiceError


def _card(c, card_id):
    return c.execute(
        "SELECT id, isin FROM instrument_cards WHERE id=?", (card_id,)
    ).fetchone()


def _stamp(source, card) -> bool:
    """Scheda e ISIN dell'associazione sulla fonte; True se sono cambiati."""
    isin = card["isin"] or ""
    if source.get("alias_card_id") == card["id"] and source.get("isin") == isin:
        return False
    source["alias_card_id"] = card["id"]
    source["isin"] = isin
    return True


def stamp_rows(c, user_id: str, rows: list[dict]) -> None:
    """Le righe appena lette ricevono le associazioni gia' scelte."""
    brokers = {r.get("broker") for r in rows if r.get("instrument_key")} - {None}
    for broker in brokers:
        aliases = db.get_aliases(c, user_id, broker)
        for row in rows:
            card_id = aliases.get(row.get("instrument_key"))
            if row.get("broker") == broker and card_id:
                card = _card(c, card_id)
                if card:
                    _stamp(row, card)


def remember(c, user_id: str, source: dict, card_id: str) -> None:
    """Salva la scelta e la estende alle righe aperte con la stessa denominazione."""
    broker, key = source.get("broker"), source.get("instrument_key")
    if not broker or not key or not card_id:
        return
    card = _card(c, card_id)
    if card is None:
        raise ServiceError("Scheda strumento non trovata.")
    db.set_alias(
        c,
        user_id,
        broker,
        key,
        source.get("name") or key,
        card_id,
        timestamp(utc_now()),
    )
    pending = c.execute(
        "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id"
        " WHERE b.user_id=? AND r.transaction_id IS NULL",
        (user_id,),
    ).fetchall()
    for record in pending:
        row = db.decode(record)
        other = row["source"]
        if (other.get("broker"), other.get("instrument_key")) != (broker, key):
            continue
        if _stamp(other, card):
            c.execute(
                "UPDATE import_rows SET source_json=?,version=version+1 WHERE id=?",
                (encode(other), row["id"]),
            )
    _stamp(source, card)
