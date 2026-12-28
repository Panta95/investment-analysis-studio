"""Shared validation for ledger queries and CSV exports."""

from datetime import date

from app.services.errors import ServiceError


def validate_period(date_from: str | None, date_to: str | None) -> None:
    try:
        start = date.fromisoformat(date_from) if date_from else None
        end = date.fromisoformat(date_to) if date_to else None
    except ValueError as exc:
        raise ServiceError("Data non valida: usa il formato AAAA-MM-GG.") from exc
    if start and end and start > end:
        raise ServiceError(
            "La data iniziale deve precedere o coincidere con quella finale."
        )
