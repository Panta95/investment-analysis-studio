from __future__ import annotations

from app.db.watchlists import delete_watchlist, list_watchlists, upsert_watchlist
from app.schemas.watchlist import Watchlist, WatchlistListResponse, WatchlistSaveRequest
from app.services.errors import NotFoundError


class WatchlistService:
    def save(self, user_id: str, payload: WatchlistSaveRequest) -> Watchlist:
        saved = upsert_watchlist(user_id, payload.name, payload.payload)
        return Watchlist(**saved)

    def list(self, user_id: str) -> WatchlistListResponse:
        rows = list_watchlists(user_id)
        return WatchlistListResponse(
            results=[Watchlist(**row) for row in rows],
            total=len(rows),
        )

    def delete(self, user_id: str, watchlist_id: str) -> None:
        if not delete_watchlist(user_id, watchlist_id):
            raise NotFoundError("Watchlist non trovata.")
