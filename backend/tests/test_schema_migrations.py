from __future__ import annotations

import os
import shutil
import sqlite3
import unittest
import unittest.mock
from contextlib import closing
from pathlib import Path

import _temp
from app.core.config import settings
from app.db.connection import get_connection
from app.db.schema import SCHEMA_VERSION, init_db

_FIXTURE = (
    Path(__file__).resolve().parents[2] / "tools/checks/fixture/market_cache.sqlite3"
)


def _prepare_v62(target: Path) -> None:
    """Nella copia pubblica si parte dal DDL congelato con dati sintetici."""
    if os.getenv("SYNTHETIC_FIXTURE") != "1" and _FIXTURE.is_file():
        shutil.copyfile(_FIXTURE, target)
        return
    baseline = Path(__file__).resolve().parents[1] / "app/db/schema_v62.sql"
    with closing(sqlite3.connect(target)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(baseline.read_text(encoding="utf-8"))
        db.executescript("""
            PRAGMA user_version = 62;
            INSERT INTO users (id, username, password_hash, role, created_at, updated_at)
                VALUES ('u', 'demo', 'disabled', 'admin', 'x', 'x');
            INSERT INTO accounts (id, user_id, name, created_at, updated_at)
                VALUES ('a', 'u', 'Demo', 'x', 'x');
            INSERT INTO instrument_cards (id, primary_identifier, primary_identifier_type,
                instrument_type, name, status, created_at, updated_at)
                VALUES ('c', 'DEMO', 'ticker', 'stock', 'Demo', 'active', 'x', 'x');
            INSERT INTO portfolios (id, user_id, account_id, name, kind, created_at, updated_at)
                VALUES ('p', 'u', 'a', 'Demo', 'real', 'x', 'x');
            INSERT INTO portfolio_positions (id, portfolio_id, card_id, shares, created_at)
                VALUES ('pos', 'p', 'c', 2, 'x');
            INSERT INTO portfolio_transactions (id, portfolio_id, card_id, type,
                trade_date, quantity, price, amount_eur, created_at, updated_at)
                VALUES ('tx', 'p', 'c', 'buy', '2025-01-02', 2, 100, 200, 'x', 'x');
        """)


def _user_version() -> int:
    with get_connection() as connection:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])


def _tables() -> set[str]:
    with get_connection() as connection:
        return {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }


class MigrationTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = _temp.isolate(self, "migrations", init=False)

    def _use(self, data_dir: Path) -> Path:
        data_dir.mkdir(parents=True)
        db_path = data_dir / "market_cache.sqlite3"
        self.enterContext(_temp.overridden_settings(data_dir=data_dir, db_path=db_path))
        return db_path

    def _assert_refused_without_writes(self, message: str) -> None:
        before = settings.db_path.read_bytes()
        with self.assertRaisesRegex(RuntimeError, message):
            init_db()
        self.assertEqual(settings.db_path.read_bytes(), before)
        self.assertFalse(Path(str(settings.db_path) + "-wal").exists())


class InitDbTests(MigrationTestCase):
    def test_future_database_is_rejected_without_any_write(self) -> None:
        connection = sqlite3.connect(settings.db_path)
        connection.executescript(
            "CREATE TABLE future_data (value TEXT);"
            "INSERT INTO future_data VALUES ('keep');"
            "PRAGMA user_version = 999;"
        )
        connection.close()
        self._assert_refused_without_writes("Schema database 999 più recente")

    def test_database_older_than_the_baseline_is_rejected_without_any_write(
        self,
    ) -> None:
        # Le migrazioni 001-062 non ci sono piu': un database vecchio si porta
        # alla 62 con la 0.58.x, e questa versione non deve toccarlo.
        for version in (0, 48, 61):
            with self.subTest(version=version):
                connection = sqlite3.connect(settings.db_path)
                connection.executescript(
                    "CREATE TABLE IF NOT EXISTS portfolios (id TEXT PRIMARY KEY);"
                    "INSERT OR IGNORE INTO portfolios VALUES ('p1');"
                    f"PRAGMA user_version = {version};"
                )
                connection.close()
                self._assert_refused_without_writes(
                    f"Schema database {version} troppo vecchio.*0.58.x"
                )

    def test_fresh_database_is_created_at_the_current_version(self) -> None:
        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        self.assertIn("portfolios", _tables())
        self.assertNotIn("composition_snapshots", _tables())

    def test_init_db_is_idempotent(self) -> None:
        init_db()
        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)

    def test_a_group_id_must_carry_its_prefix(self) -> None:
        init_db()
        with get_connection() as connection:
            connection.execute(
                "INSERT INTO users"
                " (id, username, password_hash, role, created_at, updated_at)"
                " VALUES ('u', 'u', 'x', 'member', 'x', 'x')"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO equivalent_groups"
                    " (id, user_id, name, created_at, updated_at)"
                    " VALUES ('uuid-senza-prefisso', 'u', 'n', 'x', 'x')"
                )


def _schema(path: Path) -> dict[str, tuple]:
    """Colonne, indici e chiavi esterne per tabella, ordine delle colonne escluso."""
    connection = sqlite3.connect(path)
    try:
        result = {}
        for (table,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
            " AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall():
            columns = {
                row[1]: (row[2].upper(), row[3], row[4], row[5])
                for row in connection.execute(f"PRAGMA table_info({table})")
            }
            indexes = {}
            for index in connection.execute(f"PRAGMA index_list({table})").fetchall():
                keys = tuple(
                    str(row[2])
                    for row in connection.execute(f"PRAGMA index_xinfo({index[1]})")
                    if row[5]
                )
                name = "auto" if index[1].startswith("sqlite_autoindex") else index[1]
                indexes[(name, keys)] = (index[2], index[4])
            foreign_keys = sorted(
                tuple(row[2:7])
                for row in connection.execute(f"PRAGMA foreign_key_list({table})")
            )
            result[table] = (columns, indexes, foreign_keys)
        triggers = connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('trigger', 'view')"
        ).fetchall()
        result["(trigger e viste)"] = tuple(sorted(row[0] for row in triggers))
        return result
    finally:
        connection.close()


class BaselineTests(MigrationTestCase):
    """Un database nuovo nasce da schema_v62.sql e dalle migrazioni successive:
    deve avere lo stesso schema di un archivio popolato e aggiornato dalla 62."""

    def test_a_new_database_matches_the_upgraded_fixture(self) -> None:
        init_db()
        fresh = _schema(settings.db_path)

        upgraded = self._use(self.test_dir / "fixture")
        _prepare_v62(upgraded)
        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        self.assertEqual(_schema(upgraded), fresh)


class ApiTokenScopeMigrationTests(MigrationTestCase):
    def test_tokens_survive_without_the_unread_scope(self) -> None:
        """La 63 toglie api_tokens.scope; i token restano come sono."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", []):
            init_db()
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0], 62
            )
            user_id = connection.execute("SELECT id FROM users LIMIT 1").fetchone()[0]
            connection.execute(
                "INSERT INTO api_tokens (id, user_id, name, token_hash, scope,"
                " created_at, expires_at, admin_rights) VALUES"
                " ('t1', ?, 'Claude', 'h', 'crypto', 'x', 'x', 1)",
                (user_id,),
            )
            connection.execute(
                "INSERT INTO api_token_areas (token_id, area, access)"
                " VALUES ('t1', 'cripto', 'write')"
            )

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(api_tokens)")
            }
            token = connection.execute(
                "SELECT user_id, admin_rights FROM api_tokens WHERE id = 't1'"
            ).fetchone()
            areas = connection.execute(
                "SELECT area, access FROM api_token_areas WHERE token_id = 't1'"
            ).fetchall()
        self.assertNotIn("scope", columns)
        self.assertEqual(tuple(token), (user_id, 1))
        self.assertEqual([tuple(row) for row in areas], [("cripto", "write")])


class ApiTokenDiagnosticsAreaMigrationTests(MigrationTestCase):
    def test_existing_areas_survive_and_diagnostics_is_accepted(self) -> None:
        """La 64 ricostruisce api_token_areas per ammettere 'diagnostica'."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", schema._MIGRATIONS[:1]):
            init_db()
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0], 63
            )
            user_id = connection.execute("SELECT id FROM users LIMIT 1").fetchone()[0]
            connection.execute(
                "INSERT INTO api_tokens (id, user_id, name, token_hash,"
                " created_at, expires_at, admin_rights) VALUES"
                " ('t1', ?, 'Claude', 'h', 'x', 'x', 1)",
                (user_id,),
            )
            connection.execute(
                "INSERT INTO api_token_areas (token_id, area, access)"
                " VALUES ('t1', 'fisco', 'read')"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO api_token_areas (token_id, area, access)"
                    " VALUES ('t1', 'diagnostica', 'read')"
                )

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            connection.execute(
                "INSERT INTO api_token_areas (token_id, area, access)"
                " VALUES ('t1', 'diagnostica', 'read')"
            )
            areas = connection.execute(
                "SELECT area, access FROM api_token_areas WHERE token_id = 't1'"
                " ORDER BY area"
            ).fetchall()
            connection.execute("DELETE FROM api_tokens WHERE id = 't1'")
            left = connection.execute("SELECT COUNT(*) FROM api_token_areas").fetchone()
        self.assertEqual(
            [tuple(row) for row in areas], [("diagnostica", "read"), ("fisco", "read")]
        )
        self.assertEqual(left[0], 0)


class CertificatesCategoryMigrationTests(MigrationTestCase):
    def test_categories_and_cards_survive_and_certificates_are_accepted(self):
        """La 66 ricostruisce le quattro tabelle con le categorie, schede comprese."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", schema._MIGRATIONS[:3]):
            init_db()
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0], 65
            )
            cards = connection.execute(
                "SELECT COUNT(*) FROM instrument_cards"
            ).fetchone()[0]
            references = connection.execute(
                "SELECT COUNT(*) FROM portfolio_transactions"
            ).fetchone()[0]
            connection.execute(
                "INSERT INTO instrument_cards (id, primary_identifier,"
                " primary_identifier_type, instrument_type, name, status, created_at,"
                " updated_at) VALUES ('cert', 'XS0', 'isin', 'certificate', 'C',"
                " 'active', 'x', 'x')"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE instrument_cards SET default_category = 'certificates'"
                    " WHERE id = 'cert'"
                )

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM instrument_cards").fetchone()[
                    0
                ],
                cards + 1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM portfolio_transactions"
                ).fetchone()[0],
                references,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT default_category FROM instrument_cards WHERE id = 'cert'"
                ).fetchone()[0],
                "certificates",
            )
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_check").fetchall(), []
            )
            indexes = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                )
            }
            self.assertTrue(
                {
                    "idx_instrument_cards_isin",
                    "idx_portfolio_categories_card",
                    "idx_portfolio_state_rows_card",
                    "idx_portfolio_equivalent_categories_group",
                }
                <= indexes
            )


class CurrencySectionsMigrationTests(MigrationTestCase):
    def test_existing_operations_stay_in_euro_and_sections_are_one_per_currency(self):
        """La 67: sezioni dei conti e valuta di regolamento delle operazioni."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", schema._MIGRATIONS[:4]):
            init_db()
        with get_connection() as connection:
            before = connection.execute(
                "SELECT COUNT(*) FROM portfolio_transactions"
            ).fetchone()[0]

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM portfolio_transactions"
                    " WHERE settlement_currency = 'EUR' AND settlement_amount IS NULL"
                ).fetchone()[0],
                before,
            )
            user = connection.execute("SELECT id FROM users LIMIT 1").fetchone()[0]
            insert = (
                "INSERT INTO accounts (id, user_id, name, currency, parent_account_id,"
                " created_at, updated_at) VALUES (?, ?, 'C', ?, ?, 'x', 'x')"
            )
            connection.execute(insert, ("main", user, "EUR", None))
            connection.execute(insert, ("usd", user, "USD", "main"))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(insert, ("usd-bis", user, "USD", "main"))


class ApiTokenOpenUntilMigrationTests(MigrationTestCase):
    def test_each_valid_token_keeps_the_opening_of_its_author(self) -> None:
        """La 69 sposta l'apertura dall'utente ai suoi token ancora validi."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", schema._MIGRATIONS[:6]):
            init_db()
        with get_connection() as connection:
            user_id = connection.execute("SELECT id FROM users LIMIT 1").fetchone()[0]
            connection.execute(
                "UPDATE users SET api_access_open_until = 'always' WHERE id = ?",
                (user_id,),
            )
            insert = (
                "INSERT INTO api_tokens (id, user_id, name, token_hash, created_at,"
                " expires_at, revoked_at) VALUES (?, ?, 'Claude', ?, 'x', 'x', ?)"
            )
            connection.execute(insert, ("valido", user_id, "h1", None))
            connection.execute(insert, ("revocato", user_id, "h2", "x"))

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
            opened = dict(
                connection.execute("SELECT id, open_until FROM api_tokens").fetchall()
            )
        self.assertNotIn("api_access_open_until", columns)
        self.assertEqual(opened, {"valido": "always", "revocato": None})


class FundDocumentTaxMigrationTests(MigrationTestCase):
    def test_existing_operations_have_no_document_tax(self) -> None:
        """La 70: LIE e minus della contabile, vuoti sulle operazioni esistenti."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", schema._MIGRATIONS[:7]):
            init_db()
        with get_connection() as connection:
            before = connection.execute(
                "SELECT COUNT(*) FROM portfolio_transactions"
            ).fetchone()[0]

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM portfolio_transactions"
                    " WHERE taxable_share IS NULL AND generated_loss IS NULL"
                ).fetchone()[0],
                before,
            )
            some = connection.execute(
                "SELECT id FROM portfolio_transactions LIMIT 1"
            ).fetchone()
            if some:
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        "UPDATE portfolio_transactions SET taxable_share = 101"
                        " WHERE id = ?",
                        (some[0],),
                    )


class BalancedCategoryMigrationTests(MigrationTestCase):
    def test_the_four_tables_accept_balanced_and_keep_their_rows(self) -> None:
        """La 71: «Bilanciati» nei vincoli delle categorie, dati e indici intatti."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", schema._MIGRATIONS[:8]):
            init_db()
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0], 70
            )
            counts = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "instrument_cards",
                    "portfolio_categories",
                    "portfolio_state_rows",
                    "portfolio_equivalent_categories",
                )
            }
            connection.execute(
                "INSERT INTO instrument_cards (id, primary_identifier,"
                " primary_identifier_type, instrument_type, name, status, created_at,"
                " updated_at) VALUES ('mix', 'LU0', 'isin', 'fund', 'M',"
                " 'active', 'x', 'x')"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE instrument_cards SET default_category = 'balanced'"
                    " WHERE id = 'mix'"
                )

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            connection.execute(
                "UPDATE instrument_cards SET default_category = 'balanced'"
                " WHERE id = 'mix'"
            )
            counts["instrument_cards"] += 1
            for table, count in counts.items():
                self.assertEqual(
                    connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
                    count,
                    table,
                )
            # Le categorie di prima restano ammesse.
            connection.execute(
                "UPDATE instrument_cards SET default_category = 'certificates'"
                " WHERE id = 'mix'"
            )
            for table in (
                "portfolio_categories",
                "portfolio_state_rows",
                "portfolio_equivalent_categories",
            ):
                sql = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE name = ?", (table,)
                ).fetchone()[0]
                self.assertIn("'balanced'", sql, table)
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_check").fetchall(), []
            )


class CardFixedYieldMigrationTests(MigrationTestCase):
    def test_existing_cards_have_no_fixed_yield(self) -> None:
        """La 72: il rendimento fisso della scheda, vuoto su quelle esistenti."""
        from app.db import schema

        _prepare_v62(settings.db_path)
        with unittest.mock.patch.object(schema, "_MIGRATIONS", schema._MIGRATIONS[:9]):
            init_db()
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0], 71
            )
            cards = connection.execute(
                "SELECT COUNT(*) FROM instrument_cards"
            ).fetchone()[0]

        init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        with get_connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM instrument_cards WHERE fixed_yield IS NULL"
                ).fetchone()[0],
                cards,
            )
            connection.execute(
                "INSERT INTO instrument_cards (id, primary_identifier,"
                " primary_identifier_type, instrument_type, name, status, created_at,"
                " updated_at, fixed_yield) VALUES ('pol', 'Polizza', 'name', 'fund',"
                " 'Polizza', 'active', 'x', 'x', 3)"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE instrument_cards SET fixed_yield = -100 WHERE id = 'pol'"
                )


class TransactionalMigrationTests(MigrationTestCase):
    def test_a_failing_migration_leaves_the_previous_version_intact(self) -> None:
        from app.db import schema

        init_db()

        def broken(connection: sqlite3.Connection) -> None:
            connection.execute("CREATE TABLE half_done (value TEXT)")
            raise RuntimeError("interrotta")

        with unittest.mock.patch.object(
            schema, "_MIGRATIONS", [*schema._MIGRATIONS, broken]
        ):
            with self.assertRaisesRegex(RuntimeError, "interrotta"):
                init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)
        self.assertNotIn("half_done", _tables())

    def test_a_rebuild_without_foreign_keys_cannot_leave_orphans(self) -> None:
        from app.db import schema

        init_db()

        def orphan(connection: sqlite3.Connection) -> None:
            connection.execute(
                "INSERT INTO account_movements (id, account_id, movement_date,"
                " amount, category, created_at, updated_at)"
                " VALUES ('m', 'nessuno', '2026-01-01', 1, 'other', 'x', 'x')"
            )

        with (
            unittest.mock.patch.object(
                schema, "_MIGRATIONS", [*schema._MIGRATIONS, orphan]
            ),
            unittest.mock.patch.object(
                schema, "_WITHOUT_FOREIGN_KEYS", {SCHEMA_VERSION + 1}
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "account_movements -> accounts"):
                init_db()

        self.assertEqual(_user_version(), SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
