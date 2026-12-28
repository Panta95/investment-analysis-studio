"""Owned tax workspaces. Estimates are derived on every read, never booked."""

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.core.application_warnings import diagnostic_warning
from app.db.connection import get_connection, transaction
from app.db.instrument_cards import card_columns
from app.db.transactions import list_transactions
from app.schemas.tax import TaxWalletValues
from app.services.accrued import settlement_date
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.fx import get_rate
from app.services.portfolios import resolve_latest_price
from app.services.tax.engine import (
    ZERO,
    dec,
    evaluate,
    number,
)


def today():
    return datetime.now(ZoneInfo("Europe/Rome")).date().isoformat()


def now():
    return datetime.now(ZoneInfo("UTC")).isoformat()


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def fingerprint(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def baseline_snapshots(wallet, from_origin=None):
    """The bank readings that seed the ledger: none when rebuilding from origin.

    In "comparison" mode the readings are only compared with the rebuilt ledger;
    an explicit from_origin overrides the wallet's mode either way.
    """
    if from_origin is None:
        from_origin = wallet.get("snapshot_mode") == "comparison"
    return [] if from_origin else wallet["snapshots"]


def _conflict():
    raise ConflictError(
        "I dati sono cambiati. La bozza è conservata: rileggi i valori salvati prima di riprovare.",
        code="tax_revision",
    )


def get_wallet(user_id, wallet_id):
    with get_connection() as c:
        row = c.execute(
            "SELECT * FROM tax_wallets WHERE id=? AND user_id=?", (wallet_id, user_id)
        ).fetchone()
        if row is None:
            raise NotFoundError("Zainetto non trovato.")
        portfolios = _members(c, user_id, wallet_id)
        return {
            "snapshot_mode": "baseline",
            "account_id": None,
            **json.loads(row["values_json"]),
            "automatic": bool(row["automatic"]),
            "portfolio_ids": portfolios,
            "id": row["id"],
            "name": row["name"],
            "revision": row["revision"],
            "updated_at": row["updated_at"],
        }


def _members(c, user_id, wallet_id):
    """The chosen portfolios plus every other real portfolio on the same account.

    The bank keeps one loss carry-forward per account: a loss in a portfolio left
    out of the wallet still offsets later gains. A sibling that another wallet
    already claims (a configuration from before this rule) stays with that one.
    """
    return [
        r[0]
        for r in c.execute(
            """SELECT portfolio_id FROM tax_wallet_portfolios WHERE wallet_id=:w
            UNION
            SELECT p.id FROM portfolios p
            JOIN portfolios m ON m.account_id=p.account_id
            JOIN tax_wallet_portfolios t ON t.portfolio_id=m.id AND t.wallet_id=:w
            WHERE p.user_id=:u AND p.kind='real'
            AND p.id NOT IN (SELECT portfolio_id FROM tax_wallet_portfolios)
            ORDER BY 1""",
            {"w": wallet_id, "u": user_id},
        )
    ]


def wallet_for_portfolio(c, user_id, portfolio_id):
    """The wallet of a portfolio, chosen directly or through its account."""
    row = (
        c.execute(
            """SELECT t.wallet_id FROM tax_wallet_portfolios t
        JOIN tax_wallets w ON w.id=t.wallet_id
        WHERE t.portfolio_id=? AND w.user_id=?""",
            (portfolio_id, user_id),
        ).fetchone()
        or c.execute(
            """SELECT t.wallet_id FROM portfolios p
        JOIN portfolios m ON m.account_id=p.account_id
        JOIN tax_wallet_portfolios t ON t.portfolio_id=m.id
        JOIN tax_wallets w ON w.id=t.wallet_id
        WHERE p.id=? AND w.user_id=? ORDER BY t.wallet_id LIMIT 1""",
            (portfolio_id, user_id),
        ).fetchone()
    )
    return row[0] if row else None


def list_wallets(user_id):
    with get_connection() as c:
        ids = [
            r[0]
            for r in c.execute(
                "SELECT id FROM tax_wallets WHERE user_id=? ORDER BY name,id",
                (user_id,),
            )
        ]
        return [get_wallet(user_id, i) for i in ids]


def save_wallet(user_id, payload, wallet_id=None):
    from app.services.tax.history import fiscal_mutation

    return fiscal_mutation(
        user_id,
        "Impostazioni dello zainetto fiscale",
        lambda: _save_wallet(user_id, payload, wallet_id),
    )


def _stored_values(current):
    """The saved values in canonical form, or None if they are no longer valid.

    A reading saved without a year fails today's validation: the new payload
    differs from it by definition, so the save goes through.
    """
    try:
        return TaxWalletValues.model_validate(current).model_dump(mode="json")
    except ValidationError:
        return None


def _save_wallet(user_id, payload, wallet_id=None):
    values = TaxWalletValues.model_validate(payload.model_dump()).model_dump(
        mode="json"
    )
    with transaction() as c:
        if wallet_id:
            current = get_wallet(user_id, wallet_id)
            if current["revision"] != payload.expected_revision:
                _conflict()
        else:
            current = None
            wallet_id = str(uuid4())
        owned = {
            r["id"]: dict(r)
            for r in c.execute(
                "SELECT * FROM portfolios WHERE user_id=? AND kind='real'", (user_id,)
            )
        }
        if not set(values["portfolio_ids"]) <= owned.keys():
            raise NotFoundError("Portafoglio reale non trovato.")
        linked = {owned[p]["account_id"] for p in values["portfolio_ids"]}
        if len(linked) > 1:
            raise ServiceError(
                "Uno zainetto corrisponde a un solo conto, come presso la banca: "
                "associa portafogli dello stesso conto."
            )
        if linked - {None}:
            values["portfolio_ids"] = sorted(
                p for p, v in owned.items() if v["account_id"] in linked
            )
        if values["account_id"]:
            account = c.execute(
                "SELECT currency FROM accounts WHERE id=? AND user_id=?",
                (values["account_id"], user_id),
            ).fetchone()
            if account is None or account[0] != "EUR":
                raise ServiceError("Scegli un conto personale in EUR.")
        for pid in values["portfolio_ids"]:
            existing = c.execute(
                "SELECT wallet_id FROM tax_wallet_portfolios WHERE portfolio_id=?",
                (pid,),
            ).fetchone()
            if existing and existing[0] != wallet_id:
                raise ConflictError(
                    f"Il portafoglio {owned[pid]['name']} appartiene già a un altro "
                    "zainetto: lo zainetto comprende tutti i portafogli del conto.",
                    code="tax_membership",
                )
        # References can survive undo/delete, but cannot introduce another user's IDs.
        tx_ids = {
            r[0]
            for r in c.execute(
                "SELECT t.id FROM portfolio_transactions t JOIN portfolios p ON p.id=t.portfolio_id WHERE p.user_id=?",
                (user_id,),
            )
        }
        previous_adjustments = set(current["adjustments"]) if current else set()
        if not set(values["adjustments"]) <= tx_ids | previous_adjustments:
            raise NotFoundError("Operazione non trovata.")
        cards = {r[0] for r in c.execute("SELECT id FROM instrument_cards")}
        if not set(values["profiles"]) <= cards:
            raise NotFoundError("Strumento non trovato.")
        if current and _stored_values(current) == values:
            return current
        from app.services.tax.profiles import legacy_profile

        for card_id, profile in values["profiles"].items():
            if not current or profile != current.get("profiles", {}).get(card_id):
                legacy_profile(user_id, card_id, profile)
        timestamp = now()
        c.execute(
            """INSERT INTO tax_wallets(id,user_id,name,revision,values_json,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,
            revision=excluded.revision,values_json=excluded.values_json,updated_at=excluded.updated_at""",
            (
                wallet_id,
                user_id,
                values["name"],
                current["revision"] + 1 if current else 1,
                dump(values),
                timestamp,
                timestamp,
            ),
        )
        c.execute("DELETE FROM tax_wallet_portfolios WHERE wallet_id=?", (wallet_id,))
        c.executemany(
            "INSERT INTO tax_wallet_portfolios(portfolio_id,wallet_id) VALUES(?,?)",
            [(pid, wallet_id) for pid in values["portfolio_ids"]],
        )
        return get_wallet(user_id, wallet_id)


def delete_wallet(user_id, wallet_id, revision):
    """Delete a wallet, undoably; its automatic charges leave the account too.

    A manual movement linked to a charge is the user's own and stays.
    """
    from app.services.tax.history import fiscal_mutation

    def mutate():
        with transaction() as c:
            if get_wallet(user_id, wallet_id)["revision"] != revision:
                _conflict()
            c.execute(
                "DELETE FROM account_movements WHERE tax_settlement_id IN "
                "(SELECT id FROM tax_settlements WHERE wallet_id=?)",
                (wallet_id,),
            )
            c.execute("DELETE FROM tax_wallets WHERE id=?", (wallet_id,))

    fiscal_mutation(user_id, "Eliminazione dello zainetto fiscale", mutate)


def wallet_inputs(user_id, wallet_id, *, fingerprinted=True):
    """Wallet inputs; the version fingerprint is skipped when nobody compares it."""
    from app.services.tax.profiles import get_profile

    wallet = get_wallet(user_id, wallet_id)
    with get_connection() as c:
        portfolios = {
            r["id"]: dict(r)
            for r in c.execute(
                "SELECT * FROM portfolios WHERE user_id=? AND kind='real'", (user_id,)
            )
        }
        accounts = {
            r["id"]: dict(r)
            for r in c.execute("SELECT * FROM accounts WHERE user_id=?", (user_id,))
        }
        selected = set(wallet["portfolio_ids"])
        account_ids = {
            portfolios[p]["account_id"] for p in selected if portfolios[p]["account_id"]
        }
        relevant = {
            p: v
            for p, v in portfolios.items()
            if p in selected or v["account_id"] in account_ids
        }
        txs = [t for pid in relevant for t in list_transactions(pid)]
        card_ids = sorted({t["card_id"] for t in txs})
        cards = {
            r["id"]: dict(r)
            for r in c.execute(
                f"SELECT {card_columns(c)} FROM instrument_cards"
                f" WHERE id IN ({','.join('?' * len(card_ids))})",
                card_ids,
            )
        }
        imports = imported_value_dates(c, user_id)
        discounts = imported_issue_discounts(c, user_id)
    documents = {cid: get_profile(user_id, cid) for cid in cards}
    dated = []
    for t in txs:
        adj = wallet["adjustments"].get(t["id"], {})
        imported_dates = imports.get(t["id"], set())
        imported_date = next(iter(imported_dates)) if len(imported_dates) == 1 else None
        fiscal_date, date_source = (
            (adj["fiscal_date"], "rettificata")
            if adj.get("fiscal_date")
            else (imported_date, "documento")
            if imported_date
            else estimated_fiscal_date(t)
        )
        dated.append((t, adj, fiscal_date, date_source))
    # One journal entry per wallet and cause; every row keeps its text.
    estimated = (
        diagnostic_warning(
            "tax_wallets.data_di_regolamento_assente_o.e4c8b6",
            "Data di regolamento assente o discordante: stimata a due giorni lavorativi dalla negoziazione.",
            entity_type="wallet",
            entity_id=wallet_id,
        )
        if any(item[3].endswith("(stima)") for item in dated)
        else None
    )
    bond = (
        diagnostic_warning(
            "tax_wallets.obbligazione_verifica_costo_fiscale_disaggio.884868",
            "Obbligazione: verifica costo fiscale, disaggio, ratei e indicizzazione sulla contabile.",
            entity_type="wallet",
            entity_id=wallet_id,
        )
        if any(card["instrument_type"] == "bond" for card in cards.values())
        else None
    )
    suggested = (
        diagnostic_warning(
            "tax_wallets.profilo_fiscale_suggerito_dal_tipo.d918c9",
            "Profilo fiscale suggerito dal tipo di strumento: verifica aliquota e natura del reddito.",
            entity_type="wallet",
            entity_id=wallet_id,
        )
        if any(document["suggested"] for document in documents.values())
        else None
    )
    mixed = (
        diagnostic_warning(
            "tax_wallets.zainetto_con_piu_conti",
            "Lo zainetto comprende più conti: la banca ne tiene uno per conto, "
            "quindi saldo e compensazioni non sono confrontabili. Dividilo per conto.",
            entity_type="wallet",
            entity_id=wallet_id,
        )
        if len(account_ids) > 1
        else None
    )
    rows = []
    for t, adj, fiscal_date, date_source in dated:
        card = cards[t["card_id"]]
        warnings = [
            message
            for message, applies in (
                (mixed, mixed is not None),
                (estimated, date_source.endswith("(stima)")),
                (bond, card["instrument_type"] == "bond"),
                (suggested, documents[t["card_id"]]["suggested"]),
            )
            if applies
        ]
        rows.append(
            {
                **card,
                **t,
                "account_id": relevant[t["portfolio_id"]]["account_id"],
                "card_name": card["name"],
                "profile_document": documents[t["card_id"]],
                "adjustment": adj,
                "fiscal_date": fiscal_date,
                "date_source": date_source,
                "sequence": adj.get("sequence", 0),
                "warnings": warnings,
                "include_tax": t["portfolio_id"] in selected,
                **discounts.get(t["id"], {}),
            }
        )
    source = {
        "wallet": wallet,
        "rows": rows,
        "accounts": {i: accounts[i] for i in account_ids},
        "portfolios": relevant,
        "profile_documents": documents,
    }
    return (
        wallet,
        rows,
        portfolios,
        accounts,
        fingerprint(source) if fingerprinted else None,
    )


def estimated_fiscal_date(t):
    """Fiscal date and its source when no document or adjustment gives one.

    Trades settle two business days later, which decides the year of a loss and
    so its expiry; coupons, redemptions and transfers are valued on their day.
    """
    if t["type"] in {"buy", "sell"}:
        day = settlement_date(date.fromisoformat(str(t["trade_date"])))
        return day.isoformat(), "regolamento (stima)"
    return str(t["trade_date"]), "operazione"


def imported_value_dates(c, user_id):
    dates = {}
    for transaction_id, value in c.execute(
        """SELECT r.transaction_id,json_extract(r.source_json,'$.value_date') FROM import_rows r
        JOIN import_batches b ON b.id=r.batch_id WHERE b.user_id=? AND r.transaction_id IS NOT NULL""",
        (user_id,),
    ):
        if value:
            dates.setdefault(transaction_id, set()).add(value)
    return dates


def imported_issue_discounts(c, user_id):
    """Issue discount printed on each imported PDF, in EUR, by transaction.

    Purchases and sales print the discount accrued at that date; a redemption
    prints only its withholding, which the engine converts at the bond's rate.
    A quantity or tax changed by hand no longer matches the document.
    """
    found = {}
    for transaction_id, source, overrides in c.execute(
        """SELECT r.transaction_id,r.source_json,r.overrides_json FROM import_rows r
        JOIN import_batches b ON b.id=r.batch_id WHERE b.user_id=? AND r.transaction_id IS NOT NULL""",
        (user_id,),
    ):
        source, overrides = json.loads(source), json.loads(overrides)
        if source.get("source_kind") != "pdf" or "quantity" in overrides:
            continue
        if source.get("type") == "redemption":
            withholding = source.get("details", {}).get("ritenuta")
            if withholding is None or "tax" in overrides:
                continue
            value = ("issue_discount_withholding_eur", str(withholding))
        else:
            parts = source.get("order_executions") or [source]
            amounts = [p.get("details", {}).get("disaggio_emissione") for p in parts]
            if not amounts or None in amounts:
                continue
            value = ("issue_discount_eur", str(sum(map(Decimal, map(str, amounts)))))
        found.setdefault(transaction_id, set()).add(value)
    return {t: dict(values) for t, values in found.items() if len(values) == 1}


def workspace(user_id, wallet_id, as_of=None):
    from app.services.tax.engine import resolve_profile

    as_of = as_of or today()
    with transaction():
        wallet, rows, portfolios, accounts, version = wallet_inputs(user_id, wallet_id)
        _state, holdings, pools = evaluate(
            rows,
            baseline_snapshots(wallet),
            as_of,
            wallet["confirmed_zero"],
        )
        positions = []
        for (pid, cid), holding in holdings.items():
            if pid not in wallet["portfolio_ids"] or holding["quantity"] <= 0:
                continue
            row = holding["row"]
            pool = pools[holding["pool_key"]]
            price = resolve_latest_price(row)
            fx = get_rate(row.get("currency"))
            account = accounts.get(portfolios[pid]["account_id"], {})
            positions.append(
                {
                    "portfolio_id": pid,
                    "portfolio_name": portfolios[pid]["name"],
                    "card_id": cid,
                    "card_name": row["card_name"],
                    "isin": row.get("isin"),
                    "instrument_type": row["instrument_type"],
                    "currency": row.get("currency") or "EUR",
                    "quotation_mode": row.get("quotation_mode"),
                    "quantity": float(holding["quantity"]),
                    "fiscal_unit_cost_eur": float(
                        (pool["cost"] + pool["expenses"]) / pool["quantity"]
                    ),
                    "price": price["price"] if price else None,
                    "price_date": price["trade_date"] if price else None,
                    "fx_rate": fx["rate"] if fx else None,
                    "fx_date": fx["rate_date"] if fx else None,
                    "profile": resolve_profile(row["profile_document"], as_of),
                    "warnings": row["warnings"],
                    "fees": {
                        k: account.get(k)
                        for k in (
                            "fee_fixed",
                            "fee_pct",
                            "fee_min",
                            "fee_max",
                            "fractional_shares",
                        )
                    },
                }
            )
        latent_results(rows, holdings, positions, as_of)
        from app.services.tax.accounting import projection

        ledger = projection(user_id, wallet_id, as_of)
        return {
            "wallet": wallet,
            "state": ledger["state"],
            "ledger": ledger,
            "positions": positions,
            "source_fingerprint": version,
            # Profiles still inferred from the instrument type: to be confirmed,
            # since they decide whether a gain absorbs losses.
            "suggested_profiles": sorted(
                {r["card_id"] for r in rows if r["profile_document"].get("suggested")}
            ),
            "transactions": [
                {
                    k: r.get(k)
                    for k in (
                        "id",
                        "portfolio_id",
                        "card_id",
                        "card_name",
                        "type",
                        "trade_date",
                        "fiscal_date",
                        "date_source",
                        "profile",
                        "sequence",
                        "quantity",
                        "price",
                    )
                }
                for r in rows
                if r["include_tax"]
            ],
        }


def latent_results(rows, holdings, positions, as_of):
    """The fiscal result of selling every position today, at its last price.

    One replay with a full sale per position, without selling fees and, for a
    bond quoted tel quel, without the accrued interest: the same engine as the
    simulator, so cost pools, issue discounts and fund rules agree with it. A
    position without price or exchange rate has no latent result.
    """
    from app.services.tax.engine import replay_tax

    sales = []
    for i, position in enumerate(positions):
        position.update(latent_result_eur=None, latent_capital_eur=None)
        if position["price"] is None or position["fx_rate"] is None:
            continue
        row = holdings[(position["portfolio_id"], position["card_id"])]["row"]
        sales.append(
            {
                **row,
                "id": f"latent-{i}",
                "type": "sell",
                "quantity": position["quantity"],
                "price": position["price"],
                "fx_rate": 1 if position["currency"] == "EUR" else position["fx_rate"],
                "fees": 0,
                "fees_currency": "EUR",
                "accrued_interest": 0,
                "fiscal_date": as_of,
                "trade_date": as_of,
                "sequence": 1_000_000 + i,
                "created_at": f"latent-{i:04}",
                "adjustment": {},
                "simulated": True,
                "include_tax": True,
            }
        )
    if not sales:
        return
    history = [r for r in rows if r["fiscal_date"] <= as_of]
    events, *_ = replay_tax(history + sales)
    by_id = {e["id"]: e for e in events if e.get("simulated")}
    for i, position in enumerate(positions):
        event = by_id.get(f"latent-{i}")
        if event is None:
            continue
        position["latent_result_eur"] = number(
            dec(event["diverse_result"])
            + dec(event["capital_result"])
            - dec(event["separate_fee_loss"])
        )
        position["latent_capital_eur"] = number(event["capital_result"])


def reconstruct(user_id, wallet_id, payload):
    with transaction():
        wallet, rows, _, _, version = wallet_inputs(user_id, wallet_id)
        state, _, _ = evaluate(
            rows,
            baseline_snapshots(wallet, payload.from_origin or None),
            payload.as_of.isoformat(),
            wallet["confirmed_zero"] or payload.confirmed_zero,
        )
        if not state["initialized"]:
            raise ServiceError(
                "Inserisci una rilevazione iniziale oppure conferma l'assenza di minus pregresse."
            )
        return {**state, "source_fingerprint": version}


def simulate(user_id, wallet_id, payload):
    with transaction():
        wallet, rows, portfolios, accounts, version = wallet_inputs(user_id, wallet_id)
        as_of = payload.as_of.isoformat()
        rows = [r for r in rows if r["fiscal_date"] <= as_of]
        # Readings after as_of stay out of the later "after" evaluation too.
        snapshots = [s for s in baseline_snapshots(wallet) if s["as_of"] <= as_of]
        before, holdings, _ = evaluate(rows, snapshots, as_of, wallet["confirmed_zero"])
        if not before["initialized"]:
            raise ServiceError(
                "Imposta un saldo iniziale o conferma l'assenza di minus pregresse nello zainetto."
            )
        available = {key: h["quantity"] for key, h in holdings.items()}
        for i, sale in enumerate(payload.sales):
            key = (sale.portfolio_id, sale.card_id)
            if sale.portfolio_id not in wallet["portfolio_ids"] or key not in holdings:
                raise ServiceError(
                    "La vendita deve riguardare un titolo dello zainetto selezionato."
                )
            available[key] -= sale.quantity
            if available[key] < 0:
                raise ServiceError(
                    "La quantità complessiva delle vendite supera il posseduto."
                )
            row = holdings[key]["row"]
            account = accounts.get(portfolios[sale.portfolio_id]["account_id"], {})
            if (
                account.get("fractional_shares") == 0
                and row["instrument_type"] != "bond"
                and sale.quantity != sale.quantity.to_integral_value()
            ):
                raise ServiceError("Il conto non consente quote frazionarie.")
            if row.get("currency") in {None, "EUR"} and sale.fx_rate != 1:
                raise ServiceError("Per uno strumento in EUR il cambio deve essere 1.")
            values = sale.model_dump(mode="json")
            rows.append(
                {
                    **row,
                    **values,
                    "id": f"simulation-{i}",
                    "type": "sell",
                    "trade_date": values["fiscal_date"],
                    "fees": values["fees_eur"],
                    "fees_currency": "EUR",
                    "created_at": f"simulation-{i:04}",
                    "adjustment": values,
                    "sequence": sale.sequence,
                    "date_source": "simulazione",
                    "simulated": True,
                    "include_tax": True,
                }
            )
        end = max(s.fiscal_date.isoformat() for s in payload.sales)
        after, _, _ = evaluate(rows, snapshots, end, wallet["confirmed_zero"])
        events = [e for e in after["events"] if e.get("simulated")]
        totals = {
            key: number(sum((dec(e[key]) for e in events), ZERO))
            for key in (
                "economic_result",
                "fiscal_result",
                "capital_income",
                "equivalent_26",
                "used",
                "generated",
                "taxable_26",
                "uncompensated_gain",
                "tax",
            )
        }
        return {
            "before": before,
            "after": after,
            "sales": events,
            "totals": totals,
            "source_fingerprint": version,
            "inputs_fingerprint": fingerprint(payload.model_dump(mode="json")),
            "calculated_at": now(),
            "incomplete": after["incomplete"],
        }


def list_scenarios(user_id, wallet_id):
    with transaction() as c:
        _, _, _, _, version = wallet_inputs(user_id, wallet_id)
        return [
            _scenario(dict(r), version)
            for r in c.execute(
                "SELECT * FROM tax_scenarios WHERE wallet_id=? ORDER BY updated_at DESC,id",
                (wallet_id,),
            )
        ]


def _scenario(row, version):
    return {k: v for k, v in row.items() if k not in {"inputs_json", "result_json"}} | {
        "inputs": json.loads(row["inputs_json"]),
        "result": json.loads(row["result_json"]),
        "stale": row["source_fingerprint"] != version
        or json.loads(row["inputs_json"])["as_of"] != today(),
    }


def save_scenario(user_id, wallet_id, payload, scenario_id=None):
    with transaction() as c:
        result = simulate(user_id, wallet_id, payload.inputs)
        if result["source_fingerprint"] != payload.source_fingerprint:
            _conflict()
        if scenario_id:
            current = c.execute(
                "SELECT * FROM tax_scenarios WHERE id=? AND wallet_id=?",
                (scenario_id, wallet_id),
            ).fetchone()
            if current is None:
                raise NotFoundError("Scenario non trovato.")
            if current["revision"] != payload.expected_revision:
                _conflict()
        else:
            current = None
            scenario_id = str(uuid4())
        stamp = now()
        c.execute(
            """INSERT INTO tax_scenarios(id,wallet_id,name,revision,inputs_json,result_json,source_fingerprint,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,revision=excluded.revision,
            inputs_json=excluded.inputs_json,result_json=excluded.result_json,source_fingerprint=excluded.source_fingerprint,updated_at=excluded.updated_at""",
            (
                scenario_id,
                wallet_id,
                payload.name.strip(),
                current["revision"] + 1 if current else 1,
                dump(payload.inputs.model_dump(mode="json")),
                dump(result),
                result["source_fingerprint"],
                stamp,
                stamp,
            ),
        )
        return _scenario(
            dict(
                c.execute(
                    "SELECT * FROM tax_scenarios WHERE id=?", (scenario_id,)
                ).fetchone()
            ),
            result["source_fingerprint"],
        )


def delete_scenario(user_id, wallet_id, scenario_id, revision):
    with transaction() as c:
        get_wallet(user_id, wallet_id)
        row = c.execute(
            "SELECT revision FROM tax_scenarios WHERE id=? AND wallet_id=?",
            (scenario_id, wallet_id),
        ).fetchone()
        if row is None:
            raise NotFoundError("Scenario non trovato.")
        if row[0] != revision:
            _conflict()
        c.execute("DELETE FROM tax_scenarios WHERE id=?", (scenario_id,))
