"""Cifratura delle chiavi API degli exchange (docs/technical/cripto.md §3).

Le chiavi si cifrano con Fernet (AES-128-CBC e HMAC-SHA256, dalla libreria
`cryptography`) sotto una chiave maestra che sta in `CRYPTO_SECRETS_KEY`, cioe'
in app.env: fuori dal database e quindi fuori dai backup. Chi ruba il database,
o una sua copia, non legge le chiavi; e comunque sono in sola lettura.

Senza chiave maestra gli exchange non si collegano, con un messaggio che dice
come generarla. Una chiave maestra cambiata, o un backup ripristinato altrove,
lascia credenziali illeggibili: si reinseriscono, il resto dei dati non cambia.
"""

from __future__ import annotations

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings
from app.services.errors import ServiceError

GENERATE_HINT = (
    'backend/.venv/bin/python -c "from cryptography.fernet import Fernet; '
    'print(Fernet.generate_key().decode())"'
)


class SecretsUnavailable(ServiceError):
    """Manca la chiave maestra, o non apre le credenziali salvate."""


def _fernet() -> Fernet:
    key = settings.crypto_secrets_key
    if not key:
        raise SecretsUnavailable(
            "Per collegare un exchange serve la chiave di cifratura: aggiungi "
            "CRYPTO_SECRETS_KEY all'ambiente dell'app (sul Raspberry "
            "ANALISI_CRYPTO_SECRETS_KEY nel file env) e "
            f"riavvia. Si genera con: {GENERATE_HINT}"
        )
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise SecretsUnavailable(
            "CRYPTO_SECRETS_KEY non è una chiave valida: deve essere quella "
            f"generata con {GENERATE_HINT}"
        ) from exc


def seal(values: dict[str, Any]) -> str:
    """Il testo cifrato di un insieme di valori (chiave, segreto, passphrase)."""
    payload = json.dumps(values, separators=(",", ":"), sort_keys=True)
    return _fernet().encrypt(payload.encode()).decode()


def unseal(token: str) -> dict[str, Any]:
    try:
        payload = _fernet().decrypt(token.encode())
    except InvalidToken as exc:
        raise SecretsUnavailable(
            "La chiave salvata non si apre con l'attuale CRYPTO_SECRETS_KEY "
            "(chiave maestra cambiata o backup di un'altra installazione): "
            "reinserisci la chiave API dell'exchange."
        ) from exc
    values = json.loads(payload)
    if not isinstance(values, dict):  # pragma: no cover - difesa
        raise SecretsUnavailable("Credenziali salvate illeggibili.")
    return values


def hint(api_key: str) -> str:
    """Come riconoscere una chiave senza mostrarla: le prime e le ultime cifre."""
    key = api_key.strip()
    if len(key) <= 8:
        return "…" + key[-2:]
    return f"{key[:4]}…{key[-4:]}"
