"""Tests for Agent 11 Bayesian Source Learning Engine & Full 5-Day Pilot Simulation."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from anchorline.config.settings import Settings
from anchorline.db.models import (
    NewsEventRow,
    NewsSourceRow,
    PositionRow,
    SourceLearningEventRow,
    TradeThesisRow,
)
from anchorline.db.session import DatabaseManager
from anchorline.execution.simulator import run_five_day_pilot_simulation
from anchorline.learning.engine import PerformanceLearningEngine


def _insert_closed_position(
    db,
    *,
    source_row: NewsSourceRow,
    symbol: str,
    return_bps: int,
    idx: int,
) -> None:
    now = datetime(2026, 12, 15, 16, idx, tzinfo=UTC)
    ev = NewsEventRow(
        source_id=source_row.id,
        dedup_hash=f"hash-{source_row.source_key}-{idx}-{symbol}",
        canonical_url=f"https://example.com/{symbol}/{idx}",
        url_verified=True,
        http_status=200,
        headline=f"{symbol} news {idx}",
        summary="summary",
        published_at=now,
        primary_ticker=symbol,
        tickers_json=[symbol],
        sector="Technology",
        event_category="EARNINGS_SURPRISE",
        verification_status="VERIFIED",
        novelty_score=Decimal("80"),
    )
    db.add(ev)
    db.flush()
    th = TradeThesisRow(
        news_event_id=ev.id,
        symbol=symbol,
        sector="Technology",
        direction="LONG",
        event_category="EARNINGS_SURPRISE",
        composite_conviction=Decimal("80"),
        suggested_entry_cents=10_000,
        stop_loss_cents=9_750,
        take_profit_cents=10_400,
        max_exit_trading_date=date(2026, 12, 17),
        written_rationale="x" * 100,
        supporting_links_json=[{"url": ev.canonical_url, "verified": True}],
        status="EXECUTED",
    )
    db.add(th)
    db.flush()
    exit_px = int(10_000 * (1 + return_bps / 10_000))
    pnl = (exit_px - 10_000) * 50
    db.add(
        PositionRow(
            symbol=symbol,
            sector="Technology",
            status="CLOSED",
            entry_thesis_id=th.id,
            primary_source_id=source_row.id,
            event_category="EARNINGS_SURPRISE",
            qty=Decimal(50),
            avg_entry_price_cents=10_000,
            current_price_cents=exit_px,
            peak_price_cents=max(10_000, exit_px),
            stop_loss_cents=9_750,
            take_profit_cents=10_400,
            avg_exit_price_cents=exit_px,
            realized_pnl_cents=pnl,
            realized_return_bps=return_bps,
            entry_trading_date=date(2026, 12, 14),
            max_exit_trading_date=date(2026, 12, 16),
            opened_at=now,
            closed_at=now,
            exit_reason="STOP_LOSS" if return_bps < 0 else "TAKE_PROFIT",
            trading_days_held=1,
            learning_processed=False,
        )
    )
    db.flush()


def test_bayesian_source_learning_penalizes_repeated_losses_and_respects_small_sample_damping(
    db_manager: DatabaseManager,
) -> None:
    with db_manager.session() as db:
        yahoo = db.execute(
            select(NewsSourceRow).where(NewsSourceRow.source_key == "yahoo_finance")
        ).scalar_one()
        sec = db.execute(
            select(NewsSourceRow).where(NewsSourceRow.source_key == "sec_edgar_8k")
        ).scalar_one()

        initial_yahoo = float(yahoo.credibility_score)
        initial_sec = float(sec.credibility_score)

        # Single loss on yahoo must NOT knee-jerk ban it (small-sample damping)
        _insert_closed_position(db, source_row=yahoo, symbol="INTC", return_bps=-250, idx=1)
        PerformanceLearningEngine.process_closed_positions(db)
        assert yahoo.status == "ACTIVE"
        assert float(yahoo.credibility_score) < initial_yahoo
        assert float(yahoo.credibility_score) > 0.45  # Prior prevents wild single-trade drop

        # Repeated losses (5 total losing trades) must steadily erode credibility into PROBATION/BLOCKED
        for i in range(2, 7):
            _insert_closed_position(db, source_row=yahoo, symbol=f"BAD{i}", return_bps=-300, idx=i)
        summary = PerformanceLearningEngine.process_closed_positions(db)
        assert summary.positions_processed == 5
        assert float(yahoo.credibility_score) < 0.40
        assert yahoo.status in {"PROBATION", "BLOCKED"}

        # Consistent winners on SEC EDGAR raise credibility
        for i in range(1, 5):
            _insert_closed_position(db, source_row=sec, symbol=f"WIN{i}", return_bps=+380, idx=10 + i)
        PerformanceLearningEngine.process_closed_positions(db)
        assert float(sec.credibility_score) > initial_sec
        assert sec.status == "ACTIVE"

        # Verify transparent historical ledger recorded all 10 adjustments
        events = list(db.execute(select(SourceLearningEventRow)).scalars())
        assert len(events) == 10


@pytest.mark.asyncio
async def test_five_day_pilot_simulation_hits_20_plus_trades_zero_rule_breaches_and_learns(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    with db_manager.session() as db:
        initial_yahoo_cred = float(
            db.execute(
                select(NewsSourceRow.credibility_score).where(
                    NewsSourceRow.source_key == "yahoo_finance"
                )
            ).scalar_one()
        )
        initial_sec_cred = float(
            db.execute(
                select(NewsSourceRow.credibility_score).where(
                    NewsSourceRow.source_key == "sec_edgar_8k"
                )
            ).scalar_one()
        )

        report = await run_five_day_pilot_simulation(db, test_settings)

        # Core PDF pilot requirements verified across all 5 trading days:
        assert report.completed_trades >= 20, f"Expected >=20 completed trades, got {report.completed_trades}"
        assert report.open_positions_at_end == 0  # Clean pilot-end closeout
        assert report.max_single_position_pct <= 10.0
        assert report.min_cash_usd > 0.0  # Never ran out of cash
        assert report.max_days_held <= 3  # Strictly <= 3 trading days
        assert report.audit_chain_verified is True
        assert report.final_equity_usd > 100_000.0  # Grew the $100k portfolio!

        # Verify Day 3 Karthik Energy block prevented XOM from being traded!
        xom_positions = list(
            db.execute(select(PositionRow).where(PositionRow.symbol == "XOM")).scalars()
        )
        assert xom_positions == []

        # Verify Bayesian learning downgraded noisy yahoo_finance & rewarded sec_edgar_8k!
        assert report.source_credibilities["yahoo_finance"] < initial_yahoo_cred
        assert report.source_credibilities["sec_edgar_8k"] > initial_sec_cred
