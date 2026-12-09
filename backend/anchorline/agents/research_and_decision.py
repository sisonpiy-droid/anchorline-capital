"""Agents 3, 5, 6, 7 & 8: Fundamental Impact, Bull/Bear Debate, Quantitative Scoring & Portfolio Manager.

LLM calls are strictly bounded to qualitative business-impact & adversarial debate
(Agents 3, 5, 6) with instant deterministic fallback when keys are absent or unavailable.
Agents 7 (Quantitative Scoring) and 8 (Portfolio Manager) are 100% deterministic Python.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from uuid import uuid4

from anchorline.agents.llm_gateway import LLMGateway, LLMResult
from anchorline.config.pilot_rules import PilotRules
from anchorline.domain.money import pct_of_cents
from anchorline.domain.schemas import (
    DebateArgument,
    EventCategory,
    FundamentalImpactAssessment,
    MarketSnapshot,
    OrderProposal,
    OrderSide,
    PortfolioState,
    QuantScoreBreakdown,
    VerifiedNewsEvent,
)

POSITIVE_CATALYST_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bbeats\b.{0,50}\bestimates\b",
        r"\btops\b.{0,50}\bestimates\b",
        r"\bearnings\s+beat\b",
        r"\brevenue\s+beat\b",
        r"\braises\b.{0,50}\b(?:guidance|outlook|forecast|dividend)\b",
        r"\blifts\b.{0,50}\b(?:guidance|outlook|forecast)\b",
        r"\bboosts\b.{0,50}\b(?:guidance|outlook|forecast)\b",
        r"\bfda\s+(?:approv\w*|clear\w*|grant\w*)\b",
        r"\bwins\s+fda\s+(?:approval|clearance)\b",
        r"\bawarded\b.{0,65}\b(?:contract|deal|agreement)\b",
        r"\bwins\b.{0,65}\b(?:contract|deal|agreement|supply)\b",
        r"\bmulti-year\s+(?:deal|contract|agreement)\b",
        r"\brecord\s+(?:revenue|earnings|backlog|orders)\b",
        r"\bstrong\s+demand\b",
        r"\bupgrades\b",
        r"\b(?:buyback|share\s+repurchase)\b",
        r"\bstrategic\s+partnership\b",
        r"\bphase\s+3\s+success\b",
        r"\bmet\s+primary\s+endpoint\b",
        r"\bexpansion\b",
    )
)

NEGATIVE_CATALYST_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bmisses\b.{0,35}\bestimates\b",
        r"\bearnings\s+miss\b",
        r"\brevenue\s+miss\b",
        r"\b(?:cuts|lowers|slashes)\b.{0,30}\b(?:guidance|outlook|forecast)\b",
        r"\bfda\s+rejects\b",
        r"\bcomplete\s+response\s+letter\b",
        r"\bfailed\s+trial\b",
        r"\bmissed\s+primary\s+endpoint\b",
        r"\bdowngrades\b",
        r"\b(?:sec\s+investigation|doj\s+probe|antitrust\s+lawsuit)\b",
        r"\b(?:data\s+breach|recall|layoffs|bankruptcy|shortfall)\b",
        r"\b(?:cfo\s+resigns|ceo\s+ousted)\b",
        r"\bwarning\b",
        r"\bdelay\b",
    )
)

CATEGORY_SIGNIFICANCE_BASE: dict[EventCategory, float] = {
    EventCategory.EARNINGS_SURPRISE: 88.0,
    EventCategory.GUIDANCE_CHANGE: 86.0,
    EventCategory.REGULATORY_DECISION: 85.0,
    EventCategory.MERGER_ACQUISITION: 84.0,
    EventCategory.MAJOR_CONTRACT: 80.0,
    EventCategory.PRODUCT_LAUNCH: 72.0,
    EventCategory.MANAGEMENT_CHANGE: 68.0,
    EventCategory.LEGAL_LITIGATION: 66.0,
    EventCategory.ANALYST_ACTION: 62.0,
    EventCategory.MACROECONOMIC: 70.0,
    EventCategory.OTHER: 50.0,
}

CATEGORY_DURABILITY: dict[EventCategory, str] = {
    EventCategory.EARNINGS_SURPRISE: "MULTI_DAY",
    EventCategory.GUIDANCE_CHANGE: "STRUCTURAL",
    EventCategory.REGULATORY_DECISION: "STRUCTURAL",
    EventCategory.MERGER_ACQUISITION: "MULTI_DAY",
    EventCategory.MAJOR_CONTRACT: "STRUCTURAL",
    EventCategory.PRODUCT_LAUNCH: "MULTI_DAY",
    EventCategory.MANAGEMENT_CHANGE: "MULTI_DAY",
    EventCategory.LEGAL_LITIGATION: "MULTI_DAY",
    EventCategory.ANALYST_ACTION: "INTRADAY",
    EventCategory.MACROECONOMIC: "INTRADAY",
    EventCategory.OTHER: "INTRADAY",
}


@dataclass(frozen=True)
class AgentOutputEnvelope:
    payload: object
    llm_result: LLMResult | None = None


class FundamentalImpactAgent:
    """Agent 3: Evaluates business, revenue, margin & competitive moat impact."""

    def __init__(self, llm: LLMGateway) -> None:
        self.llm = llm

    async def analyze(self, event: VerifiedNewsEvent) -> tuple[FundamentalImpactAssessment, LLMResult | None]:
        sys_prompt = (
            "You are Anchorline Capital's Fundamental Impact Analyst. "
            "Assess how a verified public news event affects the company's revenue, margins, "
            "and competitive position over a 1-3 trading day window. Respond strictly as JSON with keys: "
            "revenue_impact_direction (POSITIVE|NEGATIVE|NEUTRAL), "
            "margin_impact_direction (POSITIVE|NEGATIVE|NEUTRAL), "
            "competitive_position_effect (string <=140 chars), "
            "durability_horizon (INTRADAY|MULTI_DAY|STRUCTURAL), "
            "expected_business_impact_score (number 0-100), "
            "catalyst_summary (string <=220 chars)."
        )
        user_prompt = (
            f"Ticker: {event.primary_ticker} ({event.sector})\n"
            f"Category: {event.event_category.value}\n"
            f"Source: {event.source_key} (credibility={event.source_credibility})\n"
            f"Headline: {event.headline}\n"
            f"Summary: {event.summary[:800]}"
        )
        llm_res = await self.llm.complete_json(system_prompt=sys_prompt, user_prompt=user_prompt, max_tokens=320)
        if llm_res.ok:
            try:
                d = llm_res.data
                rev = str(d.get("revenue_impact_direction", "NEUTRAL")).upper()
                mar = str(d.get("margin_impact_direction", "NEUTRAL")).upper()
                dur = str(d.get("durability_horizon", "MULTI_DAY")).upper()
                if rev not in {"POSITIVE", "NEGATIVE", "NEUTRAL"}:
                    rev = "NEUTRAL"
                if mar not in {"POSITIVE", "NEGATIVE", "NEUTRAL"}:
                    mar = "NEUTRAL"
                if dur not in {"INTRADAY", "MULTI_DAY", "STRUCTURAL"}:
                    dur = "MULTI_DAY"
                score = max(0.0, min(100.0, float(d.get("expected_business_impact_score", 60.0))))
                return (
                    FundamentalImpactAssessment(
                        revenue_impact_direction=rev,
                        margin_impact_direction=mar,
                        competitive_position_effect=str(d.get("competitive_position_effect", ""))[:200]
                        or "Material catalyst affecting near-term operating expectations.",
                        durability_horizon=dur,
                        expected_business_impact_score=Decimal(str(round(score, 2))),
                        catalyst_summary=str(d.get("catalyst_summary", ""))[:300] or event.headline,
                    ),
                    llm_res,
                )
            except Exception:
                pass

        return self._deterministic_analyze(event), llm_res

    @staticmethod
    def _deterministic_analyze(event: VerifiedNewsEvent) -> FundamentalImpactAssessment:
        text = f"{event.headline} {event.summary}"
        pos_hits = sum(1 for pat in POSITIVE_CATALYST_PATTERNS if pat.search(text))
        neg_hits = sum(1 for pat in NEGATIVE_CATALYST_PATTERNS if pat.search(text))

        if pos_hits > neg_hits:
            rev_dir = "POSITIVE"
            mar_dir = "POSITIVE" if event.event_category in {
                EventCategory.EARNINGS_SURPRISE,
                EventCategory.GUIDANCE_CHANGE,
                EventCategory.REGULATORY_DECISION,
                EventCategory.MAJOR_CONTRACT,
            } else "NEUTRAL"
        elif neg_hits > pos_hits:
            rev_dir = "NEGATIVE"
            mar_dir = "NEGATIVE"
        else:
            rev_dir = "NEUTRAL"
            mar_dir = "NEUTRAL"

        base = CATEGORY_SIGNIFICANCE_BASE.get(event.event_category, 55.0)
        dollar_boost = 8.0 if re.search(r"\$\d+(?:\.\d+)?\s*(?:billion|b\b)", text) else (
            4.0 if re.search(r"\$\d+(?:\.\d+)?\s*(?:million|m\b)", text) else 0.0
        )
        polarity_adj = min(10.0, pos_hits * 4.5) if rev_dir == "POSITIVE" else (
            -15.0 if rev_dir == "NEGATIVE" else -12.0
        )
        score = max(10.0, min(98.0, base + dollar_boost + polarity_adj - 6.0))
        durability = CATEGORY_DURABILITY.get(event.event_category, "MULTI_DAY")

        moat = (
            f"Positive {event.event_category.value.lower().replace('_', ' ')} strengthens "
            f"{event.primary_ticker}'s commercial momentum in {event.sector}."
            if rev_dir == "POSITIVE"
            else (
                f"Adverse {event.event_category.value.lower().replace('_', ' ')} introduces "
                f"downside revision risk for {event.primary_ticker}."
                if rev_dir == "NEGATIVE"
                else f"Neutral fundamental read on {event.primary_ticker}; lacks clear directional catalyst."
            )
        )
        return FundamentalImpactAssessment(
            revenue_impact_direction=rev_dir,
            margin_impact_direction=mar_dir,
            competitive_position_effect=moat,
            durability_horizon=durability,
            expected_business_impact_score=Decimal(str(round(score, 2))),
            catalyst_summary=f"{event.primary_ticker}: {event.headline[:220]}",
        )


class BullCaseAgent:
    """Agent 5: Builds the strongest evidence-backed bullish investment thesis."""

    def __init__(self, llm: LLMGateway) -> None:
        self.llm = llm

    async def build_case(
        self,
        event: VerifiedNewsEvent,
        fundamental: FundamentalImpactAssessment,
        market: MarketSnapshot,
    ) -> tuple[DebateArgument, LLMResult | None]:
        sys_prompt = (
            "You are Anchorline Capital's Bull Case Analyst. Build the strongest disciplined "
            "1-3 trading day long case strictly grounded in the provided verified event and market data. "
            "Respond as JSON with keys: headline_claim (string), key_points (array of 2-3 short strings), "
            "key_risks (array of 1-2 strings), price_target_upside_pct (number 1.5-6.0), invalidation_trigger (string)."
        )
        user_prompt = (
            f"Ticker: {event.primary_ticker} | Price: ${market.last_price_cents / 100:.2f} | "
            f"Intraday: {market.intraday_change_pct}% | RVOL: {market.relative_volume}x\n"
            f"Event ({event.event_category.value}, novelty={event.novelty_score}): {event.headline}\n"
            f"Fundamental: rev={fundamental.revenue_impact_direction}, score={fundamental.expected_business_impact_score}, "
            f"horizon={fundamental.durability_horizon}\nSummary: {event.summary[:600]}"
        )
        llm_res = await self.llm.complete_json(system_prompt=sys_prompt, user_prompt=user_prompt, max_tokens=320)
        if llm_res.ok:
            try:
                d = llm_res.data
                upside = max(1.0, min(8.0, float(d.get("price_target_upside_pct", 3.5))))
                return (
                    DebateArgument(
                        stance="BULL",
                        headline_claim=str(d.get("headline_claim", ""))[:220] or f"Catalyst-driven upside in {event.primary_ticker}.",
                        key_points=[str(x)[:180] for x in (d.get("key_points") or [])[:3]],
                        key_risks=[str(x)[:180] for x in (d.get("key_risks") or [])[:2]],
                        price_target_upside_pct=Decimal(str(round(upside, 2))),
                        invalidation_trigger=str(d.get("invalidation_trigger", ""))[:180] or "Break below entry stop-loss.",
                    ),
                    llm_res,
                )
            except Exception:
                pass

        upside = min(5.0, max(2.2, float(market.atr_pct) * 1.6))
        return (
            DebateArgument(
                stance="BULL",
                headline_claim=(
                    f"{event.event_category.value.replace('_', ' ').title()} from {event.source_key} "
                    f"drives near-term institutional repricing in {event.primary_ticker}."
                ),
                key_points=[
                    f"Verified primary catalyst ({event.event_category.value}) with {fundamental.expected_business_impact_score}/100 fundamental score.",
                    f"Tape confirmation: {market.intraday_change_pct:+}% intraday on {market.relative_volume}x relative volume.",
                    f"Liquid execution profile (${market.avg_daily_volume_usd / Decimal(1_000_000):,.0f}M ADV, {market.spread_bps} bps spread).",
                ],
                key_risks=["Post-event profit-taking if broader index momentum fades."],
                price_target_upside_pct=Decimal(str(round(upside, 2))),
                invalidation_trigger="Close below intraday VWAP or breach of hard stop-loss.",
            ),
            llm_res,
        )


class BearCaseAgent:
    """Agent 6: Adversarially challenges the Bull thesis and scores downside severity (0-15 penalty)."""

    def __init__(self, llm: LLMGateway) -> None:
        self.llm = llm

    async def challenge(
        self,
        event: VerifiedNewsEvent,
        fundamental: FundamentalImpactAssessment,
        market: MarketSnapshot,
        bull_case: DebateArgument,
    ) -> tuple[DebateArgument, Decimal, LLMResult | None]:
        sys_prompt = (
            "You are Anchorline Capital's Bear Case Adversary. Ruthlessly identify why this "
            "1-3 day long trade could fail (already priced in, weak source, negative margin read-through, "
            "macro headwind, low liquidity). Respond as JSON with keys: headline_claim (string), "
            "key_points (array of 2-3 strings), key_risks (array of 2 strings), "
            "invalidation_trigger (string), severity_penalty (number 0-15; >=10 means severe flaw)."
        )
        user_prompt = (
            f"Ticker: {event.primary_ticker} | Intraday: {market.intraday_change_pct}% | RVOL: {market.relative_volume}x | "
            f"SPY: {market.spy_intraday_pct}%\n"
            f"Bull Claim: {bull_case.headline_claim}\n"
            f"Event: {event.headline}\n"
            f"Fundamental: rev={fundamental.revenue_impact_direction}, mar={fundamental.margin_impact_direction}"
        )
        llm_res = await self.llm.complete_json(system_prompt=sys_prompt, user_prompt=user_prompt, max_tokens=320)
        if llm_res.ok:
            try:
                d = llm_res.data
                penalty = Decimal(str(round(max(0.0, min(15.0, float(d.get("severity_penalty", 4.0)))), 2)))
                return (
                    DebateArgument(
                        stance="BEAR",
                        headline_claim=str(d.get("headline_claim", ""))[:220] or "Execution and priced-in risks challenge upside.",
                        key_points=[str(x)[:180] for x in (d.get("key_points") or [])[:3]],
                        key_risks=[str(x)[:180] for x in (d.get("key_risks") or [])[:2]],
                        invalidation_trigger=str(d.get("invalidation_trigger", ""))[:180] or "Sustained breakout above high.",
                    ),
                    penalty,
                    llm_res,
                )
            except Exception:
                pass

        # Deterministic adversarial stress check
        penalty_f = 2.0
        points: list[str] = []
        if float(market.intraday_change_pct) > 6.0:
            penalty_f += 6.5
            points.append(f"Move already extended ({market.intraday_change_pct:+}% intraday), raising mean-reversion chase risk.")
        if float(market.intraday_change_pct) < -1.0:
            penalty_f += 7.5
            points.append(f"Negative price action ({market.intraday_change_pct}%) contradicts bullish headline read.")
        if float(event.source_credibility) < 0.65:
            penalty_f += 3.5
            points.append(f"Moderate source reliability ({event.source_credibility}) increases false-positive probability.")
        if float(market.spy_intraday_pct) <= -1.0:
            penalty_f += 2.5
            points.append(f"Broad market headwind (SPY {market.spy_intraday_pct}%) may cap follow-through.")
        if fundamental.revenue_impact_direction != "POSITIVE":
            penalty_f += 8.0
            points.append(f"Fundamental revenue read is {fundamental.revenue_impact_direction}, not unambiguously positive.")
        if not points:
            points = [
                "Catalyst upside could fade quickly if institutional volume dries up after initial reaction.",
                "Short 1-3 trading day holding window limits recovery time if market volatility spikes.",
            ]

        penalty = Decimal(str(round(min(15.0, penalty_f), 2)))
        return (
            DebateArgument(
                stance="BEAR",
                headline_claim=points[0],
                key_points=points[:3],
                key_risks=[
                    "Overnight gap-down risk against stop-loss.",
                    "Sector rotation or macro headline reversal within 3-day window.",
                ],
                invalidation_trigger="Sustained high-volume bid holding above entry midpoint.",
            ),
            penalty,
            llm_res,
        )


class QuantitativeScoringAgent:
    """Agent 7: 100% deterministic, explainable 8-factor opportunity scorer."""

    @staticmethod
    def score(
        *,
        event: VerifiedNewsEvent,
        fundamental: FundamentalImpactAssessment,
        market: MarketSnapshot,
        bull: DebateArgument,
        bear_penalty: Decimal,
        rules: PilotRules,
        category_weight_multiplier: Decimal = Decimal("1.0"),
    ) -> tuple[QuantScoreBreakdown, Decimal, Decimal]:
        """Return (QuantScoreBreakdown, calibrated_stop_loss_pct, calibrated_take_profit_pct)."""
        # 1. News significance (0-100)
        base_sig = CATEGORY_SIGNIFICANCE_BASE.get(event.event_category, 55.0)
        news_sig = min(100.0, max(10.0, base_sig * float(category_weight_multiplier)))

        # 2. Source reliability (0-100)
        source_rel = min(100.0, max(0.0, float(event.source_credibility) * 100.0))

        # 3. Event novelty (0-100)
        novelty = float(event.novelty_score)

        # 4. Expected business impact (0-100)
        biz_impact = float(fundamental.expected_business_impact_score)

        # 5. Market reaction / confirmation (0-100)
        mkt_conf = float(market.market_confirmation_score)

        # 6. Liquidity score (0-100)
        adv_m = float(market.avg_daily_volume_usd) / 1_000_000.0
        liq_score = min(100.0, 45.0 + min(45.0, (adv_m / 200.0) * 45.0) + (10.0 if float(market.spread_bps) <= 5.0 else 3.0))

        # 7. Volatility fit (0-100; sweet spot ATR 1.0% - 4.0% for 1-3d catalyst trades)
        atr = float(market.atr_pct)
        if 1.0 <= atr <= 4.0:
            vol_fit = 90.0
        elif 0.6 <= atr < 1.0 or 4.0 < atr <= 6.0:
            vol_fit = 72.0
        else:
            vol_fit = 45.0

        # 8. Risk / Reward calibration bounded by PilotRules
        sl_pct = min(rules.stop_loss_pct, Decimal(str(round(max(1.25, min(2.5, atr * 0.95)), 2))))
        desired_tp = float(bull.price_target_upside_pct or Decimal("3.5"))
        tp_pct = min(rules.take_profit_pct, Decimal(str(round(max(2.2, min(4.5, desired_tp)), 2))))
        rr_ratio = Decimal(str(round(float(tp_pct) / float(sl_pct), 2))) if sl_pct > 0 else Decimal("1.5")
        rr_score = min(100.0, max(20.0, float(rr_ratio) * 45.0))

        weighted = (
            0.20 * news_sig
            + 0.18 * source_rel
            + 0.14 * biz_impact
            + 0.14 * mkt_conf
            + 0.10 * novelty
            + 0.10 * rr_score
            + 0.08 * liq_score
            + 0.06 * vol_fit
            - float(bear_penalty)
        )
        # Hard directional gate: long-only system must never assign high conviction to NEGATIVE fundamental catalysts
        if fundamental.revenue_impact_direction == "NEGATIVE":
            weighted = min(weighted, 30.0)
        elif fundamental.revenue_impact_direction == "NEUTRAL":
            weighted = min(weighted, 58.0)

        composite = Decimal(str(round(max(0.0, min(100.0, weighted)), 2)))

        # Expected holding period (1-3 trading days, clamped to rules.max_holding_trading_days)
        raw_hold = 1 if fundamental.durability_horizon == "INTRADAY" else (2 if fundamental.durability_horizon == "MULTI_DAY" else 3)
        hold_days = max(1, min(raw_hold, rules.max_holding_trading_days, 3))

        breakdown = QuantScoreBreakdown(
            news_significance=Decimal(str(round(news_sig, 2))),
            source_reliability=Decimal(str(round(source_rel, 2))),
            event_novelty=Decimal(str(round(novelty, 2))),
            expected_business_impact=Decimal(str(round(biz_impact, 2))),
            market_reaction=Decimal(str(round(mkt_conf, 2))),
            liquidity_score=Decimal(str(round(liq_score, 2))),
            volatility_fit=Decimal(str(round(vol_fit, 2))),
            risk_reward_ratio=rr_ratio,
            composite_conviction=composite,
            expected_holding_days=hold_days,
        )
        return breakdown, sl_pct, tp_pct


class PortfolioManagerAgent:
    """Agent 8: Selects top-conviction opportunities, sizes allocations & writes auditable rationales."""

    @staticmethod
    def build_proposal(
        *,
        event: VerifiedNewsEvent,
        fundamental: FundamentalImpactAssessment,
        market: MarketSnapshot,
        bull: DebateArgument,
        bear: DebateArgument,
        quant: QuantScoreBreakdown,
        stop_loss_pct: Decimal,
        take_profit_pct: Decimal,
        portfolio: PortfolioState,
        rules: PilotRules,
        thesis_id: str | None = None,
    ) -> OrderProposal | None:
        """Return an OrderProposal if conviction clears rules.min_conviction_score, else None."""
        if quant.composite_conviction < rules.min_conviction_score:
            return None
        if fundamental.revenue_impact_direction != "POSITIVE":
            return None

        # Conviction-tiered sizing inside safe single-stock cap (5.5% to 9.5% of equity)
        safe_cap_pct = max(Decimal("1.0"), rules.max_position_pct - rules.execution_buffer_pct)
        conv = float(quant.composite_conviction)
        if conv >= 84.0:
            target_pct = min(safe_cap_pct, Decimal("9.5"))
        elif conv >= 76.0:
            target_pct = min(safe_cap_pct, Decimal("8.0"))
        else:
            target_pct = min(safe_cap_pct, Decimal("6.25"))

        # Inverse-volatility damping for higher-ATR names (> 3.5% ATR)
        if float(market.atr_pct) > 3.5:
            target_pct = max(Decimal("3.0"), (target_pct * Decimal("0.82")).quantize(Decimal("0.01")))

        requested_notional = pct_of_cents(portfolio.equity_cents, target_pct, round_down=True)
        tid = thesis_id or str(uuid4())
        idempotency_key = f"buy-{event.primary_ticker.lower()}-{event.news_event_id[:16]}"

        rationale = (
            f"[{event.event_category.value}] {event.primary_ticker} ({event.sector}) — "
            f"Catalyst: {event.headline} (Source: {event.source_key}, credibility {event.source_credibility}). "
            f"Bull thesis: {bull.headline_claim} "
            f"Fundamental impact: {fundamental.competitive_position_effect} "
            f"Market confirmation: {market.intraday_change_pct:+}% intraday on {market.relative_volume}x RVOL. "
            f"Bear counterargument: {bear.headline_claim} "
            f"Composite conviction: {quant.composite_conviction}/100 (R:R {quant.risk_reward_ratio}x). "
            f"Exit discipline: Take-profit +{take_profit_pct}%, stop-loss -{stop_loss_pct}%, "
            f"mandatory close within {quant.expected_holding_days} trading day(s) (hard max {rules.max_holding_trading_days}d). "
            f"Verified link: {event.canonical_url}"
        )

        return OrderProposal(
            idempotency_key=idempotency_key,
            thesis_id=tid,
            news_event_id=event.news_event_id,
            symbol=event.primary_ticker,
            sector=event.sector,
            side=OrderSide.BUY,
            requested_notional_cents=requested_notional,
            conviction_score=quant.composite_conviction,
            source_key=event.source_key,
            source_credibility=event.source_credibility,
            event_category=event.event_category,
            written_rationale=rationale,
            supporting_urls=[event.canonical_url],
            all_supporting_urls_verified=event.url_verified,
            suggested_stop_loss_pct=stop_loss_pct,
            suggested_take_profit_pct=take_profit_pct,
            expected_holding_days=quant.expected_holding_days,
        )
