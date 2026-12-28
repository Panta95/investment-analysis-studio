import json
import sqlite3
from datetime import UTC, datetime
from uuid import uuid4

from app.db.connection import get_connection
from app.db.portfolios import get_portfolio
from app.schemas.factor_analysis import (
    FactorAnalysisRequest,
    FactorConfiguration,
    FactorConfigurationInput,
)
from app.services.errors import ConflictError, NotFoundError, ServiceError


def list_configurations(user_id: str) -> list[FactorConfiguration]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM factor_configurations WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [
        FactorConfiguration(
            id=r["id"],
            name=r["name"],
            updated_at=r["updated_at"],
            configuration=FactorAnalysisRequest.model_validate_json(
                r["configuration_json"]
            ),
        )
        for r in rows
    ]


def save_configuration(
    user_id: str, payload: FactorConfigurationInput
) -> FactorConfiguration:
    if not get_portfolio(payload.configuration.portfolio_id, user_id=user_id):
        raise NotFoundError("Portafoglio non trovato.")
    name = payload.name.strip()
    if not name:
        raise ServiceError("Indica un nome per la configurazione.")
    result = FactorConfiguration(
        id=str(uuid4()),
        name=name,
        updated_at=datetime.now(UTC).isoformat(),
        configuration=payload.configuration,
    )
    try:
        with get_connection() as connection:
            connection.execute(
                "INSERT INTO factor_configurations VALUES (?, ?, ?, ?, ?)",
                (
                    result.id,
                    user_id,
                    name,
                    payload.configuration.model_dump_json(),
                    result.updated_at,
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise ConflictError(
            "Esiste già una configurazione con questo nome; scegli un nome nuovo.",
            code="factor_configuration_name",
        ) from exc
    return result


def delete_configuration(user_id: str, identifier: str) -> None:
    with get_connection() as connection:
        count = connection.execute(
            "DELETE FROM factor_configurations WHERE id=? AND user_id=?",
            (identifier, user_id),
        ).rowcount
    if not count:
        raise NotFoundError("Configurazione non trovata.")


def update_configuration(
    user_id: str, identifier: str, payload: FactorConfigurationInput
) -> FactorConfiguration:
    """Sostituisce nome e parametri di una configurazione salvata."""
    if not get_portfolio(payload.configuration.portfolio_id, user_id=user_id):
        raise NotFoundError("Portafoglio non trovato.")
    name = payload.name.strip()
    if not name:
        raise ServiceError("Indica un nome per la configurazione.")
    result = FactorConfiguration(
        id=identifier,
        name=name,
        updated_at=datetime.now(UTC).isoformat(),
        configuration=payload.configuration,
    )
    try:
        with get_connection() as connection:
            count = connection.execute(
                "UPDATE factor_configurations SET name=?, configuration_json=?, updated_at=? "
                "WHERE id=? AND user_id=?",
                (
                    name,
                    payload.configuration.model_dump_json(),
                    result.updated_at,
                    identifier,
                    user_id,
                ),
            ).rowcount
    except sqlite3.IntegrityError as exc:
        raise ConflictError(
            "Esiste già una configurazione con questo nome; scegli un nome nuovo.",
            code="factor_configuration_name",
        ) from exc
    if not count:
        raise NotFoundError("Configurazione non trovata.")
    return result


def list_all_configurations() -> list[tuple[str, str, str, dict]]:
    """Proprietario, id, nome e configurazione grezza di tutte le configurazioni.

    Serve solo a sapere quali serie del catalogo (condiviso) sono in uso: si legge
    il JSON senza validarlo, così una configurazione di uno schema vecchio conta
    comunque.
    """
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM factor_configurations ORDER BY name COLLATE NOCASE"
        ).fetchall()
    result = []
    for r in rows:
        try:
            configuration = json.loads(r["configuration_json"])
        except ValueError:
            continue
        if isinstance(configuration, dict):
            result.append((r["user_id"], r["id"], r["name"], configuration))
    return result
