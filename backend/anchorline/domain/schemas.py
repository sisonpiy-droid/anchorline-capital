"""Structured inter-agent Pydantic v2 contracts for the 12-agent pipeline."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class EventCategory(StrEnum):
    EARNINGS_SURPRISE = "EARNINGS_SURPRISE"
    GUIDANCE_CHANGE = "GUIDANCE_CHANGE"
    MERGER_ACQUISITION = "MERGER_ACQUISITION"
    REGULATORY_DECISION = "REGULATORY_DECISION"
    PRODUCT_LAUNCH = "PRODUCT_LAUNCH"
    MAJOR_CONTRACT = "MAJOR_CONTRACT"
    MANAGEMENT_CHANGE = "MANAGEMENT_CHANGE"
    MACROECONOMIC = "MACROECONOMIC"
    ANALYST_ACTION = "ANALYST_ACTION"
    LEGAL_LITIGATION = "LEGAL_LITIGATION"
    OTHER = "OTHER"


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class RiskAction(StrEnum):
    APPROVE = "APPROVE"
    APPROVE_RESIZED = "APPROVE_RESIZED"
    REJECT = "REJECT"


class ExitReason(StrEnum):
    MAX_HOLD_PERIOD = "MAX_HOLD_PERIOD"
    PILOT_END_CLOSEOUT = "PILOT_END_CLOSEOUT"
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    TRAILING_STOP = "TRAILING_STOP"
    POLICY_LIQUIDATION = "POLICY_LIQUIDATION"
    THESIS_INVALIDATED = "THESIS_INVALIDATED"
    MANUAL_ADMIN = "MANUAL_ADMIN"


class DiscoveredNewsItem(BaseModel):
    """Output of Agent 1: News Discovery Agent."""

    source_key: str
    source_name: str
    headline: str
    summary: str = ""
    canonical_url: str
    published_at: datetime
    tickers: list[str] = Field(default_factory=list)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class VerifiedNewsEvent(BaseModel):
    """Output of Agent 2: News Verification Agent."""

    news_event_id: str
    canonical_url: str
    url_verified: bool
    http_status: int | None = None
    source_key: str
    source_credibility: Decimal
    headline: str
    summary: str
    published_at: datetime
    primary_ticker: str
    sector: str
    event_category: EventCategory
    novelty_score: Decimal = Field(ge=0, le=100)
    is_duplicate: bool = False
    is_stale: bool = False
    is_rumor_only: bool = False
    verification_notes: str = ""


class FundamentalImpactAssessment(BaseModel):
    """Output of Agent 3: Fundamental Impact Agent."""

    revenue_impact_direction: str  # POSITIVE | NEGATIVE | NEUTRAL
    margin_impact_direction: str
    competitive_position_effect: str
    durability_horizon: str        # INTRADAY | MULTI_DAY | STRUCTURAL
    expected_business_impact_score: Decimal = Field(ge=0, le=100)
    catalyst_summary: str


class MarketSnapshot(BaseModel):
    """Output of Agent 4: Market Intelligence Agent."""

    symbol: str
    last_price_cents: int
    quote_timestamp: datetime
    intraday_change_pct: Decimal
    relative_volume: Decimal
    avg_daily_volume_usd: Decimal
    market_cap_usd: Decimal
    atr_pct: Decimal
    spread_bps: Decimal
    spy_intraday_pct: Decimal = Decimal("0.0")
    market_confirmation_score: Decimal = Field(ge=0, le=100)


class DebateArgument(BaseModel):
    """Output of Agents 5 & 6: Bull Case & Bear Case Agents."""

    stance: str  # BULL | BEAR
    headline_claim: str
    key_points: list[str] = Field(default_factory=list)
    key_risks: list[str] = Field(default_factory=list)
    price_target_upside_pct: Decimal | None = None
    invalidation_trigger: str = ""


class QuantScoreBreakdown(BaseModel):
    """Output of Agent 7: Quantitative Scoring Agent."""

    news_significance: Decimal = Field(ge=0, le=100)
    source_reliability: Decimal = Field(ge=0, le=100)
    event_novelty: Decimal = Field(ge=0, le=100)
    expected_business_impact: Decimal = Field(ge=0, le=100)
    market_reaction: Decimal = Field(ge=0, le=100)
    liquidity_score: Decimal = Field(ge=0, le=100)
    volatility_fit: Decimal = Field(ge=0, le=100)
    risk_reward_ratio: Decimal = Field(ge=0)
    composite_conviction: Decimal = Field(ge=0, le=100)
    expected_holding_days: int = Field(ge=1, le=3)


class OrderProposal(BaseModel):
    """Output of Agent 8: Portfolio Manager Agent — sent to Risk Manager Agent."""

    idempotency_key: str
    thesis_id: str
    news_event_id: str
    symbol: str
    sector: str
    side: OrderSide
    requested_notional_cents: int
    limit_price_cents: int | None = None
    conviction_score: Decimal
    source_key: str
    source_credibility: Decimal
    event_category: EventCategory
    written_rationale: str
    supporting_urls: list[str]
    all_supporting_urls_verified: bool
    suggested_stop_loss_pct: Decimal
    suggested_take_profit_pct: Decimal
    expected_holding_days: int = Field(default=2, ge=1, le=3)
    exit_reason: ExitReason | None = None
    position_id: str | None = None


class PortfolioPositionState(BaseModel):
    """Snapshot of one currently open position for deterministic risk checks."""

    position_id: str
    symbol: str
    sector: str
    qty: Decimal
    avg_entry_price_cents: int
    current_price_cents: int
    peak_price_cents: int
    market_value_cents: int
    entry_trading_date: date
    max_exit_trading_date: date
    primary_source_key: str
    event_category: str


class PortfolioState(BaseModel):
    """Current paper-account snapshot fed into the deterministic Risk Manager."""

    as_of: datetime
    equity_cents: int
    cash_cents: int
    pending_buy_notional_cents: int = 0
    pending_order_symbols: list[str] = Field(default_factory=list)
    existing_idempotency_keys: set[str] = Field(default_factory=set)
    traded_news_event_ids: set[str] = Field(default_factory=set)
    open_positions: list[PortfolioPositionState] = Field(default_factory=list)
    daily_realized_pnl_cents: int = 0
    daily_unrealized_pnl_cents: int = 0
    new_trades_today: int = 0


class RiskCheckRuleResult(BaseModel):
    rule: str
    passed: bool
    detail: str


class RiskVerdict(BaseModel):
    """Output of Agent 9: Deterministic Risk Manager Agent (final veto authority)."""

    action: RiskAction
    approved: bool
    approved_notional_cents: int
    approved_qty: Decimal
    rejection_codes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    rule_results: list[RiskCheckRuleResult] = Field(default_factory=list)
    max_exit_trading_date: date | None = None
    computed_stop_loss_cents: int | None = None
    computed_take_profit_cents: int | None = None
