"""Le persone gestite in breve: patrimonio, conti, portafogli e Piano.

Serve alle card di Utenti e profili. Il patrimonio e' quello della
Panoramica della persona (liquidita' dei conti piu' portafogli reali), per
non dare due numeri diversi alla stessa domanda.
"""

from __future__ import annotations

from typing import Protocol

from app.db.connection import get_connection
from app.db.users import list_managed_profiles
from app.schemas.auth import (
    ManagedProfileOverview,
    ManagedProfileOverviewResponse,
    UserPublic,
)
from app.schemas.transactions import WealthOverview


class _WealthSource(Protocol):
    def overview(
        self, user_id: str, include_accounts: bool = True
    ) -> WealthOverview: ...


def managed_profiles_overview(
    manager: UserPublic, wealth: _WealthSource
) -> ManagedProfileOverviewResponse:
    results: list[ManagedProfileOverview] = []
    for profile in list_managed_profiles(manager.id):
        overview = wealth.overview(str(profile["id"]))
        state_count, last_as_of = _states(str(profile["id"]))
        results.append(
            ManagedProfileOverview(
                profile=UserPublic(**profile),
                total_wealth=overview.total_wealth,
                account_count=len(overview.accounts),
                portfolio_count=len(overview.portfolios),
                state_count=state_count,
                last_state_as_of=last_as_of,
            )
        )
    return ManagedProfileOverviewResponse(results=results, total=len(results))


def _states(user_id: str) -> tuple[int, str | None]:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS n, MAX(as_of) AS last FROM portfolio_states"
            " WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return int(row["n"] or 0), row["last"]
