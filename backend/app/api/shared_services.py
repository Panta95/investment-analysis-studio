"""Service instances shared by several HTTP domains."""

from app.services.exports import ExportService
from app.services.portfolio_history import PortfolioHistoryService
from app.services.real_portfolios import RealPortfolioService

real_portfolio_service = RealPortfolioService()
portfolio_history_service = PortfolioHistoryService()
export_service = ExportService()
