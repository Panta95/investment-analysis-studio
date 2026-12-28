"""Prova backup/ripristino su fixture, esclusivamente in una cartella nuova.

Uso dalla radice: backend/.venv/bin/python tools/checks/restore_rehearsal.py /tmp/prova-nuova
La directory deve non esistere. Il database ripristinato è in <directory>/restored.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    if len(sys.argv) not in (2, 3):
        raise SystemExit("Indicare una directory di prova NUOVA.")
    root = Path(sys.argv[1]).resolve()
    root.mkdir(parents=True, exist_ok=False)
    source = root / "source"
    restored = root / "restored"
    source.mkdir()
    restored.mkdir()
    fixture = (
        Path(sys.argv[2])
        if len(sys.argv) == 3
        else ROOT / "tools/checks/fixture/market_cache.sqlite3"
    )
    shutil.copy2(fixture, source / "market_cache.sqlite3")
    os.environ["DATA_DIR"] = str(source)
    sys.path.insert(0, str(ROOT / "backend"))

    from app.core.config import settings
    from app.core.instance_identity import (
        ensure_instance_identity,
        verify_instance_identity,
    )
    from app.db.connection import get_connection
    from app.db.schema import init_db
    from app.services.auth import AuthService
    from app.services.backups import BackupService
    from app.services.real_portfolios import RealPortfolioService

    # Salvare PRIMA di inizializzare: init_db applica le migrazioni. La fixture
    # sorgente resta intatta e il pre-upgrade e' separato dal backup schema nuovo.
    with get_connection() as connection:
        legacy_version = connection.execute("PRAGMA user_version").fetchone()[0]
        legacy_dump = list(connection.iterdump())
    pre_upgrade = BackupService().create(root / "pre-upgrade")
    with sqlite3.connect(root / "pre-upgrade" / pre_upgrade.filename) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == legacy_version
        assert list(connection.iterdump()) == legacy_dump
    print(
        f"Backup pre-migrazione OK: schema {legacy_version}, integrità e dump completo."
    )
    init_db()
    ensure_instance_identity()
    auth = AuthService()
    user, _ = auth.login("invarianti", "invarianti-2026")
    before_totals = RealPortfolioService().overview(user.id).totals.model_dump()
    with get_connection() as connection:
        # Il dump confronta anche metadati, composizioni e dati manuali, non
        # soltanto le operazioni che alimentano i totali.
        before_dump = list(connection.iterdump())
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        count = connection.execute(
            "SELECT COUNT(*) FROM portfolio_transactions"
        ).fetchone()[0]
    backup = BackupService().create(root / "backups")
    shutil.copy2(root / "backups" / backup.filename, restored / "market_cache.sqlite3")
    object.__setattr__(settings, "data_dir", restored)
    object.__setattr__(settings, "db_path", restored / "market_cache.sqlite3")
    with sqlite3.connect(settings.db_path) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == version
        assert list(connection.iterdump()) == before_dump, (
            "Dati diversi dopo il ripristino"
        )
    init_db()
    ensure_instance_identity()  # nella nuova directory adotta l'ID del backup
    assert verify_instance_identity() is None
    user, _ = auth.login("invarianti", "invarianti-2026")
    assert RealPortfolioService().overview(user.id).totals.model_dump() == before_totals
    print(
        f"Restore OK: integrity_check, schema {version}, dump completo, login, {count} operazioni e totali invariati."
    )
    print(f"Database ripristinato: {settings.db_path}")


if __name__ == "__main__":
    main()
