"""Bozze Fineco, conferma atomica e documenti eliminabili separatamente."""

from __future__ import annotations

import base64
import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from app.core.config import settings
from app.core.diagnostics import diagnostics, request_id
from app.db import broker_imports as db
from app.db.connection import get_connection, read_snapshot, transaction
from app.db.history import ActionDraft, encode, timestamp, utc_now
from app.db.history_transactions import transaction_snapshot
from app.db.instrument_cards import card_columns, get_instrument_card
from app.db.transactions import (
    insert_transaction,
    list_transactions,
    update_transaction,
)
from app.schemas.broker_imports import ImportCommit, ImportRowEdit, ImportUpload
from app.schemas.transactions import TransactionCreateRequest
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.history import HistoryService, MutationResult
from app.services.imports.aggregation import order_groups
from app.services.imports.aliases import remember, stamp_rows
from app.services.imports.fingerprint import digest
from app.services.imports.matching import (
    close,
    combined_origins,
    differences,
    execution_refs,
    same_identity,
)
from app.services.imports.order_merge import merge_orders
from app.services.imports.orders import order_key
from app.services.imports.parsers import parse_document
from app.services.imports.reconciliation import reconcile_upload
from app.services.imports.view import view_row
from app.services.position_replay import replay
from app.services.real_portfolios import RealPortfolioService
from app.services.settlement import settled_cash, settlement_currency
from app.services.transaction_history import comparable_snapshot, dependencies


def documents_dir() -> Path:
    data = settings.data_dir.resolve()
    root = (
        Path(
            os.environ.get("IMPORT_DOCUMENTS_DIR")
            or data.with_name(data.name + "-import-documents")
        )
        .expanduser()
        .resolve()
    )
    if root == data or root.is_relative_to(data) or data.is_relative_to(root):
        raise ServiceError(
            "IMPORT_DOCUMENTS_DIR deve essere separata dalla directory dati."
        )
    # Le immagini e i backup di release escludono il suffisso convenzionale.
    # Una directory personalizzata con un altro nome deve stare fuori dal codice.
    if root.is_relative_to(settings.project_dir.resolve()) and not any(
        part.endswith("-import-documents") for part in root.parts
    ):
        raise ServiceError(
            "Dentro il progetto, la directory originali deve terminare con -import-documents; in alternativa scegli un percorso esterno."
        )
    return root


def document_path(user_id: str, document_id: str) -> Path:
    root = documents_dir()
    # Gli ID sono generati sul server; controllo anche symlink creati esternamente.
    path = root / user_id / document_id
    if (
        not path.resolve().is_relative_to(root)
        or path.is_symlink()
        or path.parent.is_symlink()
    ):
        raise ServiceError("Percorso documento non valido.")
    return path


def write_document(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{uuid4()}.tmp")
    try:
        temporary.write_bytes(content)
        temporary.chmod(0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class BrokerImportService:
    def __init__(self):
        self.portfolios = RealPortfolioService()

    def _batch(self, user_id, batch_id):
        batch = db.get_batch(user_id, batch_id)
        portfolio = self.portfolios._load_real_portfolio(user_id, batch["portfolio_id"])
        return batch, portfolio

    def upload(self, user_id: str, portfolio_id: str, payload: ImportUpload) -> dict:
        self.portfolios._load_real_portfolio(user_id, portfolio_id)
        try:
            content = base64.b64decode(payload.content_base64, validate=True)
        except ValueError as exc:
            raise ServiceError("Contenuto del file non valido.") from exc
        sha = hashlib.sha256(content).hexdigest()
        if payload.as_new_part and not payload.upload_id:
            raise ServiceError(
                "Identificativo del caricamento richiesto per una nuova tranche."
            )
        fingerprint = digest(
            [portfolio_id, payload.batch_id, payload.filename, sha, payload.as_new_part]
        )
        rows = parse_document(payload.filename, content)
        for row in rows:
            row["diagnostic_reference"] = request_id.get()
        diagnostics.emit(
            "import.parsed",
            level="WARNING"
            if any(r.get("errors") or r.get("excluded") for r in rows)
            else "INFO",
            count=len(rows),
            errors=sum(bool(r.get("errors")) for r in rows),
        )
        path = None
        try:
            with transaction() as c:
                self.portfolios._load_real_portfolio(user_id, portfolio_id)
                if payload.upload_id:
                    receipt = c.execute(
                        "SELECT * FROM import_documents WHERE user_id=? AND upload_id=?",
                        (user_id, str(payload.upload_id)),
                    ).fetchone()
                    if receipt:
                        if receipt["upload_fingerprint"] != fingerprint:
                            raise ConflictError(
                                "Identificativo di caricamento già utilizzato per un altro file.",
                                code="import_changed",
                            )
                        return {
                            "batch_id": receipt["batch_id"],
                            "already_loaded": False,
                        }
                existing = c.execute(
                    "SELECT * FROM import_documents WHERE user_id=? AND portfolio_id=? AND sha256=? ORDER BY created_at,id LIMIT 1",
                    (user_id, portfolio_id, sha),
                ).fetchone()
                if existing and not payload.as_new_part:
                    # Il reupload ripristina anche un allegato precedentemente svuotato.
                    target = document_path(user_id, existing["id"])
                    write_document(target, content)
                    diagnostics.emit("import.already_loaded")
                    return {
                        "batch_id": existing["batch_id"],
                        "already_loaded": True,
                        "diagnostic_reference": request_id.get(),
                    }
                batch_id = payload.batch_id
                if batch_id:
                    batch, _ = self._batch(user_id, batch_id)
                    if batch["portfolio_id"] != portfolio_id:
                        raise ServiceError(
                            "La bozza appartiene a un altro portafoglio."
                        )
                else:
                    batch_id = str(uuid4())
                    c.execute(
                        "INSERT INTO import_batches VALUES (?, ?, ?, ?)",
                        (batch_id, user_id, portfolio_id, timestamp(utc_now())),
                    )
                document_id = str(uuid4())
                filename = payload.filename.replace("\\", "/").split("/")[-1]
                c.execute(
                    "INSERT INTO import_documents (id,user_id,portfolio_id,batch_id,filename,sha256,size,created_at,upload_id,upload_fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        document_id,
                        user_id,
                        portfolio_id,
                        batch_id,
                        filename,
                        sha,
                        len(content),
                        timestamp(utc_now()),
                        str(payload.upload_id) if payload.upload_id else None,
                        fingerprint if payload.upload_id else None,
                    ),
                )
                stamp_rows(c, user_id, rows)
                offset = c.execute(
                    "SELECT COUNT(*) FROM import_rows WHERE batch_id=?", (batch_id,)
                ).fetchone()[0]
                if offset + len(rows) > 5000:
                    raise ServiceError("Una bozza può contenere al massimo 5000 righe.")
                new_ids = []
                for index, row in enumerate(rows):
                    if payload.as_new_part:
                        if not order_key(row):
                            raise ServiceError(
                                "Solo le contabili PDF di acquisto o vendita possono essere aggiunte come tranche."
                            )
                        row["explicit_new_part"] = True
                    row_id = str(uuid4())
                    new_ids.append(row_id)
                    origin = {
                        "document_id": document_id,
                        "filename": filename,
                        "locator": row["locator"],
                        "extracted": row,
                    }
                    c.execute(
                        "INSERT INTO import_rows (id,batch_id,document_id,ordinal,source_json,overrides_json,origins_json) VALUES (?,?,?,?,?,?,?)",
                        (
                            row_id,
                            batch_id,
                            document_id,
                            offset + index,
                            encode(row),
                            "{}",
                            encode([origin]),
                        ),
                    )
                reconcile_upload(self, c, user_id, portfolio_id, new_ids)
                path = document_path(user_id, document_id)
                write_document(path, content)
                self._record_review(user_id, batch_id, new_ids)
                return {
                    "batch_id": batch_id,
                    "already_loaded": False,
                    "diagnostic_reference": request_id.get(),
                }
        except BaseException:
            if path is not None:
                path.unlink(missing_ok=True)
            raise

    def _record_review(self, user_id, batch_id, row_ids=None):
        """Gli esiti delle righe, per la diagnostica: quelle indicate, o tutta
        la bozza dopo una correzione.

        Un caricamento passa solo le righe del suo file: valutare tutta la
        bozza a ogni file rendeva ogni file più lento del precedente.
        """
        with read_snapshot() as c:
            _, portfolio = self._batch(user_id, batch_id)
            cards, txs, all_rows = self._view_context(c, user_id, portfolio["id"])
            wanted = set(row_ids) if row_ids is not None else None
            rows = [
                view_row(self, row, cards, txs, all_rows)
                for row in all_rows
                if (
                    row["id"] in wanted
                    if wanted is not None
                    else row["batch_id"] == batch_id
                )
            ]
        for status in ("incomplete", "duplicate", "excluded"):
            selected = [r for r in rows if r["status"] == status]
            if selected:
                diagnostics.emit(
                    "import.review",
                    level="WARNING",
                    status=status,
                    count=len(selected),
                    errors=sum(len(r["errors"]) for r in selected),
                )

    def clear_imports(self, user_id: str, portfolio_id: str) -> dict:
        return self._remove_imports(user_id, portfolio_id=portfolio_id)

    def delete_batch(self, user_id: str, batch_id: str) -> dict:
        return self._remove_imports(user_id, batch_id=batch_id)

    def _remove_imports(self, user_id, *, portfolio_id=None, batch_id=None) -> dict:
        """Remove this user's import workspaces; never mutate financial records.

        Original files are disposable. Unlink them only after the SQL commit so
        a failed transaction cannot destroy attachments of surviving drafts.
        """
        with transaction() as c:
            if batch_id is not None:
                batch, _ = self._batch(user_id, batch_id)
                portfolio_id = batch["portfolio_id"]
            else:
                self.portfolios._load_real_portfolio(user_id, portfolio_id)
            scope = "SELECT id FROM import_batches WHERE user_id=? AND portfolio_id=?"
            params = (user_id, portfolio_id)
            if batch_id is not None:
                scope += " AND id=?"
                params += (batch_id,)
            documents = c.execute(
                f"SELECT id FROM import_documents WHERE batch_id IN ({scope})",
                params,
            ).fetchall()
            paths = [document_path(user_id, doc["id"]) for doc in documents]
            removed_ids = {
                r[0]
                for r in c.execute(
                    f"SELECT id FROM import_rows WHERE batch_id IN ({scope})", params
                )
            }
            if batch_id is not None:
                # Altre bozze possono essere unite o confrontate con questa.
                # Riattivale senza perdere dati estratti o correzioni manuali;
                # le normali verifiche impediranno eventuali doppie registrazioni.
                survivors = c.execute(
                    "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id "
                    "WHERE b.user_id=? AND b.portfolio_id=? AND b.id<>?",
                    (user_id, portfolio_id, batch_id),
                ).fetchall()
                self._detach_survivors(
                    c, [db.decode(r) for r in survivors], removed_ids
                )
            deleted = c.execute(
                f"DELETE FROM import_batches WHERE id IN ({scope})", params
            ).rowcount
        remaining_files = 0
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                remaining_files += 1
        diagnostics.emit(
            "import.cleared",
            level="WARNING" if remaining_files else "INFO",
            count=deleted,
            errors=remaining_files,
        )
        return {
            "deleted_batches": deleted,
            "deleted_rows": len(removed_ids),
            "deleted_documents": len(documents),
            "remaining_files": remaining_files,
        }

    @staticmethod
    def _detach_survivors(c, survivors, removed_ids):
        for row in survivors:
            unmerge = row["merged_into"] in removed_ids
            unlink = (
                row["source"].get("reconciliation", {}).get("source_row_id")
                in removed_ids
            )
            if not unmerge and not unlink:
                continue
            if unlink:
                row["source"].pop("reconciliation", None)
            c.execute(
                "UPDATE import_rows SET merged_into=?,source_json=?,version=version+1 WHERE id=?",
                (
                    None if unmerge else row["merged_into"],
                    encode(row["source"]),
                    row["id"],
                ),
            )

    def delete_row(self, user_id: str, row_id: str, version: int) -> dict:
        """Remove one unrecorded operation of a draft, with its own originals.

        Rows merged into it are sources of the same operation and go too.
        A document survives while another row still uses it (an Excel with
        more operations, a PDF already linked to a recorded tranche).
        Recorded rows stay: undo/redo of the import relies on their links.
        """
        with transaction() as c:
            row = db.get_row(user_id, row_id)
            batch, _ = self._batch(user_id, row["batch_id"])
            if row["version"] != version or row["transaction_id"] or row["merged_into"]:
                raise ConflictError(
                    "La riga è cambiata o è già registrata. Aggiorna l'anteprima.",
                    code="import_changed",
                )
            rows = [
                db.decode(r)
                for r in c.execute(
                    "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id "
                    "WHERE b.user_id=? AND b.portfolio_id=?",
                    (user_id, batch["portfolio_id"]),
                )
            ]
            removed_ids = {row_id}
            while (
                donors := {r["id"] for r in rows if r["merged_into"] in removed_ids}
                - removed_ids
            ):
                removed_ids |= donors
            removed = [r for r in rows if r["id"] in removed_ids]
            if any(r["transaction_id"] for r in removed):
                raise ConflictError(
                    "Una fonte unita a questa riga è già registrata: l'operazione non può essere eliminata dalla bozza.",
                    code="import_changed",
                )
            survivors = [r for r in rows if r["id"] not in removed_ids]

            def used(items):
                return {r["document_id"] for r in items} | {
                    o["document_id"] for r in items for o in r["origins"]
                }

            orphans = sorted(used(removed) - used(survivors))
            marks = ",".join("?" * len(orphans))
            documents = [
                dict(d)
                for d in c.execute(
                    f"SELECT id, filename FROM import_documents WHERE user_id=? AND id IN ({marks}) ORDER BY created_at,id",
                    (user_id, *orphans),
                )
            ]
            paths = [document_path(user_id, doc["id"]) for doc in documents]
            c.executemany(
                "DELETE FROM import_rows WHERE id=?", [(i,) for i in removed_ids]
            )
            c.executemany(
                "DELETE FROM import_documents WHERE id=?",
                [(doc["id"],) for doc in documents],
            )
            self._detach_survivors(c, survivors, removed_ids)
            # Una bozza rimasta senza righe né allegati non ha più nulla da mostrare.
            batch_deleted = (
                c.execute(
                    "DELETE FROM import_batches WHERE id=? "
                    "AND NOT EXISTS (SELECT 1 FROM import_rows WHERE batch_id=?) "
                    "AND NOT EXISTS (SELECT 1 FROM import_documents WHERE batch_id=?)",
                    (batch["id"], batch["id"], batch["id"]),
                ).rowcount
                > 0
            )
        remaining_files = 0
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                remaining_files += 1
        diagnostics.emit(
            "import.cleared",
            level="WARNING" if remaining_files else "INFO",
            count=len(removed_ids),
            errors=remaining_files,
        )
        return {
            "batch_id": batch["id"],
            "batch_deleted": batch_deleted,
            "deleted_rows": len(removed_ids),
            "deleted_documents": [doc["filename"] for doc in documents],
            "remaining_files": remaining_files,
        }

    def settings(self, user_id: str, portfolio_id: str) -> dict:
        """Le scelte d'importazione del portafoglio."""
        self.portfolios._load_real_portfolio(user_id, portfolio_id)
        with get_connection() as c:
            return {"ignore_internal_transfers": _ignores_transfers(c, portfolio_id)}

    def update_settings(self, user_id: str, portfolio_id: str, payload) -> dict:
        self.portfolios._load_real_portfolio(user_id, portfolio_id)
        with transaction() as c:
            c.execute(
                "INSERT INTO portfolio_import_settings"
                " (portfolio_id, ignore_internal_transfers, updated_at)"
                " VALUES (?, ?, ?) ON CONFLICT(portfolio_id) DO UPDATE SET"
                " ignore_internal_transfers=excluded.ignore_internal_transfers,"
                " updated_at=excluded.updated_at",
                (
                    portfolio_id,
                    int(payload.ignore_internal_transfers),
                    datetime.now(UTC).isoformat(),
                ),
            )
        return self.settings(user_id, portfolio_id)

    def batches(self, user_id, portfolio_id):
        """Le importazioni del portafoglio, dalla piu' recente, con i conteggi.

        ``open_rows`` sono le righe non ancora registrate, unite o escluse: dice
        se la bozza e' da finire senza calcolarne l'anteprima.
        """
        self.portfolios._load_real_portfolio(user_id, portfolio_id)
        with get_connection() as c:
            ignore = _ignores_transfers(c, portfolio_id)
            batches = [
                dict(row)
                for row in c.execute(
                    "SELECT b.*, COUNT(r.id) AS row_count, (SELECT COUNT(*) FROM import_documents d WHERE d.batch_id=b.id) AS document_count FROM import_batches b LEFT JOIN import_rows r ON r.batch_id=b.id WHERE b.user_id=? AND b.portfolio_id=? GROUP BY b.id ORDER BY b.created_at DESC",
                    (user_id, portfolio_id),
                )
            ]
            for batch in batches:
                rows = [
                    db.decode(r)
                    for r in c.execute(
                        "SELECT * FROM import_rows WHERE batch_id=?", (batch["id"],)
                    )
                ]
                batch["recorded_rows"] = sum(1 for r in rows if r["transaction_id"])
                # I riepiloghi degli ordini in più tranche non mancano: se ne
                # registrano gli eseguiti.
                batch["excluded_rows"] = sum(
                    1
                    for r in rows
                    if not r["transaction_id"]
                    and not r["merged_into"]
                    and r["source"].get("excluded")
                    and not r["source"].get("order_summary")
                    and not (ignore and r["source"].get("internal_transfer"))
                )
                batch["open_rows"] = sum(
                    1
                    for r in rows
                    if not r["transaction_id"]
                    and not r["merged_into"]
                    and not r["source"].get("excluded")
                )
            return batches

    def _prepare_import_data(self, payload, card, source):
        prepared = self.portfolios._prepare_transaction_data(payload, card)
        parts = source.get("order_executions", [])
        for part in parts:
            data = TransactionCreateRequest.model_validate(
                {**part["payload"], "card_id": card["id"]}
            )
            execution = self.portfolios._prepare_transaction_data(
                data.model_dump(mode="json"), card
            )
            if not close(abs(settled_cash(execution)), part["total"]):
                raise ServiceError(
                    "Il flusso di un eseguito non coincide con la sua contabile: verifica i PDF dell’ordine."
                )
        economic_fields = (
            "type",
            "trade_date",
            "quantity",
            "price",
            "fees",
            "tax",
            "accrued_interest",
            "fx_rate",
            "fees_currency",
            "tax_currency",
        )
        if (
            parts
            and all(payload.get(k) == source["payload"].get(k) for k in economic_fields)
            and payload.get("settlement_currency", "EUR")
            == source["payload"].get("settlement_currency", "EUR")
        ):
            # Each execution is settled and rounded separately by the broker.
            # Preserve that sum instead of rounding the combined gross once.
            flow = round(source["total"], 2) * (-1 if payload["type"] == "buy" else 1)
            if settlement_currency(prepared) == "EUR":
                prepared["amount_eur"] = flow
            else:
                prepared["settlement_amount"] = flow
        return prepared

    def _view_context(self, c, user_id, portfolio_id):
        """Schede, operazioni e righe d'importazione del portafoglio: ciò con
        cui si confronta ogni riga."""
        cards = [
            dict(row)
            for row in c.execute(f"SELECT {card_columns(c)} FROM instrument_cards")
        ]
        preferred = {
            r[0]
            for r in c.execute(
                "SELECT card_id FROM listing_preferences WHERE user_id=?",
                (user_id,),
            )
        }
        for item in cards:
            item["preferred_listing"] = item["id"] in preferred
        txs = list_transactions(portfolio_id)
        all_rows = [
            db.decode(row)
            for row in c.execute(
                "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id WHERE b.user_id=? AND b.portfolio_id=?",
                (user_id, portfolio_id),
            )
        ]
        return cards, txs, all_rows

    def preview(self, user_id, batch_id):
        with read_snapshot() as c:
            batch, portfolio = self._batch(user_id, batch_id)
            rows = db.get_rows(batch_id)
            cards, txs, all_rows = self._view_context(c, user_id, portfolio["id"])
            views = [view_row(self, row, cards, txs, all_rows) for row in rows]
            ignore = _ignores_transfers(c, portfolio["id"])
            for view in views:
                # Un giro interno resta escluso; il portafoglio può chiedere di
                # non vederlo fra le escluse, che avvisano di un portafoglio
                # forse incompleto.
                if (
                    ignore
                    and view["status"] == "excluded"
                    and view["source"].get("internal_transfer")
                ):
                    view["status"] = "ignored"
            _require_sections(c, portfolio, views)
            token = digest(
                {
                    "rows": rows,
                    "all_rows": all_rows,
                    "transactions": comparable_snapshot(txs),
                    "dependencies": dependencies(
                        user_id,
                        portfolio["id"],
                        sorted(
                            {
                                v["payload"].get("card_id")
                                for v in views
                                if any(
                                    c["id"] == v["payload"].get("card_id")
                                    for c in cards
                                )
                            }
                        ),
                    ),
                }
            )
            for view in views:
                view.pop("prepared")
            docs = [
                dict(row)
                for row in c.execute(
                    "SELECT * FROM import_documents WHERE batch_id=?", (batch_id,)
                )
            ]
            for doc in docs:
                doc["available"] = document_path(user_id, doc["id"]).is_file()
            account_name = None
            if portfolio.get("account_id"):
                account_name = c.execute(
                    "SELECT name FROM accounts WHERE id=?", (portfolio["account_id"],)
                ).fetchone()[0]
            return {
                "id": batch_id,
                "portfolio_id": portfolio["id"],
                "portfolio_name": portfolio["name"],
                "account_name": account_name,
                "created_at": batch["created_at"],
                "rows": views,
                "orders": order_groups(rows, views, all_rows, portfolio["id"]),
                "documents": docs,
                "preview_token": token,
                "settings": {"ignore_internal_transfers": ignore},
            }

    def edit(self, user_id: str, row_id: str, payload: ImportRowEdit):
        with transaction() as c:
            row = db.get_row(user_id, row_id)
            batch, _ = self._batch(user_id, row["batch_id"])
            if (
                row["version"] != payload.version
                or row["transaction_id"]
                or row["merged_into"]
            ):
                raise ConflictError(
                    "La riga è cambiata o è già registrata. Aggiorna l'anteprima.",
                    code="import_changed",
                )
            chosen_card = payload.fields.model_dump(exclude_unset=True).get("card_id")
            if chosen_card:
                remember(c, user_id, row["source"], chosen_card)
            if payload.decision:
                from app.services.imports.resolution import apply_decision

                return apply_decision(self, c, user_id, row, batch, payload)
            fields = payload.fields.model_dump(mode="json", exclude_unset=True)
            if "tax" in fields and "tax_source" not in fields:
                fields["tax_source"] = "manual"
            overrides = {**row["overrides"], **fields}
            target_id = payload.target_id
            target_snapshot = None
            if target_id and target_id != "new":
                target_snapshot = _target_snapshot(target_id, row, batch, overrides)
            meta = row["source"].get("reconciliation", {})
            donor_id = payload.source_row_id or (
                meta.get("source_row_id")
                if payload.resolution and target_id != "new"
                else None
            )
            if donor_id:
                overrides = self._merge_donor(
                    c, user_id, row, batch, donor_id, payload, overrides
                )
            if payload.resolution or target_id == "new":
                overrides = _resolve(row, payload, overrides)
            row["source"]["diagnostic_reference"] = request_id.get()
            c.execute(
                "UPDATE import_rows SET source_json=?,overrides_json=?,origins_json=?,target_id=?,target_snapshot=?,version=version+1 WHERE id=?",
                (
                    encode(row["source"]),
                    encode(overrides),
                    encode(row["origins"]),
                    target_id,
                    target_snapshot,
                    row_id,
                ),
            )
            if payload.resolution:
                merge_orders(
                    c, user_id, batch["portfolio_id"], [row_id], reviewed_row_id=row_id
                )
            self._record_review(user_id, row["batch_id"])
            return {"batch_id": row["batch_id"]}

    def _merge_donor(self, c, user_id, row, batch, donor_id, payload, overrides):
        """Unisce alla riga un'altra fonte della stessa operazione; le nuove scelte vincono."""
        meta = row["source"].get("reconciliation", {})
        donor = db.get_row(user_id, donor_id)
        if (
            meta.get("source_row_id") == donor_id
            and (
                payload.source_version
                if payload.source_version is not None
                else meta.get("source_version")
            )
            != donor["version"]
        ):
            raise ConflictError(
                "La fonte da unire è cambiata: ricarica i documenti e ricontrolla il confronto.",
                code="import_changed",
            )
        donor_batch, _ = self._batch(user_id, donor["batch_id"])
        if (
            donor["id"] == row["id"]
            or donor_batch["portfolio_id"] != batch["portfolio_id"]
            or donor["transaction_id"]
            or donor["merged_into"]
            or donor["source"].get("errors")
            or donor["source"].get("excluded")
            or not same_identity(row["source"], donor["source"])
        ):
            raise ServiceError("Le righe non possono essere unite.")
        diff = differences(row["source"], donor["source"])
        if diff and not payload.resolution:
            raise ServiceError(
                "Le fonti differiscono: scegli esplicitamente come risolvere il confronto."
            )
        primary = (
            donor["source"]
            if donor["source"].get("source_kind") == "pdf"
            else row["source"]
        )
        if payload.resolution != "manual":
            row["source"] = dict(primary)
        row["origins"] = combined_origins(row["origins"], donor["origins"])
        c.execute(
            "UPDATE import_rows SET merged_into=?,version=version+1 WHERE id=?",
            (row["id"], donor["id"]),
        )
        return {**donor["overrides"], **overrides}

    def commit(self, user_id, batch_id, payload: ImportCommit, key, revision):
        def mutate():
            _, portfolio = self._batch(user_id, batch_id)
            preview = self.preview(user_id, batch_id)
            if preview["preview_token"] != payload.preview_token:
                raise ConflictError(
                    "Dati o bozze cambiati: aggiorna l'anteprima prima di confermare.",
                    code="import_changed",
                )
            ids = [r.id for r in payload.rows]
            if len(ids) != len(set(ids)):
                raise ServiceError("La selezione contiene righe ripetute.")
            views = {r["id"]: r for r in preview["rows"]}
            selected = []
            for item in payload.rows:
                row = views.get(item.id)
                if (
                    row is None
                    or row["version"] != item.version
                    or row["status"] not in ("ready", "integration")
                ):
                    raise ConflictError(
                        "La selezione contiene righe non pronte o modificate.",
                        code="import_changed",
                    )
                selected.append(row)
            references = [ref for r in selected for ref in execution_refs(r["source"])]
            if len(references) != len(set(references)):
                raise ServiceError(
                    "Più righe hanno lo stesso riferimento eseguito: unire le fonti prima di confermare."
                )
            selected.sort(
                key=lambda r: (
                    r["payload"]["trade_date"],
                    r["source"].get("execution_time") or "",
                    0 if r["payload"]["type"] == "buy" else 1,
                    r["id"],
                )
            )
            targets = [
                r["target_id"] for r in selected if r["target_id"] not in (None, "new")
            ]
            if len(set(targets)) != len(targets):
                raise ServiceError(
                    "Due righe aggiornano la stessa operazione: unirle prima della conferma."
                )
            before, after, links_before, links_after = {}, {}, {}, {}
            cards = set()
            with get_connection() as c:
                for row in selected:
                    p = TransactionCreateRequest.model_validate(row["payload"])
                    card = self.portfolios._load_card(p.card_id)
                    cards.add(p.card_id)
                    data = self._prepare_import_data(
                        p.model_dump(mode="json"), card, row["source"]
                    )
                    target_id = row["target_id"] if row["target_id"] != "new" else None
                    if target_id:
                        old = transaction_snapshot(target_id)
                        cards.add(old["transaction"]["card_id"])
                        before[target_id] = old
                        created = update_transaction(target_id, data)
                    else:
                        created = insert_transaction(portfolio["id"], data)
                        before[created["id"]] = None
                    self.portfolios._sync_movement(portfolio, created)
                    after[created["id"]] = transaction_snapshot(created["id"])
                    links_before[row["id"]] = None
                    links_after[row["id"]] = created["id"]
                    c.execute(
                        "UPDATE import_rows SET transaction_id=?,version=version+1 WHERE id=?",
                        (created["id"], row["id"]),
                    )
                # Valida lo stato finale, non prefissi intermedi di un lotto di correzioni.
                replay(list_transactions(portfolio["id"]))
                self.portfolios.rebuild_positions(user_id, portfolio)
                deps = dependencies(user_id, portfolio["id"], sorted(cards))
                action = ActionDraft(
                    kind="import",
                    operation="insert",
                    label=f"Importazione · {len(selected)} operazioni · {portfolio['name']}",
                    before={"transactions": before, "links": links_before},
                    after={"transactions": after, "links": links_after},
                    dependencies=deps,
                    resources={
                        "portfolio_ids": [portfolio["id"]],
                        "account_ids": [portfolio["account_id"]]
                        if portfolio.get("account_id")
                        else [],
                        "card_ids": sorted(cards),
                    },
                )
                return MutationResult(
                    {
                        "batch_id": batch_id,
                        "inserted": len(selected) - len(targets),
                        "updated": len(targets),
                    },
                    action=action,
                )

        return (
            HistoryService()
            .run_mutation(
                user_id,
                method="POST",
                path=f"/api/imports/{batch_id}/commit",
                body=payload.model_dump(mode="json"),
                authorize=lambda: (
                    HistoryService.authorize_mutation(user_id),
                    self._batch(user_id, batch_id),
                ),
                mutate=mutate,
                idempotency_key=key,
                expected_revision=revision,
            )
            .response
        )

    def document(self, user_id, document_id):
        with get_connection() as c:
            row = c.execute(
                "SELECT * FROM import_documents WHERE user_id=? AND id=?",
                (user_id, document_id),
            ).fetchone()
            if row is None:
                raise NotFoundError("Documento non trovato.")
            return dict(row), document_path(user_id, document_id)

    def delete_document(self, user_id, document_id):
        with transaction():
            _, path = self.document(user_id, document_id)
            path.unlink(missing_ok=True)

    def clear_documents(self, user_id):
        # Include originali rimasti orfani dopo la cancellazione di un portafoglio.
        # Soltanto file UUID generati dall'app nella directory dell'utente corrente.
        with transaction():
            directory = document_path(user_id, str(uuid4())).parent
            deleted = 0
            if directory.is_dir():
                for item in directory.iterdir():
                    try:
                        UUID(item.name)
                    except ValueError:
                        continue
                    path = document_path(user_id, item.name)
                    if path.is_file():
                        path.unlink()
                        deleted += 1
            return {"deleted": deleted}


def _target_snapshot(target_id, row, batch, overrides):
    """L'impronta dell'operazione che la riga aggiorna, dopo averla verificata."""
    snapshot = transaction_snapshot(target_id)
    if (
        snapshot is None
        or snapshot["transaction"]["portfolio_id"] != batch["portfolio_id"]
    ):
        raise NotFoundError("Operazione non trovata nel portafoglio.")
    target_card = get_instrument_card(snapshot["transaction"]["card_id"])
    source = row["source"]
    if source.get("instrument_key") and not source.get("isin"):
        # Senza ISIN vale la scheda scelta per la denominazione del broker.
        chosen = overrides.get("card_id") or source.get("alias_card_id")
        matches = chosen == target_card["id"]
    else:
        matches = target_card.get("isin") == source.get("isin")
    if not matches:
        raise ServiceError("Lo strumento dell'operazione non corrisponde.")
    # La nota manuale non viene sovrascritta da una fonte che non la contiene.
    if "note" not in overrides:
        overrides["note"] = snapshot["transaction"].get("note")
    return digest(comparable_snapshot(snapshot))


def _resolve(row, payload, overrides):
    """Chiude il confronto della riga; con la scelta 'pdf' restano solo nota e scheda."""
    if payload.resolution == "pdf":
        if row["source"].get("source_kind") != "pdf":
            raise ServiceError("Nessuna fonte PDF disponibile per questa riga.")
        overrides = {k: v for k, v in overrides.items() if k in ("note", "card_id")}
    row["source"]["reconciliation"] = {
        "kind": "resolved",
        "resolved": True,
        "differences": [],
    }
    diagnostics.emit("import.resolved")
    return overrides


def _require_sections(c, portfolio, views) -> None:
    """Una riga regolata in valuta ha bisogno della sezione in quella valuta
    sul conto del portafoglio: senza, la conferma non saprebbe dove metterla."""
    account_id = portfolio.get("account_id")
    if not account_id:
        return
    available = {
        row[0]
        for row in c.execute(
            "SELECT currency FROM accounts WHERE id=? OR parent_account_id=?",
            (account_id, account_id),
        )
    }
    for view in views:
        currency = view["payload"].get("settlement_currency") or "EUR"
        if currency in available or view["status"] not in (
            "ready",
            "integration",
            "duplicate",
        ):
            continue
        view["errors"].append(
            f"Regolata in {currency}: il conto del portafoglio non ha una sezione "
            f"in {currency}. Aggiungila dalla pagina del conto."
        )
        view["status"] = "incomplete"


def _ignores_transfers(c, portfolio_id: str) -> bool:
    row = c.execute(
        "SELECT ignore_internal_transfers FROM portfolio_import_settings"
        " WHERE portfolio_id=?",
        (portfolio_id,),
    ).fetchone()
    return bool(row and row[0])
