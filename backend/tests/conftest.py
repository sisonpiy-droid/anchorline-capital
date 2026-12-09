"""Shared pytest fixtures for Anchorline Capital tests."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from anchorline.api.main import create_app
from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import Settings
from anchorline.db.seed import seed_initial_state
from anchorline.db.session import DatabaseManager
from anchorline.domain.schemas import (
    EventCategory,
    MarketSnapshot,
    OrderProposal,
    OrderSide,
    PortfolioState,
)


@pytest.fixture()
def db_manager(tmp_path: Path) -> Iterator[DatabaseManager]:
    db_file = tmp_path / "anchorline_test.db"
    mgr = DatabaseManager(f"sqlite:///{db_file.as_posix()}")
    mgr.create_all()
    with mgr.session() as db:
        seed_initial_state(db, initial_capital_usd=100_000.00)
    yield mgr
    mgr.dispose()


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "anchorline_api_test.db"
    return Settings(
        anchorline_mode="PAPER",
        database_url=f"sqlite:///{db_file.as_posix()}",
        alpaca_base_url="https://paper-api.alpaca.markets",
        pilot_start_date=date(2026, 12, 14),
        pilot_end_date=date(2026, 12, 18),
    )


@pytest.fixture()
def api_client(test_settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def base_rules() -> PilotRules:
    return PilotRules()


@pytest.fixture()
def sample_portfolio() -> PortfolioState:
    return PortfolioState(
        as_of=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
        equity_cents=10_000_000,   # $100,000.00
        cash_cents=10_000_000,     # $100,000.00
    )


@pytest.fixture()
def sample_market() -> MarketSnapshot:
    return MarketSnapshot(
        symbol="MSFT",
        last_price_cents=42_000,   # $420.00
        quote_timestamp=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
        intraday_change_pct=Decimal("2.1"),
        relative_volume=Decimal("1.9"),
        avg_daily_volume_usd=Decimal("8500000000"),
        market_cap_usd=Decimal("3100000000000"),
        atr_pct=Decimal("1.6"),
        spread_bps=Decimal("1.5"),
        market_confirmation_score=Decimal("82.0"),
    )


@pytest.fixture()
def sample_buy_proposal() -> OrderProposal:
    return OrderProposal(
        idempotency_key="buy-msft-evt-001",
        thesis_id="thesis-001",
        news_event_id="news-001",
        symbol="MSFT",
        sector="Technology",
        side=OrderSide.BUY,
        requested_notional_cents=900_000,  # $9,000.00
        conviction_score=Decimal("81.5"),
        source_key="sec_edgar_8k",
        source_credibility=Decimal("0.90"),
        event_category=EventCategory.MAJOR_CONTRACT,
        written_rationale=(
            "SEC Form 8-K discloses a multi-year $4.2B federal cloud infrastructure award with "
            "immediate backlog expansion. Bear case: margin dilution from hardware ramp; "
            "exit strictly at +3.75% target, -2.25% stop, or within 3 trading days."
        ),
        supporting_urls=["https://www.sec.gov/Archives/edgar/data/789019/000078901926000001/msft-8k.htm"],
        all_supporting_urls_verified=True,
        suggested_stop_loss_pct=Decimal("2.25"),
        suggested_take_profit_pct=Decimal("3.75"),
        expected_holding_days=2,
    )
