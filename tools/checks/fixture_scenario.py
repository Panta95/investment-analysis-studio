"""Conti, modello e operazioni comuni ai due generatori di prova."""


def create_accounts(call):
    # Conto con commissioni vere e quote INTERE: cosi' riallineamento e piano
    # di ingresso devono fare i conti con arrotondamenti, resto e minimi.
    account = call(
        "POST",
        "/accounts",
        json={
            "name": "Conto Broker",
            "opening_balance": 50000,
            "fee_pct": 0.19,
            "fee_min": 2.95,
            "fee_max": 19,
            "fractional_shares": False,
        },
    )["id"]
    liquidity = call(
        "POST", "/accounts", json={"name": "Conto Liquidita", "opening_balance": 5000}
    )["id"]
    call(
        "POST",
        "/accounts/transfers",
        json={
            "from_account_id": liquidity,
            "to_account_id": account,
            "amount": 2000,
            "movement_date": "2025-02-03",
        },
    )
    call(
        "POST",
        f"/accounts/{account}/movements",
        json={
            "movement_date": "2025-01-31",
            "amount": 12.5,
            "tax": 4.4,
            "category": "interessi",
            "description": "Interessi trimestrali",
        },
    )

    return account


def create_portfolios(call, account, first, second):
    model = call(
        "POST",
        "/portfolios",
        json={
            "name": "Modello 60-40",
            "kind": "portfolio",
            "allocation_mode": "weight",
            "positions": [
                {"card_id": first, "weight_pct": 60},
                {"card_id": second, "weight_pct": 40},
            ],
        },
    )["id"]

    real = call(
        "POST",
        "/portfolios",
        json={"name": "Portafoglio Broker", "kind": "real", "account_id": account},
    )["id"]
    call("PATCH", f"/portfolios/{real}", json={"model_portfolio_id": model})

    # Acquisti in date diverse, una vendita parziale e un dividendo: attribuzione
    # e contributo devono avere realizzato, latente e cedole da far tornare.
    operations: list[dict[str, object]] = [
        {
            "type": "buy",
            "card_id": first,
            "trade_date": "2025-01-15",
            "quantity": 120,
            "price": 95.2,
            "fees": 19,
        },
        {
            "type": "buy",
            "card_id": second,
            "trade_date": "2025-01-15",
            "quantity": 80,
            "price": 128.7,
            "fees": 19,
        },
        {
            "type": "buy",
            "card_id": first,
            "trade_date": "2025-06-10",
            "quantity": 40,
            "price": 101.4,
            "fees": 7.71,
        },
        {
            "type": "sell",
            "card_id": second,
            "trade_date": "2025-09-08",
            "quantity": 15,
            "price": 135.1,
            "fees": 3.85,
        },
        {
            "type": "dividend",
            "card_id": second,
            "trade_date": "2025-10-01",
            "amount": 96.3,
            "tax": 25.04,
        },
        {
            "type": "buy",
            "card_id": second,
            "trade_date": "2026-02-02",
            "quantity": 25,
            "price": 141.9,
            "fees": 6.74,
        },
    ]
    for operation in operations:
        call("POST", f"/portfolios/{real}/transactions", json=operation)

    call(
        "POST",
        "/portfolio-groups",
        json={"name": "Lungo periodo", "portfolio_ids": [real]},
    )

    return real
