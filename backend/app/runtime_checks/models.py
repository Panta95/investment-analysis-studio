from __future__ import annotations

import math
from datetime import date
from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from app.schemas.base import BaseModel
from app.schemas.price_validation import PriceValidationDetails

Kind = Literal["morningstar", "yahoo", "borsa_bond", "borsa_certificate"]
State = Literal[
    "pending", "running", "passed", "failed", "not_applicable", "interrupted"
]

CATALOG = [
    {
        "kind": "morningstar",
        "provider": "morningstar",
        "label": "Morningstar / mstarpy",
        "identifier": "IE00B4L5Y983",
        "steps": ["session", "search", "profile", "history", "holdings"],
    },
    {
        "kind": "yahoo",
        "provider": "yahoo",
        "label": "Yahoo Finance",
        "identifier": "AAPL",
        "steps": ["search", "profile", "history", "quote"],
    },
    {
        "kind": "borsa_bond",
        "provider": "borsaitaliana",
        "label": "Borsa Italiana · obbligazioni",
        "identifier": "IT0005425233",
        "steps": ["profile", "history"],
    },
    {
        "kind": "borsa_certificate",
        "provider": "borsaitaliana",
        "label": "Borsa Italiana · certificati",
        "identifier": "XS2725065580",
        "steps": ["listing", "profile", "history", "quote"],
    },
]
STEP_LABELS = {
    "session": "Preparazione sessione",
    "search": "Ricerca e identificazione",
    "listing": "Risoluzione mercato",
    "profile": "Metadati",
    "history": "Storico prezzi",
    "holdings": "Composizione",
    "quote": "Quotazione corrente",
}


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    identifier: str | None = Field(
        None, min_length=1, max_length=80, pattern=r"^[A-Za-z0-9^=._-]+$"
    )
    card_id: str | None = Field(None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def one_source(self):
        if bool(self.identifier) == bool(self.card_id):
            raise ValueError("Scegli un identificativo oppure una scheda.")
        return self


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selections: list[Selection] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def unique_kinds(self):
        if len({s.kind for s in self.selections}) != len(self.selections):
            raise ValueError("Selezionare una sola prova per tipo di provider.")
        return self


class Target(BaseModel):
    kind: Kind
    identifier: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9^=._-]+$")
    security_id: str | None = Field(None, max_length=40, pattern=r"^[A-Za-z0-9]+$")
    currency: str | None = Field(None, pattern=r"^[A-Z]{3}$")


class TraceFrame(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str = Field(max_length=160, pattern=r"^[A-Za-z0-9_.<>-]+$")
    function: str = Field(max_length=160, pattern=r"^[A-Za-z0-9_.<>-]+$")
    line: int = Field(ge=0)


class TraceCause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(max_length=100, pattern=r"^[A-Za-z0-9_]+$")
    frames: list[TraceFrame] = Field(max_length=24)


class StepResult(PriceValidationDetails):
    """Only this bounded schema crosses the worker/report boundary."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    status: Literal["passed", "failed", "not_applicable", "interrupted"]
    code: str | None = Field(None, max_length=40, pattern=r"^[a-z_]+$")
    count: int = Field(0, ge=0)
    first_date: str | None = Field(None, max_length=10)
    last_date: str | None = Field(None, max_length=10)
    currency: str | None = Field(None, pattern=r"^[A-Z]{3}$")
    security_id: str | None = Field(None, max_length=40, pattern=r"^[A-Za-z0-9]+$")
    exchange: str | None = Field(None, max_length=20, pattern=r"^[A-Za-z0-9_.-]+$")
    preview: list[dict[str, str | float | int | None]] = Field(
        default_factory=list, max_length=5
    )
    traceback: list[TraceCause] = Field(default_factory=list, max_length=8)

    @field_validator("preview")
    @classmethod
    def only_public_numbers(cls, rows):
        for row in rows:
            for key, value in row.items():
                if key == "date":
                    date.fromisoformat(str(value))
                elif (
                    key not in {"price", "close", "weight_pct"}
                    or isinstance(value, (bool, str))
                    or value is None
                    or not math.isfinite(float(value))
                ):
                    raise ValueError("Invalid preview field")
        return rows


MESSAGES = {
    "network": "Connessione al provider non riuscita.",
    "timeout": "Tempo massimo della prova superato.",
    "authentication": "Il provider richiede una sessione valida o ha respinto l’accesso.",
    "rate_limit": "Limite di richieste del provider raggiunto; riprovare più tardi.",
    "not_found": "Strumento non trovato: controllare l’identificativo.",
    "empty_data": "Il provider non ha restituito dati per questa prova.",
    "missing_price": "Lo storico non contiene osservazioni complete utilizzabili. L'aggiornamento conserva la cache; riprovare più tardi. Quando sono presenti osservazioni complete, vengono importate con un avviso sulle righe saltate.",
    "invalid_data": "I dati ricevuti non rispettano il formato o l’identità attesi.",
    "unsupported": "Operazione non supportata per questo strumento.",
    "provider_error": "La prova è fallita; consultare i dettagli tecnici.",
    "prerequisite": "Sessione browser non disponibile: verificare browser, driver e display del Raspberry.",
    "dependency": "Prova saltata perché un passaggio preliminare non è riuscito.",
    "market_closed": "Quotazione corrente non disponibile; il mercato potrebbe essere chiuso.",
    "cancelled": "Prova interrotta su richiesta.",
    "total_timeout": "Raggiunto il limite complessivo di 15 minuti.",
    "worker_failed": "Il processo di prova non ha restituito un risultato valido.",
    "storage": "Impossibile predisporre o pulire i file temporanei della prova.",
}
