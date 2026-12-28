from __future__ import annotations

from uuid import uuid4

from pydantic import ValidationError

from app.core.application_warnings import diagnostic_warning
from app.db.accounts import (
    balance_points,
    count_linked_portfolios,
    count_transaction_movements,
    delete_account,
    delete_movement,
    first_negative_balance,
    get_account,
    get_movement,
    insert_account,
    insert_movement,
    list_accounts,
    list_movements,
    require_account,
    section_ids,
    update_account,
    update_movement,
)
from app.db.connection import transaction
from app.db.history_movements import movement_snapshot, transfer_snapshot
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountListResponse,
    AccountSummary,
    AccountUpdateRequest,
    BalanceHistoryResponse,
    BalancePoint,
    Movement,
    MovementCreateRequest,
    MovementListResponse,
    MovementUpdateRequest,
    TransferRequest,
    TransferResponse,
)
from app.services.categories import TRANSFER_CATEGORY as _TRANSFER_CATEGORY
from app.services.errors import NotFoundError, ServiceError
from app.services.fx import convert_to_eur
from app.services.history import HistoryService, MutationResult, record_external_change
from app.services.movement_history import movement_action, validate_movements


def _has_linked_portfolios(user_id: str, account_id: str) -> bool:
    from app.db.connection import get_connection

    with get_connection() as c:
        return (
            c.execute(
                "SELECT 1 FROM portfolios WHERE user_id=? AND account_id=? LIMIT 1",
                (user_id, account_id),
            ).fetchone()
            is not None
        )


class AccountError(ServiceError):
    pass


#: Ri-esportata: vive in services/categories.py insieme a tutte le altre, ma chi la
#: importava da qui continua a trovarla.
TRANSFER_CATEGORY = _TRANSFER_CATEGORY


def summarize_accounts(results: list[AccountSummary]) -> tuple[float, list[str]]:
    """Totale in euro e avvisi per un insieme di conti gia' con balance_eur.

    Estratto per riusarlo sia sul patrimonio (tutti i conti) sia su un gruppo
    (i soli conti collegati ai suoi portafogli).
    """
    warnings: list[str] = []
    missing = sorted({a.currency for a in results if a.balance_eur is None})
    if missing:
        warnings.append(
            diagnostic_warning(
                "accounts.tassi_di_cambio_mancanti_i.97f5eb",
                f"Tassi di cambio mancanti ({', '.join(missing)}): i conti in queste "
                "valute sono esclusi dal totale. Aggiorna i cambi.",
            )
        )
    total = round(
        sum(a.balance_eur or 0 for a in results if a.balance_eur is not None), 2
    )
    return total, warnings


def _credited_amount(
    payload: TransferRequest, source_currency: str, target_currency: str
) -> float:
    """Quanto entra nel conto di destinazione.

    Nella stessa valuta è l'importo uscito. Fra valute diverse è la conversione
    della banca, che solo la contabile conosce: si chiede, non si stima.
    """
    if source_currency == target_currency:
        if (
            payload.target_amount is not None
            and payload.target_amount != payload.amount
        ):
            raise AccountError(
                "I due conti sono nella stessa valuta: l'importo accreditato è "
                "quello addebitato."
            )
        return payload.amount
    if payload.target_amount is None:
        raise AccountError(
            f"Giroconto fra valute diverse ({source_currency} → {target_currency}): "
            f"indica anche l'importo accreditato in {target_currency}, quello "
            "applicato dalla banca."
        )
    return payload.target_amount


def _rate_text(rate: float) -> str:
    return f"{rate:.6f}".rstrip("0").rstrip(".").replace(".", ",")


class AccountService:
    def create(self, user_id: str, payload: AccountCreateRequest) -> AccountSummary:
        if not payload.name:
            raise AccountError("Il conto deve avere un nome.")
        with transaction():
            if payload.parent_account_id:
                self._check_new_section(user_id, payload)
            created = insert_account(user_id, payload.model_dump(mode="json"))
            result = AccountSummary(**created)
            record_external_change(user_id)
            return result

    def list(self, user_id: str) -> AccountListResponse:
        rows = list_accounts(user_id)
        results = [AccountSummary(**row) for row in rows]
        for account in results:
            account.balance_eur = convert_to_eur(account.balance, account.currency)
            if account.balance_eur is not None:
                account.balance_eur = round(account.balance_eur, 2)

        total_balance, warnings = summarize_accounts(results)
        return AccountListResponse(
            results=results,
            total=len(results),
            total_balance=total_balance,
            warnings=warnings,
        )

    def get(self, user_id: str, account_id: str) -> AccountSummary:
        payload = require_account(account_id, user_id=user_id)
        account = AccountSummary(**payload)
        # Il controvalore in euro lo popolava solo la 'list': nel dettaglio di un conto in
        # dollari mancava, e la pagina mostrava un saldo senza dire quanto valesse davvero.
        account.balance_eur = convert_to_eur(account.balance, account.currency)
        if account.balance_eur is not None:
            account.balance_eur = round(account.balance_eur, 2)
        return account

    def update(
        self,
        user_id: str,
        account_id: str,
        payload: AccountUpdateRequest,
    ) -> AccountSummary:
        fields_set = set(payload.model_fields_set)
        updates = payload.model_dump(mode="json", exclude_unset=True)
        if "name" in fields_set and not str(updates.get("name") or "").strip():
            raise AccountError("Il conto deve avere un nome.")
        with transaction():
            current = require_account(account_id, user_id=user_id)
            fields_set = {key for key in fields_set if current.get(key) != updates[key]}
            if not fields_set:
                return AccountSummary(**current)
            if "currency" in fields_set and current.get("parent_account_id"):
                raise AccountError(
                    "Una sezione resta nella sua valuta: per un'altra valuta aggiungi "
                    "una sezione al conto principale."
                )
            if "currency" in fields_set and any(
                get_account(section, user_id=user_id)["currency"] == updates["currency"]
                for section in section_ids(account_id)
            ):
                raise AccountError(
                    f"Il conto ha già una sezione in {updates['currency']}."
                )
            if "currency" in fields_set and _has_linked_portfolios(user_id, account_id):
                raise AccountError(
                    "Il conto ha portafogli collegati, che lo addebitano in euro: "
                    "scollegali prima di cambiarne la valuta."
                )
            updated = update_account(account_id, updates, fields_set, user_id=user_id)
            result = AccountSummary(**updated)
            record_external_change(user_id)
            return result

    def delete(self, user_id: str, account_id: str) -> None:
        with transaction():
            account = require_account(account_id, user_id=user_id)
            if section_ids(account_id):
                raise AccountError(
                    "Il conto ha sezioni in valuta: eliminale prima del conto principale."
                )
            if account.get("parent_account_id") and count_transaction_movements(
                account_id
            ):
                raise AccountError(
                    "La sezione ha movimenti di operazioni di portafoglio regolate in "
                    f"{account['currency']}: elimina o modifica prima quelle operazioni."
                )
            if count_linked_portfolios(account_id) > 0:
                raise AccountError(
                    "Il conto è collegato a uno o più portafogli reali: scollegali prima "
                    "di eliminarlo."
                )
            delete_account(account_id, user_id=user_id)
            record_external_change(user_id)

    @staticmethod
    def _check_new_section(user_id: str, payload: AccountCreateRequest) -> None:
        """Una sezione sta sotto un conto principale, in una valuta che il conto
        non ha ancora: un livello solo, una sezione per valuta."""
        parent = get_account(str(payload.parent_account_id), user_id=user_id)
        if parent is None:
            raise NotFoundError("Conto principale non trovato.")
        if parent.get("parent_account_id"):
            raise AccountError(
                "Una sezione si aggiunge al conto principale, non a un'altra sezione."
            )
        if payload.currency == parent["currency"]:
            raise AccountError(
                f"Il conto è già in {payload.currency}: la sezione serve per "
                "un'altra valuta."
            )
        for section in section_ids(str(parent["id"])):
            if get_account(section, user_id=user_id)["currency"] == payload.currency:
                raise AccountError(
                    f"Il conto ha già una sezione in {payload.currency}."
                )

    def list_movements(
        self,
        user_id: str,
        account_id: str,
        date_from: str | None = None,
        date_to: str | None = None,
        category: str | None = None,
        limit: int = 100,
        offset: int = 0,
        query: str | None = None,
        origin: str | None = None,
    ) -> MovementListResponse:
        account = require_account(account_id, user_id=user_id)
        from app.services.ledger_filters import validate_period

        validate_period(date_from, date_to)
        rows, total = list_movements(
            account_id,
            date_from=date_from,
            date_to=date_to,
            category=category,
            query=query,
            origin=origin,
            limit=limit,
            offset=offset,
        )
        return MovementListResponse(
            results=[Movement(**row) for row in rows],
            total=total,
            balance=float(account["balance"]),
            first_negative=first_negative_balance(account_id),
        )

    def balance_history(
        self, user_id: str, account_id: str, date_from: str | None = None
    ) -> BalanceHistoryResponse:
        account = require_account(account_id, user_id=user_id)
        return BalanceHistoryResponse(
            currency=account.get("currency") or "EUR",
            points=[
                BalancePoint(**point) for point in balance_points(account_id, date_from)
            ],
        )

    def create_movement(
        self,
        user_id: str,
        account_id: str,
        payload: MovementCreateRequest,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
        request_body: dict | None = None,
    ) -> Movement:
        def mutate():
            if get_account(account_id, user_id=user_id) is None:
                raise NotFoundError("Conto non trovato.")
            created = insert_movement(account_id, payload.model_dump(mode="json"))
            return MutationResult(
                Movement(**created).model_dump(mode="json"),
                action=movement_action(
                    user_id,
                    "movement",
                    "insert",
                    None,
                    movement_snapshot(created["id"]),
                ),
            )

        result = HistoryService().run_mutation(
            user_id,
            method="POST",
            path=f"/api/accounts/{account_id}/movements",
            body=request_body
            if request_body is not None
            else payload.model_dump(mode="json", exclude_unset=True),
            authorize=lambda: HistoryService.authorize_mutation(user_id),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )
        return Movement.model_validate(result.response)

    def update_movement(
        self,
        user_id: str,
        account_id: str,
        movement_id: str,
        payload: MovementUpdateRequest,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
        request_body: dict | None = None,
    ) -> Movement:
        def mutate():
            movement = self._owned_movement(user_id, account_id, movement_id)
            self._reject_nonmanual(movement)
            updates = payload.model_dump(mode="json", exclude_unset=True)
            fields_set = {
                key for key, value in updates.items() if movement.get(key) != value
            }
            if not fields_set:
                return MutationResult(Movement(**movement).model_dump(mode="json"))
            # PATCH ammette null nei campi opzionali, ma data/importo/imposta
            # del record completo devono sempre essere validi.
            try:
                MovementCreateRequest.model_validate({**movement, **updates})
            except ValidationError as error:
                raise AccountError(
                    "Data, importo o imposta del movimento non validi."
                ) from error
            before = movement_snapshot(movement_id)
            updated = update_movement(movement_id, updates, fields_set)
            return MutationResult(
                Movement(**updated).model_dump(mode="json"),
                action=movement_action(
                    user_id,
                    "movement",
                    "update",
                    before,
                    movement_snapshot(movement_id),
                ),
            )

        result = HistoryService().run_mutation(
            user_id,
            method="PATCH",
            path=f"/api/accounts/{account_id}/movements/{movement_id}",
            body=request_body
            if request_body is not None
            else payload.model_dump(mode="json", exclude_unset=True),
            authorize=lambda: HistoryService.authorize_mutation(user_id),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )
        return Movement.model_validate(result.response)

    def delete_movement(
        self,
        user_id: str,
        account_id: str,
        movement_id: str,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
    ) -> None:
        def mutate():
            movement = self._owned_movement(user_id, account_id, movement_id)
            self._reject_nonmanual(movement)
            before = movement_snapshot(movement_id)
            action = movement_action(user_id, "movement", "delete", before, None)
            delete_movement(movement_id)
            return MutationResult(None, status_code=204, action=action)

        HistoryService().run_mutation(
            user_id,
            method="DELETE",
            path=f"/api/accounts/{account_id}/movements/{movement_id}",
            body=None,
            authorize=lambda: HistoryService.authorize_mutation(user_id, delete=True),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )

    def transfer(
        self,
        user_id: str,
        payload: TransferRequest,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
        request_body: dict | None = None,
    ) -> TransferResponse:
        def mutate():
            if payload.from_account_id == payload.to_account_id:
                raise AccountError("Il giroconto richiede due conti diversi.")
            source = get_account(payload.from_account_id, user_id=user_id)
            target = get_account(payload.to_account_id, user_id=user_id)
            if source is None or target is None:
                raise NotFoundError("Conto non trovato.")
            source_currency = str(source.get("currency") or "EUR")
            target_currency = str(target.get("currency") or "EUR")
            credited = _credited_amount(payload, source_currency, target_currency)
            transfer_group = str(uuid4())
            default = f"Giroconto {source['name']} → {target['name']}"
            if source_currency != target_currency:
                # Il cambio effettivo della banca, spread compreso: 1 di origine
                # vale tanto di destinazione.
                rate = credited / payload.amount
                default = (
                    f"Cambio {source_currency} → {target_currency} "
                    f"{source['name']} → {target['name']} "
                    f"(1 {source_currency} = {_rate_text(rate)} {target_currency})"
                )
            data = {
                "movement_date": payload.movement_date.isoformat(),
                "category": TRANSFER_CATEGORY,
                "description": payload.description or default,
                "transfer_group": transfer_group,
            }
            outgoing = insert_movement(
                payload.from_account_id, {**data, "amount": -payload.amount}
            )
            incoming = insert_movement(
                payload.to_account_id, {**data, "amount": credited}
            )
            return MutationResult(
                TransferResponse(
                    transfer_group=transfer_group,
                    movements=[Movement(**outgoing), Movement(**incoming)],
                ).model_dump(mode="json"),
                action=movement_action(
                    user_id,
                    "transfer",
                    "insert",
                    None,
                    transfer_snapshot(transfer_group),
                ),
            )

        result = HistoryService().run_mutation(
            user_id,
            method="POST",
            path="/api/accounts/transfers",
            body=request_body
            if request_body is not None
            else payload.model_dump(mode="json", exclude_unset=True),
            authorize=lambda: HistoryService.authorize_mutation(user_id),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )
        return TransferResponse.model_validate(result.response)

    def delete_transfer(
        self,
        user_id: str,
        transfer_group: str,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
    ) -> None:
        def mutate():
            movements = transfer_snapshot(transfer_group)
            if not movements:
                raise NotFoundError("Giroconto non trovato.")
            for movement in movements:
                if get_account(movement["account_id"], user_id=user_id) is None:
                    raise NotFoundError("Giroconto non trovato.")
            action = movement_action(user_id, "transfer", "delete", movements, None)
            validate_movements(
                movements,
                transfer=True,
                same_currency=len(
                    {row["currency"] for row in action.dependencies.values()}
                )
                == 1,
            )
            for movement in movements:
                delete_movement(movement["id"])
            return MutationResult(None, status_code=204, action=action)

        HistoryService().run_mutation(
            user_id,
            method="DELETE",
            path=f"/api/accounts/transfers/{transfer_group}",
            body=None,
            authorize=lambda: HistoryService.authorize_mutation(user_id, delete=True),
            mutate=mutate,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )

    @classmethod
    def _reject_nonmanual(cls, movement: dict) -> None:
        cls._reject_derived(movement)
        if movement.get("transfer_group"):
            raise AccountError(
                "I movimenti di giroconto vanno gestiti insieme: elimina il giroconto "
                "e registralo nuovamente per modificarlo."
            )

    def _owned_movement(self, user_id: str, account_id: str, movement_id: str) -> dict:
        if get_account(account_id, user_id=user_id) is None:
            raise NotFoundError("Conto non trovato.")
        movement = get_movement(movement_id, account_id=account_id)
        if movement is None:
            raise NotFoundError("Movimento non trovato.")
        return movement

    @staticmethod
    def _reject_derived(movement: dict) -> None:
        if movement.get("tax_settlement_id"):
            raise AccountError(
                "Questo addebito è generato dalla fiscalità: apri la liquidazione per correggerlo o ripristinare il calcolo automatico."
            )
        if movement.get("transaction_id"):
            raise AccountError(
                "Questo movimento è generato da un'operazione di portafoglio: "
                "modifica o elimina l'operazione corrispondente."
            )
