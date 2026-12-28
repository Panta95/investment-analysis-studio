"""Reusable allocation targets, independent of accounting and simulated portfolios."""

import json
from datetime import UTC, datetime
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_portfolio
from app.schemas.equivalents import is_group_id
from app.schemas.portfolio_organization import CATEGORIES
from app.schemas.target_models import (
    CASH_ID,
    GOVT_ID,
    GOVT_LABEL,
    LEVERAGED_ID,
    PLACEHOLDER_IDS,
    TargetModel,
    TargetModelUpdate,
    TargetModelValues,
)
from app.services.equivalents import check_target, load_refs
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.exposure import (
    effective_allocation,
)
from app.services.portfolio_cash import (
    CASH_LABEL,
)

LABELS = {c.id: c.label for c in CATEGORIES} | {
    "unclassified": "Da classificare",
    LEVERAGED_ID: "Quota a leva",
}


def _instruments(categories):
    for category in categories:
        yield from category.instruments


def get_target_model(user_id: str, model_id: str) -> TargetModel:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM target_models WHERE id = ? AND user_id = ?",
            (model_id, user_id),
        ).fetchone()
        if row is None:
            raise NotFoundError("Modello target non trovato.")
        linked = connection.execute(
            "SELECT id, name FROM portfolios WHERE target_model_id = ? AND user_id = ? ORDER BY name",
            (model_id, user_id),
        ).fetchall()
        names = connection.execute(
            "SELECT c.id, c.name FROM target_model_cards t JOIN instrument_cards c ON c.id = t.card_id WHERE t.model_id = ?"
            " UNION ALL SELECT g.id, g.name FROM target_model_groups t JOIN equivalent_groups g ON g.id = t.group_id WHERE t.model_id = ?",
            (model_id, model_id),
        ).fetchall()
        return TargetModel(
            **{
                k: row[k]
                for k in (
                    "id",
                    "name",
                    "description",
                    "revision",
                    "created_at",
                    "updated_at",
                )
            },
            categories=json.loads(row["categories_json"]),
            measure=row["measure"],
            leveraged=json.loads(row["leveraged_json"]),
            target_amount=row["target_amount"],
            linked_portfolios=[dict(p) for p in linked],
            instrument_names={r["id"]: r["name"] or r["id"] for r in names}
            | {CASH_ID: CASH_LABEL, GOVT_ID: GOVT_LABEL},
        )


def list_target_models(user_id: str) -> list[TargetModel]:
    with transaction() as connection:
        rows = connection.execute(
            "SELECT id FROM target_models WHERE user_id = ? ORDER BY name, id",
            (user_id,),
        ).fetchall()
        return [get_target_model(user_id, row["id"]) for row in rows]


def save_target_model(
    user_id: str, payload: TargetModelValues, model_id: str | None = None
) -> TargetModel:
    with transaction() as connection:
        current = get_target_model(user_id, model_id) if model_id else None
        if current and (
            not isinstance(payload, TargetModelUpdate)
            or payload.expected_revision != current.revision
        ):
            raise ConflictError(
                "Il modello è cambiato in un’altra scheda. Ricarica i valori salvati.",
                code="target_revision",
            )
        # Liquidita' del conto, titoli di stato e gruppi di equivalenti non sono
        # schede: niente catalogo, niente indice delle schede.
        cards = [
            i
            for i in _instruments(payload.categories)
            if i.card_id not in PLACEHOLDER_IDS and not is_group_id(i.card_id)
        ]
        groups = [
            i.card_id
            for i in _instruments(payload.categories)
            if is_group_id(i.card_id)
        ]
        if any(is_group_id(i.card_id) for i in payload.leveraged):
            raise ServiceError(
                "Un gruppo di strumenti equivalenti non è uno strumento a leva."
            )
        check_target(
            [
                i.card_id
                for i in [*_instruments(payload.categories), *payload.leveraged]
            ],
            load_refs(user_id),
        )
        for item in [*cards, *payload.leveraged]:
            card = get_instrument_card(item.card_id)
            if card is None or card.get("instrument_type") == "index":
                raise ServiceError(
                    "Scegli strumenti presenti nel catalogo, esclusi gli indici."
                )
        _check_leverage_placement(payload, cards)
        categories = json.dumps([c.model_dump() for c in payload.categories])
        leveraged = json.dumps([i.model_dump() for i in payload.leveraged])
        now = datetime.now(UTC).isoformat()
        if current:
            if TargetModelValues(**current.model_dump()) == TargetModelValues(
                **payload.model_dump()
            ):
                return current
            connection.execute(
                "UPDATE target_models SET name=?, description=?, categories_json=?, measure=?, leveraged_json=?, target_amount=?, revision=revision+1, updated_at=? WHERE id=?",
                (
                    payload.name,
                    payload.description,
                    categories,
                    payload.measure,
                    leveraged,
                    payload.target_amount,
                    now,
                    model_id,
                ),
            )
            connection.execute(
                "DELETE FROM target_model_cards WHERE model_id=?", (model_id,)
            )
            connection.execute(
                "DELETE FROM target_model_groups WHERE model_id=?", (model_id,)
            )
        else:
            model_id = str(uuid4())
            connection.execute(
                "INSERT INTO target_models (id,user_id,name,description,categories_json,measure,leveraged_json,target_amount,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    model_id,
                    user_id,
                    payload.name,
                    payload.description,
                    categories,
                    payload.measure,
                    leveraged,
                    payload.target_amount,
                    now,
                    now,
                ),
            )
        connection.executemany(
            "INSERT INTO target_model_cards (model_id,card_id) VALUES (?,?)",
            [(model_id, c.card_id) for c in [*cards, *payload.leveraged]],
        )
        connection.executemany(
            "INSERT INTO target_model_groups (model_id,group_id) VALUES (?,?)",
            [(model_id, group_id) for group_id in groups],
        )
        return get_target_model(user_id, model_id)


def _check_leverage_placement(payload: TargetModelValues, cards) -> None:
    """In esposizione gli strumenti a leva stanno nella quota a leva, e solo li'.

    Dentro una categoria conterebbero due volte: per intero li', e per cio' che
    espongono nelle altre. Lo si controlla con la ripartizione di oggi; se manca,
    lo dira' il calcolo dei pesi, che non puo' farne a meno.
    """
    if payload.measure != "exposure":
        return
    for item in cards:
        allocation = effective_allocation(item.card_id)
        if allocation is not None and allocation.leveraged:
            name = (get_instrument_card(item.card_id) or {}).get("name") or item.card_id
            raise ServiceError(
                f"{name} è a leva: in un target in esposizione va nella quota a leva, "
                "non in una categoria."
            )
    for item in payload.leveraged:
        allocation = effective_allocation(item.card_id)
        if allocation is not None and not allocation.leveraged:
            name = (get_instrument_card(item.card_id) or {}).get("name") or item.card_id
            raise ServiceError(
                f"{name} non è a leva: la sua ripartizione non ha finanziamento. "
                "Mettilo in una categoria, o correggi la ripartizione sulla scheda."
            )


def delete_target_model(user_id: str, model_id: str, expected_revision: int):
    with transaction() as connection:
        model = get_target_model(user_id, model_id)
        if model.revision != expected_revision:
            raise ConflictError(
                "Il modello è cambiato. Ricarica prima di eliminarlo.",
                code="target_revision",
            )
        if model.linked_portfolios:
            raise ConflictError(
                "Scollega prima il modello da: "
                + ", ".join(p.name for p in model.linked_portfolios),
                code="target_linked",
                context={
                    "portfolios": [p.model_dump() for p in model.linked_portfolios]
                },
            )
        connection.execute("DELETE FROM target_models WHERE id=?", (model_id,))


def effective_band(
    target: float | None, tolerance_pp: float | None, tolerance_rel_pct: float | None
) -> tuple[float | None, str | None]:
    """La banda che vale, in punti percentuali, e da quale delle due viene.

    L'assoluta e' uguale per tutti i target; la relativa e' proporzionale al target,
    quindi stretta sui pesi piccoli e larga su quelli grandi. Con entrambe vale la
    piu' stretta: 2 p.p. e 25% fanno ±2 p.p. su un target del 10%, ±1 su uno del 4%.
    """
    candidates = []
    if tolerance_pp is not None:
        candidates.append((tolerance_pp, "absolute"))
    if tolerance_rel_pct is not None and target is not None:
        candidates.append((target * tolerance_rel_pct / 100, "relative"))
    if not candidates:
        return None, None
    # A parita' vince l'assoluta: e' quella che si legge cosi' com'e' scritta.
    return min(candidates, key=lambda c: (c[0], c[1] != "absolute"))


def portfolio_target(user_id: str, portfolio: dict):
    """The target associated with a real portfolio: (categories model, instrument model).

    The instrument model is a model portfolio linked through `model_portfolio_id`,
    with weights per instrument instead of per category. At most one of the two is
    set. Weights comparison and rebalancing both read the
    target from here, so they can never chase two different models.
    """
    model = (
        get_target_model(user_id, portfolio["target_model_id"])
        if portfolio.get("target_model_id")
        else None
    )
    instrument_model = (
        get_portfolio(portfolio["model_portfolio_id"], user_id)
        if portfolio.get("model_portfolio_id")
        else None
    )
    return model, instrument_model
