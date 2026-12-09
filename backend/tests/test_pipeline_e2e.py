"""End-to-end tests for the orchestrated 9-agent pipeline + DB persistence + API exposure."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from anchorline.agents.pipeline import InvestmentPipelineOrchestrator
from anchorline.audit.ledger import AuditLedger
from anchorline.config.settings import Settings
from anchorline.db.models import (
    AgentDecisionRow,
    AgentRunRow,
    NewsEventRow,
    RiskCheckRow,
    TradeThesisRow,
)
from anchorline.db.session import DatabaseManager
from anchorline.domain.schemas import DiscoveredNewsItem, MarketSnapshot, PortfolioState


@pytest.mark.asyncio
async def test_full_pipeline_persists_all_stages_and_enforces_multi_candidate_cash_budget(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    now = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)
    orchestrator = InvestmentPipelineOrchestrator(test_settings)

    items = [
        # 1. Strong positive SEC 8-K for MSFT -> should APPROVE
        DiscoveredNewsItem(
            source_key="sec_edgar_8k",
            source_name="SEC EDGAR Form 8-K",
            headline="Microsoft awarded $4.2B federal cloud infrastructure contract in Item 1.01 filing",
            summary="Multi-year federal deal raises cloud backlog and full-year revenue outlook by 8%.",
            canonical_url="https://www.sec.gov/Archives/edgar/data/789019/msft-8k-2026.htm",
            published_at=now - timedelta(minutes=45),
        ),
        # 2. Strong positive FDA approval for LLY -> should APPROVE (and deduct pending cash)
        DiscoveredNewsItem(
            source_key="fda_press",
            source_name="FDA Press Announcements",
            headline="Eli Lilly wins FDA approval for $3.1B next-generation metabolic therapy",
            summary="FDA approves therapy ahead of schedule with strong commercial demand outlook.",
            canonical_url="https://www.fda.gov/news-events/press-announcements/lly-2026",
            published_at=now - timedelta(minutes=30),
        ),
        # 3. Clickbait rumor -> rejected at Agent 2 (never creates AgentRun)
        DiscoveredNewsItem(
            source_key="yahoo_finance",
            source_name="Yahoo Finance",
            headline="3 Stocks to Buy Now — Unconfirmed rumor on Tesla robotaxi",
            summary="Speculation swirls on social media.",
            canonical_url="https://finance.yahoo.com/news/tsla-rumor-2026.html",
            published_at=now - timedelta(minutes=20),
        ),
        # 4. Negative earnings miss -> evaluated, skipped at Agent 7/8 (never proposed to Risk)
        DiscoveredNewsItem(
            source_key="reuters_business",
            source_name="Reuters Business",
            headline="Intel misses estimates and cuts guidance amid foundry shortfall",
            summary="Revenue miss and lower full-year outlook pressure margins.",
            canonical_url="https://www.reuters.com/technology/intel-q4-miss-2026",
            published_at=now - timedelta(minutes=25),
        ),
    ]

    snapshots = {
        "SPY": MarketSnapshot(
            symbol="SPY",
            last_price_cents=60_000,
            quote_timestamp=now,
            intraday_change_pct=Decimal("0.4"),
            relative_volume=Decimal("1.1"),
            avg_daily_volume_usd=Decimal(35_000_000_000),
            market_cap_usd=Decimal(600_000_000_000),
            atr_pct=Decimal("1.1"),
            spread_bps=Decimal("0.5"),
            market_confirmation_score=Decimal("75.0"),
        ),
        "MSFT": MarketSnapshot(
            symbol="MSFT",
            last_price_cents=42_000,
            quote_timestamp=now,
            intraday_change_pct=Decimal("2.3"),
            relative_volume=Decimal("2.0"),
            avg_daily_volume_usd=Decimal(9_500_000_000),
            market_cap_usd=Decimal(3_100_000_000_000),
            atr_pct=Decimal("1.8"),
            spread_bps=Decimal("1.5"),
            market_confirmation_score=Decimal("90.0"),
        ),
        "LLY": MarketSnapshot(
            symbol="LLY",
            last_price_cents=80_000,
            quote_timestamp=now,
            intraday_change_pct=Decimal("2.9"),
            relative_volume=Decimal("2.2"),
            avg_daily_volume_usd=Decimal(3_000_000_000),
            market_cap_usd=Decimal(780_000_000_000),
            atr_pct=Decimal("2.1"),
            spread_bps=Decimal("2.0"),
            market_confirmation_score=Decimal("92.0"),
        ),
        "INTC": MarketSnapshot(
            symbol="INTC",
            last_price_cents=2_200,
            quote_timestamp=now,
            intraday_change_pct=Decimal("-5.2"),
            relative_volume=Decimal("2.5"),
            avg_daily_volume_usd=Decimal(1_800_000_000),
            market_cap_usd=Decimal(100_000_000_000),
            atr_pct=Decimal("3.4"),
            spread_bps=Decimal("3.0"),
            market_confirmation_score=Decimal("32.0"),
        ),
    }

    portfolio = PortfolioState(
        as_of=now,
        equity_cents=10_000_000,
        cash_cents=10_000_000,
    )

    with db_manager.session() as db:
        res = await orchestrator.run_discovery_to_risk_cycle(
            db,
            portfolio,
            injected_items=items,
            injected_snapshots=snapshots,
            verify_http_live=False,
            now_utc=now,
        )
        assert res.discovered_count == 4
        assert res.verified_count == 3  # Rumor filtered out
        assert res.rejected_news_counts.get("REJECTED_RUMOR") == 1
        assert len(res.approved_proposals) == 2  # MSFT and LLY approved; INTC skipped
        approved_syms = {p.symbol for p, _ in res.approved_proposals}
        assert approved_syms == {"MSFT", "LLY"}
        for _prop, verdict in res.approved_proposals:
            assert verdict.approved_notional_cents <= 965_000  # Strictly <= 9.65% < 10%

        # Verify all relational tables were populated cleanly
        assert db.execute(select(func.count(NewsEventRow.id))).scalar_one() == 3
        assert db.execute(select(func.count(AgentRunRow.id))).scalar_one() == 3
        assert db.execute(select(func.count(TradeThesisRow.id))).scalar_one() == 2
        assert db.execute(select(func.count(RiskCheckRow.id))).scalar_one() == 2
        # 2 approved runs * 7 agent stages (3..9) + 1 skipped run * 6 stages (3..8) = 20 decisions
        assert db.execute(select(func.count(AgentDecisionRow.id))).scalar_one() == 20

        chain_ok, audit_count = AuditLedger.verify_chain(db)
        assert chain_ok is True and audit_count >= 2


def test_pipeline_and_news_api_endpoints_return_clean_empty_or_live_data(
    api_client: TestClient,
) -> None:
    r_runs = api_client.get("/api/pipeline/runs")
    assert r_runs.status_code == 200
    assert r_runs.json()["runs"] == []

    r_news = api_client.get("/api/news/events")
    assert r_news.status_code == 200
    assert r_news.json()["events"] == []
