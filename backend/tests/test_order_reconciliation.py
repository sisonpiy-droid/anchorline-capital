"""Regression: a real Alpaca market order is pending_new at submit; the fill must be synced later."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select

from anchorline.config.settings import Settings
from anchorline.db.models import NewsEventRow, NewsSourceRow, OrderRow, PositionRow, TradeThesisRow
from anchorline.execution.lifecycle import ExecutionLifecycleEngine


class PendingThenFilledBroker:
    def __init__(self) -> None:
        self.status = "pending_new"

    async def get_order_by_client_id(self, cid: str):
        done = self.status == "filled"
        return {
            "status": self.status,
            "filled_qty": "32" if done else "0",
            "filled_avg_price": "156.49" if done else None,
            "filled_at": "2026-12-14T16:08:00Z" if done else None,
        }


def test_pending_buy_becomes_position_when_filled(db_manager):
    now = datetime(2026, 12, 14, 16, 10, tzinfo=UTC)
    with db_manager.session() as db:
        src = db.execute(select(NewsSourceRow)).scalars().first()
        ev = NewsEventRow(
            source_id=src.id, dedup_hash="h1", canonical_url="https://e.com/a", url_verified=True,
            headline="h", published_at=now, primary_ticker="MRVL", verification_status="VERIFIED",
        )
        db.add(ev)
        db.flush()
        th = TradeThesisRow(
            news_event_id=ev.id, symbol="MRVL", sector="Technology", event_category="OTHER",
            composite_conviction=Decimal("70"), suggested_entry_cents=15626, stop_loss_cents=15275,
            take_profit_cents=16211, max_exit_trading_date=date(2026, 12, 16),
            written_rationale="r", status="EXECUTED",
        )
        db.add(th)
        db.flush()
        db.add(OrderRow(
            idempotency_key="buy-mrvl-x", alpaca_order_id="a1", thesis_id=th.id, symbol="MRVL",
            side="BUY", qty=Decimal(32), requested_notional_cents=500032, status="PENDING_NEW",
            filled_qty=Decimal(0), execution_env="ALPACA_PAPER", submitted_at=now,
        ))
        db.flush()
        eng = ExecutionLifecycleEngine(Settings())
        broker = PendingThenFilledBroker()
        assert asyncio.run(eng.reconcile_pending_orders(db, broker=broker, now_utc=now)) == 0
        assert db.execute(select(PositionRow)).scalars().first() is None
        broker.status = "filled"
        assert asyncio.run(eng.reconcile_pending_orders(db, broker=broker, now_utc=now)) == 1
        pos = db.execute(select(PositionRow)).scalars().one()
        assert pos.status == "OPEN" and pos.qty == 32 and pos.avg_entry_price_cents == 15649
        assert pos.entry_trading_date == date(2026, 12, 14)
        order = db.execute(select(OrderRow)).scalars().one()
        assert order.status == "FILLED" and order.position_id == pos.id


def test_pending_sell_closes_position_when_filled(db_manager):
    now = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
    with db_manager.session() as db:
        src = db.execute(select(NewsSourceRow)).scalars().first()
        ev = NewsEventRow(
            source_id=src.id, dedup_hash="h2", canonical_url="https://e.com/b", url_verified=True,
            headline="h", published_at=now, primary_ticker="MRVL", verification_status="VERIFIED",
        )
        db.add(ev)
        db.flush()
        th = TradeThesisRow(
            news_event_id=ev.id, symbol="MRVL", sector="Technology", event_category="OTHER",
            composite_conviction=Decimal("70"), suggested_entry_cents=15649, stop_loss_cents=15275,
            take_profit_cents=16211, max_exit_trading_date=date(2026, 12, 16),
            written_rationale="r", status="EXECUTED",
        )
        db.add(th)
        db.flush()
        pos = PositionRow(
            symbol="MRVL", sector="Technology", status="OPEN", entry_thesis_id=th.id,
            primary_source_id=src.id, event_category="OTHER", qty=Decimal(32),
            avg_entry_price_cents=15649, current_price_cents=15649, peak_price_cents=15649,
            stop_loss_cents=15275, take_profit_cents=16211, unrealized_pnl_cents=0,
            realized_pnl_cents=0, entry_trading_date=date(2026, 12, 14),
            max_exit_trading_date=date(2026, 12, 16), opened_at=now, trading_days_held=3,
            data_source="ALPACA_PAPER",
        )
        db.add(pos)
        db.flush()
        pos.exit_reason = "MAX_HOLD"
        db.add(OrderRow(
            idempotency_key="sell-x", alpaca_order_id="a2", thesis_id=th.id, position_id=pos.id,
            symbol="MRVL", side="SELL", qty=Decimal(32), requested_notional_cents=500000,
            status="PENDING_NEW", filled_qty=Decimal(0), execution_env="ALPACA_PAPER", submitted_at=now,
        ))
        db.flush()
        broker = PendingThenFilledBroker()
        broker.status = "filled"
        eng = ExecutionLifecycleEngine(Settings())
        assert asyncio.run(eng.reconcile_pending_orders(db, broker=broker, now_utc=now)) == 1
        assert pos.status == "CLOSED" and pos.avg_exit_price_cents == 15649
        assert pos.realized_pnl_cents == 0
