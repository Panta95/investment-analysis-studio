"""Basi comuni dei test sui portafogli: modello, reale e ribilanciamento."""

from __future__ import annotations

import datetime as dt

import _temp
from app.db.cache import upsert_prices
from app.db.instrument_cards import (
    insert_holding_snapshot,
    insert_instrument_card,
)
from app.db.users import insert_user
from app.schemas.accounts import AccountCreateRequest
from app.schemas.portfolio import (
    PortfolioCreateRequest,
    PortfolioPositionInput,
    PortfolioUpdateRequest,
)
from app.schemas.portfolio_organization import OrganizationUpdate
from app.schemas.target_models import TargetModelValues
from app.schemas.transactions import TransactionCreateRequest
from app.services.accounts import AccountService
from app.services.fx import fx_symbol
from app.services.portfolio_history import PortfolioHistoryService
from app.services.portfolio_organization import update_organization
from app.services.portfolios import PortfolioService
from app.services.real_portfolios import RealPortfolioService
from app.services.rebalancing import RebalanceService
from app.services.target_models import save_target_model


class IsolatedPortfolioTestCase(_temp.IsolatedDataTestCase):
    temp_name = "portfolio"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.service = PortfolioService()

    def _create_card(
        self,
        isin: str,
        name: str,
        holdings: list[dict[str, object]] | None = None,
        snapshot_status: str = "ok",
        exposures: dict[str, object] | None = None,
        instrument_type: str = "etf",
    ) -> str:
        card = insert_instrument_card(
            {
                "primary_identifier": isin,
                "primary_identifier_type": "isin",
                "isin": isin,
                "name": name,
                "instrument_type": instrument_type,
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        card_id = str(card["id"])
        if holdings is not None:
            insert_holding_snapshot(
                card_id,
                {
                    "source_type": "manual_csv",
                    "status": snapshot_status,
                    "raw_metadata": {"exposures": exposures} if exposures else {},
                },
                holdings,
                set_as_selected=True,
            )
        return card_id


class RealPortfolioTestCase(_temp.IsolatedDataTestCase):
    temp_name = "real"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.accounts = AccountService()
        self.portfolios = PortfolioService()
        self.service = RealPortfolioService()

        self.account_id = self.accounts.create(
            self.user_id,
            AccountCreateRequest(name="Conto investimenti", opening_balance=10000),
        ).id
        self.portfolio_id = self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Portafoglio reale",
                kind="real",
                account_id=self.account_id,
            ),
        ).id

        self.etf_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IE00B4L5Y983",
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": "IE00B4L5Y983",
                    "name": "iShares Core MSCI World",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        self.bond_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005425233",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005425233",
                    "name": "BTP Tf 0,90% Apr31",
                    "currency": "EUR",
                    "issuer_type": "government",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def _buy(
        self,
        card_id: str,
        day: int,
        quantity: float,
        price: float,
        fees: float = 0,
        fx_rate: float = 1,
    ):
        return self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, day),
                quantity=quantity,
                price=price,
                fees=fees,
                fx_rate=fx_rate,
            ),
        )

    def _sell(
        self,
        card_id: str,
        day: int,
        quantity: float,
        price: float,
        fees: float = 0,
        tax: float = 0,
    ):
        return self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="sell",
                trade_date=dt.date(2026, 1, day),
                quantity=quantity,
                price=price,
                fees=fees,
                tax=tax,
            ),
        )

    def _set_price(self, isin: str, price: float, day: str = "2026-02-01") -> None:
        upsert_prices(
            "morningstar",
            isin,
            [{"trade_date": day, "close": price, "fetched_at": "2026-02-01T00:00:00Z"}],
        )

    def _set_price_and_total_return(
        self,
        isin: str,
        nav: float,
        total_return: float,
        day: str = "2026-02-01",
    ) -> None:
        """Uno strumento a distribuzione: Morningstar salva il NAV in 'close' e
        l'indice total return in 'adj_close', che diverge sempre di piu'."""
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": day,
                    "close": nav,
                    "adj_close": total_return,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )


class RebalanceTestCase(_temp.IsolatedDataTestCase):
    temp_name = "rebalance"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.service = RebalanceService()
        self.portfolios = PortfolioService()
        self.transactions = RealPortfolioService()
        self.portfolio_id = self.portfolios.create(
            self.user_id, PortfolioCreateRequest(name="Reale", kind="real")
        ).id

    # -- fixture ------------------------------------------------------

    def _card(self, isin: str, name: str, price: float) -> str:
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": isin,
                    "name": name,
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": "2026-01-30",
                    "close": price,
                    "adj_close": price,
                    "fetched_at": "2026-01-30T00:00:00Z",
                }
            ],
        )
        return card_id

    def _buy(self, card_id: str, quantity: float, price: float) -> None:
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, 30),
                quantity=quantity,
                price=price,
            ),
        )

    def _model(self, weights: dict[str, float], name: str = "60/40") -> str:
        return self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(
                name=name,
                kind="benchmark",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=card_id, weight_pct=weight)
                    for card_id, weight in weights.items()
                ],
            ),
        ).id

    def _rebalance(self, model_id: str, contribution: float = 0.0, mode: str = "full"):
        return self._build(
            model_id,
            contribution=contribution,
            mode=mode,  # type: ignore[arg-type]
        )

    def _follow(self, model_id: str) -> None:
        """Il consiglio insegue il modello associato al portafoglio, come Pesi e target."""
        self.portfolios.update(
            self.user_id,
            self.portfolio_id,
            PortfolioUpdateRequest(model_portfolio_id=model_id),
        )

    def _build(self, model_id: str, **kwargs):
        self._follow(model_id)
        return self.service.build(self.user_id, self.portfolio_id, **kwargs)

    def _entry_plan(self, model_id: str, **kwargs):
        self._follow(model_id)
        return self.service.entry_plan(self.user_id, self.portfolio_id, **kwargs)

    def _by_name(self, result) -> dict[str, object]:
        return {str(row.card_name): row for row in result.rows}


class CategoryTargetFixture(RebalanceTestCase):
    """Target per categorie e due fondi: base senza test propri."""

    def _target(self, categories: list[dict], assignments: dict[str, str]) -> str:
        model = save_target_model(
            self.user_id,
            TargetModelValues(name="Target 60/40", categories=categories),
        )
        update_organization(
            self.user_id,
            self.portfolio_id,
            OrganizationUpdate(assignments=assignments, expected_revision=0),
        )
        self.portfolios.update(
            self.user_id,
            self.portfolio_id,
            PortfolioUpdateRequest(target_model_id=model.id),
        )
        return model.id

    def _two_funds(self) -> tuple[str, str]:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        return equity, bonds


class CashFixture(CategoryTargetFixture):
    """Conto dedicato con liquidita' e target con la categoria Liquidita'."""

    def _with_account(self, opening: float = 15000.0) -> str:
        account_id = (
            AccountService()
            .create(
                self.user_id,
                AccountCreateRequest(name="Conto", opening_balance=opening),
            )
            .id
        )
        self.portfolios.update(
            self.user_id,
            self.portfolio_id,
            PortfolioUpdateRequest(account_id=account_id),
        )
        return account_id

    def _target_with_cash(self, equity: str, bonds: str, cash_items=()) -> str:
        return self._target(
            [
                {
                    "category_id": "equity",
                    "weight_pct": 60,
                    "instruments": [{"card_id": equity, "weight_pct": 100}],
                },
                {
                    "category_id": "bonds",
                    "weight_pct": 30,
                    "instruments": [{"card_id": bonds, "weight_pct": 100}],
                },
                {
                    "category_id": "cash",
                    "weight_pct": 10,
                    "instruments": list(cash_items),
                },
            ],
            {equity: "equity", bonds: "bonds"},
        )

    def _setup(self, opening: float = 15000.0) -> tuple[str, str]:
        # 15.000 sul conto, 10.000 spesi in strumenti: restano 5.000 di liquidita'.
        self._with_account(opening)
        equity, bonds = self._two_funds()
        self._target_with_cash(equity, bonds)
        return equity, bonds


#: L'ultimo giorno delle cronologie di prova.
HISTORY_END = dt.date(2026, 1, 31)


class PortfolioHistoryTestCase(_temp.IsolatedDataTestCase):
    temp_name = "history"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.service = PortfolioHistoryService()
        self.transactions = RealPortfolioService()
        self.portfolio_id = (
            PortfolioService()
            .create(self.user_id, PortfolioCreateRequest(name="Reale", kind="real"))
            .id
        )

    # -- fixture ------------------------------------------------------

    def _card(
        self,
        isin: str,
        name: str,
        instrument_type: str = "etf",
        currency: str = "EUR",
        **extra: object,
    ) -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": instrument_type,
                    "isin": isin,
                    "name": name,
                    "currency": currency,
                    "morningstar_item_range": 0,
                    "status": "active",
                    **extra,
                }
            )["id"]
        )

    def _prices(self, isin: str, prices: dict[str, float]) -> None:
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": day,
                    "close": value,
                    # La serie total return e' piu' alta: se venisse usata per
                    # valorizzare, il valore risulterebbe gonfiato.
                    "adj_close": value * 1.30,
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
                for day, value in prices.items()
            ],
        )

    def _rates(self, currency: str, rates: dict[str, float]) -> None:
        upsert_prices(
            "yahoo",
            fx_symbol(currency),
            [
                {
                    "trade_date": day,
                    "close": value,
                    "adj_close": value,
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
                for day, value in rates.items()
            ],
        )

    def _buy(
        self,
        card_id: str,
        day: int,
        quantity: float,
        price: float,
        fees: float = 0.0,
        fx_rate: float = 1.0,
    ):
        return self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, day),
                quantity=quantity,
                price=price,
                fees=fees,
                fx_rate=fx_rate,
            ),
        )

    def _sell(self, card_id: str, day: int, quantity: float, price: float):
        return self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="sell",
                trade_date=dt.date(2026, 1, day),
                quantity=quantity,
                price=price,
            ),
        )

    def _dividend(self, card_id: str, day: int, amount: float):
        return self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="dividend",
                trade_date=dt.date(2026, 1, day),
                amount=amount,
            ),
        )

    def _history(self, start: dt.date | None = None):
        return self.service.build(self.user_id, self.portfolio_id, start, HISTORY_END)

    def _daily(
        self, first: float, growth: float, wiggle: float = 0.01
    ) -> dict[str, float]:
        """Un prezzo per ogni giorno di gennaio: crescita media 'growth' con
        un'oscillazione attorno a essa.

        L'oscillazione non e' un dettaglio estetico. Una serie che cresce a tasso
        esattamente costante ha varianza dei rendimenti nulla, e beta e
        correlazione rispetto a essa non esistono (si dividerebbe per zero): il
        servizio li tace, giustamente, ma cosi' non si potrebbe provarli.

        Servono anche almeno una ventina di rendimenti perche' volatilita', beta
        e tracking error vengano calcolati: sotto quella soglia sono numeri che
        ballano, e il servizio li tace apposta.
        """
        prices: dict[str, float] = {}
        value = first
        for day in range(1, 32):
            prices[dt.date(2026, 1, day).isoformat()] = round(value, 6)
            value *= growth * (1.0 + wiggle if day % 2 else 1.0 - wiggle)
        return prices

    @staticmethod
    def _value_on(history, day: str) -> float | None:
        for point in history.points:
            if point.date == day:
                return point.value_eur
        return None
