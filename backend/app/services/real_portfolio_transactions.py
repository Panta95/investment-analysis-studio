"""Registro delle operazioni dei portafogli reali."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.db.accounts import (
    delete_movement,
    get_movement_by_transaction,
    insert_movement,
    update_movement,
)
from app.db.connection import transaction
from app.db.history_transactions import transaction_snapshot
from app.db.instrument_cards import require_instrument_card
from app.db.portfolios import (
    require_portfolio,
)
from app.db.transactions import (
    delete_transaction,
    get_transaction,
    insert_transaction,
    list_transactions,
    replace_positions,
    update_transaction,
)
from app.schemas.transactions import (
    Transaction,
    TransactionCreateRequest,
    TransactionListResponse,
    TransactionUpdateRequest,
)
from app.services.categories import DIVIDEND_CATEGORY, INVESTMENT_CATEGORY
from app.services.errors import NotFoundError
from app.services.fx import BASE_CURRENCY, get_rate_on, normalize_currency
from app.services.history import HistoryService, MutationResult
from app.services.portfolios import (
    price_factor,
)
from app.services.position_replay import (
    EPSILON,
    EXIT_TYPES,
    PRICED_TYPES,
    RealPortfolioError,
    card_metadata,
    money_in_eur,
    replay,
)
from app.services.settlement import (
    settled_cash,
    settlement_account,
    settlement_currency,
)
from app.services.transaction_history import transaction_action


class RealPortfolioBase:
    """Lettura del portafoglio reale e della scheda, comune ai servizi."""

    def _load_real_portfolio(self, user_id: str, portfolio_id: str) -> dict[str, Any]:
        portfolio = require_portfolio(portfolio_id, user_id=user_id)
        if str(portfolio.get("kind")) != "real":
            raise RealPortfolioError(
                "Le operazioni sono disponibili solo per i portafogli reali."
            )
        return portfolio

    def _load_card(self, card_id: str) -> dict[str, Any]:
        card = require_instrument_card(card_id)
        if str(card.get("instrument_type")) == "index":
            raise RealPortfolioError(
                "Gli indici non sono strumenti acquistabili: scegli ETF, fondo, "
                "azione o obbligazione."
            )
        return card


class RealPortfolioTransactions(RealPortfolioBase):
    """Registro delle operazioni: inserimento, modifica, cancellazione e movimenti di conto."""

    def list_transactions(
        self,
        user_id: str,
        portfolio_id: str,
        *,
        query: str | None = None,
        card_id: str | None = None,
        transaction_type: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> TransactionListResponse:
        self._load_real_portfolio(user_id, portfolio_id)
        rows = list_transactions(portfolio_id)
        results = [_to_transaction(row) for row in rows]
        from app.services.tax.accounting import portfolio_effects

        fiscal_events, _ = portfolio_effects(user_id, portfolio_id)
        fiscal_by_id = {e["id"]: e for e in fiscal_events}
        from app.schemas.fiscal_display import FiscalDisplayEvent

        for result in results:
            event = fiscal_by_id.get(result.id)
            result.fiscal = FiscalDisplayEvent.model_validate(event) if event else None
        from app.services.listing_history import original_listings

        origins = original_listings([result.id for result in results])
        for result in results:
            result.original_listing = origins.get(result.id)
        from app.services.ledger_filters import validate_period

        validate_period(date_from, date_to)
        needle = (query or "").strip().casefold()
        results = [
            t
            for t in results
            if (not card_id or t.card_id == card_id)
            and (not transaction_type or t.type == transaction_type)
            and (not date_from or t.trade_date >= date_from)
            and (not date_to or t.trade_date <= date_to)
            and (
                not needle
                or any(
                    needle in (value or "").casefold()
                    for value in (t.card_name, t.canonical_symbol, t.isin, t.note)
                )
            )
        ]
        results.reverse()  # le piu' recenti per prime nella UI
        return TransactionListResponse(results=results, total=len(results))

    def create_transaction(
        self,
        user_id: str,
        portfolio_id: str,
        payload: TransactionCreateRequest,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
        request_body: dict | None = None,
    ) -> Transaction:
        def mutate():
            portfolio = self._load_real_portfolio(user_id, portfolio_id)
            card = self._load_card(payload.card_id)
            data = self._prepare_transaction_data(payload.model_dump(mode="json"), card)
            candidate = list_transactions(portfolio_id)
            candidate.append(
                {**data, **card_metadata(card), "id": "__new__", "created_at": "9999"}
            )
            replay(candidate)
            created = insert_transaction(portfolio_id, data)
            self.rebuild_positions(user_id, portfolio)
            self._sync_movement(portfolio, created)
            return MutationResult(
                _to_transaction(created).model_dump(mode="json"),
                action=transaction_action(
                    user_id,
                    portfolio,
                    "insert",
                    None,
                    transaction_snapshot(created["id"]),
                ),
            )

        result = HistoryService().run_mutation(
            user_id,
            method="POST",
            path=f"/api/portfolios/{portfolio_id}/transactions",
            body=request_body
            if request_body is not None
            else payload.model_dump(mode="json", exclude_unset=True),
            authorize=lambda: HistoryService.authorize_mutation(user_id),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )
        return Transaction.model_validate(result.response)

    def update_transaction(
        self,
        user_id: str,
        portfolio_id: str,
        transaction_id: str,
        payload: TransactionUpdateRequest,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
        request_body: dict | None = None,
    ) -> Transaction:
        def mutate():
            portfolio = self._load_real_portfolio(user_id, portfolio_id)
            current = get_transaction(transaction_id, portfolio_id=portfolio_id)
            if current is None:
                raise NotFoundError("Operazione non trovata.")
            updates = payload.model_dump(mode="json", exclude_unset=True)
            # Prima di risolvere nuovamente FX o rigenerare timestamp/posizioni.
            if all(current.get(key) == value for key, value in updates.items()):
                return MutationResult(_to_transaction(current).model_dump(mode="json"))
            merged = {
                key: current.get(key) for key in TransactionCreateRequest.model_fields
            }
            merged.update(updates)
            card = self._load_card(str(merged["card_id"]))
            data = self._prepare_transaction_data(merged, card)
            if all(current.get(key) == value for key, value in data.items()):
                return MutationResult(_to_transaction(current).model_dump(mode="json"))
            before = transaction_snapshot(transaction_id)
            candidate = [
                {
                    **data,
                    **card_metadata(card),
                    "id": transaction_id,
                    "created_at": current["created_at"],
                }
                if row["id"] == transaction_id
                else row
                for row in list_transactions(portfolio_id)
            ]
            replay(candidate)
            updated = update_transaction(transaction_id, data)
            if updated is None:  # pragma: no cover - esistenza gia' verificata
                raise NotFoundError("Operazione non trovata.")
            self.rebuild_positions(user_id, portfolio)
            self._sync_movement(portfolio, updated)
            return MutationResult(
                _to_transaction(updated).model_dump(mode="json"),
                action=transaction_action(
                    user_id,
                    portfolio,
                    "update",
                    before,
                    transaction_snapshot(transaction_id),
                ),
            )

        result = HistoryService().run_mutation(
            user_id,
            method="PATCH",
            path=f"/api/portfolios/{portfolio_id}/transactions/{transaction_id}",
            body=request_body
            if request_body is not None
            else payload.model_dump(mode="json", exclude_unset=True),
            authorize=lambda: HistoryService.authorize_mutation(user_id),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )
        return Transaction.model_validate(result.response)

    def delete_transaction(
        self,
        user_id: str,
        portfolio_id: str,
        transaction_id: str,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
    ) -> None:
        def mutate():
            portfolio = self._load_real_portfolio(user_id, portfolio_id)
            current = get_transaction(transaction_id, portfolio_id=portfolio_id)
            if current is None:
                raise NotFoundError("Operazione non trovata.")
            before = transaction_snapshot(transaction_id)
            candidate = [
                row
                for row in list_transactions(portfolio_id)
                if row["id"] != transaction_id
            ]
            replay(candidate)
            action = transaction_action(user_id, portfolio, "delete", before, None)
            delete_transaction(transaction_id)
            self.rebuild_positions(user_id, portfolio)
            return MutationResult(None, status_code=204, action=action)

        HistoryService().run_mutation(
            user_id,
            method="DELETE",
            path=f"/api/portfolios/{portfolio_id}/transactions/{transaction_id}",
            body=None,
            authorize=lambda: HistoryService.authorize_mutation(user_id, delete=True),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )

    def _prepare_transaction_data(
        self,
        data: dict[str, Any],
        card: dict[str, Any],
    ) -> dict[str, Any]:
        """Normalizza i campi e calcola amount_eur (flusso di cassa firmato).

        Prezzo e importo del dividendo si inseriscono sempre nella valuta della
        scheda e passano per 'fx_rate'; commissioni e imposta hanno una valuta
        propria. E' l'unica regola da ricordare per capire tutte le formule qui
        sotto: cio' che riguarda il titolo e' in valuta del titolo, cio' che
        riguarda il broker e' dove lo addebita il broker.
        """
        transaction_type = str(data.get("type"))
        _reject_future_trade_date(str(data["trade_date"]))
        factor = price_factor(card.get("instrument_type"))
        card_currency = normalize_currency(card.get("currency")) or BASE_CURRENCY
        fx_rate = (
            1.0
            if transaction_type == "split"
            else _resolve_fx_rate(
                float(data.get("fx_rate") or 1),
                card.get("currency"),
                str(data["trade_date"]),
            )
        )

        fees = float(data.get("fees") or 0)
        tax = float(data.get("tax") or 0)
        fees_currency = _validate_money_currency(
            data.get("fees_currency"), card_currency, "Le commissioni"
        )
        tax_currency = _validate_money_currency(
            data.get("tax_currency"), card_currency, "L'imposta"
        )
        settlement = _settlement_currency(data, transaction_type, card_currency)
        if settlement != BASE_CURRENCY:
            # Un importo nullo non ha valuta da difendere: si allinea.
            fees_currency = settlement if not fees else fees_currency
            tax_currency = settlement if not tax else tax_currency
            if settlement not in (fees_currency, tax_currency) or (
                fees_currency != tax_currency
            ):
                raise RealPortfolioError(
                    f"L'operazione è regolata in {settlement}: commissioni e imposta "
                    f"vanno in {settlement}, come le addebita la sezione in valuta."
                )
        fees_eur = money_in_eur(fees, fees_currency, fx_rate)
        tax_eur = money_in_eur(tax, tax_currency, fx_rate)

        quantity = data.get("quantity")
        price = data.get("price")
        amount = data.get("amount")
        split_ratio = data.get("split_ratio")
        accrued = float(data.get("accrued_interest") or 0)
        if accrued < 0 and card.get("instrument_type") != "bond":
            raise RealPortfolioError(
                "Il rateo di regolamento negativo è ammesso soltanto sulle obbligazioni."
            )
        accrued_eur = accrued * fx_rate

        native = None  # il flusso nella valuta del titolo, per la sezione
        if transaction_type in PRICED_TYPES:
            if not quantity or not price:
                raise RealPortfolioError(
                    "Acquisti, vendite, rimborsi e trasferimenti richiedono "
                    "quantità e prezzo."
                )
            gross = float(quantity) * float(price) * factor * fx_rate
            # Il rateo muove la cassa solo dove non e' gia' dentro il prezzo. Su
            # un titolo quotato tel quel il corso lo comprende: sommarlo lo
            # conterebbe due volte, e a scorporarlo e' il carico (vedi replay).
            cash_accrued = 0.0 if _price_includes_accrued(card) else accrued_eur
            native_gross = float(quantity) * float(price) * factor
            native_accrued = 0.0 if _price_includes_accrued(card) else accrued
            if transaction_type in EXIT_TYPES:
                amount_eur = gross - fees_eur - tax_eur + cash_accrued
                native = native_gross - fees - tax + native_accrued
            else:
                native = -(native_gross + fees + tax + native_accrued)
                # L'acquisto e il trasferimento pesano uguale sul capitale investito:
                # il denaro l'hai messo tu, e per il trasferimento il costo di carico
                # e' quello storico che ti porti dietro dall'altro intermediario.
                # A differenziarli e' il conto, non il calcolo: un trasferimento non
                # genera un movimento di liquidita' (vedi _sync_movement).
                # L'imposta su un acquisto (la Tobin tax, per esempio) e' un costo
                # pagato insieme al prezzo, come le commissioni.
                amount_eur = -(gross + fees_eur + tax_eur + cash_accrued)
            amount = None
            split_ratio = None
        elif transaction_type == "dividend":
            if not amount:
                raise RealPortfolioError(
                    "Per dividendi e cedole serve l'importo lordo incassato."
                )
            amount_eur = float(amount) * fx_rate - fees_eur - tax_eur
            native = float(amount) - fees - tax
            quantity = None
            price = None
            split_ratio = None
            # Una cedola non ha rateo: il rateo e' la cedola in corso di
            # maturazione, e questa e' gia' staccata.
            accrued = 0.0
        elif transaction_type == "split":
            if not split_ratio or float(split_ratio) == 1:
                raise RealPortfolioError(
                    "Per uno split serve il rapporto: 4 per un frazionamento 4:1, "
                    "0,1 per un raggruppamento 1:10."
                )
            # Uno split non muove denaro e non ha commissioni: azzerarle qui evita
            # che un valore rimasto nel form entri nei conti da una porta di servizio.
            amount_eur = 0.0
            quantity = None
            price = None
            amount = None
            fees = tax = accrued = 0.0
            fees_currency = tax_currency = BASE_CURRENCY
        else:  # pragma: no cover - vincolato dal Literal pydantic
            raise RealPortfolioError("Tipo operazione non valido.")

        return {
            "card_id": str(data["card_id"]),
            "type": transaction_type,
            "trade_date": str(data["trade_date"]),
            "quantity": quantity,
            "price": price,
            "amount": amount,
            "split_ratio": split_ratio,
            "accrued_interest": accrued,
            "fees": fees,
            "fees_currency": fees_currency,
            "tax": tax,
            "tax_source": data.get("tax_source") or ("manual" if tax else "unknown"),
            "tax_currency": tax_currency,
            "fx_rate": fx_rate,
            "amount_eur": round(amount_eur, 2),
            "settlement_currency": settlement,
            "settlement_amount": round(native, 2)
            if settlement != BASE_CURRENCY and native is not None
            else None,
            # Il LIE c'è su vendite e proventi, la minus della banca solo sulle
            # vendite: altrove non hanno significato e si scartano.
            "taxable_share": _optional_float(data.get("taxable_share"))
            if transaction_type in EXIT_TYPES or transaction_type == "dividend"
            else None,
            "generated_loss": _optional_float(data.get("generated_loss"))
            if transaction_type in EXIT_TYPES
            else None,
            "note": data.get("note"),
        }

    def rebuild_positions(self, user_id: str, portfolio: dict[str, Any]) -> None:
        """Rimaterializza le posizioni correnti dalle operazioni."""
        states = replay(list_transactions(str(portfolio["id"]))).states
        positions = [
            (card_id, round(float(state["quantity"]), 8))
            for card_id, state in states.items()
            if float(state["quantity"]) > EPSILON
        ]
        replace_positions(str(portfolio["id"]), positions)

    def _sync_movement(
        self, portfolio: dict[str, Any], transaction: dict[str, Any]
    ) -> None:
        """Crea/aggiorna il movimento di conto derivato dall'operazione.

        Non tutte le operazioni toccano la liquidita' del conto collegato. Uno split
        non muove un euro. Un trasferimento in ingresso muove denaro che e' uscito da
        un altro conto, spesso anni prima: pesa sul capitale investito e sul TIR, ma
        addebitarlo su questo conto ne abbasserebbe il saldo di soldi che da qui non
        sono mai usciti. Nessuno dei due genera quindi un movimento.
        """
        existing = get_movement_by_transaction(str(transaction["id"]))
        account_id = portfolio.get("account_id")
        label = _MOVEMENT_LABELS.get(str(transaction["type"]))
        if not account_id or label is None:
            if existing is not None:
                delete_movement(str(existing["id"]))
            return

        target = settlement_account(
            str(account_id), transaction, str(portfolio.get("user_id"))
        )
        if settlement_currency(transaction) != BASE_CURRENCY:
            self._sync_section_movement(portfolio, transaction, existing, target, label)
            return
        is_dividend = transaction["type"] == "dividend"
        fx_rate = float(transaction.get("fx_rate") or 1)
        # La ritenuta viaggia col movimento, non solo con l'operazione: senza, la stessa
        # colonna 'tax' significherebbe "quanto ti hanno trattenuto" sugli interessi e
        # "zero" sui dividendi, e il lordo mostrato sul conto sarebbe falso per meta' delle
        # entrate finanziarie. Solo per i dividendi: l'imposta di una vendita e' sulla
        # plusvalenza, non una ritenuta sull'incasso, ed e' gia' dentro amount_eur.
        tax_eur = (
            money_in_eur(
                transaction.get("tax"), transaction.get("tax_currency"), fx_rate
            )
            if is_dividend
            else 0.0
        )
        data = {
            "account_id": str(account_id),
            "movement_date": str(transaction["trade_date"]),
            "amount": float(transaction["amount_eur"]),
            "tax": round(tax_eur, 2),
            "category": DIVIDEND_CATEGORY if is_dividend else INVESTMENT_CATEGORY,
            "description": f"{label} {transaction.get('card_name') or transaction['card_id']}"
            f" ({portfolio.get('name')})",
        }
        if existing is None:
            insert_movement(
                str(account_id),
                {**data, "transaction_id": str(transaction["id"])},
            )
        else:
            update_movement(
                str(existing["id"]),
                data,
                {
                    "account_id",
                    "movement_date",
                    "amount",
                    "tax",
                    "category",
                    "description",
                },
            )

    def _sync_section_movement(
        self,
        portfolio: dict[str, Any],
        transaction: dict[str, Any],
        existing: dict[str, Any] | None,
        target: dict[str, Any],
        label: str,
    ) -> None:
        """Il movimento sulla sezione in valuta: importo e ritenuta in quella
        valuta, che è anche la valuta di commissioni e imposta."""
        is_dividend = transaction["type"] == "dividend"
        data = {
            "account_id": str(target["id"]),
            "movement_date": str(transaction["trade_date"]),
            "amount": settled_cash(transaction),
            "tax": round(float(transaction.get("tax") or 0), 2) if is_dividend else 0.0,
            "category": DIVIDEND_CATEGORY if is_dividend else INVESTMENT_CATEGORY,
            "description": f"{label} {transaction.get('card_name') or transaction['card_id']}"
            f" ({portfolio.get('name')})",
        }
        if existing is None:
            insert_movement(
                str(target["id"]), {**data, "transaction_id": str(transaction["id"])}
            )
        else:
            update_movement(str(existing["id"]), data, set(data))

    def resync_movements(self, user_id: str, portfolio_id: str) -> None:
        """Riallinea tutti i movimenti derivati (es. dopo il cambio di conto)."""
        portfolio = self._load_real_portfolio(user_id, portfolio_id)
        # Tutto o niente: un riallineamento interrotto a meta' lascerebbe i
        # movimenti in uno stato peggiore di quello di partenza.
        with transaction():
            for row in list_transactions(portfolio_id):
                self._sync_movement(portfolio, row)


#: Le operazioni che diventano un movimento sul conto collegato, e come si chiamano
#: li' dentro. Chi manca (split, trasferimento) non tocca la liquidita'.
_MOVEMENT_LABELS = {
    "buy": "Acquisto",
    "sell": "Vendita",
    "redemption": "Rimborso",
    "dividend": "Dividendo/cedola",
}


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _to_transaction(row: dict[str, Any]) -> Transaction:
    """Riga del database -> operazione esposta dalla API, con commissioni e imposta
    gia' convertite: chi legge non deve rifare la conversione per far quadrare i
    numeri con il flusso."""
    fx_rate = float(row.get("fx_rate") or 1)
    return Transaction(
        **row,
        fees_eur=round(
            money_in_eur(row.get("fees"), row.get("fees_currency"), fx_rate), 2
        ),
        tax_eur=round(
            money_in_eur(row.get("tax"), row.get("tax_currency"), fx_rate), 2
        ),
        # Il rateo e' nella valuta del titolo: nessuna valuta propria da
        # interpretare, solo il cambio dell'operazione.
        accrued_interest_eur=round(
            float(row.get("accrued_interest") or 0) * fx_rate, 2
        ),
    )


def _settlement_currency(
    data: dict[str, Any], transaction_type: str, card_currency: str
) -> str:
    """In che valuta l'operazione muove la liquidità: euro, o la valuta del
    titolo sulla sezione in valuta del conto. Split e trasferimenti non muovono
    liquidità, e restano in euro."""
    settlement = normalize_currency(data.get("settlement_currency")) or BASE_CURRENCY
    if transaction_type in ("split", "transfer_in"):
        return BASE_CURRENCY
    if settlement not in {BASE_CURRENCY, card_currency}:
        raise RealPortfolioError(
            f"L'operazione si regola in euro o in {card_currency} (la valuta del "
            f"titolo), non in {settlement}."
        )
    return settlement


def _validate_money_currency(currency: Any, card_currency: str, label: str) -> str:
    """Un importo accessorio sta in euro o nella valuta del titolo: non c'e' una
    terza possibilita', e un cambio per una valuta che l'operazione non conosce
    non esiste."""
    normalized = normalize_currency(currency) or BASE_CURRENCY
    if normalized not in {BASE_CURRENCY, card_currency}:
        raise RealPortfolioError(
            f"{label} possono essere in euro o in {card_currency} (la valuta del "
            f"titolo), non in {normalized}."
        )
    return normalized


#: Scarto oltre il quale un cambio inserito non e' una differenza fra fonti ma un
#: errore: tipicamente il cambio inverso (1,08 dollari per euro invece di 0,926
#: euro per dollaro), che sposta il costo di circa il 17%. Lo spread di una banca
#: e qualche giorno di oscillazione restano ben sotto.
_FX_TOLERANCE = 0.1


def _resolve_fx_rate(fx_rate: float, currency: Any, trade_date: str) -> float:
    """Il cambio dell'operazione in valuta estera, in euro per un'unita'.

    Un cambio reale non e' mai esattamente 1: se l'utente ha lasciato 1 (il
    default), si prende il tasso in cache alla data, cosi' amount_eur e il capitale
    investito nella curva usano lo stesso cambio. Senza tasso in cache l'operazione
    non si salva: amount_eur e' scritto una volta sola, e un costo registrato a 1:1
    resterebbe sbagliato per sempre anche dopo aver scaricato i cambi.
    """
    normalized = normalize_currency(currency)
    if normalized is None or normalized == BASE_CURRENCY:
        return fx_rate
    day = date.fromisoformat(trade_date)
    rate = get_rate_on(normalized, day, day)
    if fx_rate == 1:
        if rate is None:
            raise RealPortfolioError(
                f"Nessun cambio {normalized}/EUR disponibile al {trade_date}: "
                "inserisci il cambio della contabile (euro per 1 "
                f"{normalized}) oppure aggiorna i cambi."
            )
        return rate
    if rate is not None and abs(fx_rate / rate - 1) > _FX_TOLERANCE:
        raise RealPortfolioError(
            f"Cambio {fx_rate:g} lontano da quello del {trade_date} ({rate:.4f} "
            f"euro per 1 {normalized}): il cambio va espresso in euro per 1 "
            f"{normalized}, non in {normalized} per euro."
        )
    return fx_rate


def _reject_future_trade_date(trade_date: str) -> None:
    """Un'operazione non si puo' essere eseguita domani.

    E' l'errore di battitura piu' comune quando si inserisce dello storico -- un
    anno sbagliato basta -- e non e' innocuo: la quantita' entra nel replay, la
    curva si allunga su giorni che non esistono, e i prezzi di quei giorni non
    li ha nessuno. Qui si rifiuta invece di avvisare perche' non c'e' una
    lettura legittima: cio' che non e' ancora accaduto non e' un'operazione, e
    per i versamenti programmati la app ha il piano di ingresso.
    """
    try:
        day = date.fromisoformat(trade_date)
    except ValueError:  # pragma: no cover - lo schema pydantic arriva prima
        raise RealPortfolioError("La data dell'operazione non e' valida.") from None
    today = date.today()
    if day > today:
        raise RealPortfolioError(
            f"L'operazione e' datata {day.isoformat()}, nel futuro: oggi e' "
            f"{today.isoformat()}. Correggi la data."
        )


def _price_includes_accrued(card_like: dict[str, Any]) -> bool:
    """Il corso quotato comprende gia' il rateo?

    'Corso secco' e 'tel quel' sono due convenzioni di quotazione, e la scheda di
    Borsa Italiana le dichiara titolo per titolo. Sul secco il rateo si paga in
    aggiunta al prezzo; sul tel quel e' dentro il prezzo, e va scorporato dal
    carico invece che sommato alla cassa. Quando non lo sappiamo si assume il
    corso secco: e' la convenzione della quasi totalita' dei titoli sul MOT, e
    l'unica che rende il rateo un numero da inserire.
    """
    return str(card_like.get("quotation_mode") or "") == "dirty"
