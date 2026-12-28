"""Dove i test creano database e allegati temporanei.

Nella cartella temporanea di sistema, di norma in memoria (tmpfs): ogni test
ricrea il proprio database, e su disco ogni commit aspetta la scrittura fisica.
Su WSL la differenza è di dieci volte sull'intera suite. TMPDIR la sposta.

`isolated_data` prepara il caso tipico: una cartella nuova, `settings` puntato
lì, il database creato; alla fine `settings` torna com'era e la cartella sparisce.
Nei TestCase si usa con `isolate(self, nome)` o ereditando `IsolatedDataTestCase`.
"""

import shutil
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4


def temp_root(name: str) -> Path:
    """La cartella dei casi di un gruppo di test, creata se manca."""
    root = Path(tempfile.gettempdir()) / "investimenti-tests" / name
    root.mkdir(parents=True, exist_ok=True)
    return root


@contextmanager
def overridden_settings(**values: Any) -> Iterator[None]:
    """Cambia alcuni campi di `settings` (congelato) e li rimette com'erano."""
    from app.core.config import settings

    original = {key: getattr(settings, key) for key in values}
    for key, value in values.items():
        object.__setattr__(settings, key, value)
    try:
        yield
    finally:
        for key, value in original.items():
            object.__setattr__(settings, key, value)


@contextmanager
def isolated_data(name: str, *, init: bool = True) -> Iterator[Path]:
    """Una cartella `case-…` nuova con `settings.data_dir` in `<cartella>/data`.

    Restituisce la cartella del caso. `data` esiste già; il database
    (`data/market_cache.sqlite3`) è creato subito, salvo `init=False`.
    """
    case = temp_root(name) / f"case-{uuid4().hex}"
    data_dir = case / "data"
    data_dir.mkdir(parents=True)
    try:
        with overridden_settings(
            data_dir=data_dir, db_path=data_dir / "market_cache.sqlite3"
        ):
            if init:
                from app.db.schema import init_db

                init_db()
            yield case
    finally:
        shutil.rmtree(case, ignore_errors=True)


def isolate(test: unittest.TestCase, name: str, *, init: bool = True) -> Path:
    """`isolated_data` per un TestCase: si chiude da sola dopo tearDown."""
    return test.enterContext(isolated_data(name, init=init))


class IsolatedDataTestCase(unittest.TestCase):
    """Ogni caso con il proprio database; `temp_name` sceglie la cartella."""

    temp_name = "misc"

    def setUp(self) -> None:
        self.test_dir = isolate(self, self.temp_name)
