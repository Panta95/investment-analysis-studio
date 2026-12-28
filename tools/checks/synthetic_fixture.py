"""Crea da zero un archivio dimostrativo offline in una cartella nuova."""

import math
import os
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

from fixture_scenario import create_accounts, create_portfolios

ROOT = Path(__file__).resolve().parents[2]


def populate(client):
    from _data_support import daily_prices, etf_card
    from app.services.instrument_search import normalize_isin

    def call(method, path, **kwargs):
        response = client.request(method, "/api" + path, **kwargs)
        response.raise_for_status()
        return response.json() if response.content else {}

    call(
        "POST",
        "/auth/setup",
        json={"username": "invarianti", "password": "invarianti-2026"},
    )
    account = create_accounts(call)
    cards = []
    for index, (isin, name) in enumerate(
        (("XX0000000010", "Demo Aurora"), ("XX0000000028", "Demo Levante"))
    ):
        card = etf_card(
            normalize_isin(isin), name, canonical_symbol=("AURD", "LEVD")[index]
        )
        cards.append(card)
        closes = [
            round(40 + 32 * index + i * 0.015 + 3 * math.sin(i / 15 + index), 2)
            for i in range((date(2026, 12, 1) - date(2016, 1, 1)).days)
        ]
        daily_prices(isin, date(2016, 1, 1), closes, provider="morningstar")
        csv = (
            "Ticker,Name,Weight (%),Sector,Country\n"
            f"ALFA,Alfa Demo,{40 + index * 10},Technology,Italy\n"
            f"BETA,Beta Demo,{45 - index * 10},Energy,France\n"
            f"DEMO{index},Societa Demo {index},15,Energy,Spain\n"
        )
        call(
            "POST",
            f"/cards/{card}/holdings/refresh",
            json={
                "source_type": "manual_csv",
                "csv_text": csv,
                "file_name": "demo.csv",
                "set_as_selected": True,
            },
        )
    create_portfolios(call, account, *cards)
    client.post("/api/auth/logout").raise_for_status()


def build(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for key in list(os.environ):
        if key.startswith("ANALISI_"):
            del os.environ[key]
    os.environ.update(
        DATA_DIR=str(directory),
        IMPORT_DOCUMENTS_DIR=str(directory / "attachments"),
        APP_TEST_INSTANCE="1",
        SESSION_COOKIE_SECURE="false",
        PYTHON_DOTENV_DISABLED="1",
    )
    sys.path[:0] = [
        str(ROOT / "backend"),
        str(ROOT / "backend/tests"),
        str(ROOT / "tools/testing"),
    ]
    from offline import OfflineGuard

    with OfflineGuard() as guard:
        from fastapi.testclient import TestClient

        from app.core.config import settings
        from app.db.schema import init_db
        from app.main import app

        if settings.db_path != directory / "market_cache.sqlite3":
            raise RuntimeError("Directory dati inattesa")
        init_db()
        with closing(TestClient(app)) as client:
            populate(client)
        if guard.attempts:
            raise RuntimeError("Tentativo di connessione esterna")
        with closing(sqlite3.connect(settings.db_path)) as db:
            db.execute("DELETE FROM sessions")
            db.commit()
            db.execute("VACUUM")
            if (
                db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            ):
                raise RuntimeError("Archivio sintetico non valido")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Indicare una directory nuova")
    build(Path(sys.argv[1]).resolve())
