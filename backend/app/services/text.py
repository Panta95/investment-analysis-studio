"""Pulizia di testi condivisa fra i servizi.

Tre semantiche, e la differenza e' voluta:

- clean_text: la normalizzazione minima (strip, vuoto -> None). Era copiata
  identica in otto moduli.
- clean_csv_cell: per celle CSV e payload dei provider, dove arrivano BOM,
  spazi non separabili e segnaposto ("-", "None", "nan") che vanno trattati
  come vuoto -- "nan" lasciato passare diventava float('nan') piu' avanti.
- clean_error_message: messaggi d'eccezione su una riga e troncati, per
  warning mostrati all'utente.
"""

from __future__ import annotations

from typing import Any


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def clean_csv_cell(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\ufeff", "").replace("\xa0", " ").strip()
    if not text or text in {"-", "--", "None", "nan"}:
        return None
    return text


def clean_error_message(exc: Exception, max_length: int = 500) -> str:
    message = str(exc).strip().replace("\n", " ")
    if len(message) > max_length:
        message = f"{message[: max_length - 3]}..."
    return message or exc.__class__.__name__
