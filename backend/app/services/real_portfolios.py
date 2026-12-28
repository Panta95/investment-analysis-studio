from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.core.application_warnings import diagnostic_warning, warning_entity
from app.db.accounts import (
    get_account,
    section_ids,
)
from app.db.portfolios import list_portfolios
from app.db.transactions import (
    list_transactions,
)
from app.schemas.accounts import AccountSummary
from app.schemas.transactions import (
    PerformanceTotals,
    PortfolioAttribution,
    PortfolioPerformance,
    PositionAttribution,
    PositionPerformance,
    PriceReplaced,
    WealthOverview,
    WealthPortfolioItem,
)
from app.services.accounts import AccountService, summarize_accounts
from app.services.accrued import indexed_bond_warnings
from app.services.errors import NotFoundError
from app.services.fx import BASE_CURRENCY, get_rate, normalize_currency
from app.services.portfolio_cash import cash_position
from app.services.portfolios import (
    PortfolioService,
    matured_price,
    matured_warning,
    missing_rate_warning,
    price_checked_at,
    price_factor,
    resolve_latest_price,
)
from app.services.position_freshness import (
    flag_stale_holdings,
    flag_stale_prices,
    prices_as_of,
)
from app.services.position_replay import (
    CASH_FLOW_TYPES,
    DIVIDEND_TYPES,
    EPSILON,
    EXIT_TYPES,
    money_in_eur,
    replay,
)
from app.services.price_freshness import STALE_DAYS, days_between
from app.services.price_routing import provider_label
from app.services.real_portfolio_coupons import RealPortfolioCoupons
from app.services.real_portfolio_transactions import RealPortfolioTransactions
from app.services.xirr import calculate_xirr

#: Gli strumenti i cui proventi sono cedole e non dividendi: nel risultato
#: il realizzato si divide in vendite, cedole e dividendi.
COUPON_TYPES = frozenset({"bond", "certificate"})


# Le soglie di "vecchio" e "morto" vivono in price_freshness: le usa anche
# l'aggiornamento dei prezzi, e due definizioni divergenti darebbero due risposte
# diverse alla stessa domanda, nella stessa pagina.


class RealPortfolioService(RealPortfolioTransactions, RealPortfolioCoupons):
    def performance(self, user_id: str, portfolio_id: str) -> PortfolioPerformance:
        return self._performance(user_id, portfolio_id)[0]

    def _performance(
        self, user_id: str, portfolio_id: str
    ) -> tuple[PortfolioPerformance, list[dict[str, Any]], list[dict[str, Any]]]:
        """The page's performance, with the transactions and booked tax flows it used."""
        portfolio = self._load_real_portfolio(user_id, portfolio_id)
        transactions = list_transactions(portfolio_id)
        states = replay(transactions).states
        from app.services.tax.accounting import portfolio_effects, portfolio_warning

        fiscal_events, tax_flows = portfolio_effects(user_id, portfolio_id)
        taxes = _apply_tax_effects(states, transactions, fiscal_events, tax_flows)

        warnings: list[str] = []
        fiscal_warning = portfolio_warning(user_id, portfolio_id)
        if fiscal_warning:
            warnings.append(fiscal_warning)
        open_positions: list[PositionPerformance] = []
        closed_positions: list[PositionPerformance] = []
        for state in states.values():
            position = self._build_position_performance(state)
            if position.quantity > EPSILON:
                open_positions.append(position)
            else:
                closed_positions.append(position)
        open_positions.sort(key=lambda item: item.market_value or 0, reverse=True)
        closed_positions.sort(key=lambda item: item.card_name or "")

        totals = self._build_totals(transactions, open_positions, closed_positions)
        taxes.fill(totals)
        warnings.extend(_unconverted_trade_warnings(transactions))
        # Un titolo scaduto ha gia' il suo avviso, che chiede lo stesso rimborso.
        matured = {card_id for card_id, state in states.items() if matured_price(state)}
        flag_stale_prices(
            [p for p in open_positions if p.card_id not in matured], warnings
        )
        flag_stale_holdings(open_positions)
        warnings.extend(_late_trade_warnings(states))
        unvalued = [p for p in open_positions if p.market_value is None]
        warnings.extend(_unvalued_warnings(unvalued, portfolio_id))

        account_id = portfolio.get("account_id")
        account_name, account_balance = _account_fields(user_id, account_id)
        # Il valore del portafoglio comprende la liquidita' solo se il conto e'
        # suo soltanto: un conto condiviso non dice quanta ne spetti a questo.
        cash = cash_position(user_id, portfolio)
        cash_value = cash.value if cash is not None and not cash.shared else None
        total_value = (
            round(totals.market_value + (cash_value or 0.0), 2)
            if totals.market_value is not None
            else None
        )

        performance = PortfolioPerformance(
            portfolio_id=str(portfolio["id"]),
            name=str(portfolio["name"]),
            account_id=account_id,
            account_name=account_name,
            account_balance=account_balance,
            cash_value=cash_value,
            cash_shared=bool(cash is not None and cash.shared),
            cash_currencies=[
                {"currency": currency, "balance": balance, "value_eur": eur}
                for currency, balance, eur in (cash.parts if cash else ())
            ],
            total_value=total_value,
            positions=open_positions,
            closed_positions=closed_positions,
            totals=totals,
            xirr_pct=(
                self._xirr_pct(
                    [*transactions, *tax_flows], totals.market_value, warnings
                )
                if not unvalued
                else None
            ),
            transaction_count=len(transactions),
            prices_as_of=prices_as_of(open_positions),
            warnings=warnings,
        )
        return performance, transactions, tax_flows

    def open_positions(
        self, user_id: str, portfolio_id: str
    ) -> list[PositionPerformance]:
        """Open positions with the page's price and composition freshness.

        Same valuation and thresholds as performance(), without totals, IRR and
        fiscal effects: enough for whoever counts what is out of date.
        """
        self._load_real_portfolio(user_id, portfolio_id)
        positions = [
            self._build_position_performance(state)
            for state in replay(list_transactions(portfolio_id)).states.values()
            if float(state["quantity"]) > EPSILON
        ]
        flag_stale_holdings(positions)
        return positions

    def attribution(self, user_id: str, portfolio_id: str) -> PortfolioAttribution:
        """Chi ha fatto il risultato: il contributo di ogni posizione, in euro.

        La decomposizione e' in euro, e per costruzione e' esatta: la somma dei
        contributi e' il risultato del portafoglio. E' il motivo per cui e' fatta
        cosi' e non come una scomposizione del TWR, che richiederebbe i pesi
        periodo per periodo ed e' mal definita quando i versamenti sono sporadici:
        avremmo ottenuto dei numeri che *sembrano* piu' precisi senza esserlo.

        Il contributo di una posizione e' la somma di plusvalenza latente,
        realizzato e dividendi. Le imposte pagate restano fuori: sono gia'
        scontate nel realizzato e nei dividendi netti, e sommarle di nuovo le
        conterebbe due volte. Anche le posizioni chiuse compaiono, perche' il
        risultato che hanno lasciato e' parte del risultato del portafoglio.
        """
        performance = self.performance(user_id, portfolio_id)

        total_market_value = sum(
            position.market_value or 0.0 for position in performance.positions
        )
        positions: list[PositionAttribution] = []
        for position in [*performance.positions, *performance.closed_positions]:
            is_open = position.quantity > EPSILON
            total_pnl = (
                float(position.unrealized_pnl or 0.0)
                + float(position.realized_pnl)
                + float(position.dividends)
                - float(position.accrued_interest)
            )
            weight = None
            if is_open and position.market_value is not None and total_market_value:
                weight = round(100.0 * position.market_value / total_market_value, 2)

            positions.append(
                PositionAttribution(
                    card_id=position.card_id,
                    card_name=position.card_name,
                    isin=position.isin,
                    instrument_type=position.instrument_type,
                    currency=position.currency,
                    is_open=is_open,
                    market_value=position.market_value,
                    weight_pct=weight,
                    unrealized_pnl=round(float(position.unrealized_pnl or 0.0), 2),
                    realized_pnl=round(float(position.realized_pnl), 2),
                    dividends=round(float(position.dividends), 2),
                    total_pnl=round(total_pnl, 2),
                    warnings=list(position.warnings),
                )
            )

        total_pnl = sum(position.total_pnl for position in positions)
        for position in positions:
            # La quota ha senso solo se c'e' un risultato da ripartire: con un
            # risultato quasi nullo le percentuali esploderebbero senza dire nulla.
            if abs(total_pnl) > 0.01:
                position.share_pct = round(100.0 * position.total_pnl / total_pnl, 2)

        # Dal piu' grande contributo al piu' piccolo: la domanda e' "chi ha fatto
        # il risultato", e la risposta si legge dall'alto.
        positions.sort(key=lambda item: item.total_pnl, reverse=True)

        notes = [
            (
                "Il contributo e' in euro ed e' esatto: la somma dei contributi e' il "
                "risultato del portafoglio. Per ogni posizione somma plusvalenza latente, "
                "realizzato e dividendi."
            ),
            (
                "Non e' una scomposizione del rendimento time-weighted: quella richiede i "
                "pesi periodo per periodo, che con versamenti sporadici non sono definiti."
            ),
        ]
        if any(not position.is_open for position in positions):
            notes.append(
                "Le posizioni chiuse restano in elenco: non pesano piu' sul "
                "controvalore, ma il risultato che hanno lasciato conta."
            )

        return PortfolioAttribution(
            portfolio_id=performance.portfolio_id,
            name=performance.name,
            positions=positions,
            total_pnl=round(total_pnl, 2),
            unrealized_pnl=round(sum(p.unrealized_pnl for p in positions), 2),
            realized_pnl=round(sum(p.realized_pnl for p in positions), 2),
            dividends=round(sum(p.dividends for p in positions), 2),
            notes=notes,
            warnings=performance.warnings,
        )

    def overview(
        self,
        user_id: str,
        include_accounts: bool = True,
        include_composition: bool = True,
    ) -> WealthOverview:
        """Tutti i portafogli reali, con la liquidità dei conti se richiesta.

        Senza `include_composition` la composizione resta vuota: chi mostra solo
        totali, portafogli e conti non paga il look-through.
        """
        portfolios = list(list_portfolios(user_id, kind="real"))
        if not include_accounts:
            return self._aggregate_overview(
                user_id,
                portfolios,
                [],
                0,
                [],
                include_accounts=False,
                include_composition=include_composition,
            )
        accounts = AccountService().list(user_id)
        return self._aggregate_overview(
            user_id,
            portfolios,
            accounts.results,
            accounts.total_balance,
            accounts.warnings,
            include_composition=include_composition,
        )

    def group_overview(
        self,
        user_id: str,
        portfolio_ids: list[str],
        include_accounts: bool = True,
        include_composition: bool = True,
    ) -> WealthOverview:
        """Visione d'insieme di un sottoinsieme scelto di portafogli reali.

        La liquidita' inclusa e' solo quella dei conti collegati a quei
        portafogli: e' il patrimonio di quel gruppo, non dell'intero utente.
        """
        portfolios = [
            self._load_real_portfolio(user_id, portfolio_id)
            for portfolio_id in portfolio_ids
        ]
        if not include_accounts:
            return self._aggregate_overview(
                user_id,
                portfolios,
                [],
                0,
                [],
                include_accounts=False,
                include_composition=include_composition,
            )
        linked = {str(p["account_id"]) for p in portfolios if p.get("account_id")}
        all_accounts = AccountService().list(user_id)
        # Con le loro sezioni in valuta: la liquidita' in dollari e' sempre del conto.
        results = [
            a
            for a in all_accounts.results
            if a.id in linked or a.parent_account_id in linked
        ]
        total, warnings = summarize_accounts(results)
        return self._aggregate_overview(user_id, portfolios, results, total, warnings)

    def account_portfolio_ids(self, user_id: str, account_id: str) -> list[str]:
        """I portafogli reali appoggiati a un conto. Vuoto e' legittimo: un conto puo'
        essere solo liquidita', e la sua curva e' comunque quella del saldo."""
        if get_account(account_id, user_id) is None:
            raise NotFoundError("Conto non trovato.")
        return [
            str(portfolio["id"])
            for portfolio in list_portfolios(user_id, kind="real")
            if str(portfolio.get("account_id") or "") == account_id
        ]

    def account_overview(
        self, user_id: str, account_id: str, include_accounts: bool = True
    ) -> WealthOverview:
        """Quanto hai presso un intermediario: la sua liquidita' e i portafogli che ci
        stanno appoggiati.

        E' un gruppo implicito, i cui membri non li scegli tu ma il conto: sono i
        portafogli che hanno *quel* conto. Per questo non riusa group_overview, che i
        conti li ricava dai portafogli -- cosi' un intermediario con la sola liquidita' e
        nessun portafoglio sparirebbe, mentre e' proprio uno dei casi da vedere.
        """
        portfolio_ids = self.account_portfolio_ids(user_id, account_id)
        if not include_accounts:
            return self.group_overview(user_id, portfolio_ids, include_accounts=False)
        service = AccountService()
        accounts = [
            service.get(user_id, linked)
            for linked in (account_id, *section_ids(account_id))
        ]
        portfolios = [
            portfolio
            for portfolio in list_portfolios(user_id, kind="real")
            if str(portfolio.get("account_id") or "") == account_id
        ]
        total, warnings = summarize_accounts(accounts)
        return self._aggregate_overview(user_id, portfolios, accounts, total, warnings)

    def _aggregate_overview(
        self,
        user_id: str,
        portfolios: list[dict[str, Any]],
        account_results: list[AccountSummary],
        accounts_total: float,
        account_warnings: list[str],
        include_accounts: bool = True,
        include_composition: bool = True,
    ) -> WealthOverview:
        items: list[WealthPortfolioItem] = []
        all_transactions: list[dict[str, Any]] = []
        warnings: list[str] = list(account_warnings)
        totals = PerformanceTotals()
        market_values: list[float] = []
        has_value = False
        # Copertura piena = ogni portafoglio ha potuto calcolare il proprio
        # P&L (unrealized_pnl valorizzato; per _build_totals significa tutte le
        # posizioni aperte prezzate). Senza questo controllo il totale sommava
        # il carico di TUTTI i portafogli ma il controvalore solo di quelli
        # prezzabili: bastava una posizione senza prezzo per mostrare una
        # perdita inventata sulla pagina Patrimonio.
        pnl_coverage = True
        valuations: dict[str, dict[str, Any]] = {}
        open_positions: list[PositionPerformance] = []
        colors = {
            str(p["id"]): index
            for index, p in enumerate(list_portfolios(user_id, kind="real"))
        }
        portfolios = sorted(portfolios, key=lambda p: colors.get(str(p["id"]), 0))

        for portfolio in portfolios:
            performance, transactions, tax_flows = self._performance(
                user_id, str(portfolio["id"])
            )
            open_positions.extend(performance.positions)
            for position in performance.positions:
                previous = valuations.get(position.card_id)
                if previous is None:
                    valuations[position.card_id] = position.model_dump()
                else:
                    previous["market_value"] = (
                        round(previous["market_value"] + position.market_value, 2)
                        if previous["market_value"] is not None
                        and position.market_value is not None
                        else None
                    )
                    if previous["last_price"] != position.last_price:
                        previous["last_price"] = None
                    if previous["price_date"] != position.price_date:
                        previous["price_date"] = None
                        previous["price_is_live"] = False
                    previous["warnings"].extend(position.warnings)
            all_transactions.extend(transactions)
            all_transactions.extend(tax_flows)
            items.append(
                WealthPortfolioItem(
                    portfolio_id=performance.portfolio_id,
                    name=performance.name,
                    color_index=colors.get(performance.portfolio_id, 0),
                    account_id=performance.account_id,
                    account_name=performance.account_name,
                    cost_basis=performance.totals.cost_basis,
                    market_value=performance.totals.market_value,
                    unrealized_pnl=performance.totals.unrealized_pnl,
                    unrealized_pnl_pct=performance.totals.unrealized_pnl_pct,
                    realized_pnl=performance.totals.realized_pnl,
                    dividends=performance.totals.dividends,
                    coupons=performance.totals.coupons,
                    xirr_pct=performance.xirr_pct,
                    position_count=len(performance.positions),
                    prices_as_of=performance.prices_as_of,
                    warnings=performance.warnings,
                )
            )
            totals.cost_basis += performance.totals.cost_basis
            totals.realized_pnl += performance.totals.realized_pnl
            totals.realized_pnl_gross += performance.totals.realized_pnl_gross
            totals.taxes_accrued += performance.totals.taxes_accrued
            totals.taxes_paid += performance.totals.taxes_paid
            totals.taxes_pending += performance.totals.taxes_pending
            totals.dividends += performance.totals.dividends
            totals.coupons += performance.totals.coupons
            totals.accrued_interest += performance.totals.accrued_interest
            totals.invested += performance.totals.invested
            if performance.totals.market_value is not None:
                market_values.append(performance.totals.market_value)
                has_value = True
            if performance.totals.unrealized_pnl is None:
                pnl_coverage = False
            warnings.extend(performance.warnings)

        if has_value:
            # Il controvalore parziale resta utile e viene mostrato (coerente
            # con _build_totals); il P&L invece solo a copertura piena, come
            # nelle righe per-portafoglio che mostrano "n.d.".
            totals.market_value = round(sum(market_values), 2)
            if pnl_coverage:
                totals.unrealized_pnl = round(
                    totals.market_value - totals.cost_basis, 2
                )
                if totals.cost_basis:
                    totals.unrealized_pnl_pct = round(
                        totals.unrealized_pnl / totals.cost_basis * 100, 2
                    )
                # Match the curve's ledger arithmetic, including its rounding.
                # Summing rounded per-position P&L can otherwise differ by cents.
                net_invested = round(
                    -sum(
                        float(row["amount_eur"])
                        for row in all_transactions
                        if row["type"] in CASH_FLOW_TYPES
                    ),
                    2,
                )
                net_dividends = round(
                    sum(
                        float(row["amount_eur"])
                        for row in all_transactions
                        if row["type"] in DIVIDEND_TYPES
                    ),
                    2,
                )
                # Accrual basis, as on each portfolio page: the cash flows hold
                # only booked tax payments, so taxes still pending are deducted
                # here. Without them the card's total would not be the sum of
                # its unrealized and (already net) realized results.
                totals.total_pnl = round(
                    totals.market_value
                    - net_invested
                    + net_dividends
                    - totals.taxes_pending,
                    2,
                )
        totals.cost_basis = round(totals.cost_basis, 2)
        totals.realized_pnl = round(totals.realized_pnl, 2)
        totals.realized_pnl_gross = round(totals.realized_pnl_gross, 2)
        totals.taxes_accrued = round(totals.taxes_accrued, 2)
        totals.taxes_paid = round(totals.taxes_paid, 2)
        totals.taxes_pending = round(totals.taxes_pending, 2)
        totals.dividends = round(totals.dividends, 2)
        totals.coupons = round(totals.coupons, 2)
        totals.accrued_interest = round(totals.accrued_interest, 2)
        totals.invested = round(totals.invested, 2)

        composition = None
        if portfolios and include_composition:
            composition = PortfolioService().aggregate_composition(
                user_id,
                [str(portfolio["id"]) for portfolio in portfolios],
                valuations=valuations,
            )

        portfolios_total_value = totals.market_value or 0
        return WealthOverview(
            includes_accounts=include_accounts,
            accounts=[
                AccountSummary(**account.model_dump()) for account in account_results
            ],
            accounts_total_balance=accounts_total,
            portfolios=items,
            portfolios_total_value=portfolios_total_value,
            total_wealth=round(accounts_total + portfolios_total_value, 2),
            totals=totals,
            # Never compare all cash outflows with only the valued positions.
            xirr_pct=(
                self._xirr_pct(all_transactions, totals.market_value, warnings)
                if pnl_coverage
                else None
            ),
            composition=composition,
            prices_as_of=prices_as_of(open_positions),
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # Helpers

    def _build_position_performance(self, state: dict[str, Any]) -> PositionPerformance:
        quantity = float(state["quantity"])
        cost_basis = round(float(state["cost_basis"]), 2)
        position = PositionPerformance(
            card_id=str(state["card_id"]),
            card_name=state.get("card_name"),
            isin=state.get("isin"),
            canonical_symbol=state.get("canonical_symbol"),
            instrument_type=state.get("instrument_type"),
            currency=state.get("currency"),
            min_lot=state.get("min_lot"),
            quantity=quantity,
            cost_basis=cost_basis,
            realized_pnl=round(float(state["realized_pnl"]), 2),
            dividends=round(float(state["dividends"]), 2),
            coupons=round(float(state["dividends"]), 2)
            if state.get("instrument_type") in COUPON_TYPES
            else 0.0,
            accrued_interest=round(float(state["accrued_interest"]), 2),
            taxes_paid=round(float(state["taxes_paid"]), 2),
        )
        # Su un indicizzato all'inflazione cedole attese e rateo sono stime per
        # difetto: la cedola dichiarata e' quella reale, e il capitale si
        # rivaluta. Vale anche a posizione chiusa, perche' riguarda i numeri gia'
        # registrati quanto quelli da registrare.
        position.warnings.extend(indexed_bond_warnings(state))

        if quantity <= EPSILON:
            return position

        position.avg_cost = round(cost_basis / quantity, 6) if quantity else None
        position.avg_price = round(float(state["price_cost"]) / quantity, 6)
        matured = matured_price(state)
        price: dict[str, Any] | None
        if matured is not None:
            position.warnings.append(
                matured_warning(matured, str(state.get("instrument_type") or ""))
            )
            if matured.price is None:
                # ETF a scadenza liquidato: il NAV di rimborso non si inventa. Senza,
                # la posizione resta senza controvalore -- ed e' cio' che va detto.
                return position
            price = {"price": matured.price, "trade_date": matured.maturity}
        else:
            # Lo stato intero, non un sottoinsieme scelto a mano: ogni campo
            # tolto qui e' una chiave sotto cui i prezzi non si trovano piu'.
            # E' successo due volte -- prima con il securityID, che vive sul
            # listing e non sull'ISIN, poi con lo yahoo_symbol, senza il quale
            # le obbligazioni dichiaravano "nessun prezzo in cache" con i
            # prezzi in cache. Quali campi servano lo decide price_routing.
            price = resolve_latest_price(state)
        if price is None:
            position.warnings.append(
                diagnostic_warning(
                    "real_portfolios.nessun_prezzo_in_cache_aggiorna.1d15b4",
                    "Nessun prezzo in cache: aggiorna i prezzi della scheda o registra "
                    "un prezzo manuale.",
                )
            )
            return position

        factor = price_factor(state.get("instrument_type"))
        position.last_price = float(price["price"])
        position.price_date = str(price["trade_date"])
        position.price_is_live = bool(price.get("is_live"))
        position.price_quoted_at = price.get("quoted_at")
        position.price_fetched_at = (
            price.get("fetched_at") if not price.get("quoted_at") else None
        )
        _fill_price_provenance(position, price)
        replaced = price.get("replaces")
        if replaced:
            position.warnings.append(
                diagnostic_warning(
                    "real_portfolios.fonte_prezzi_sostituita",
                    f"Prezzo del {position.price_date} "
                    f"({provider_label(price['provider'])}): la fonte principale "
                    f"({provider_label(replaced['provider'])}) è ferma al "
                    f"{replaced['trade_date']}.",
                    **warning_entity(position),
                    last_date=replaced["trade_date"],
                )
            )
        # Il costo di carico e' gia' in euro (le operazioni salvano fx_rate): per
        # confrontarlo con il controvalore serve convertire anche quest'ultimo.
        rate = get_rate(state.get("currency"))
        if rate is None:
            position.warnings.append(
                missing_rate_warning(normalize_currency(state.get("currency")))
            )
            return position
        position.market_value = quantity * position.last_price * factor * rate["rate"]
        position.fx_rate_date = rate["rate_date"]
        # Un cambio vecchio di mesi valorizza in silenzio quanto un prezzo fermo.
        if (
            rate["rate_date"]
            and days_between(rate["rate_date"], date.today().isoformat()) > STALE_DAYS
        ):
            position.warnings.append(
                diagnostic_warning(
                    "real_portfolios.cambio_fermo",
                    f"Cambio {rate['currency']}/EUR fermo al {rate['rate_date']}: il "
                    "controvalore in euro usa quel tasso. Aggiorna i cambi.",
                    **warning_entity(position),
                    last_date=rate["rate_date"],
                )
            )
        position.unrealized_pnl = round(position.market_value - cost_basis, 2)
        if cost_basis:
            position.unrealized_pnl_pct = round(
                position.unrealized_pnl / cost_basis * 100, 2
            )
        return position

    def _build_totals(
        self,
        transactions: list[dict[str, Any]],
        open_positions: list[PositionPerformance],
        closed_positions: list[PositionPerformance],
    ) -> PerformanceTotals:
        totals = PerformanceTotals()
        totals.cost_basis = round(sum(p.cost_basis for p in open_positions), 2)
        totals.realized_pnl = round(
            sum(p.realized_pnl for p in [*open_positions, *closed_positions]), 2
        )
        totals.dividends = round(
            sum(p.dividends for p in [*open_positions, *closed_positions]), 2
        )
        totals.coupons = round(
            sum(p.coupons for p in [*open_positions, *closed_positions]), 2
        )
        totals.accrued_interest = round(
            sum(p.accrued_interest for p in [*open_positions, *closed_positions]), 2
        )
        totals.invested = round(
            -sum(
                float(row["amount_eur"])
                for row in transactions
                if float(row["amount_eur"]) < 0
            ),
            2,
        )
        if not open_positions:
            totals.market_value = 0.0
            totals.unrealized_pnl = 0.0
            totals.total_pnl = round(
                totals.realized_pnl + totals.dividends - totals.accrued_interest, 2
            )
            return totals

        valued = [p for p in open_positions if p.market_value is not None]
        if not valued:
            return totals

        totals.market_value = round(sum(p.market_value or 0 for p in valued), 2)
        # Le posizioni senza prezzo o senza tasso di cambio restano fuori dal
        # controvalore: confrontarlo con il carico di tutte le posizioni darebbe
        # una plusvalenza inventata. Il P&L si calcola solo a copertura piena.
        if len(valued) < len(open_positions):
            return totals

        totals.unrealized_pnl = round(totals.market_value - totals.cost_basis, 2)
        if totals.cost_basis:
            totals.unrealized_pnl_pct = round(
                totals.unrealized_pnl / totals.cost_basis * 100, 2
            )
        # Il rateo anticipato si sottrae: e' interesse gia' pagato a chi ha
        # venduto, e la cedola che si incassera' lo restituisce. Sommare le cedole
        # senza toglierlo conterebbe due volte lo stesso interesse.
        totals.total_pnl = round(
            totals.unrealized_pnl
            + totals.realized_pnl
            + totals.dividends
            - totals.accrued_interest,
            2,
        )
        return totals

    def _xirr_pct(
        self,
        transactions: list[dict[str, Any]],
        market_value: float | None,
        warnings: list[str] | None = None,
    ) -> float | None:
        if not transactions:
            return None
        flows = [
            (date.fromisoformat(str(row["trade_date"])), float(row["amount_eur"]))
            for row in transactions
        ]
        if market_value:
            flows.append((date.today(), market_value))
        result = calculate_xirr(flows)
        if result.rate is None and warnings is not None:
            reasons = {
                "no_duration": "flussi senza un intervallo temporale utile dopo l'aggregazione per data",
                "no_sign_change": "mancano flussi di segno opposto",
                "non_conventional": (
                    "flussi con più cambi di segno: non è stato possibile verificare "
                    "un tasso unico. Per il rendimento depurato dai flussi consulta il TWR"
                ),
                "invalid_flows": "flussi non finiti",
                "out_of_range": "nessuna soluzione nell'intervallo numerico supportato",
            }
            warnings.append(
                diagnostic_warning(
                    "real_portfolios.tir_non_calcolabile_act.de81d8",
                    f"TIR non calcolabile (ACT/365.25): {reasons[result.status]}.",
                )
            )
        rate = result.rate
        return round(rate * 100, 2) if rate is not None else None


@dataclass(frozen=True)
class _TaxTotals:
    """Le imposte del portafoglio, in euro: maturate, pagate e il realizzato lordo."""

    gross_realized: float
    inline_tax: float
    additional_tax: float
    booked_flows: float

    def fill(self, totals: PerformanceTotals) -> None:
        totals.realized_pnl_gross = round(self.gross_realized, 2)
        totals.taxes_accrued = round(self.inline_tax + self.additional_tax, 2)
        totals.taxes_paid = round(self.inline_tax - self.booked_flows, 2)
        totals.taxes_pending = round(totals.taxes_accrued - totals.taxes_paid, 2)


def _apply_tax_effects(
    states: dict[str, dict[str, Any]],
    transactions: list[dict[str, Any]],
    fiscal_events: list[dict[str, Any]],
    tax_flows: list[dict[str, Any]],
) -> _TaxTotals:
    """Toglie dalle posizioni l'imposta in piu' della fiscalita' e i flussi registrati.

    L'imposta scritta su ogni operazione, in euro, e' quella delle vendite gia' tolta
    dal realizzato: il realizzato lordo la riaggiunge.
    """
    inline_taxes = [
        (t, money_in_eur(t.get("tax"), t.get("tax_currency"), t.get("fx_rate") or 1))
        for t in transactions
    ]
    gross_realized = sum(s["realized_pnl"] for s in states.values()) + sum(
        tax for t, tax in inline_taxes if t["type"] in EXIT_TYPES
    )
    for event in fiscal_events:
        if event["card_id"] in states:
            field = "dividends" if event.get("type") == "dividend" else "realized_pnl"
            states[event["card_id"]][field] -= event.get("additional_tax", 0)
    for flow in tax_flows:
        if flow["card_id"] in states:
            states[flow["card_id"]]["taxes_paid"] -= flow["amount_eur"]
    return _TaxTotals(
        gross_realized=gross_realized,
        inline_tax=sum(tax for _, tax in inline_taxes),
        additional_tax=sum(e.get("additional_tax", 0) for e in fiscal_events),
        booked_flows=sum(f["amount_eur"] for f in tax_flows),
    )


def _unvalued_warnings(
    unvalued: list[PositionPerformance], portfolio_id: str
) -> list[str]:
    """Perche' il controvalore e' parziale: cambi o prezzi mancanti."""
    if not unvalued:
        return []
    warnings: list[str] = []
    missing_rates = sorted(
        {
            normalize_currency(p.currency) or "?"
            for p in unvalued
            if p.last_price is not None
        }
    )
    if missing_rates:
        warnings.append(
            diagnostic_warning(
                "real_portfolios.tassi_di_cambio_mancanti_aggiorna.475cbe",
                f"Tassi di cambio mancanti ({', '.join(missing_rates)}): aggiorna i "
                "cambi per includere le posizioni nel controvalore.",
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
        )
    if any(p.last_price is None for p in unvalued):
        warnings.append(
            diagnostic_warning(
                "real_portfolios.alcune_posizioni_non_hanno_un.48bfd0",
                "Alcune posizioni non hanno un prezzo in cache: aggiorna i prezzi "
                "delle schede.",
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
        )
    warnings.append(
        diagnostic_warning(
            "real_portfolios.controvalore_parziale_le_posizioni_non.2ac1fd",
            "Controvalore parziale: le posizioni non valorizzate sono escluse. "
            "Guadagno e TIR non sono calcolati finché mancano prezzi o cambi.",
            entity_type="portfolio",
            entity_id=portfolio_id,
        )
    )
    return warnings


def _account_fields(user_id: str, account_id: Any) -> tuple[str | None, float | None]:
    """Nome e saldo del conto collegato, se c'e'."""
    if not account_id:
        return None, None
    account = get_account(str(account_id), user_id=user_id)
    if account is None:
        return None, None
    return str(account["name"]), float(account["balance"])


def _unconverted_trade_warnings(transactions: list[dict[str, Any]]) -> list[str]:
    """Operazioni in valuta salvate a cambio 1, prima che il salvataggio le rifiutasse."""
    names = sorted(
        {
            str(row.get("card_name") or row["card_id"])
            for row in transactions
            if row["type"] != "split"
            and (normalize_currency(row.get("currency")) or BASE_CURRENCY)
            != BASE_CURRENCY
            and float(row.get("fx_rate") or 1) == 1
        }
    )
    return [
        diagnostic_warning(
            "real_portfolios.operazioni_in_valuta_con_cambio_uno",
            f"{name}: operazioni in valuta registrate con cambio 1, quindi carico e "
            "risultato non sono in euro. Correggi il cambio delle operazioni.",
        )
        for name in names
    ]


def _late_trade_warnings(states: dict[str, dict[str, Any]]) -> list[str]:
    """Titoli comprati dopo la loro scadenza: qualcosa non torna, ma cosa?

    Comprare un titolo gia' rimborsato e' impossibile, quindi o la data
    dell'operazione e' sbagliata o lo e' la scadenza sulla scheda -- e la app non
    ha modo di sapere quale delle due. Per questo avvisa invece di rifiutare: un
    blocco costringerebbe a correggere il campo che magari e' giusto.

    Il rimborso resta fuori dal controllo: e' *l'operazione della* scadenza, ed
    e' normale registrarlo quel giorno o qualche giorno dopo.
    """
    warnings: list[str] = []
    for state in states.values():
        maturity = str(state.get("maturity_date") or "").strip()
        latest = state.get("latest_entry_date")
        if not maturity or not latest or latest <= maturity:
            continue
        name = state.get("card_name") or state.get("card_id")
        warnings.append(
            diagnostic_warning(
                "real_portfolios.acquisto_del_dopo_la_scadenza.c97506",
                f"{name}: acquisto del {latest}, dopo la scadenza del {maturity}. "
                "Controlla la data dell'operazione o la scadenza sulla scheda.",
                **warning_entity(state),
                start_date=latest,
                end_date=maturity,
            )
        )
    return warnings


def _fill_price_provenance(
    position: PositionPerformance, price: dict[str, Any]
) -> None:
    """Da dove viene il prezzo che valorizza la posizione, e quando e' stato controllato."""
    position.price_provider = price.get("provider")
    position.price_kind = price.get("kind")
    position.price_checked_at = price_checked_at(price)
    replaced = price.get("replaces")
    if replaced:
        position.price_replaces = PriceReplaced(
            provider=str(replaced["provider"]), trade_date=str(replaced["trade_date"])
        )
