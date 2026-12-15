"""Agent 9: Deterministic Risk Manager Agent (Final Veto Authority).

Hard engineering rule: NO LLM may ever bypass, relax, or override this module.
Every check uses exact integer-cent and Decimal arithmetic with conservative
ROUND_DOWN sizing so concentration caps and cash floors cannot be breached.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from pydantic import BaseModel

from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import PaperTradingViolationError, assert_paper_trading_only
from anchorline.domain.calendar import (
    compute_max_exit_date,
    is_in_forced_exit_window,
    ny_now,
    trading_days_held_inclusive,
)
from anchorline.domain.money import (
    floor_share_qty,
    order_notional_cents,
    pct_of_cents,
    usd_to_cents,
)
from anchorline.domain.schemas import (
    ExitReason,
    MarketSnapshot,
    OrderProposal,
    OrderSide,
    PortfolioPositionState,
    PortfolioState,
    RiskAction,
    RiskCheckRuleResult,
    RiskVerdict,
)


class MandatoryExitDecision(BaseModel):
    position_id: str
    symbol: str
    qty: Decimal
    reason: ExitReason
    detail: str
    urgency: str  # IMMEDIATE | EOD_WINDOW


class RiskManager:
    """Deterministic pre-trade and post-trade risk engine with absolute veto power."""

    def __init__(self, *, alpaca_base_url: str, pilot_end_date: date | None = None) -> None:
        self.alpaca_base_url = alpaca_base_url
        self.pilot_end_date = pilot_end_date

    def evaluate_order(
        self,
        proposal: OrderProposal,
        portfolio: PortfolioState,
        rules: PilotRules,
        market: MarketSnapshot | None,
        *,
        now_utc: datetime | None = None,
    ) -> RiskVerdict:
        """Independently verify an OrderProposal against all hard & dynamic risk rules."""
        now = now_utc or datetime.now(UTC)
        rule_results: list[RiskCheckRuleResult] = []
        rejection_codes: list[str] = []
        warnings: list[str] = []

        # 1. PAPER-ONLY INVARIANT (non-overridable)
        try:
            assert_paper_trading_only(self.alpaca_base_url)
            if not rules.paper_trading_only:
                raise PaperTradingViolationError("PilotRules paper_trading_only flag was False.")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="PAPER_TRADING_ONLY",
                    passed=True,
                    detail=f"Verified paper endpoint {self.alpaca_base_url}.",
                )
            )
        except PaperTradingViolationError as exc:
            rejection_codes.append("HARD_STOP_LIVE_TRADING_FORBIDDEN")
            rule_results.append(
                RiskCheckRuleResult(rule="PAPER_TRADING_ONLY", passed=False, detail=str(exc))
            )
            return self._reject(rejection_codes, warnings, rule_results)

        # 2. DUPLICATE IDEMPOTENCY KEY CHECK (applies to BOTH BUY and SELL)
        if proposal.idempotency_key in portfolio.existing_idempotency_keys:
            rejection_codes.append("DUPLICATE_IDEMPOTENCY_KEY")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="IDEMPOTENCY_GUARD",
                    passed=False,
                    detail=f"Order idempotency key '{proposal.idempotency_key}' was already submitted.",
                )
            )
            return self._reject(rejection_codes, warnings, rule_results)
        rule_results.append(
            RiskCheckRuleResult(
                rule="IDEMPOTENCY_GUARD", passed=True, detail="Unique idempotency key confirmed."
            )
        )

        # 3. MARKET DATA FRESHNESS & VALIDITY
        if market is None or market.last_price_cents <= 0:
            rejection_codes.append("MISSING_MARKET_DATA")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="MARKET_DATA_VALIDITY",
                    passed=False,
                    detail="Missing or non-positive market price quote.",
                )
            )
            return self._reject(rejection_codes, warnings, rule_results)

        quote_ts = market.quote_timestamp
        if quote_ts.tzinfo is None:
            quote_ts = quote_ts.replace(tzinfo=UTC)
        quote_age_s = (now - quote_ts).total_seconds()
        if quote_age_s > rules.max_quote_age_seconds or quote_age_s < -60:
            rejection_codes.append("STALE_MARKET_DATA")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="MARKET_DATA_FRESHNESS",
                    passed=False,
                    detail=f"Quote age {quote_age_s:.1f}s exceeds limit {rules.max_quote_age_seconds}s.",
                )
            )
            return self._reject(rejection_codes, warnings, rule_results)
        rule_results.append(
            RiskCheckRuleResult(
                rule="MARKET_DATA_FRESHNESS",
                passed=True,
                detail=f"Fresh quote (${market.last_price_cents / 100:.2f}, age {quote_age_s:.1f}s).",
            )
        )

        # SELL EXITS: Always permitted (even during trading_halted) provided we hold the position!
        if proposal.side == OrderSide.SELL:
            return self._evaluate_sell(proposal, portfolio, market, rule_results, warnings)

        # =====================================================================
        # BUY ENTRY CHECKS (all hard + dynamic constraints)
        # =====================================================================

        # 4. EMERGENCY / KARTHIK TRADING HALT
        if rules.trading_halted:
            rejection_codes.append("TRADING_HALTED")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="TRADING_HALT_STATUS",
                    passed=False,
                    detail=f"New entries halted: {rules.halt_reason or 'Pilot halt active'}.",
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(rule="TRADING_HALT_STATUS", passed=True, detail="Trading active.")
            )

        # 5. VERIFIED NEWS PROVENANCE & WRITTEN RATIONALE (PDF Mandate)
        has_valid_news = (
            bool(proposal.news_event_id.strip())
            and len(proposal.supporting_urls) > 0
            and proposal.all_supporting_urls_verified
            and len(proposal.written_rationale.strip()) >= 80
        )
        if not has_valid_news:
            rejection_codes.append("MISSING_VERIFIED_NEWS_PROVENANCE")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="NEWS_PROVENANCE_AND_RATIONALE",
                    passed=False,
                    detail="Every entry requires a verified HTTP-200 news URL and >=80-char written rationale.",
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(
                    rule="NEWS_PROVENANCE_AND_RATIONALE",
                    passed=True,
                    detail=f"{len(proposal.supporting_urls)} verified URL(s) + auditable rationale attached.",
                )
            )

        # 6. DUPLICATE OPEN ORDER OR DUPLICATE NEWS EVENT
        symbol_upper = proposal.symbol.upper()
        pending_syms = {s.upper() for s in portfolio.pending_order_symbols}
        if symbol_upper in pending_syms:
            rejection_codes.append("DUPLICATE_PENDING_ORDER_FOR_SYMBOL")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="NO_DUPLICATE_PENDING_SYMBOL",
                    passed=False,
                    detail=f"Pending order already exists for {symbol_upper}.",
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(
                    rule="NO_DUPLICATE_PENDING_SYMBOL", passed=True, detail="No pending order conflict."
                )
            )

        if proposal.news_event_id in portfolio.traded_news_event_ids:
            rejection_codes.append("DUPLICATE_NEWS_EVENT_TRADE")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="UNIQUE_EVENT_ORIGINATION",
                    passed=False,
                    detail=f"News event {proposal.news_event_id} already triggered a trade.",
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(
                    rule="UNIQUE_EVENT_ORIGINATION", passed=True, detail="Fresh untraded news catalyst."
                )
            )

        # 7. DYNAMIC POLICY FILTERS (Ticker, Sector, Source, Event Category, Conviction, Liquidity)
        blocked_tickers = {t.upper() for t in rules.blocked_tickers}
        allowed_tickers = {t.upper() for t in rules.allowed_tickers}
        blocked_sectors = {s.lower() for s in rules.blocked_sectors}
        allowed_sectors = {s.lower() for s in rules.allowed_sectors}
        blocked_sources = {s.lower() for s in rules.blocked_sources}
        blocked_categories = {c.upper() for c in rules.blocked_event_categories}

        if symbol_upper in blocked_tickers:
            rejection_codes.append("TICKER_BLOCKED_BY_POLICY")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="TICKER_POLICY", passed=False, detail=f"{symbol_upper} is in blocked_tickers."
                )
            )
        elif allowed_tickers and symbol_upper not in allowed_tickers:
            rejection_codes.append("TICKER_NOT_IN_ALLOWLIST")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="TICKER_POLICY", passed=False, detail=f"{symbol_upper} not in allowed_tickers."
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(rule="TICKER_POLICY", passed=True, detail=f"{symbol_upper} permitted.")
            )

        sector_lower = proposal.sector.strip().lower()
        if sector_lower in blocked_sectors:
            rejection_codes.append("SECTOR_BLOCKED_BY_POLICY")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="SECTOR_POLICY", passed=False, detail=f"Sector '{proposal.sector}' is blocked."
                )
            )
        elif allowed_sectors and sector_lower not in allowed_sectors:
            rejection_codes.append("SECTOR_NOT_IN_ALLOWLIST")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="SECTOR_POLICY",
                    passed=False,
                    detail=f"Sector '{proposal.sector}' outside allowed_sectors.",
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(rule="SECTOR_POLICY", passed=True, detail=f"Sector '{proposal.sector}' permitted.")
            )

        if proposal.source_key.lower() in blocked_sources:
            rejection_codes.append("SOURCE_BLOCKED_BY_POLICY")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="SOURCE_POLICY",
                    passed=False,
                    detail=f"Source '{proposal.source_key}' is blocked.",
                )
            )
        elif proposal.source_credibility < rules.min_source_credibility:
            rejection_codes.append("SOURCE_CREDIBILITY_TOO_LOW")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="SOURCE_CREDIBILITY",
                    passed=False,
                    detail=(
                        f"Source credibility {proposal.source_credibility} < "
                        f"minimum {rules.min_source_credibility}."
                    ),
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(
                    rule="SOURCE_CREDIBILITY",
                    passed=True,
                    detail=f"Source '{proposal.source_key}' credibility {proposal.source_credibility} OK.",
                )
            )

        if proposal.event_category.value.upper() in blocked_categories:
            rejection_codes.append("EVENT_CATEGORY_BLOCKED")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="EVENT_CATEGORY_POLICY",
                    passed=False,
                    detail=f"Event category '{proposal.event_category.value}' blocked.",
                )
            )

        if proposal.conviction_score < rules.min_conviction_score:
            rejection_codes.append("BELOW_MIN_CONVICTION")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="CONVICTION_THRESHOLD",
                    passed=False,
                    detail=f"Conviction {proposal.conviction_score} < min {rules.min_conviction_score}.",
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(
                    rule="CONVICTION_THRESHOLD",
                    passed=True,
                    detail=f"Conviction {proposal.conviction_score} >= {rules.min_conviction_score}.",
                )
            )

        if market.market_cap_usd < rules.min_market_cap_usd:
            rejection_codes.append("BELOW_MIN_MARKET_CAP")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="MARKET_CAP_FLOOR",
                    passed=False,
                    detail=f"Market cap ${market.market_cap_usd:,.0f} < min ${rules.min_market_cap_usd:,.0f}.",
                )
            )
        if market.avg_daily_volume_usd < rules.min_avg_daily_volume_usd:
            rejection_codes.append("INSUFFICIENT_LIQUIDITY")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="LIQUIDITY_FLOOR",
                    passed=False,
                    detail=f"ADV ${market.avg_daily_volume_usd:,.0f} < min ${rules.min_avg_daily_volume_usd:,.0f}.",
                )
            )

        # 8. PORTFOLIO DAILY LOSS CIRCUIT BREAKER & FREQUENCY CAPS
        if portfolio.equity_cents <= 0:
            rejection_codes.append("INVALID_PORTFOLIO_EQUITY")
            return self._reject(rejection_codes, warnings, rule_results)

        daily_pnl_cents = portfolio.daily_realized_pnl_cents + portfolio.daily_unrealized_pnl_cents
        max_daily_loss_cents = pct_of_cents(portfolio.equity_cents, rules.daily_loss_limit_pct)
        if daily_pnl_cents <= -max_daily_loss_cents and max_daily_loss_cents > 0:
            rejection_codes.append("DAILY_LOSS_CIRCUIT_BREAKER")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="DAILY_DRAWDOWN_LIMIT",
                    passed=False,
                    detail=f"Daily P&L {daily_pnl_cents}c breached -{max_daily_loss_cents}c limit.",
                )
            )
        else:
            rule_results.append(
                RiskCheckRuleResult(rule="DAILY_DRAWDOWN_LIMIT", passed=True, detail="Within daily drawdown budget.")
            )

        if portfolio.new_trades_today >= rules.max_daily_new_trades:
            rejection_codes.append("MAX_DAILY_TRADES_REACHED")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="DAILY_TRADE_CAP",
                    passed=False,
                    detail=f"New trades today ({portfolio.new_trades_today}) reached cap {rules.max_daily_new_trades}.",
                )
            )

        existing_pos = next(
            (p for p in portfolio.open_positions if p.symbol.upper() == symbol_upper), None
        )
        if existing_pos is None and len(portfolio.open_positions) >= rules.max_open_positions:
            rejection_codes.append("MAX_OPEN_POSITIONS_REACHED")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="MAX_CONCURRENT_POSITIONS",
                    passed=False,
                    detail=f"Open positions ({len(portfolio.open_positions)}) at cap {rules.max_open_positions}.",
                )
            )

        # Abort early if any non-sizing rule failed
        if rejection_codes:
            return self._reject(rejection_codes, warnings, rule_results)

        # 9. DETERMINISTIC CAPITAL & CONCENTRATION SIZING (10% Single-Stock Cap + Cash Floor + Sector Cap)
        # Apply execution slippage buffer so a market fill tick never pushes filled exposure past 10.0%
        effective_max_stock_pct = max(
            Decimal("0.50"), rules.max_position_pct - rules.execution_buffer_pct
        )
        hard_stock_cap_cents = pct_of_cents(
            portfolio.equity_cents, effective_max_stock_pct, round_down=True
        )
        existing_sym_cents = existing_pos.market_value_cents if existing_pos is not None else 0
        stock_headroom_cents = max(0, hard_stock_cap_cents - existing_sym_cents)

        if stock_headroom_cents <= 0:
            rejection_codes.append("MAX_SINGLE_STOCK_EXPOSURE_EXCEEDED")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="SINGLE_STOCK_CAP",
                    passed=False,
                    detail=f"{symbol_upper} already at/above {effective_max_stock_pct}% safe cap.",
                )
            )

        # Cash reserve floor & zero-margin invariant (account MUST NEVER run out of cash)
        min_cash_reserve_cents = pct_of_cents(
            portfolio.equity_cents, rules.min_cash_reserve_pct, round_down=False
        )
        spendable_cash_cents = max(
            0,
            portfolio.cash_cents - portfolio.pending_buy_notional_cents - min_cash_reserve_cents,
        )
        if spendable_cash_cents <= 0:
            rejection_codes.append("INSUFFICIENT_CASH_RESERVE")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="CASH_RESERVE_FLOOR",
                    passed=False,
                    detail=(
                        f"Cash {portfolio.cash_cents}c minus pending {portfolio.pending_buy_notional_cents}c "
                        f"leaves 0c above {rules.min_cash_reserve_pct}% reserve ({min_cash_reserve_cents}c)."
                    ),
                )
            )

        # Sector exposure cap
        sector_cap_cents = pct_of_cents(
            portfolio.equity_cents, rules.max_sector_exposure_pct, round_down=True
        )
        existing_sector_cents = sum(
            p.market_value_cents
            for p in portfolio.open_positions
            if p.sector.strip().lower() == sector_lower
        )
        sector_headroom_cents = max(0, sector_cap_cents - existing_sector_cents)
        if sector_headroom_cents <= 0:
            rejection_codes.append("MAX_SECTOR_EXPOSURE_EXCEEDED")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="SECTOR_EXPOSURE_CAP",
                    passed=False,
                    detail=f"Sector '{proposal.sector}' already at {rules.max_sector_exposure_pct}% cap.",
                )
            )

        if rejection_codes:
            return self._reject(rejection_codes, warnings, rule_results)

        max_allowed_notional_cents = min(
            proposal.requested_notional_cents,
            stock_headroom_cents,
            spendable_cash_cents,
            sector_headroom_cents,
        )

        # Compute floor-rounded whole share quantity so executed notional NEVER breaches any cap
        qty = floor_share_qty(max_allowed_notional_cents, market.last_price_cents, fractional=False)
        final_notional_cents = order_notional_cents(qty, market.last_price_cents)
        min_order_cents = usd_to_cents(rules.min_order_notional_usd)

        if qty <= 0 or final_notional_cents < min_order_cents:
            rejection_codes.append("BELOW_MIN_ORDER_NOTIONAL_AFTER_CAPS")
            rule_results.append(
                RiskCheckRuleResult(
                    rule="MINIMUM_ORDER_SIZE",
                    passed=False,
                    detail=(
                        f"Post-cap notional {final_notional_cents}c ({qty} sh) "
                        f"is below minimum {min_order_cents}c."
                    ),
                )
            )
            return self._reject(rejection_codes, warnings, rule_results)

        # Final belt-and-suspenders mathematical invariant verification
        assert existing_sym_cents + final_notional_cents <= pct_of_cents(
            portfolio.equity_cents, rules.max_position_pct, round_down=True
        ), "Invariant violation: single-stock cap breached"
        assert final_notional_cents <= portfolio.cash_cents - portfolio.pending_buy_notional_cents, (
            "Invariant violation: cash depleted"
        )

        resized = final_notional_cents < proposal.requested_notional_cents
        if resized:
            warnings.append(
                f"Resized order from ${proposal.requested_notional_cents / 100:,.2f} "
                f"to ${final_notional_cents / 100:,.2f} ({qty} shares) to enforce risk caps."
            )

        rule_results.extend(
            [
                RiskCheckRuleResult(
                    rule="SINGLE_STOCK_CAP",
                    passed=True,
                    detail=(
                        f"Post-trade {symbol_upper} exposure "
                        f"{((existing_sym_cents + final_notional_cents) / portfolio.equity_cents) * 100:.2f}% "
                        f"<= {rules.max_position_pct}%."
                    ),
                ),
                RiskCheckRuleResult(
                    rule="CASH_RESERVE_FLOOR",
                    passed=True,
                    detail=(
                        f"Post-trade cash ${(portfolio.cash_cents - portfolio.pending_buy_notional_cents - final_notional_cents) / 100:,.2f} "
                        f">= reserve ${min_cash_reserve_cents / 100:,.2f}."
                    ),
                ),
                RiskCheckRuleResult(
                    rule="SECTOR_EXPOSURE_CAP",
                    passed=True,
                    detail=f"Post-trade '{proposal.sector}' within {rules.max_sector_exposure_pct}% cap.",
                ),
            ]
        )

        # Compute strict mandatory exit date (<= max_holding_trading_days) & bracket levels
        entry_date = ny_now(now).date()
        max_exit = compute_max_exit_date(
            entry_date,
            rules.max_holding_trading_days,
            pilot_end_date=self.pilot_end_date,
            close_all_at_pilot_end=rules.close_all_at_pilot_end,
        )
        effective_sl_pct = min(proposal.suggested_stop_loss_pct, rules.stop_loss_pct)
        effective_tp_pct = min(proposal.suggested_take_profit_pct, rules.take_profit_pct)
        sl_cents = max(1, market.last_price_cents - pct_of_cents(market.last_price_cents, effective_sl_pct))
        tp_cents = market.last_price_cents + pct_of_cents(market.last_price_cents, effective_tp_pct)

        return RiskVerdict(
            action=RiskAction.APPROVE_RESIZED if resized else RiskAction.APPROVE,
            approved=True,
            approved_notional_cents=final_notional_cents,
            approved_qty=qty,
            rejection_codes=[],
            warnings=warnings,
            rule_results=rule_results,
            max_exit_trading_date=max_exit,
            computed_stop_loss_cents=sl_cents,
            computed_take_profit_cents=tp_cents,
        )

    def _evaluate_sell(
        self,
        proposal: OrderProposal,
        portfolio: PortfolioState,
        market: MarketSnapshot,
        rule_results: list[RiskCheckRuleResult],
        warnings: list[str],
    ) -> RiskVerdict:
        symbol_upper = proposal.symbol.upper()
        pos = next((p for p in portfolio.open_positions if p.symbol.upper() == symbol_upper), None)
        if pos is None or pos.qty <= 0:
            rule_results.append(
                RiskCheckRuleResult(
                    rule="POSITION_OWNERSHIP_FOR_SELL",
                    passed=False,
                    detail=f"No open long position found in {symbol_upper}; naked shorting forbidden.",
                )
            )
            return self._reject(["NO_OPEN_POSITION_TO_SELL"], warnings, rule_results)

        notional_cents = order_notional_cents(pos.qty, market.last_price_cents)
        rule_results.append(
            RiskCheckRuleResult(
                rule="POSITION_OWNERSHIP_FOR_SELL",
                passed=True,
                detail=f"Closing {pos.qty} shares of {symbol_upper} ({proposal.exit_reason or 'EXIT'}).",
            )
        )
        return RiskVerdict(
            action=RiskAction.APPROVE,
            approved=True,
            approved_notional_cents=notional_cents,
            approved_qty=pos.qty,
            rejection_codes=[],
            warnings=warnings,
            rule_results=rule_results,
        )

    def evaluate_mandatory_exits(
        self,
        open_positions: list[PortfolioPositionState],
        rules: PilotRules,
        *,
        now_utc: datetime | None = None,
        force_exit_window_minutes: int = 20,
    ) -> list[MandatoryExitDecision]:
        """Determine every open position that MUST be closed right now.

        Enforces:
          1. Three-trading-day maximum holding period (inclusive calendar count).
          2. Pilot-end orderly closeout (final day before market close).
          3. Stop-loss, take-profit, and trailing-stop triggers.
          4. Dynamic policy changes from Karthik (blocked ticker / blocked sector).
        """
        now = now_utc or datetime.now(UTC)
        et_now = ny_now(now)
        today_et = et_now.date()
        in_eod_window = is_in_forced_exit_window(now, minutes_before_close=force_exit_window_minutes)
        blocked_tickers = {t.upper() for t in rules.blocked_tickers}
        blocked_sectors = {s.lower() for s in rules.blocked_sectors}

        exits: list[MandatoryExitDecision] = []
        for pos in open_positions:
            if rules.liquidate_all:
                exits.append(
                    MandatoryExitDecision(
                        position_id=pos.position_id,
                        symbol=pos.symbol,
                        qty=pos.qty,
                        reason=ExitReason.POLICY_LIQUIDATION,
                        detail="Karthik instructed the system to close all positions.",
                        urgency="IMMEDIATE",
                    )
                )
                continue
            # Dynamically recompute max exit date in case Karthik tightened max_holding_trading_days!
            effective_max_exit = compute_max_exit_date(
                pos.entry_trading_date,
                rules.max_holding_trading_days,
                pilot_end_date=self.pilot_end_date,
                close_all_at_pilot_end=rules.close_all_at_pilot_end,
            )
            hard_deadline = min(pos.max_exit_trading_date, effective_max_exit)
            days_held = trading_days_held_inclusive(pos.entry_trading_date, today_et)

            # 1. Overdue holding period -> IMMEDIATE liquidation
            if today_et > hard_deadline or days_held > rules.max_holding_trading_days:
                exits.append(
                    MandatoryExitDecision(
                        position_id=pos.position_id,
                        symbol=pos.symbol,
                        qty=pos.qty,
                        reason=ExitReason.MAX_HOLD_PERIOD,
                        detail=(
                            f"Holding period overdue: held {days_held} trading days "
                            f"(limit {rules.max_holding_trading_days}, deadline {hard_deadline})."
                        ),
                        urgency="IMMEDIATE",
                    )
                )
                continue

            # 2. Final day of holding period within EOD forced-exit window -> EOD liquidation
            if today_et == hard_deadline and in_eod_window:
                reason = (
                    ExitReason.PILOT_END_CLOSEOUT
                    if (
                        self.pilot_end_date is not None
                        and today_et == self.pilot_end_date
                        and rules.close_all_at_pilot_end
                    )
                    else ExitReason.MAX_HOLD_PERIOD
                )
                exits.append(
                    MandatoryExitDecision(
                        position_id=pos.position_id,
                        symbol=pos.symbol,
                        qty=pos.qty,
                        reason=reason,
                        detail=(
                            f"Mandatory EOD closeout on {today_et} "
                            f"(held {days_held}/{rules.max_holding_trading_days} trading days)."
                        ),
                        urgency="EOD_WINDOW",
                    )
                )
                continue

            # 3. Price-based exits: Stop-loss, Take-profit, Trailing stop
            if pos.avg_entry_price_cents > 0 and pos.current_price_cents > 0:
                ret_pct = (
                    Decimal(pos.current_price_cents - pos.avg_entry_price_cents)
                    * Decimal("100")
                    / Decimal(pos.avg_entry_price_cents)
                )
                if ret_pct <= -rules.stop_loss_pct:
                    exits.append(
                        MandatoryExitDecision(
                            position_id=pos.position_id,
                            symbol=pos.symbol,
                            qty=pos.qty,
                            reason=ExitReason.STOP_LOSS,
                            detail=f"Stop-loss triggered at {ret_pct:.2f}% <= -{rules.stop_loss_pct}%.",
                            urgency="IMMEDIATE",
                        )
                    )
                    continue

                if ret_pct >= rules.take_profit_pct:
                    exits.append(
                        MandatoryExitDecision(
                            position_id=pos.position_id,
                            symbol=pos.symbol,
                            qty=pos.qty,
                            reason=ExitReason.TAKE_PROFIT,
                            detail=f"Take-profit target hit at +{ret_pct:.2f}% >= +{rules.take_profit_pct}%.",
                            urgency="IMMEDIATE",
                        )
                    )
                    continue

                peak_gain_pct = (
                    Decimal(pos.peak_price_cents - pos.avg_entry_price_cents)
                    * Decimal("100")
                    / Decimal(pos.avg_entry_price_cents)
                )
                if peak_gain_pct >= rules.trailing_stop_activation_pct and pos.peak_price_cents > 0:
                    drawdown_from_peak_pct = (
                        Decimal(pos.peak_price_cents - pos.current_price_cents)
                        * Decimal("100")
                        / Decimal(pos.peak_price_cents)
                    )
                    if drawdown_from_peak_pct >= rules.trailing_stop_pct:
                        exits.append(
                            MandatoryExitDecision(
                                position_id=pos.position_id,
                                symbol=pos.symbol,
                                qty=pos.qty,
                                reason=ExitReason.TRAILING_STOP,
                                detail=(
                                    f"Trailing stop hit: pulled back {drawdown_from_peak_pct:.2f}% "
                                    f"from +{peak_gain_pct:.2f}% peak."
                                ),
                                urgency="IMMEDIATE",
                            )
                        )
                        continue

            # 4. Dynamic policy exclusion from Karthik
            if pos.symbol.upper() in blocked_tickers or pos.sector.strip().lower() in blocked_sectors:
                exits.append(
                    MandatoryExitDecision(
                        position_id=pos.position_id,
                        symbol=pos.symbol,
                        qty=pos.qty,
                        reason=ExitReason.POLICY_LIQUIDATION,
                        detail=f"Policy exclusion active for {pos.symbol} ({pos.sector}).",
                        urgency="IMMEDIATE",
                    )
                )

        return exits

    @staticmethod
    def _reject(
        rejection_codes: list[str],
        warnings: list[str],
        rule_results: list[RiskCheckRuleResult],
    ) -> RiskVerdict:
        return RiskVerdict(
            action=RiskAction.REJECT,
            approved=False,
            approved_notional_cents=0,
            approved_qty=Decimal("0"),
            rejection_codes=rejection_codes,
            warnings=warnings,
            rule_results=rule_results,
        )
