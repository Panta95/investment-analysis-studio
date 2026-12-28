"""Fiscal projection and idempotent cash posting; reads never write."""

import calendar
import json
from datetime import date, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from app.core.application_warnings import diagnostic_warning
from app.db.connection import get_connection, transaction
from app.services.accrued import is_target_business_day
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.tax.engine import (
    STANDARD,
    ZERO,
    dec,
    eur,
    evaluate,
    money,
    number,
)

#: Above this gap the bank's withholding and the calculation disagree for a
#: reason, not for rounding: the ledger may be using or creating other losses.
WITHHOLDING_TOLERANCE = ZERO + 1


def stable_id(wallet_id, key):
    return str(uuid5(NAMESPACE_URL, f"tax:{wallet_id}:{key}"))


def next_month_end(day):
    """L'ultimo giorno lavorativo TARGET2 del mese successivo: la valuta con cui la
    banca addebita l'imposta sulle plusvalenze del mese (Fineco: «Imposta
    Sostitutiva Capit.gain … Mese/Anno 12/2025», valuta 30/01/2026, un venerdì)."""
    d = date.fromisoformat(day)
    year, month = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    while not is_target_business_day(end):
        end -= timedelta(days=1)
    return end.isoformat()


def allocate(total, parts):
    """Stable cent allocation, including manually corrected monthly totals."""
    keys = sorted(parts)
    denominator = sum((dec(v) for v in parts.values()), ZERO)
    if not keys:
        return {}
    amounts = {
        key: money(dec(total) * dec(parts[key]) / denominator) if denominator else ZERO
        for key in keys
    }
    remainder = money(total) - sum(amounts.values(), ZERO)
    # Fix rounding without producing negative allocations for tiny totals.
    for key in reversed(keys):
        change = max(-amounts[key], remainder) if remainder < 0 else remainder
        amounts[key] += change
        remainder -= change
        if not remainder:
            break
    return {key: number(value) for key, value in amounts.items()}


def tax_years(events, settlements):
    """Taxes by year of payment, split as on the bank statement, and the taxes
    the losses avoided by year of the gain they offset (used × 26%)."""
    years = {}

    def year(key):
        return years.setdefault(
            key,
            {
                "year": key,
                "withheld": ZERO,
                "capital": ZERO,
                "capital_gain": ZERO,
                "suspended": ZERO,
                "pending": ZERO,
                "count": 0,
                "used": ZERO,
                "offsetting_gains": 0,
            },
        )

    for s in settlements:
        row = year(int(s["payment_date"][:4]))
        amount = dec(s["amount"])
        if s["status"] == "suspended":
            row["suspended"] += amount
            continue
        field = (
            "withheld"
            if s["inline"]
            else "capital_gain"
            if s["kind"] == "diverse"
            else "capital"
        )
        row[field] += amount
        row["count"] += 1 if amount else 0
        if s["status"] == "pending":
            row["pending"] += amount
    for e in events:
        if dec(e["used"]) > 0:
            row = year(int(e["fiscal_date"][:4]))
            row["used"] += dec(e["used"])
            row["offsetting_gains"] += 1
    return [
        {
            **{k: number(v) if isinstance(v, Decimal) else v for k, v in row.items()},
            "total": number(row["withheld"] + row["capital"] + row["capital_gain"]),
            "avoided": number(row["used"] * STANDARD / 100),
        }
        for _, row in sorted(years.items(), reverse=True)
    ]


def projection(
    user_id,
    wallet_id,
    as_of=None,
    *,
    from_origin=None,
    confirmed_zero=None,
    account_id=None,
    full=True,
):
    """Ledger of a wallet. full=False is what synchronization persists: no
    snapshot comparisons and no fingerprints, which only previews compare."""
    from app.services.tax.wallets import (
        baseline_snapshots,
        dump,
        fingerprint,
        today,
        wallet_inputs,
    )

    as_of = as_of or today()
    wallet, rows, portfolios, _accounts, version = wallet_inputs(
        user_id, wallet_id, fingerprinted=full
    )
    origin = (
        wallet.get("snapshot_mode") == "comparison"
        if from_origin is None
        else from_origin
    )
    snapshots = baseline_snapshots(wallet, origin)
    zero = wallet["confirmed_zero"] if confirmed_zero is None else confirmed_zero
    state, _, _ = evaluate(rows, snapshots, as_of, zero)
    selected_account = account_id or wallet.get("account_id")
    if not selected_account:
        ids = {
            portfolios[p]["account_id"]
            for p in wallet["portfolio_ids"]
            if portfolios[p]["account_id"]
        }
        selected_account = next(iter(ids)) if len(ids) == 1 else None
    with get_connection() as c:
        account = c.execute(
            "SELECT * FROM accounts WHERE id=? AND user_id=?",
            (selected_account, user_id),
        ).fetchone()
        stored = {
            r["id"]: dict(r)
            for r in c.execute(
                "SELECT * FROM tax_settlements WHERE wallet_id=?", (wallet_id,)
            )
        }
    cash_available = account is not None and account["currency"] == "EUR"
    events = state["events"]
    groups = _settlement_groups(state, rows, wallet_id, selected_account)
    for sid, previous in stored.items():
        if sid not in groups and json.loads(previous["override_json"]):
            old = json.loads(previous["values_json"])
            groups[sid] = {**old, "parts": {}, "calculated_amount": 0, "orphaned": True}
    settlements = []
    events_by_id = {event["id"]: event for event in events}
    for sid, group in groups.items():
        values = _settlement(
            user_id,
            wallet,
            wallet_id,
            sid,
            group,
            stored.get(sid),
            as_of,
            cash_available,
        )
        settlements.append(values)
        for event_id, allocated in values["allocations"].items():
            event = events_by_id.get(event_id)
            if event is None:
                continue
            event["operative_tax"] = number(
                dec(event["operative_tax"]) + dec(allocated)
            )
            event["additional_tax"] = number(
                dec(event["additional_tax"])
                + (ZERO if group["inline"] else dec(allocated))
            )
            event["settlements"].append(sid)
    return {
        "state": state,
        "settlements": sorted(settlements, key=lambda s: (s["payment_date"], s["id"])),
        "summary": _summary(state, settlements, wallet_id, as_of),
        "years": tax_years(events, settlements),
        "comparisons": _bank_comparisons(wallet, rows, as_of, zero) if full else [],
        "account_id": selected_account,
        "cash_available": cash_available,
        "automatic": bool(wallet.get("automatic")),
        "source_fingerprint": fingerprint(
            [
                version,
                [dict(r) for r in stored.values()],
                dump(account_id),
                as_of,
                origin,
                zero,
            ]
        )
        if full
        else None,
        "as_of": as_of,
    }


def _settlement_groups(state, rows, wallet_id, selected_account):
    """The calculated charges: one per withheld sale, one per capital gain,
    one per month of other income. Flags withholdings far from the calculation."""
    txs = {r["id"]: r for r in rows}
    groups = {}
    withholding_gaps = 0
    for event in state["events"]:
        row = txs[event["id"]]
        tax = dec(row.get("tax")) * (
            1 if row.get("tax_currency", "EUR") == "EUR" else dec(row.get("fx_rate", 1))
        )
        # A coupon filed under redditi diversi (a certificate's premium, a
        # credit-linked coupon) is paid gross: the document's zero withholding
        # does not settle it, the bank taxes it with the month's capital gains.
        paid_gross = (
            event["type"] == "dividend"
            and tax == 0
            and row.get("tax_source") == "document"
            and (event.get("profile") or {}).get("income_kind") == "diverse"
        )
        inline = (
            tax > 0 or row.get("tax_source") in {"document", "manual"}
        ) and not paid_gross
        event.update(
            recorded_tax=number(tax), operative_tax=0, additional_tax=0, settlements=[]
        )
        if (
            inline
            and event["type"] in {"sell", "redemption"}
            and state["initialized"]
            and not event.get("calculation_incomplete")
            and abs(tax - dec(event["tax"])) > WITHHOLDING_TOLERANCE
        ):
            withholding_gaps += 1
            event["warnings"] = [
                *event.get("warnings", []),
                diagnostic_warning(
                    "tax_accounting.imposta_della_banca_diversa_dal_calcolo",
                    f"La banca ha trattenuto {eur(tax)}, il calcolo dà "
                    f"{eur(dec(event['tax']))}: il saldo delle minus segue il "
                    "calcolo, e può divergere da quello della banca. Verifica data "
                    "fiscale, costo medio, profilo e commissioni.",
                    entity_type="transaction",
                    entity_id=event["id"],
                ),
            ]
        pieces = (
            [("inline", tax, event["fiscal_date"])]
            if inline
            else [
                ("capital", dec(event["capital_tax"]), event["fiscal_date"]),
                (
                    "diverse",
                    dec(event["diverse_tax"]),
                    next_month_end(event["fiscal_date"]),
                ),
            ]
        )
        for kind, amount, payment_date in pieces:
            if not amount and kind != "inline":
                continue
            key = (
                f"{kind}:{event['fiscal_date'][:7]}"
                if kind == "diverse"
                else f"{kind}:{event['id']}"
            )
            sid = stable_id(wallet_id, key)
            group = groups.setdefault(
                sid,
                {
                    "id": sid,
                    "wallet_id": wallet_id,
                    "kind": kind,
                    "account_id": selected_account,
                    "payment_date": payment_date,
                    "period": event["fiscal_date"][:7],
                    "calculated_amount": 0,
                    "parts": {},
                    "inline": kind == "inline",
                    "incomplete": False,
                },
            )
            group["parts"][event["id"]] = number(amount)
            group["incomplete"] = (
                group["incomplete"]
                or event.get("calculation_incomplete", False)
                or not state["initialized"]
            )
            group["calculated_amount"] = number(
                dec(group["calculated_amount"]) + amount
            )
    if withholding_gaps:
        state["warnings"] = [
            *state["warnings"],
            diagnostic_warning(
                "tax_accounting.imposte_della_banca_diverse_dal_calcolo",
                "Vendite con un'imposta della banca diversa di oltre 1 € dal "
                f"calcolo: {withholding_gaps}. Il dettaglio degli eventi indica quali.",
                entity_type="wallet",
                entity_id=wallet_id,
            ),
        ]
    return groups


def _settlement(user_id, wallet, wallet_id, sid, group, old, as_of, cash_available):
    """One charge with the user's corrections and its status on as_of."""
    override = json.loads(old["override_json"]) if old else {}
    # What the user typed, before a linked movement replaces it: marking a
    # charge as verified must resend exactly these, not the effective ones.
    manual = {
        "amount": None
        if override.get("amount") is None
        else number(dec(override["amount"])),
        "payment_date": override.get("payment_date"),
    }
    linked = override.get("linked_movement_id")
    if linked:
        with get_connection() as c:
            movement = c.execute(
                "SELECT m.* FROM account_movements m JOIN accounts a ON a.id=m.account_id WHERE m.id=? AND a.user_id=?",
                (linked, user_id),
            ).fetchone()
        if movement:
            override = {
                **override,
                "amount": abs(movement["amount"]),
                "payment_date": movement["movement_date"],
            }
        else:
            group["orphaned"] = True
    amount = (
        override.get("amount")
        if override.get("amount") is not None
        else group["calculated_amount"]
    )
    payment_date = override.get("payment_date") or group["payment_date"]
    suspended = bool(
        group.get("orphaned")
        or ((group.get("incomplete") or not cash_available) and not group["inline"])
    )
    status = (
        "suspended"
        if suspended
        else "booked"
        if payment_date <= as_of
        and (wallet.get("automatic") or group["inline"] or linked)
        else "pending"
    )
    return {
        **group,
        "amount": number(amount),
        "payment_date": payment_date,
        "calculated_date": group.get("calculated_date", group["payment_date"]),
        "status": status,
        "revision": old["revision"] if old else 0,
        "verified": override.get("verified", False),
        "manual_amount": manual["amount"],
        "manual_date": manual["payment_date"],
        "note": override.get("note", ""),
        "linked_movement_id": linked,
        "source": "document"
        if group["inline"]
        else "manual"
        if override.get("amount") is not None or override.get("payment_date") or linked
        else "automatic",
        "difference": number(dec(amount) - dec(group["calculated_amount"])),
        "movement_id": linked
        or (
            stable_id(wallet_id, f"movement:{sid}")
            if status == "booked" and not group["inline"]
            else None
        ),
        "allocations": allocate(amount, group["parts"]) if not suspended else {},
    }


def _bank_comparisons(wallet, rows, as_of, zero):
    """The balance of losses rebuilt at each bank statement, against the bank's."""
    comparison_rows = []
    for snapshot in wallet["snapshots"]:
        if snapshot["as_of"] > as_of:
            continue
        reconstructed, *_ = evaluate(rows, [], snapshot["as_of"], zero)
        bank = number(sum((dec(b["amount"]) for b in snapshot["buckets"]), ZERO))
        comparison_rows.append(
            {
                "date": snapshot["as_of"],
                "bank_balance": bank,
                "calculated_balance": reconstructed["balance"],
                "difference": number(dec(reconstructed["balance"]) - dec(bank)),
                "incomplete": reconstructed["incomplete"],
            }
        )
    return comparison_rows


def _summary(state, settlements, wallet_id, as_of):
    def total(values):
        return number(sum(values, ZERO))

    events = state["events"]
    summary = {
        key: total(dec(e.get(field)) for e in events)
        for key, field in (
            ("generated", "generated"),
            ("used", "used"),
            ("tax_calculated", "tax"),
            ("tax_operative", "operative_tax"),
            ("capital_income", "capital_income"),
            ("taxable_26", "taxable_26"),
        )
    }
    summary.update(
        expired=total(dec(b["amount"]) for b in state["expired"]),
        booked=total(dec(s["amount"]) for s in settlements if s["status"] == "booked"),
        pending=total(
            dec(s["amount"]) for s in settlements if s["status"] == "pending"
        ),
    )
    # Cash still to move: what is due and not yet posted as a movement.
    due = sum(
        (
            dec(s["amount"])
            for s in settlements
            if not s["inline"]
            and not s["linked_movement_id"]
            and s["status"] != "suspended"
            and s["payment_date"] <= as_of
        ),
        ZERO,
    )
    with get_connection() as c:
        already_posted = sum(
            (
                dec(r[0])
                for r in c.execute(
                    "SELECT m.amount FROM account_movements m JOIN tax_settlements s ON s.id=m.tax_settlement_id WHERE s.wallet_id=? AND m.movement_date<=?",
                    (wallet_id, as_of),
                )
            ),
            ZERO,
        )
    summary["cash_change"] = number(dec(number(-due)) - already_posted)
    return summary


def _automatic_wallets(c, user_id):
    return [
        r[0]
        for r in c.execute(
            "SELECT id FROM tax_wallets WHERE user_id=? AND automatic=1 ORDER BY id",
            (user_id,),
        )
    ]


def _sync_plan(c, user_id, wallet_id):
    """Statements that persist the current projection; empty when already stored."""
    from app.services.tax.wallets import dump, now

    result = projection(user_id, wallet_id, full=False)
    writes = []
    stored_events = dict(
        c.execute(
            "SELECT transaction_id,values_json FROM tax_events WHERE wallet_id=?",
            (wallet_id,),
        ).fetchall()
    )
    events = {e["id"]: dump(e) for e in result["state"]["events"]}
    for tid in sorted(stored_events.keys() - events.keys()):
        writes.append(
            (
                "DELETE FROM tax_events WHERE wallet_id=? AND transaction_id=?",
                (wallet_id, tid),
            )
        )
    for tid, encoded in events.items():
        if stored_events.get(tid) != encoded:
            writes.append(
                (
                    "INSERT INTO tax_events VALUES(?,?,?) ON CONFLICT(wallet_id,transaction_id) DO UPDATE SET values_json=excluded.values_json",
                    (wallet_id, tid, encoded),
                )
            )
    stored = dict(
        c.execute(
            "SELECT id,values_json FROM tax_settlements WHERE wallet_id=?",
            (wallet_id,),
        ).fetchall()
    )
    movements = {
        r["id"]: r
        for r in c.execute(
            "SELECT m.id,m.tax_settlement_id,m.account_id,m.movement_date,m.amount,m.description FROM account_movements m JOIN tax_settlements s ON s.id=m.tax_settlement_id WHERE s.wallet_id=?",
            (wallet_id,),
        )
    }
    charged = {r["tax_settlement_id"] for r in movements.values()}
    active = set()
    for settlement in result["settlements"]:
        sid = settlement["id"]
        active.add(sid)
        encoded = dump({k: v for k, v in settlement.items() if k != "revision"})
        if sid not in stored:
            writes.append(
                (
                    "INSERT INTO tax_settlements(id,wallet_id,values_json) VALUES(?,?,?)",
                    (sid, wallet_id, encoded),
                )
            )
        elif stored[sid] != encoded:
            writes.append(
                (
                    "UPDATE tax_settlements SET values_json=?,revision=revision+1 WHERE id=?",
                    (encoded, sid),
                )
            )
        movement_id = stable_id(wallet_id, f"movement:{sid}")
        previous = movements.get(movement_id)
        if (
            settlement["status"] == "booked"
            and result["cash_available"]
            and not settlement["inline"]
            and not settlement["linked_movement_id"]
            and settlement["amount"]
        ):
            description = f"Imposte investimenti · {settlement['period']} · {'capital gain' if settlement['kind'] == 'diverse' else 'redditi di capitale'}"
            data = (
                settlement["account_id"],
                settlement["payment_date"],
                -settlement["amount"],
                description,
            )
            if not previous:
                writes.append(
                    (
                        """INSERT INTO account_movements(id,account_id,movement_date,amount,tax,category,description,created_at,updated_at,tax_settlement_id)
                        VALUES(?,?,?,?,0,'imposte',?,?,?,?)""",
                        (movement_id, *data[:3], description, now(), now(), sid),
                    )
                )
            elif (
                previous["account_id"],
                previous["movement_date"],
                previous["amount"],
                previous["description"],
            ) != data:
                writes.append(
                    (
                        "UPDATE account_movements SET account_id=?,movement_date=?,amount=?,description=?,updated_at=? WHERE id=?",
                        (*data, now(), movement_id),
                    )
                )
        elif sid in charged:
            writes.append(
                ("DELETE FROM account_movements WHERE tax_settlement_id=?", (sid,))
            )
    for sid in sorted(stored.keys() - active):
        if sid in charged:
            writes.append(
                ("DELETE FROM account_movements WHERE tax_settlement_id=?", (sid,))
            )
        old = json.loads(stored[sid])
        # A superseded group is not a suspended charge for its former
        # transactions. A later replay rebuilds its parts.
        superseded = {
            **old,
            "status": "suspended",
            "allocations": {},
            "parts": {},
            "movement_id": None,
        }
        if superseded != old:
            writes.append(
                (
                    "UPDATE tax_settlements SET values_json=? WHERE id=?",
                    (dump(superseded), sid),
                )
            )
    outcome = dump(
        {
            "incomplete": result["state"]["incomplete"],
            "cash_available": result["cash_available"],
        }
    )
    current = c.execute(
        "SELECT sync_json FROM tax_wallets WHERE id=?", (wallet_id,)
    ).fetchone()
    if current[0] != outcome:
        writes.append(
            ("UPDATE tax_wallets SET sync_json=? WHERE id=?", (outcome, wallet_id))
        )
    return writes


def synchronize_user(user_id):
    """Persist every automatic wallet, writing only rows whose content changed."""
    with transaction() as c:
        for wallet_id in _automatic_wallets(c, user_id):
            for statement, params in _sync_plan(c, user_id, wallet_id):
                c.execute(statement, params)


def reconcile_user(user_id):
    """Background clock: compare without the write lock, lock only to apply changes.

    The plan is computed again inside the transaction, so a concurrent mutation
    between the two reads can never be overwritten by a stale projection.
    """
    with get_connection() as c:
        stale = any(
            _sync_plan(c, user_id, wallet_id)
            for wallet_id in _automatic_wallets(c, user_id)
        )
    if stale:
        synchronize_user(user_id)
    return stale


def activate(user_id, wallet_id, payload):
    from app.services.tax.history import fiscal_mutation
    from app.services.tax.wallets import dump, get_wallet

    def mutate():
        result = projection(
            user_id,
            wallet_id,
            from_origin=payload.from_origin,
            confirmed_zero=payload.confirmed_zero
            or get_wallet(user_id, wallet_id)["confirmed_zero"],
            account_id=payload.account_id,
        )
        if result["source_fingerprint"] != payload.source_fingerprint:
            raise ConflictError(
                "I dati sono cambiati: ricalcola l'anteprima.", code="tax_revision"
            )
        if result["state"]["incomplete"] or not result["cash_available"]:
            raise ServiceError(
                "Completa la storia fiscale e scegli un conto in EUR prima di attivare gli addebiti."
            )
        with get_connection() as c:
            row = c.execute(
                "SELECT values_json FROM tax_wallets WHERE id=?", (wallet_id,)
            ).fetchone()
            values = json.loads(row[0])
            values.update(
                snapshot_mode="comparison" if payload.from_origin else "baseline",
                confirmed_zero=payload.confirmed_zero
                or values.get("confirmed_zero", False),
                account_id=payload.account_id,
            )
            c.execute(
                "UPDATE tax_wallets SET automatic=1,revision=revision+1,values_json=? WHERE id=?",
                (dump(values), wallet_id),
            )
        return {"activated": True}

    return fiscal_mutation(user_id, "Attivazione fiscalità automatica", mutate)


def update_settlement(user_id, wallet_id, settlement_id, payload):
    from app.services.tax.history import fiscal_mutation
    from app.services.tax.wallets import dump, get_wallet

    def mutate():
        get_wallet(user_id, wallet_id)
        with get_connection() as c:
            row = c.execute(
                "SELECT * FROM tax_settlements WHERE id=? AND wallet_id=?",
                (settlement_id, wallet_id),
            ).fetchone()
            if not row:
                raise NotFoundError("Liquidazione non trovata.")
            if row["revision"] != payload.expected_revision:
                raise ConflictError(
                    "Liquidazione modificata: rileggi i valori.", code="tax_revision"
                )
            values = json.loads(row["values_json"])
            if values["inline"]:
                raise ServiceError(
                    "Correggi la ritenuta direttamente nell'operazione originale."
                )
            if payload.linked_movement_id:
                movement = c.execute(
                    "SELECT m.* FROM account_movements m JOIN accounts a ON a.id=m.account_id WHERE m.id=? AND a.user_id=?",
                    (payload.linked_movement_id, user_id),
                ).fetchone()
                if (
                    not movement
                    or movement["account_id"] != values["account_id"]
                    or movement["amount"] >= 0
                    or movement["transaction_id"]
                    or movement["tax_settlement_id"]
                    or movement["transfer_group"]
                ):
                    raise ServiceError("Scegli un addebito manuale dello stesso conto.")
                for other in c.execute("SELECT id,override_json FROM tax_settlements"):
                    if (
                        other["id"] != settlement_id
                        and json.loads(other["override_json"]).get("linked_movement_id")
                        == payload.linked_movement_id
                    ):
                        raise ServiceError(
                            "Movimento già collegato a una liquidazione."
                        )
            override = (
                {}
                if payload.reset
                else payload.model_dump(
                    mode="json", exclude={"expected_revision", "reset"}
                )
            )
            c.execute(
                "UPDATE tax_settlements SET override_json=?,revision=revision+1 WHERE id=?",
                (dump(override), settlement_id),
            )
        return {"updated": True}

    return fiscal_mutation(user_id, "Rettifica addebito fiscale", mutate)


def portfolio_effects(user_id, portfolio_id):
    """Persisted active projection for accounting consumers; no replay recursion."""
    with get_connection() as c:
        rows = c.execute(
            """SELECT e.wallet_id,e.values_json FROM tax_events e JOIN tax_wallets w ON w.id=e.wallet_id
            WHERE w.user_id=? AND w.automatic=1 AND json_extract(e.values_json,'$.portfolio_id')=?""",
            (user_id, portfolio_id),
        ).fetchall()
        wallets = sorted({r[0] for r in rows})
        settlements = [
            json.loads(r[0])
            for r in c.execute(
                f"SELECT values_json FROM tax_settlements WHERE wallet_id IN ({','.join('?' * len(wallets))})",
                wallets,
            )
        ]
    events = [json.loads(r[1]) for r in rows]
    by_id = {e["id"]: e for e in events}
    for event in events:
        event["settlement_details"] = []
    flows = []
    for s in settlements:
        # Suspended settlements have no allocations: retain their explanation.
        for tid in s["parts"]:
            if tid in by_id:
                by_id[tid]["settlement_details"].append(
                    {
                        "id": s["id"],
                        "status": s["status"],
                        "payment_date": s["payment_date"],
                        "amount": s["allocations"].get(tid),
                        "inline": s["inline"],
                        "account_id": s["account_id"],
                        "movement_id": s["movement_id"],
                        "verified": s["verified"],
                    }
                )
        if s["status"] != "booked" or s["inline"]:
            continue
        for tid, amount in s["allocations"].items():
            if tid in by_id and amount:
                e = by_id[tid]
                flows.append(
                    {
                        "id": f"tax-{s['id']}-{tid}",
                        "portfolio_id": portfolio_id,
                        "card_id": e["card_id"],
                        "card_name": e["card_name"],
                        "type": "tax_payment",
                        "trade_date": s["payment_date"],
                        "amount_eur": -amount,
                        "created_at": "",
                        "tax": 0,
                        "fees": 0,
                    }
                )
    return events, flows


def portfolio_warning(user_id, portfolio_id):
    """Read the outcome persisted by synchronize_user: a read never replays."""
    from app.services.tax.wallets import wallet_for_portfolio

    with get_connection() as c:
        wallet_id = wallet_for_portfolio(c, user_id, portfolio_id)
        wallet = c.execute(
            "SELECT sync_json FROM tax_wallets WHERE id=? AND automatic=1",
            (wallet_id,),
        ).fetchone()
    if wallet:
        state = json.loads(wallet[0])
        if state.get("incomplete") or state.get("cash_available") is False:
            return diagnostic_warning(
                "tax_accounting.fiscalit_incompleta_alcuni_addebiti_automatici.677124",
                "Fiscalità incompleta: alcuni addebiti automatici sono sospesi e il risultato netto è parziale. Controlla il registro fiscale.",
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
    return None
