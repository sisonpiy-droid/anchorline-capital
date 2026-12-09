"""Normalized SQLAlchemy 2.0 relational schema (16 tables; Postgres + SQLite compatible).

Monetary amounts are stored strictly as integer cents (BigInteger) and
prices/quantities as fixed-precision Numeric to eliminate IEEE-754 float drift.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _uuid_str() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class PilotConfigRow(Base):
    """Versioned dynamic pilot rules (initial + Karthik email overrides)."""

    __tablename__ = "pilot_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    version: Mapped[int] = mapped_column(Integer, unique=True, nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="INITIAL")
    source_email_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("email_messages.id", ondelete="SET NULL"), nullable=True
    )
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    rules_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    diff_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )


class NewsSourceRow(Base):
    """Monitored public news and filing sources with Bayesian credibility tracking."""

    __tablename__ = "news_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    source_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)  # REGULATORY | WIRE | MEDIA | MACRO
    feed_url: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    # Bayesian Beta(alpha, beta) prior/posterior -> credibility = alpha / (alpha + beta)
    alpha_prior: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("7.0"))
    beta_prior: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("3.0"))
    credibility_score: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False, default=Decimal("0.7000"))
    total_closed_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    winning_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    losing_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cumulative_return_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    false_positive_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")  # ACTIVE | PROBATION | BLOCKED
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class NewsEventRow(Base):
    """Discovered and verified public news/filing events with HTTP-checked URLs."""

    __tablename__ = "news_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("news_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    dedup_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    canonical_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    url_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    url_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    headline: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    primary_ticker: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    tickers_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    sector: Mapped[str] = mapped_column(String(64), nullable=False, default="Unknown")
    event_category: Mapped[str] = mapped_column(String(48), nullable=False, default="OTHER")
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING", index=True
    )  # PENDING | VERIFIED | REJECTED_DUPLICATE | REJECTED_STALE | REJECTED_RUMOR | REJECTED_DEAD_LINK
    novelty_score: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("0"))
    raw_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class AgentRunRow(Base):
    """Top-level orchestration trace for each autonomous cycle or opportunity evaluation."""

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    trace_id: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    cycle_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    news_event_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("news_events.id", ondelete="SET NULL"), nullable=True
    )
    symbol: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="RUNNING")
    final_action: Mapped[str] = mapped_column(String(32), nullable=False, default="NO_ACTION")
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_cost_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentDecisionRow(Base):
    """Per-agent structured decision telemetry attached to an agent_run."""

    __tablename__ = "agent_decisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    stage_order: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="DETERMINISTIC")
    model_used: Mapped[str] = mapped_column(String(96), nullable=False, default="deterministic")
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verdict: Mapped[str] = mapped_column(String(32), nullable=False, default="OK")
    confidence: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("0"))
    structured_output_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )


class TradeThesisRow(Base):
    """Complete auditable investment dossier with bull/bear debate and news links."""

    __tablename__ = "trade_theses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    news_event_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("news_events.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    symbol: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    sector: Mapped[str] = mapped_column(String(64), nullable=False, default="Unknown")
    direction: Mapped[str] = mapped_column(String(8), nullable=False, default="LONG")
    event_category: Mapped[str] = mapped_column(String(48), nullable=False)
    bull_case_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    bear_case_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    fundamental_impact_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    market_confirmation_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    quant_score_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    composite_conviction: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    suggested_entry_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stop_loss_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    take_profit_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_exit_trading_date: Mapped[date] = mapped_column(Date, nullable=False)
    written_rationale: Mapped[str] = mapped_column(Text, nullable=False)
    supporting_links_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PROPOSED", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class RiskCheckRow(Base):
    """Auditable record of every deterministic Risk Manager approval and rejection."""

    __tablename__ = "risk_checks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    thesis_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("trade_theses.id", ondelete="SET NULL"), nullable=True, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    pilot_config_version: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False, index=True)  # APPROVE | APPROVE_RESIZED | REJECT
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    requested_notional_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approved_notional_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rejection_codes_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    rule_results_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    portfolio_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class OrderRow(Base):
    """Idempotent Alpaca Paper order records."""

    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    alpaca_order_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    thesis_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("trade_theses.id", ondelete="SET NULL"), nullable=True
    )
    risk_check_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("risk_checks.id", ondelete="SET NULL"), nullable=True
    )
    position_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("positions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    order_type: Mapped[str] = mapped_column(String(24), nullable=False, default="market")
    time_in_force: Mapped[str] = mapped_column(String(16), nullable=False, default="day")
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    requested_notional_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    limit_price_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING", index=True)
    filled_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    filled_avg_price_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    execution_env: Mapped[str] = mapped_column(String(16), nullable=False, default="ALPACA_PAPER")
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
    filled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_alpaca_payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class PositionRow(Base):
    """Complete trade lifecycle from news-driven open through <=3-day close."""

    __tablename__ = "positions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    symbol: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    sector: Mapped[str] = mapped_column(String(64), nullable=False, default="Unknown")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN", index=True)
    entry_thesis_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("trade_theses.id", ondelete="RESTRICT"), nullable=False
    )
    primary_source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("news_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    event_category: Mapped[str] = mapped_column(String(48), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    avg_entry_price_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    current_price_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    peak_price_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stop_loss_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    take_profit_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    avg_exit_price_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    unrealized_pnl_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    realized_pnl_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    realized_return_bps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entry_trading_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    max_exit_trading_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    exit_reason: Mapped[str | None] = mapped_column(String(48), nullable=True)
    trading_days_held: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    learning_processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    data_source: Mapped[str] = mapped_column(String(16), nullable=False, default="ALPACA_PAPER")


class PortfolioSnapshotRow(Base):
    """Time-series portfolio valuation, cash, exposure, and compliance history."""

    __tablename__ = "portfolio_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
    trading_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    equity_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cash_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    invested_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unrealized_pnl_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    realized_pnl_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    daily_pnl_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_return_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    open_positions_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_trades_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_single_position_pct: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("0.00")
    )
    compliance_ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    data_source: Mapped[str] = mapped_column(String(16), nullable=False, default="ALPACA_PAPER")


class ClientFamilyRow(Base):
    """The 14 client families of Anchorline Capital with strict pro-rata isolation."""

    __tablename__ = "client_families"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    family_code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    contact_name: Mapped[str] = mapped_column(String(128), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False, default="Coimbatore")
    allocation_bps: Mapped[int] = mapped_column(Integer, nullable=False)  # All 14 sum to exactly 10000
    initial_capital_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    access_token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    is_representative_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )


class SourceLearningEventRow(Base):
    """Transparent historical record of every credibility & signal-weight adjustment."""

    __tablename__ = "source_learning_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    position_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("positions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("news_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    event_category: Mapped[str] = mapped_column(String(48), nullable=False)
    realized_return_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    was_win: Mapped[bool] = mapped_column(Boolean, nullable=False)
    prev_credibility: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    new_credibility: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    prev_alpha: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    new_alpha: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    prev_beta: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    new_beta: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    adjustment_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class EmailMessageRow(Base):
    """Inbound & outbound email ledger for daily reports and Karthik condition changes."""

    __tablename__ = "email_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    direction: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # INBOUND | OUTBOUND
    message_id_header: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    sender: Mapped[str] = mapped_column(String(255), nullable=False)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(512), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    classification: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    parsed_changes_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    validation_result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    applied_config_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confirmation_email_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    report_trading_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class OperatingCostRow(Base):
    """Granular daily AI API & infrastructure cost tracking for Karthik's dashboard."""

    __tablename__ = "operating_costs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    cost_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # LLM_API | MARKET_DATA | HOSTING | EMAIL
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_or_service: Mapped[str] = mapped_column(String(96), nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_micro_usd: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)  # 1 USD = 1_000_000 micro-USD
    trace_id: Mapped[str | None] = mapped_column(String(48), nullable=True, index=True)
    notes: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )


class AuditLogRow(Base):
    """Append-only, SHA-256 hash-chained compliance audit ledger."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="INFO", index=True)
    summary: Mapped[str] = mapped_column(String(512), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class SchedulerLockRow(Base):
    """Distributed DB lease lock & idempotent job-run checkpointing across restarts."""

    __tablename__ = "scheduler_locks"

    lock_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    holder_id: Mapped[str] = mapped_column(String(96), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    last_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(32), nullable=False, default="IDLE")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


Index("ix_positions_status_symbol", PositionRow.status, PositionRow.symbol)
Index("ix_orders_symbol_status", OrderRow.symbol, OrderRow.status)
Index("ix_operating_costs_date_cat", OperatingCostRow.cost_date, OperatingCostRow.category)
