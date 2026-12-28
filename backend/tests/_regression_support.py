"""Base HTTP dei test di regressione fattoriale: fattori, prezzi e portafogli pronti."""

from datetime import date

import numpy as np
import pandas as pd

from _api_support import ApiTestCase
from app.db.cache import upsert_prices
from app.db.factors import save_revision
from app.db.instrument_cards import insert_instrument_card
from app.db.portfolios import insert_portfolio
from app.schemas.factors import FactorMetadata, FactorObservation
from app.schemas.transactions import TransactionCreateRequest
from app.services.real_portfolios import RealPortfolioService


class RegressionFixture(ApiTestCase):
    def _monetary(self, currency="EUR", gap=None):
        meta = FactorMetadata(
            name="Monetario prova",
            kind="risk_free_index",
            frequency="daily",
            unit="index_points",
            currency=currency,
            hedging="not_applicable",
            source="Test",
        )
        points = [
            FactorObservation(
                date=d.date(),
                value=100 * 1.02 ** ((d.date() - date(2019, 10, 1)).days / 365),
            )
            for d in pd.bdate_range("2019-10-01", "2024-12-31")
            if d.date().isoformat() != gap
        ]
        saved, _ = save_revision(
            f"rf-{currency}", "csv", meta, points, "test", self.user_id, None
        )
        return saved, points

    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.user_id = self.client.get("/api/auth/me").json()["id"]
        self.portfolio = insert_portfolio(
            self.user_id, {"name": "Storico", "kind": "real"}
        )
        self.cards = []
        days = pd.bdate_range("2018-01-01", "2024-12-31")
        for identifier in ("TARGET", "BENCHMARK"):
            card = insert_instrument_card(
                {
                    "primary_identifier": identifier,
                    "primary_identifier_type": "ticker",
                    "instrument_type": "index"
                    if identifier == "BENCHMARK"
                    else "stock",
                    "yahoo_symbol": identifier,
                    "name": identifier,
                    "currency": "EUR",
                    "status": "active",
                    "morningstar_item_range": 0,
                    "total_return": True,
                }
            )
            self.cards.append(card)
            prices = [100.0]
            for i in range(1, len(days)):
                r = 0.0002 + 0.006 * np.sin(i / 8) + 0.003 * np.cos(i / 3)
                if identifier == "TARGET":
                    r = 0.0001 + 0.7 * r + 0.001 * np.cos(i / 13)
                prices.append(prices[-1] * (1 + r))
            upsert_prices(
                "yahoo",
                identifier,
                [
                    {
                        "trade_date": d.date().isoformat(),
                        "close": float(p),
                        "adj_close": float(p),
                        "fetched_at": "2025-01-01T00:00:00Z",
                    }
                    for d, p in zip(days, prices, strict=True)
                ],
            )
        RealPortfolioService().create_transaction(
            self.user_id,
            self.portfolio["id"],
            TransactionCreateRequest(
                card_id=self.cards[0]["id"],
                type="buy",
                trade_date=date(2018, 1, 1),
                quantity=10,
                price=100,
            ),
        )
        self.payload = {"benchmark_card_id": self.cards[1]["id"], "end": "2024-12-31"}
        self.path = f"/api/portfolios/{self.portfolio['id']}/regression"
