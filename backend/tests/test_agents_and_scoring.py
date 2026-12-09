"""Tests for Agents 3-8 (Fundamental, Market Intel, Bull/Bear, Quant, Portfolio Mgr) & LLM Gateway."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from anchorline.agents.llm_gateway import LLMGateway
from anchorline.agents.market_intel import MarketIntelligenceAgent, score_market_confirmation
from anchorline.agents.research_and_decision import (
    BearCaseAgent,
    BullCaseAgent,
    FundamentalImpactAgent,
    PortfolioManagerAgent,
    QuantitativeScoringAgent,
)
from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import Settings
from anchorline.domain.schemas import (
    EventCategory,
    MarketSnapshot,
    PortfolioState,
    VerifiedNewsEvent,
)


def _sample_verified_event(
    *,
    headline: str = "Eli Lilly wins FDA approval for next-generation $3.5B metabolic therapy",
    summary: str = "FDA approves therapy ahead of schedule; company raises full-year revenue outlook by 12%.",
    ticker: str = "LLY",
    sector: str = "Healthcare",
    category: EventCategory = EventCategory.REGULATORY_DECISION,
    credibility: Decimal = Decimal("0.88"),
) -> VerifiedNewsEvent:
    return VerifiedNewsEvent(
        news_event_id="evt-lly-001",
        canonical_url="https://www.fda.gov/news-events/press-announcements/lly-approval-2026",
        url_verified=True,
        http_status=200,
        source_key="fda_press",
        source_credibility=credibility,
        headline=headline,
        summary=summary,
        published_at=datetime(2026, 12, 14, 14, 0, tzinfo=UTC),
        primary_ticker=ticker,
        sector=sector,
        event_category=category,
        novelty_score=Decimal("88.0"),
    )


def test_market_confirmation_rewards_healthy_breakout_and_penalizes_chase_or_crash() -> None:
    healthy = score_market_confirmation(
        intraday_change_pct=Decimal("2.4"),
        relative_volume=Decimal("2.1"),
        spread_bps=Decimal("2.0"),
        atr_pct=Decimal("2.0"),
        spy_intraday_pct=Decimal("0.3"),
    )
    chased = score_market_confirmation(
        intraday_change_pct=Decimal("12.5"),
        relative_volume=Decimal("2.1"),
        spread_bps=Decimal("2.0"),
        atr_pct=Decimal("2.0"),
        spy_intraday_pct=Decimal("0.3"),
    )
    falling_knife = score_market_confirmation(
        intraday_change_pct=Decimal("-4.5"),
        relative_volume=Decimal("2.1"),
        spread_bps=Decimal("2.0"),
        atr_pct=Decimal("2.0"),
        spy_intraday_pct=Decimal("0.3"),
    )
    assert healthy >= Decimal("85")
    assert chased < healthy - Decimal("20")
    assert falling_knife < Decimal("55")


@pytest.mark.asyncio
async def test_market_intel_yahoo_adapter_parses_real_chart_shape() -> None:
    def mock_yahoo(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "regularMarketPrice": 428.50,
                                "chartPreviousClose": 420.00,
                                "regularMarketTime": 1797260400,
                            },
                            "indicators": {
                                "quote": [
                                    {
                                        "close": [415.0, 418.0, 420.0, 428.5],
                                        "high": [418.0, 421.0, 423.0, 431.0],
                                        "low": [412.0, 416.0, 418.0, 422.0],
                                        "volume": [18_000_000, 19_000_000, 20_000_000, 36_000_000],
                                    }
                                ]
                            },
                        }
                    ]
                }
            },
        )

    agent = MarketIntelligenceAgent(Settings(), transport=httpx.MockTransport(mock_yahoo))
    snap = await agent.get_snapshot("MSFT")
    assert snap is not None
    assert snap.last_price_cents == 42_850
    assert snap.intraday_change_pct == Decimal("2.02")
    assert snap.relative_volume > Decimal("1.5")
    assert snap.market_confirmation_score >= Decimal("80")


@pytest.mark.asyncio
async def test_deterministic_agents_approve_strong_positive_and_reject_negative_catalyst(
    sample_portfolio: PortfolioState,
    base_rules: PilotRules,
    sample_market: MarketSnapshot,
) -> None:
    llm = LLMGateway(Settings(openrouter_api_key="", gemini_api_key=""))
    fund_agent = FundamentalImpactAgent(llm)
    bull_agent = BullCaseAgent(llm)
    bear_agent = BearCaseAgent(llm)

    # Strong positive FDA approval -> clears conviction gate and produces complete OrderProposal
    pos_event = _sample_verified_event()
    lly_mkt = sample_market.model_copy(update={"symbol": "LLY", "last_price_cents": 82_000})
    fund, _ = await fund_agent.analyze(pos_event)
    assert fund.revenue_impact_direction == "POSITIVE"
    bull, _ = await bull_agent.build_case(pos_event, fund, lly_mkt)
    bear, penalty, _ = await bear_agent.challenge(pos_event, fund, lly_mkt, bull)
    quant, sl, tp = QuantitativeScoringAgent.score(
        event=pos_event,
        fundamental=fund,
        market=lly_mkt,
        bull=bull,
        bear_penalty=penalty,
        rules=base_rules,
    )
    assert quant.composite_conviction >= Decimal("75")
    proposal = PortfolioManagerAgent.build_proposal(
        event=pos_event,
        fundamental=fund,
        market=lly_mkt,
        bull=bull,
        bear=bear,
        quant=quant,
        stop_loss_pct=sl,
        take_profit_pct=tp,
        portfolio=sample_portfolio,
        rules=base_rules,
    )
    assert proposal is not None
    assert proposal.symbol == "LLY"
    assert len(proposal.written_rationale) >= 120
    assert pos_event.canonical_url in proposal.written_rationale

    # Negative FDA rejection -> hard directional gate keeps conviction <= 30, Portfolio Manager skips
    neg_event = _sample_verified_event(
        headline="FDA rejects trial application with complete response letter; company cuts guidance",
        summary="Trial missed primary endpoint causing revenue shortfall and layoffs.",
    )
    neg_fund, _ = await fund_agent.analyze(neg_event)
    assert neg_fund.revenue_impact_direction == "NEGATIVE"
    neg_bull, _ = await bull_agent.build_case(neg_event, neg_fund, lly_mkt)
    neg_bear, neg_pen, _ = await bear_agent.challenge(neg_event, neg_fund, lly_mkt, neg_bull)
    neg_quant, nsl, ntp = QuantitativeScoringAgent.score(
        event=neg_event,
        fundamental=neg_fund,
        market=lly_mkt,
        bull=neg_bull,
        bear_penalty=neg_pen,
        rules=base_rules,
    )
    assert neg_quant.composite_conviction <= Decimal("30")
    assert (
        PortfolioManagerAgent.build_proposal(
            event=neg_event,
            fundamental=neg_fund,
            market=lly_mkt,
            bull=neg_bull,
            bear=neg_bear,
            quant=neg_quant,
            stop_loss_pct=nsl,
            take_profit_pct=ntp,
            portfolio=sample_portfolio,
            rules=base_rules,
        )
        is None
    )


@pytest.mark.asyncio
async def test_llm_gateway_openrouter_live_json_and_token_accounting() -> None:
    def mock_openrouter(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"revenue_impact_direction": "POSITIVE", "margin_impact_direction": "POSITIVE", "competitive_position_effect": "Expands cloud backlog", "durability_horizon": "STRUCTURAL", "expected_business_impact_score": 88, "catalyst_summary": "Major federal contract win"}'
                        }
                    }
                ],
                "usage": {"prompt_tokens": 450, "completion_tokens": 110},
            },
        )

    settings = Settings(openrouter_api_key="sk-or-test-key", openrouter_model="google/gemini-2.5-flash")
    gw = LLMGateway(settings, transport=httpx.MockTransport(mock_openrouter))
    res = await gw.complete_json(system_prompt="test", user_prompt="test")
    assert res.ok is True
    assert res.execution_mode == "LIVE_LLM"
    assert res.prompt_tokens == 450 and res.completion_tokens == 110
    assert res.cost_micro_usd > 0
    assert res.data["revenue_impact_direction"] == "POSITIVE"
