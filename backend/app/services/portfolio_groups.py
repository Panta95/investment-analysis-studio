"""Gruppi di portafogli: definire un sottoinsieme e vederlo aggregato.

Un gruppo referenzia dei portafogli reali (relazione piatta, nessun annidamento).
Le viste aggregate riusano il motore del patrimonio ristretto ai membri e ai conti
a essi collegati.
"""

from __future__ import annotations

from datetime import date

from app.db.accounts import section_ids
from app.db.portfolio_groups import (
    delete_group,
    get_group,
    get_group_member_ids,
    insert_group,
    list_groups,
    set_group_members,
    update_group,
)
from app.db.portfolios import get_portfolio
from app.schemas.portfolio import PortfolioComposition
from app.schemas.portfolio_group import (
    PortfolioGroup,
    PortfolioGroupCreate,
    PortfolioGroupListResponse,
    PortfolioGroupUpdate,
)
from app.schemas.transactions import PortfolioHistory, WealthOverview
from app.services.errors import NotFoundError, ServiceError
from app.services.portfolio_history import PortfolioHistoryService
from app.services.portfolios import PortfolioService
from app.services.real_portfolios import RealPortfolioService


class PortfolioGroupError(ServiceError):
    pass


class PortfolioGroupService:
    def __init__(self) -> None:
        self.real_portfolios = RealPortfolioService()
        self.history_service = PortfolioHistoryService()
        self.portfolios = PortfolioService()

    # -- CRUD ----------------------------------------------------------

    def create(self, user_id: str, payload: PortfolioGroupCreate) -> PortfolioGroup:
        members = self._validate_members(user_id, payload.portfolio_ids)
        group_id = insert_group(user_id, payload.name, payload.description)
        if members:
            set_group_members(group_id, members)
        return self.get(user_id, group_id)

    def list(self, user_id: str) -> PortfolioGroupListResponse:
        rows = list_groups(user_id)
        results = [
            PortfolioGroup(
                id=str(row["id"]),
                name=str(row["name"]),
                description=row.get("description"),
                member_ids=get_group_member_ids(str(row["id"])),
                member_count=int(row["member_count"]),
            )
            for row in rows
        ]
        return PortfolioGroupListResponse(results=results, total=len(results))

    def get(self, user_id: str, group_id: str) -> PortfolioGroup:
        group = self._load(user_id, group_id)
        member_ids = get_group_member_ids(group_id)
        return PortfolioGroup(
            id=str(group["id"]),
            name=str(group["name"]),
            description=group.get("description"),
            member_ids=member_ids,
            member_count=len(member_ids),
        )

    def update(
        self, user_id: str, group_id: str, payload: PortfolioGroupUpdate
    ) -> PortfolioGroup:
        self._load(user_id, group_id)
        update_group(group_id, user_id, payload.name, payload.description)
        if payload.portfolio_ids is not None:
            members = self._validate_members(user_id, payload.portfolio_ids)
            set_group_members(group_id, members)
        return self.get(user_id, group_id)

    def delete(self, user_id: str, group_id: str) -> None:
        if not delete_group(group_id, user_id):
            raise NotFoundError("Gruppo non trovato.")

    # -- Viste aggregate ----------------------------------------------

    def overview(
        self, user_id: str, group_id: str, include_accounts: bool = True
    ) -> WealthOverview:
        self._load(user_id, group_id)
        return self.real_portfolios.group_overview(
            user_id, get_group_member_ids(group_id), include_accounts=include_accounts
        )

    def history(
        self,
        user_id: str,
        group_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        benchmark_card_id: str | None = None,
        benchmark_portfolio_id: str | None = None,
        include_accounts: bool = True,
    ) -> PortfolioHistory:
        group = self._load(user_id, group_id)
        member_ids = get_group_member_ids(group_id)
        account_ids = self._linked_account_ids(user_id, member_ids)
        result = self.history_service.build_wealth(
            user_id,
            start_date,
            end_date,
            portfolio_ids=member_ids,
            account_ids=account_ids,
            benchmark_card_id=benchmark_card_id,
            benchmark_portfolio_id=benchmark_portfolio_id,
            include_accounts=include_accounts,
        )
        result.name = str(group["name"])
        return result

    def composition(self, user_id: str, group_id: str) -> PortfolioComposition:
        self._load(user_id, group_id)
        member_ids = get_group_member_ids(group_id)
        return self.portfolios.aggregate_composition(user_id, member_ids)

    # -- interni -------------------------------------------------------

    def _load(self, user_id: str, group_id: str) -> dict:
        group = get_group(group_id, user_id)
        if group is None:
            raise NotFoundError("Gruppo non trovato.")
        return group

    def _validate_members(self, user_id: str, portfolio_ids: list[str]) -> list[str]:
        """Solo portafogli reali dell'utente: il totale con valore e liquidita'
        presuppone posizioni reali. Deduplica preservando l'ordine."""
        seen: list[str] = []
        for portfolio_id in portfolio_ids:
            if portfolio_id in seen:
                continue
            portfolio = get_portfolio(portfolio_id, user_id=user_id)
            if portfolio is None:
                raise NotFoundError(f"Portafoglio non trovato: {portfolio_id}.")
            if str(portfolio.get("kind")) != "real":
                raise PortfolioGroupError(
                    "Un gruppo puo' contenere solo portafogli reali."
                )
            seen.append(portfolio_id)
        return seen

    def _linked_account_ids(self, user_id: str, portfolio_ids: list[str]) -> list[str]:
        account_ids: list[str] = []
        for portfolio_id in portfolio_ids:
            portfolio = get_portfolio(portfolio_id, user_id=user_id)
            if portfolio and portfolio.get("account_id"):
                account_id = str(portfolio["account_id"])
                for linked in (account_id, *section_ids(account_id)):
                    if linked not in account_ids:
                        account_ids.append(linked)
        return account_ids
