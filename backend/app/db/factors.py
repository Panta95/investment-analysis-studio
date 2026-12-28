"""Shared immutable factor revisions; writers use the outer transaction."""

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.schemas.factors import (
    FactorMetadata,
    FactorObservation,
    FactorRevision,
    FactorSeries,
    FactorSeriesDetail,
    SeriesProvider,
)
from app.services.errors import ConflictError, NotFoundError


def _series(row, revision=None) -> FactorSeries:
    metadata = FactorMetadata.model_validate_json(row["metadata_json"])
    return FactorSeries(
        id=row["id"],
        provider=row["provider"],
        metadata=metadata,
        stored_unit=metadata.stored_unit,
        current_revision=FactorRevision(**dict(revision)) if revision else None,
    )


def list_series() -> list[FactorSeries]:
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT s.*, r.version, r.created_at, r.source_checksum, r.content_checksum,
                   r.observations, r.missing, r.start_date, r.end_date
            FROM factor_series s LEFT JOIN factor_revisions r ON r.id = s.current_revision_id
            ORDER BY s.id
        """).fetchall()
    return [
        _series(
            row,
            {**dict(row), "id": row["current_revision_id"]}
            if row["current_revision_id"]
            else None,
        )
        for row in rows
    ]


def get_series(series_id: str, revision_id: str | None = None) -> FactorSeriesDetail:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM factor_series WHERE id = ?", (series_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(
                "Serie non ancora importata. Aggiorna la fonte o importa un CSV."
            )
        revisions = connection.execute(
            "SELECT * FROM factor_revisions WHERE series_id = ? ORDER BY version DESC",
            (series_id,),
        ).fetchall()
        selected = next(
            (
                r
                for r in revisions
                if r["id"] == (revision_id or row["current_revision_id"])
            ),
            None,
        )
        if selected is None:
            raise NotFoundError("Revisione della serie non trovata.")
        observations = connection.execute(
            "SELECT date, value FROM factor_observations WHERE revision_id = ? ORDER BY date",
            (selected["id"],),
        ).fetchall()
    snapshot = _series(
        {**dict(row), "metadata_json": selected["metadata_json"]}, selected
    )
    return FactorSeriesDetail(
        **snapshot.model_dump(),
        revisions=[FactorRevision(**dict(r)) for r in revisions],
        observations=[FactorObservation(**dict(r)) for r in observations],
    )


def save_revision(
    series_id: str,
    provider: SeriesProvider,
    metadata: FactorMetadata,
    observations: list[FactorObservation],
    source_checksum: str,
    actor_id: str,
    expected_revision: str | None,
) -> tuple[FactorSeries, bool]:
    metadata_json = metadata.model_dump_json()
    content = json.dumps(
        [metadata.model_dump(), [p.model_dump(mode="json") for p in observations]],
        sort_keys=True,
    )
    checksum = hashlib.sha256(content.encode()).hexdigest()
    valid = [p for p in observations if p.value is not None]
    with transaction() as connection:
        row = connection.execute(
            "SELECT * FROM factor_series WHERE id = ?", (series_id,)
        ).fetchone()
        current = row["current_revision_id"] if row else None
        if current != expected_revision:
            raise ConflictError(
                "La serie è cambiata: ricarica e ripeti l'anteprima.",
                code="factor_revision_conflict",
            )
        previous = (
            connection.execute(
                "SELECT * FROM factor_revisions WHERE id = ?", (current,)
            ).fetchone()
            if current
            else None
        )
        if previous and previous["content_checksum"] == checksum:
            return _series(row, previous), False
        revision_id = str(uuid4())
        if row is None:
            connection.execute(
                "INSERT INTO factor_series (id, provider, metadata_json) VALUES (?, ?, ?)",
                (series_id, provider, metadata_json),
            )
        elif row["provider"] != provider:
            raise ConflictError(
                "La fonte della serie non può essere sostituita.",
                code="factor_provider_conflict",
            )
        connection.execute(
            """
            INSERT INTO factor_revisions
            (id, series_id, version, created_at, actor_id, metadata_json, source_checksum,
             content_checksum, observations, missing, start_date, end_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                revision_id,
                series_id,
                previous["version"] + 1 if previous else 1,
                datetime.now(UTC).isoformat(),
                actor_id,
                metadata_json,
                source_checksum,
                checksum,
                len(valid),
                len(observations) - len(valid),
                valid[0].date.isoformat(),
                valid[-1].date.isoformat(),
            ),
        )
        connection.executemany(
            "INSERT INTO factor_observations (revision_id, date, value) VALUES (?, ?, ?)",
            [(revision_id, p.date.isoformat(), p.value) for p in observations],
        )
        connection.execute(
            "UPDATE factor_series SET metadata_json = ?, current_revision_id = ? WHERE id = ?",
            (metadata_json, revision_id, series_id),
        )
        saved = get_series(series_id)
        return FactorSeries(**saved.model_dump()), True


def delete_series(series_id: str) -> None:
    """Toglie la serie con tutte le revisioni; chi chiama verifica che non sia in uso."""
    with transaction() as connection:
        row = connection.execute(
            "SELECT id FROM factor_series WHERE id = ?", (series_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("Serie non trovata.")
        connection.execute(
            "UPDATE factor_series SET current_revision_id = NULL WHERE id = ?",
            (series_id,),
        )
        connection.execute(
            "DELETE FROM factor_observations WHERE revision_id IN "
            "(SELECT id FROM factor_revisions WHERE series_id = ?)",
            (series_id,),
        )
        connection.execute(
            "DELETE FROM factor_revisions WHERE series_id = ?", (series_id,)
        )
        connection.execute("DELETE FROM factor_series WHERE id = ?", (series_id,))
