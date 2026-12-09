"""Tests for dynamic PilotConfig validation, hash-chained AuditLedger, and CostTracker."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from anchorline.audit.costs import CostTracker
from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import PilotRules, apply_rule_changes
from anchorline.db.models import AuditLogRow
from anchorline.db.session import DatabaseManager


def test_pilot_rules_accepts_valid_karthik_email_change_and_rejects_unsafe() -> None:
    base = PilotRules()
    # Valid tightening: max_position_pct -> 6.0%, max_holding_trading_days -> 2, block TSLA & Energy
    res = apply_rule_changes(
        base,
        {
            "max_position_pct": 6.0,
            "max_holding_trading_days": 2,
            "add_blocked_tickers": ["tsla", "NVDA"],
            "add_blocked_sectors": ["Energy"],
        },
        source="KARTHIK_EMAIL",
    )
    assert res.accepted is True
    assert res.new_rules.version == 2
    assert res.new_rules.max_position_pct == Decimal("6.0")
    assert res.new_rules.max_holding_trading_days == 2
    assert res.new_rules.blocked_tickers == ["TSLA", "NVDA"]
    assert res.new_rules.blocked_sectors == ["Energy"]

    # Unsafe attempts: disable paper-only, allow margin, 50% single stock, 0% cash reserve
    unsafe = apply_rule_changes(
        res.new_rules,
        {
            "paper_trading_only": False,
            "allow_margin_leverage": True,
            "max_position_pct": 50.0,
            "min_cash_reserve_pct": 0.0,
        },
        source="KARTHIK_EMAIL",
    )
    assert unsafe.accepted is False
    assert unsafe.new_rules.version == 2
    assert len(unsafe.rejected_changes) == 4
    assert unsafe.new_rules.paper_trading_only is True
    assert unsafe.new_rules.allow_margin_leverage is False


def test_audit_ledger_hash_chain_verifies_and_detects_tampering(
    db_manager: DatabaseManager,
) -> None:
    with db_manager.session() as db:
        AuditLedger.record(
            db,
            event_type="RISK_CHECK_PASSED",
            actor="RISK_MANAGER",
            entity_type="THESIS",
            entity_id="th-1",
            summary="Approved MSFT entry",
            payload={"notional_cents": 882000},
        )
        AuditLedger.record(
            db,
            event_type="ORDER_SUBMITTED",
            actor="EXECUTION_AGENT",
            entity_type="ORDER",
            entity_id="ord-1",
            summary="Submitted paper order to Alpaca",
            payload={"symbol": "MSFT", "qty": 21},
        )
        ok, count = AuditLedger.verify_chain(db)
        assert ok is True
        assert count == 2

    # Simulate direct DB tampering and verify detection
    with db_manager.session() as db:
        row = db.query(AuditLogRow).first()
        assert row is not None
        row.summary = "TAMPERED SUMMARY"
        db.flush()
        ok_after, _ = AuditLedger.verify_chain(db)
        assert ok_after is False


def test_operating_cost_tracker_aggregates_llm_and_daily_infra(
    db_manager: DatabaseManager,
) -> None:
    day = date(2026, 12, 14)
    with db_manager.session() as db:
        CostTracker.ensure_daily_infra_cost(db, cost_date=day, daily_fixed_usd=0.15)
        # Second call same day must be idempotent no-op
        assert CostTracker.ensure_daily_infra_cost(db, cost_date=day, daily_fixed_usd=0.15) is None
        CostTracker.record_llm_usage(
            db,
            provider="openrouter",
            model="google/gemini-2.5-flash",
            tokens_in=100_000,
            tokens_out=20_000,
            cost_date=day,
            trace_id="trc-1",
        )
        summary = CostTracker.summarize_by_day(db)
        assert len(summary) == 1
        row = summary[0]
        assert row["date"] == "2026-12-14"
        # 100k * 0.15/1M ($0.015) + 20k * 0.60/1M ($0.012) = $0.027 LLM + $0.15 infra = $0.177
        assert row["llm_usd"] == 0.027
        assert row["infra_usd"] == 0.15
        assert row["total_usd"] == 0.177
