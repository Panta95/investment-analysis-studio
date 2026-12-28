"""Compose domain routers; authentication belongs to each data router."""

from fastapi import APIRouter

from app.api.accounts import router as accounts_router
from app.api.crypto import router as crypto_router
from app.api.health import router as public_router
from app.api.instruments import router as instruments_router
from app.api.market import router as market_router
from app.api.portfolios import router as portfolios_router
from app.api.wealth import router as wealth_router

__all__ = ["public_router", "router"]

router = APIRouter()
for domain in (
    instruments_router,
    portfolios_router,
    wealth_router,
    accounts_router,
    market_router,
    crypto_router,
):
    router.include_router(domain)
