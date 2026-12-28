"""How a draft import row looks in the preview: payload, checks, candidates, status."""

from __future__ import annotations

from decimal import Decimal

from pydantic import ValidationError

from app.db.history_transactions import transaction_snapshot
from app.schemas.transactions import TransactionCreateRequest
from app.services.errors import ServiceError
from app.services.imports.aggregation import aggregation_summary
from app.services.imports.fingerprint import digest
from app.services.imports.matching import (
    differences,
    execution_refs,
    same_identity,
    same_instrument,
    transaction_differences,
)
from app.services.imports.orders import order_key
from app.services.imports.review import review_context, same_day_and_type
from app.services.imports.zurich import settled_price
from app.services.settlement import settled_cash, settlement_currency
from app.services.transaction_history import comparable_snapshot


def view_row(service, row, cards, transactions, all_rows):
    source = row["source"]
    matching, offered = _card_choices(cards, source)
    p = dict(source.get("payload", {}))
    p["card_id"] = row["overrides"].get("card_id") or (
        matching[0]["id"] if len(matching) == 1 else ""
    )
    card = next((c for c in cards if c["id"] == p["card_id"]), None)
    errors = list(source.get("errors", []))
    if source.get("order_error"):
        errors.append(source["order_error"])
    missing = _completed_payload(p, row, card, errors)
    errors.extend(_card_errors(source, card))
    if missing:
        errors.append("Completa: " + ", ".join(sorted(missing)) + ".")
    prepared = None
    if card and not errors and not source.get("excluded"):
        prepared = _prepared(service, row, p, card, transactions, errors)
    current_id = row.get("transaction_id")
    candidates = _candidates(row, p, transactions, all_rows)
    draft_matches = _draft_matches(row, all_rows)
    if _unordered_intraday(source, all_rows):
        errors.append(
            "Acquisti e vendite dello stesso titolo nella stessa giornata: completa le righe con i PDF che indicano l'orario di esecuzione."
        )
    target_id = row.get("target_id")
    target = _target(row, transactions, all_rows, candidates, errors)
    reconciliation = _reconciliation(row, p, all_rows)
    diff = list(reconciliation.get("differences", []))
    if reconciliation.get("kind") == "conflict" and not reconciliation.get("resolved"):
        errors.append(
            "Le fonti non concordano: confronta i dati e conferma la risoluzione."
        )
    if target and not diff:
        diff = transaction_differences(p, target)
    status = _status(
        row,
        transactions,
        errors,
        target,
        reconciliation,
        diff,
        candidates,
        draft_matches,
    )
    return {
        "aggregation": aggregation_summary(row),
        "review": review_context(row, all_rows, candidates, errors),
        "reconciliation": {**reconciliation, "differences": diff},
        "diagnostic_reference": source.get("diagnostic_reference"),
        "id": row["id"],
        "version": row["version"],
        "source": source,
        "origins": row["origins"],
        "payload": p,
        "status": status,
        "errors": errors,
        "missing": sorted(missing),
        "cards": [
            {
                "id": c["id"],
                "name": c.get("name"),
                "exchange": c.get("exchange"),
                "isin": c.get("isin"),
                "currency": c.get("currency"),
            }
            for c in offered
        ],
        "candidates": candidates,
        "draft_matches": draft_matches,
        "target_id": target_id,
        "transaction_id": current_id,
        "merged_into": row["merged_into"],
        "instrument_type": card.get("instrument_type") if card else None,
        # Il movimento sul conto, nella valuta della sezione che lo riceve.
        "cash_amount": moved_cash(prepared) if prepared else None,
        "cash_currency": settlement_currency(prepared) if prepared else None,
        "cash_change": (
            moved_cash(prepared)
            - (
                moved_cash(target)
                if target
                and settlement_currency(target) == settlement_currency(prepared)
                else 0
            )
        )
        if prepared
        else None,
        "overrides": sorted(
            set(row["overrides"]) | set(source.get("manual_fields", []))
        ),
        "prepared": prepared,
    }


def _card_choices(cards, source):
    """Le schede da proporre e quelle fra cui scegliere da soli.

    Con l'ISIN: i listini di quell'ISIN nella valuta del documento (euro se non
    la dice). Senza ISIN (Zurich): la scheda
    associata alla denominazione del broker; finché manca si sceglie fra tutte.
    """
    if source.get("instrument_key"):
        chosen = [c for c in cards if c["id"] == source.get("alias_card_id")]
        if chosen:
            return chosen, chosen
        offered = sorted(
            (c for c in cards if c.get("instrument_type") != "index"),
            key=lambda c: (str(c.get("name") or "").casefold(), c["id"]),
        )
        return [], offered
    matching = _matching_cards(cards, source)
    return matching, matching


def _card_errors(source, card) -> list[str]:
    name = source.get("name")
    if not card:
        if source.get("instrument_key"):
            message = (
                f"Seleziona o crea la scheda di «{name}»: la scelta vale anche "
                "per le altre righe con questo nome."
            )
            return [message]
        if source.get("isin"):
            return [f"Seleziona o crea una scheda strumento in {_currency(source)}."]
        return []
    if not source.get("instrument_key"):
        if card.get("isin") != source.get("isin"):
            return ["L'ISIN della scheda non corrisponde al documento."]
        if card.get("currency") != _currency(source):
            currency = card.get("currency")
            return [f"La scheda è in {currency}, il documento in {_currency(source)}."]
        return []
    currency = source.get("currency")
    if currency and card.get("currency") != currency:
        return [f"La scheda è in {card.get('currency')}, il documento in {currency}."]
    if not currency and card.get("currency") != "EUR":
        message = (
            "L'Excel Zurich non riporta la valuta del titolo: carica il PDF "
            "dell'operazione."
        )
        return [message]
    return []


def _currency(source) -> str:
    """La valuta del titolo nel documento: euro quando il documento non la dice."""
    return str(source.get("currency") or "EUR").upper()


def _matching_cards(cards, source):
    """Listings of the document's ISIN in its currency; the preferred one when
    there is one."""
    matching = [
        c
        for c in cards
        if c.get("isin") == source.get("isin")
        and c.get("currency") == _currency(source)
        and c.get("instrument_type") != "index"
    ]
    preferred = [c for c in matching if c.get("preferred_listing")]
    return preferred if len(preferred) == 1 else matching


def moved_cash(transaction) -> float:
    """Quanto l'operazione muove il conto: split e trasferimenti in entrata nulla,
    anche se il loro controvalore pesa sul capitale investito."""
    if transaction.get("type") in ("split", "transfer_in"):
        return 0.0
    return settled_cash(transaction)


def _completed_payload(p, row, card, errors):
    """Fill what the Excel export leaves out, apply the user's fields and return
    the fields still missing."""
    source = row["source"]
    missing = set(source.get("missing", []))
    if source.get("broker") == "zurich" and source.get("source_kind") == "xlsx":
        missing |= _zurich_xlsx(p, row, card, errors)
    elif source.get("source_kind") == "xlsx" and card:
        if card["instrument_type"] != "bond" and source.get("type") in ("buy", "sell"):
            p.update(accrued_interest=0)
            missing.discard("accrued_interest")
            if source["type"] == "buy":
                p["tax"] = 0
            tax = row["overrides"].get("tax", p.get("tax"))
            fees = row["overrides"].get("fees", p.get("fees"))
            q = row["overrides"].get("quantity", p.get("quantity"))
            if q and tax is not None and fees is not None:
                gross = (
                    source["total"] - fees
                    if source["type"] == "buy"
                    else source["total"] + fees + tax
                )
                p["price"] = float(Decimal(str(round(gross, 8))) / Decimal(str(q)))
                missing.discard("price")
        elif source.get("type") == "buy":
            missing.update(("price", "accrued_interest"))
            p["tax"] = 0
    p.update(row["overrides"])
    if "tax" in row["overrides"] and "tax_source" not in row["overrides"]:
        p["tax_source"] = "manual"
    return {field for field in missing if p.get(field) is None}


def _zurich_xlsx(p, row, card, errors) -> set[str]:
    """Cosa si ricava dallo storico Zurich, che ha prezzo e controvalore netto.

    Prezzo per quantità è il controvalore di mercato (per cento del nominale
    sulle obbligazioni): la differenza col netto sono costi, imposte e rateo.
    Si attribuisce da sola soltanto quando ha un nome solo: le commissioni di un
    acquisto di ETF o azioni, le spese di un rimborso senza imposte.
    """
    source = row["source"]
    kind = source.get("type")
    if kind == "dividend":
        if p.get("amount") is None:
            return {"amount", "tax", "fees"}
        net = Decimal(str(p["amount"])) - Decimal(str(source["total"]))
        if net == 0:
            p.update(tax=0, fees=0, tax_source="document")
            return set()
        return {"tax", "fees"}
    if not card or card.get("currency") != "EUR":
        return set()  # prima la scheda (e la valuta): lo dicono gli errori
    if p.get("price") is None:
        return {"price"}
    if kind == "transfer_in":
        # Nessuna liquidità: il prezzo è il costo di carico, niente da ricavare.
        p.update(fees=0, tax=0, accrued_interest=0)
        return set()
    bond = card.get("instrument_type") == "bond"
    gross = Decimal(str(source["quantity"])) * Decimal(str(p["price"]))
    gross = (gross / 100 if bond else gross).quantize(Decimal("0.01"))
    total = Decimal(str(source["total"]))
    rest = total - gross if kind == "buy" else gross - total
    p["price"] = settled_price(
        source["quantity"], p["price"], "0.01" if bond else "1", gross
    )
    if kind == "buy":
        p["tax"] = 0
        if bond:
            return {"fees", "accrued_interest"}
        if rest < 0:
            errors.append("Il controvalore dell'Excel è minore di prezzo per quantità.")
            return {"fees"}
        p.update(fees=float(rest), accrued_interest=0)
        return set()
    if kind == "redemption":
        p["accrued_interest"] = 0
        if rest == 0:
            p.update(fees=0, tax=0, tax_source="document")
            return set()
        return {"fees", "tax"}
    # Vendite: costi e imposta sulla plusvalenza sono sommati nel netto.
    if bond:
        p["tax"] = 0
        return {"fees", "accrued_interest"}
    p["accrued_interest"] = 0
    if rest == 0:
        p.update(fees=0, tax=0, tax_source="document")
        return set()
    return {"fees", "tax"}


def _prepared(service, row, p, card, transactions, errors):
    """The transaction the row would record, or None with the reason in errors."""
    source = row["source"]
    try:
        if p.get("type") not in (
            "buy",
            "sell",
            "dividend",
            "redemption",
            "transfer_in",
        ):
            raise ServiceError("Tipo di operazione non supportato.")
        if card.get("currency") == "EUR" and (
            p.get("fx_rate", 1) != 1
            or p.get("fees_currency", "EUR") != "EUR"
            or p.get("tax_currency", "EUR") != "EUR"
        ):
            raise ServiceError("Su un titolo in euro il cambio deve essere 1.")
        if p.get("type") == "buy" and p.get("tax", 0):
            raise ServiceError(
                "Imposte sull'acquisto: completare la scomposizione dei costi."
            )
        if card["instrument_type"] != "bond" and p.get("accrued_interest", 0):
            raise ServiceError("Il rateo è ammesso soltanto sulle obbligazioni.")
        validated = TransactionCreateRequest.model_validate(p)
        prepared = service._prepare_import_data(
            validated.model_dump(mode="json"), card, source
        )
        if source.get("reconciliation", {}).get("kept_existing"):
            kept = next(
                (t for t in transactions if t["id"] == row.get("target_id")), None
            )
            if kept:
                prepared["amount_eur"] = kept["amount_eur"]
                prepared["settlement_amount"] = kept.get("settlement_amount")
        if (
            p["type"] != "transfer_in"
            and abs(round(abs(settled_cash(prepared)) - source["total"], 8)) > 0.01
        ):
            errors.append(
                "Il flusso calcolato non coincide con il documento (tolleranza 0,01)."
            )
        return prepared
    except (ValidationError, ServiceError, ValueError) as exc:
        errors.append(
            "Dati dell'operazione incompleti o non validi."
            if isinstance(exc, ValidationError)
            else str(exc)
        )
        return None


def _candidates(row, p, transactions, all_rows):
    """Recorded transactions that may be this operation."""
    source = row["source"]
    own_refs = execution_refs(source)
    own_order = order_key(source)

    def other_executions(t):
        # Transactions carry no broker references: those of the documents
        # that recorded them tell another order apart from a duplicate.
        linked = [r for r in all_rows if r["transaction_id"] == t["id"]]
        refs = set().union(*(execution_refs(r["source"]) for r in linked))
        return bool(
            own_refs
            and refs
            and not own_refs & refs
            and (
                own_order is None
                or own_order not in {order_key(r["source"]) for r in linked}
            )
        )

    edited = {
        **source,
        **{k: p[k] for k in ("type", "trade_date", "quantity") if k in p},
    }
    return [
        t
        for t in transactions
        if same_identity(edited, t)
        and t["id"] != row.get("transaction_id")
        and not other_executions(t)
    ]


def _draft_matches(row, all_rows):
    """Other pending drafts of the same operation."""
    return [
        {
            "id": r["id"],
            "name": r["source"].get("name"),
            "source_kind": r["source"].get("source_kind"),
            "batch_id": r["batch_id"],
        }
        for r in all_rows
        if r["id"] != row["id"]
        and not r["merged_into"]
        and not r["transaction_id"]
        and same_day_and_type(row["source"], r["source"])
        and same_identity(row["source"], r["source"])
    ]


def _target(row, transactions, all_rows, candidates, errors):
    """The transaction the row updates. Adds to candidates those that already
    carry one of its broker references."""
    source = row["source"]
    target_id = row.get("target_id")
    known_reference_ids = {
        r["transaction_id"]
        for r in all_rows
        if execution_refs(source) & execution_refs(r["source"])
        and r["transaction_id"]
        and r["id"] != row["id"]
    }
    for existing in transactions:
        if existing["id"] in known_reference_ids and all(
            t["id"] != existing["id"] for t in candidates
        ):
            candidates.append(existing)
    if known_reference_ids and target_id == "new":
        errors.append(
            "Riferimento broker già importato: confronta e aggiorna l'operazione esistente."
        )
    target = next((t for t in transactions if t["id"] == target_id), None)
    if target_id and target_id != "new":
        if target is None or row["target_snapshot"] != digest(
            comparable_snapshot(transaction_snapshot(target_id))
        ):
            errors.append(
                "L'operazione da aggiornare è cambiata: selezionala nuovamente dopo il confronto."
            )
    return target


def _unordered_intraday(source, all_rows):
    """L'Excel non fornisce l'orario: ordinare arbitrariamente un acquisto e
    una vendita dello stesso titolo può alterare il prezzo medio realizzato."""
    intraday = [
        r["source"]
        for r in all_rows
        if not r["merged_into"]
        and not r["transaction_id"]
        and same_instrument(r["source"], source)
        and r["source"].get("trade_date") == source.get("trade_date")
        and r["source"].get("type") in ("buy", "sell")
    ]
    return (
        source.get("type") in ("buy", "sell")
        and {s.get("type") for s in intraday} == {"buy", "sell"}
        and any(not s.get("execution_time") for s in intraday)
    )


def _reconciliation(row, p, all_rows):
    """The stored reconciliation, with a conflict measured on the current donor."""
    source = row["source"]
    reconciliation = dict(source.get("reconciliation", {}))
    donor = next(
        (r for r in all_rows if r["id"] == reconciliation.get("source_row_id")),
        None,
    )
    if donor and reconciliation.get("kind") == "conflict":
        reconciliation["source_version"] = donor["version"]
        reconciliation["differences"] = differences(donor["source"], source)
        for field, value in donor["overrides"].items():
            if field not in ("card_id", "note"):
                reconciliation["differences"].append(
                    {"field": field, "current": value, "incoming": p.get(field)}
                )
    return reconciliation


def _status(
    row, transactions, errors, target, reconciliation, diff, candidates, draft_matches
):
    current_id = row.get("transaction_id")
    if row["merged_into"]:
        return "merged"
    if current_id:
        return (
            "imported"
            if any(t["id"] == current_id for t in transactions)
            else "missing_transaction"
        )
    if row["source"].get("excluded"):
        return "excluded"
    if errors:
        return "incomplete"
    if target and reconciliation.get("kept_existing"):
        return "already_recorded"
    if (
        target
        and reconciliation.get("kind") == "matched"
        and not diff
        and not reconciliation.get("pdf_added")
    ):
        return "already_recorded"
    if target:
        return "integration"
    if (
        candidates or (draft_matches and not reconciliation.get("bulk_aggregate"))
    ) and not row.get("target_id"):
        return "duplicate"
    return "ready"
