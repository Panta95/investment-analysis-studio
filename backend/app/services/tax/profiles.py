"""One personal fiscal policy per economic instrument, across listings."""

import json

from app.db.connection import get_connection, transaction
from app.db.instrument_cards import get_instrument_card
from app.services.errors import ConflictError, NotFoundError
from app.services.tax.engine import default_profile, resolve_profile


def identity(card):
    """Lo strumento economico di una scheda, uguale per tutti i suoi listing."""
    return (
        f"isin:{card['isin'].strip().upper()}"
        if card.get("isin")
        else f"card:{card['id']}"
    )


def get_profile(user_id, card_id):
    card = get_instrument_card(card_id)
    if card is None:
        raise NotFoundError("Strumento non trovato.")
    key = identity(card)
    with get_connection() as c:
        row = c.execute(
            "SELECT * FROM instrument_tax_profiles WHERE user_id=? AND instrument_key=?",
            (user_id, key),
        ).fetchone()
    suggested = default_profile(card)
    values = (
        json.loads(row["values_json"])
        if row
        else {
            "mode": "fixed",
            "kind": suggested["kind"],
            # I proventi dei certificati sono di regola redditi diversi
            # (art. 67 c-quater TUIR); un certificato che protegge tutto il
            # capitale li fa redditi di capitale, e lo si corregge sulla scheda.
            "income_kind": "diverse"
            if card["instrument_type"] == "certificate"
            else "capital",
            "periods": [
                {
                    "start": "1900-01-01",
                    "end": None,
                    "rate_mode": "effective",
                    "rate": suggested["rate"],
                    "government_share": 0,
                }
            ],
        }
    )
    return {
        **values,
        "instrument_key": key,
        "revision": row["revision"] if row else 0,
        "conflicts": json.loads(row["conflict_json"]) if row else [],
        "suggested": row is None,
    }


def save_profile(user_id, card_id, payload):
    from app.services.tax.history import fiscal_mutation

    def mutate():
        current = get_profile(user_id, card_id)
        if payload.expected_revision != current["revision"]:
            raise ConflictError(
                "Profilo modificato: rileggi i valori salvati.", code="tax_revision"
            )
        values = payload.model_dump(mode="json", exclude={"expected_revision"})
        with transaction() as c:
            c.execute(
                """INSERT INTO instrument_tax_profiles VALUES(?,?,?,?,'[]')
                ON CONFLICT(user_id,instrument_key) DO UPDATE SET revision=excluded.revision,
                values_json=excluded.values_json,conflict_json='[]'""",
                (
                    user_id,
                    current["instrument_key"],
                    current["revision"] + 1,
                    json.dumps(values),
                ),
            )
        return get_profile(user_id, card_id)

    return fiscal_mutation(user_id, "Profilo fiscale dello strumento", mutate)


def legacy_profile(user_id, card_id, profile):
    """Compatibility writer for the old wallet editor; never flatten a timeline."""
    from app.services.errors import ServiceError
    from app.services.tax.wallets import today

    current = get_profile(user_id, card_id)
    effective = resolve_profile(current, today())
    if all(
        str(effective.get(k, 0)) == str(profile.get(k, 0))
        for k in ("kind", "rate", "government_share")
    ):
        return
    if current["revision"] and (
        current["mode"] == "variable" or len(current["periods"]) > 1
    ):
        raise ServiceError("Modifica i periodi fiscali dalla scheda strumento.")
    values = {
        "mode": "fixed",
        "kind": profile["kind"],
        "income_kind": current["income_kind"],
        "periods": [
            {
                "start": "1900-01-01",
                "end": None,
                "rate_mode": "government_share"
                if profile["kind"] == "fund"
                else "effective",
                "rate": profile["rate"],
                "government_share": profile.get("government_share", 0),
            }
        ],
    }
    with get_connection() as c:
        c.execute(
            """INSERT INTO instrument_tax_profiles VALUES(?,?,?,?,'[]')
            ON CONFLICT(user_id,instrument_key) DO UPDATE SET revision=excluded.revision,
            values_json=excluded.values_json,conflict_json='[]'""",
            (
                user_id,
                current["instrument_key"],
                current["revision"] + 1,
                json.dumps(values),
            ),
        )
