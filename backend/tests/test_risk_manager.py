"""Comprehensive deterministic Risk Manager tests covering every PDF & prompt rule."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from anchorline.config.pilot_rules import PilotRules
from anchorline.domain.calendar import NY_TZ
from anchorline.domain.schemas import (
    ExitReason,
    MarketSnapshot,
    OrderProposal,
    OrderSide,
    PortfolioPositionState,
    PortfolioState,
    RiskAction,
)
from anchorline.risk.manager import RiskManager


def _make_rm() -> RiskManager:
    return RiskManager(
        alpaca_base_url="https://paper-api.alpaca.markets",
        pilot_end_date=date(2026, 12, 18),
    )


def test_valid_buy_approved_within_10pct_cap_and_cash_reserve(
    sample_buy_proposal: OrderProposal,
    sample_portfolio: PortfolioState,
    base_rules: PilotRules,
    sample_market: MarketSnapshot,
) -> None:
    rm = _make_rm()
    verdict = rm.evaluate_order(
        sample_buy_proposal,
        sample_portfolio,
        base_rules,
        sample_market,
        now_utc=sample_portfolio.as_of,
    )
    assert verdict.approved is True
    assert verdict.action == RiskAction.APPROVE_RESIZED  # Whole-share floor ($8,820 for 21 sh of $420)
    assert verdict.approved_qty == Decimal("21")
    assert verdict.approved_notional_cents == 882_000
    assert verdict.approved_notional_cents <= 1_000_000  # <= 10%
    assert verdict.max_exit_trading_date == date(2026, 12, 16)  # <= 3 trading days from Mon Dec 14


def test_oversized_single_stock_clipped_below_10pct_hard_cap(
    sample_buy_proposal: OrderProposal,
    sample_portfolio: PortfolioState,
    base_rules: PilotRules,
    sample_market: MarketSnapshot,
) -> None:
    rm = _make_rm()
    # Request 25% of portfolio ($25,000) — must be resized below 10% (safe target 9.65%)
    oversized = sample_buy_proposal.model_copy(update={"requested_notional_cents": 2_500_000})
    verdict = rm.evaluate_order(
        oversized, sample_portfolio, base_rules, sample_market, now_utc=sample_portfolio.as_of
    )
    assert verdict.approved is True
    assert verdict.action == RiskAction.APPROVE_RESIZED
    assert verdict.approved_notional_cents <= 965_000  # Strictly <= 9.65% < 10.0%


def test_cash_reserve_floor_prevents_running_out_of_cash(
    sample_buy_proposal: OrderProposal,
    sample_portfolio: PortfolioState,
    base_rules: PilotRules,
    sample_market: MarketSnapshot,
) -> None:
    rm = _make_rm()
    # Only $8,200 cash left while 8% reserve requires $8,000 -> only $200 spendable (< $500 min order)
    low_cash = sample_portfolio.model_copy(update={"cash_cents": 820_000})
    verdict = rm.evaluate_order(
        sample_buy_proposal, low_cash, base_rules, sample_market, now_utc=low_cash.as_of
    )
    assert verdict.approved is False
    assert "BELOW_MIN_ORDER_NOTIONAL_AFTER_CAPS" in verdict.rejection_codes

    # Zero spendable cash above reserve -> immediate cash reserve rejection
    at_floor = sample_portfolio.model_copy(update={"cash_cents": 800_000})
    verdict2 = rm.evaluate_order(
        sample_buy_proposal, at_floor, base_rules, sample_market, now_utc=at_floor.as_of
    )
    assert verdict2.approved is False
    assert "INSUFFICIENT_CASH_RESERVE" in verdict2.rejection_codes


def test_duplicate_idempotency_pending_symbol_and_news_event_blocked(
    sample_buy_proposal: OrderProposal,
    sample_portfolio: PortfolioState,
    base_rules: PilotRules,
    sample_market: MarketSnapshot,
) -> None:
    rm = _make_rm()
    p1 = sample_portfolio.model_copy(
        update={"existing_idempotency_keys": {sample_buy_proposal.idempotency_key}}
    )
    v1 = rm.evaluate_order(sample_buy_proposal, p1, base_rules, sample_market, now_utc=p1.as_of)
    assert not v1.approved and "DUPLICATE_IDEMPOTENCY_KEY" in v1.rejection_codes

    p2 = sample_portfolio.model_copy(update={"pending_order_symbols": ["MSFT"]})
    v2 = rm.evaluate_order(sample_buy_proposal, p2, base_rules, sample_market, now_utc=p2.as_of)
    assert not v2.approved and "DUPLICATE_PENDING_ORDER_FOR_SYMBOL" in v2.rejection_codes

    p3 = sample_portfolio.model_copy(update={"traded_news_event_ids": {"news-001"}})
    v3 = rm.evaluate_order(sample_buy_proposal, p3, base_rules, sample_market, now_utc=p3.as_of)
    assert not v3.approved and "DUPLICATE_NEWS_EVENT_TRADE" in v3.rejection_codes


def test_stale_quote_and_unverified_news_rejected(
    sample_buy_proposal: OrderProposal,
    sample_portfolio: PortfolioState,
    base_rules: PilotRules,
    sample_market: MarketSnapshot,
) -> None:
    rm = _make_rm()
    stale_mkt = sample_market.model_copy(
        update={"quote_timestamp": sample_portfolio.as_of - timedelta(minutes=15)}
    )
    v_stale = rm.evaluate_order(
        sample_buy_proposal, sample_portfolio, base_rules, stale_mkt, now_utc=sample_portfolio.as_of
    )
    assert not v_stale.approved and "STALE_MARKET_DATA" in v_stale.rejection_codes

    bad_news = sample_buy_proposal.model_copy(update={"all_supporting_urls_verified": False})
    v_news = rm.evaluate_order(
        bad_news, sample_portfolio, base_rules, sample_market, now_utc=sample_portfolio.as_of
    )
    assert not v_news.approved and "MISSING_VERIFIED_NEWS_PROVENANCE" in v_news.rejection_codes


def test_trading_halt_blocks_buy_but_allows_protective_sell(
    sample_buy_proposal: OrderProposal,
    sample_portfolio: PortfolioState,
    base_rules: PilotRules,
    sample_market: MarketSnapshot,
) -> None:
    rm = _make_rm()
    halted_rules = base_rules.model_copy(
        update={"trading_halted": True, "halt_reason": "Karthik emailed halt"}
    )
    v_buy = rm.evaluate_order(
        sample_buy_proposal, sample_portfolio, halted_rules, sample_market, now_utc=sample_portfolio.as_of
    )
    assert not v_buy.approved and "TRADING_HALTED" in v_buy.rejection_codes

    pos = PortfolioPositionState(
        position_id="pos-1",
        symbol="MSFT",
        sector="Technology",
        qty=Decimal("15"),
        avg_entry_price_cents=42_000,
        current_price_cents=41_000,
        peak_price_cents=42_500,
        market_value_cents=615_000,
        entry_trading_date=date(2026, 12, 14),
        max_exit_trading_date=date(2026, 12, 16),
        primary_source_key="sec_edgar_8k",
        event_category="MAJOR_CONTRACT",
    )
    port_with_pos = sample_portfolio.model_copy(update={"open_positions": [pos]})
    sell_prop = sample_buy_proposal.model_copy(
        update={
            "idempotency_key": "sell-msft-01",
            "side": OrderSide.SELL,
            "exit_reason": ExitReason.STOP_LOSS,
        }
    )
    v_sell = rm.evaluate_order(
        sell_prop, port_with_pos, halted_rules, sample_market, now_utc=sample_portfolio.as_of
    )
    assert v_sell.approved is True
    assert v_sell.approved_qty == Decimal("15")


def test_mandatory_exits_enforce_three_day_hold_stop_loss_take_profit_and_policy(
    base_rules: PilotRules,
) -> None:
    rm = _make_rm()
    # 1. Position opened Mon Dec 14 evaluated Wed Dec 16 15:45 ET -> MUST exit (day 3 EOD)
    p_hold = PortfolioPositionState(
        position_id="pos-hold",
        symbol="AAPL",
        sector="Technology",
        qty=Decimal("30"),
        avg_entry_price_cents=23_000,
        current_price_cents=23_100,
        peak_price_cents=23_200,
        market_value_cents=693_000,
        entry_trading_date=date(2026, 12, 14),
        max_exit_trading_date=date(2026, 12, 16),
        primary_source_key="reuters_business",
        event_category="PRODUCT_LAUNCH",
    )
    # 2. Stop-loss position (-3.0% <= -2.25%)
    p_sl = p_hold.model_copy(
        update={
            "position_id": "pos-sl",
            "symbol": "NVDA",
            "entry_trading_date": date(2026, 12, 16),
            "max_exit_trading_date": date(2026, 12, 18),
            "avg_entry_price_cents": 10_000,
            "current_price_cents": 9_700,
            "peak_price_cents": 10_050,
        }
    )
    # 3. Take-profit position (+4.5% >= +3.75%)
    p_tp = p_sl.model_copy(
        update={
            "position_id": "pos-tp",
            "symbol": "JPM",
            "sector": "Financials",
            "current_price_cents": 10_450,
            "peak_price_cents": 10_450,
        }
    )
    # 4. Dynamic Karthik blocked-sector liquidation
    p_pol = p_sl.model_copy(
        update={
            "position_id": "pos-pol",
            "symbol": "XOM",
            "sector": "Energy",
            "current_price_cents": 10_050,
            "peak_price_cents": 10_050,
        }
    )

    rules = base_rules.model_copy(update={"blocked_sectors": ["Energy"]})
    wed_eod = datetime(2026, 12, 16, 15, 45, tzinfo=NY_TZ).astimezone(UTC)
    exits = rm.evaluate_mandatory_exits([p_hold, p_sl, p_tp, p_pol], rules, now_utc=wed_eod)
    reasons = {e.position_id: e.reason for e in exits}
    assert reasons["pos-hold"] == ExitReason.MAX_HOLD_PERIOD
    assert reasons["pos-sl"] == ExitReason.STOP_LOSS
    assert reasons["pos-tp"] == ExitReason.TAKE_PROFIT
    assert reasons["pos-pol"] == ExitReason.POLICY_LIQUIDATION
