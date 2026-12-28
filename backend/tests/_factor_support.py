"""Dati dei test sui fattori: le fixture in fixtures/factors e i loro costruttori."""

import io
import zipfile
from pathlib import Path

from app.schemas.factors import FactorMetadata

FIXTURES = Path(__file__).parent / "fixtures/factors"


def french_zip(filename="french-developed.csv", text=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "data.csv", text if text is not None else (FIXTURES / filename).read_text()
        )
    return buffer.getvalue()


def metadata(**changes):
    return FactorMetadata(
        **{
            "name": "Serie prova",
            "kind": "long_short",
            "frequency": "monthly",
            "unit": "percent",
            "currency": "USD",
            "source": "Test offline",
            **changes,
        }
    )
