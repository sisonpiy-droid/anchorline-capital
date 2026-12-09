"""Central Multi-Agent Pipeline Orchestrator (Agents 1 -> 9 + DB Persistence & Audit)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from anchorline.agents.llm_gateway import LLMGateway, LLMResult
from anchorline.agents.market_intel import MarketIntelligenceAgent
from anchorline.agents.research_and_decision import (
    CATEGORY_SIGNIFICANCE_BASE,
    BearCaseAgent,
    BullCaseAgent,
    FundamentalImpactAgent,
    PortfolioManagerAgent,
    QuantitativeScoringAgent,
)
from anchorline.audit.costs import CostTracker
from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import Settings
from anchorline.db.models import (
    AgentDecisionRow,
    AgentRunRow,
    NewsEventRow,
    NewsSourceRow,
    PilotConfigRow,
    RiskCheckRow,
    TradeThesisRow,
)
from anchorline.domain.calendar import compute_max_exit_date, ny_now
from anchorline.domain.schemas import (
    DiscoveredNewsItem,
    MarketSnapshot,
    OrderProposal,
    PortfolioState,
    RiskVerdict,
)
from anchorline.learning.engine import PerformanceLearningEngine
from anchorline.news.harvester import NewsDiscoveryAgent
from anchorline.news.verifier import NewsVerificationAgent, compute_dedup_hash
from anchorline.risk.manager import RiskManager


@dataclass
class EvaluatedCandidate:
    symbol: str
    news_event_id: str
    thesis_id: str
    conviction: Decimal
    proposal: OrderProposal | None
    risk_verdict: RiskVerdict | None
    status: str  # RISK_APPROVED | RISK_REJECTED | BELOW_THRESHOLD | NO_MARKET_DATA


@dataclass
class PipelineCycleResult:
    trace_id: str
    discovered_count: int = 0
    verified_count: int = 0
    rejected_news_counts: dict[str, int] = field(default_factory=dict)
    evaluated_candidates: list[EvaluatedCandidate] = field(default_factory=list)
    approved_proposals: list[tuple[OrderProposal, RiskVerdict]] = field(default_factory=list)
    harvester_errors: list[str] = field(default_factory=list)
    total_llm_tokens: int = 0
    total_llm_micro_usd: int = 0


class InvestmentPipelineOrchestrator:
    """Coordinates Agents 1-9 with complete relational persistence and audit trails."""

    def __init__(
        self,
        settings: Settings,
        *,
        discovery_agent: NewsDiscoveryAgent | None = None,
        verification_agent: NewsVerificationAgent | None = None,
        market_agent: MarketIntelligenceAgent | None = None,
        llm_gateway: LLMGateway | None = None,
        risk_manager: RiskManager | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm_gateway or LLMGateway(settings)
        self.discovery = discovery_agent or NewsDiscoveryAgent(settings)
        self.verifier = verification_agent or NewsVerificationAgent()
        self.market = market_agent or MarketIntelligenceAgent(settings)
        self.fundamental = FundamentalImpactAgent(self.llm)
        self.bull = BullCaseAgent(self.llm)
        self.bear = BearCaseAgent(self.llm)
        self.risk = risk_manager or RiskManager(
            alpaca_base_url=settings.alpaca_base_url,
            pilot_end_date=settings.pilot_end_date,
        )

    @staticmethod
    def _load_active_rules(db: Session) -> PilotRules:
        row = db.execute(
            select(PilotConfigRow)
            .where(PilotConfigRow.is_active.is_(True))
            .order_by(desc(PilotConfigRow.version))
            .limit(1)
        ).scalar_one_or_none()
        return PilotRules.model_validate(row.rules_json) if row else PilotRules()

    def _record_decision(
        self,
        db: Session,
        *,
        run_id: str,
        agent_name: str,
        stage_order: int,
        verdict: str,
        confidence: Decimal,
        output_dict: dict[str, Any],
        latency_ms: int,
        llm_res: LLMResult | None = None,
        trace_id: str | None = None,
    ) -> tuple[int, int]:
        tokens = 0
        micro = 0
        mode = "DETERMINISTIC"
        model_used = "deterministic"
        tin = 0
        tout = 0
        if llm_res is not None and llm_res.execution_mode == "LIVE_LLM":
            mode = "LIVE_LLM"
            model_used = llm_res.model
            tin = llm_res.prompt_tokens
            tout = llm_res.completion_tokens
            tokens = tin + tout
            micro = llm_res.cost_micro_usd
            if tokens > 0:
                CostTracker.record_llm_usage(
                    db,
                    provider=llm_res.provider,
                    model=llm_res.model,
                    tokens_in=tin,
                    tokens_out=tout,
                    trace_id=trace_id,
                    notes=f"{agent_name} stage={stage_order}",
                )

        db.add(
            AgentDecisionRow(
                run_id=run_id,
                agent_name=agent_name,
                stage_order=stage_order,
                execution_mode=mode,
                model_used=model_used,
                prompt_tokens=tin,
                completion_tokens=tout,
                cost_cents=round(micro / 10_000),
                latency_ms=latency_ms,
                verdict=verdict,
                confidence=confidence,
                structured_output_json=output_dict,
            )
        )
        return tokens, micro

    async def run_discovery_to_risk_cycle(
        self,
        db: Session,
        portfolio: PortfolioState,
        *,
        injected_items: list[DiscoveredNewsItem] | None = None,
        injected_snapshots: dict[str, MarketSnapshot] | None = None,
        verify_http_live: bool = True,
        max_candidates_to_evaluate: int = 12,
        now_utc: datetime | None = None,
    ) -> PipelineCycleResult:
        """Run Agents 1 -> 9 end-to-end and persist full decision provenance to DB."""
        now = now_utc or datetime.now(UTC)
        trace_id = f"trc_{uuid4().hex[:16]}"
        result = PipelineCycleResult(trace_id=trace_id)
        rules = self._load_active_rules(db)

        CostTracker.ensure_daily_infra_cost(
            db,
            cost_date=ny_now(now).date(),
            daily_fixed_usd=self.settings.daily_infra_fixed_cost_usd,
        )

        # Load active news sources & learned category signal weights from DB
        sources_rows = list(
            db.execute(select(NewsSourceRow).where(NewsSourceRow.status != "BLOCKED")).scalars()
        )
        sources_by_key = {s.source_key: s for s in sources_rows}
        category_multipliers = PerformanceLearningEngine.compute_category_multipliers(db)

        # AGENT 1: News Discovery
        if injected_items is not None:
            discovered = list(injected_items)
        else:
            active_feed_dicts = [
                {
                    "source_key": s.source_key,
                    "display_name": s.display_name,
                    "feed_url": s.feed_url,
                }
                for s in sources_rows
            ]
            discovered, harvest_errors = await self.discovery.discover(active_feed_dicts)
            result.harvester_errors = harvest_errors
        result.discovered_count = len(discovered)

        # Load existing dedup hashes & recent headlines for Agent 2
        existing_hashes = {
            row[0] for row in db.execute(select(NewsEventRow.dedup_hash)).all()
        }
        recent_rows = list(
            db.execute(
                select(NewsEventRow).order_by(desc(NewsEventRow.discovered_at)).limit(200)
            ).scalars()
        )
        recent_by_ticker: dict[str, list[str]] = {}
        for rr in recent_rows:
            if rr.primary_ticker:
                recent_by_ticker.setdefault(rr.primary_ticker, []).append(rr.headline)

        # Fetch SPY intraday regime once per cycle (if live market data used)
        spy_chg = Decimal(0)
        if injected_snapshots and "SPY" in injected_snapshots:
            spy_chg = injected_snapshots["SPY"].intraday_change_pct
        elif injected_snapshots is None:
            spy_snap = await self.market.get_snapshot("SPY")
            if spy_snap is not None:
                spy_chg = spy_snap.intraday_change_pct

        # AGENT 2: Verification & Persistence
        verified_events = []
        for item in discovered:
            src_row = sources_by_key.get(item.source_key)
            if src_row is None:
                result.rejected_news_counts["UNKNOWN_OR_BLOCKED_SOURCE"] = (
                    result.rejected_news_counts.get("UNKNOWN_OR_BLOCKED_SOURCE", 0) + 1
                )
                continue

            ver_event, status, detail = await self.verifier.verify_item(
                item,
                source_credibility=src_row.credibility_score,
                existing_hashes=existing_hashes,
                recent_headlines_by_ticker=recent_by_ticker,
                now_utc=now,
                verify_http_live=verify_http_live,
            )
            if ver_event is None:
                result.rejected_news_counts[status] = result.rejected_news_counts.get(status, 0) + 1
                continue

            dedup_hash = compute_dedup_hash(
                ver_event.primary_ticker, ver_event.headline, ver_event.published_at
            )
            existing_hashes.add(dedup_hash)
            recent_by_ticker.setdefault(ver_event.primary_ticker, []).append(ver_event.headline)

            news_row = NewsEventRow(
                id=ver_event.news_event_id,
                source_id=src_row.id,
                dedup_hash=dedup_hash,
                canonical_url=ver_event.canonical_url,
                url_verified=ver_event.url_verified,
                http_status=ver_event.http_status,
                url_verified_at=now,
                headline=ver_event.headline,
                summary=ver_event.summary,
                published_at=ver_event.published_at,
                discovered_at=now,
                primary_ticker=ver_event.primary_ticker,
                tickers_json=[ver_event.primary_ticker],
                sector=ver_event.sector,
                event_category=ver_event.event_category.value,
                verification_status="VERIFIED",
                novelty_score=ver_event.novelty_score,
                raw_metadata_json={"verification_detail": detail},
            )
            db.add(news_row)
            verified_events.append((ver_event, src_row))

        db.flush()
        result.verified_count = len(verified_events)

        # Rank verified events by (source_credibility * novelty) and evaluate top N
        # Weight by catalyst type so earnings/M&A/guidance outrank generic market recaps.
        verified_events.sort(
            key=lambda pair: float(pair[0].source_credibility)
            * float(pair[0].novelty_score)
            * CATEGORY_SIGNIFICANCE_BASE.get(pair[0].event_category, 55.0),
            reverse=True,
        )

        for idx, (ver_event, _src_row) in enumerate(verified_events[:max_candidates_to_evaluate]):
            # idx keeps traces unique when several events in one cycle share a ticker
            run_trace = f"{trace_id}_{idx}_{ver_event.primary_ticker.lower()}"
            run_row = AgentRunRow(
                trace_id=run_trace,
                cycle_type="OPPORTUNITY_EVAL",
                news_event_id=ver_event.news_event_id,
                symbol=ver_event.primary_ticker,
                status="RUNNING",
                started_at=now,
            )
            db.add(run_row)
            db.flush()

            run_tokens = 0
            run_micro = 0

            # AGENT 3: Fundamental Impact
            t0 = time.perf_counter()
            fund, fund_llm = await self.fundamental.analyze(ver_event)
            dt_ms = int((time.perf_counter() - t0) * 1000)
            tk, mc = self._record_decision(
                db,
                run_id=run_row.id,
                agent_name="FundamentalImpactAgent",
                stage_order=3,
                verdict=fund.revenue_impact_direction,
                confidence=fund.expected_business_impact_score,
                output_dict=fund.model_dump(mode="json"),
                latency_ms=dt_ms,
                llm_res=fund_llm,
                trace_id=run_trace,
            )
            run_tokens += tk
            run_micro += mc

            # AGENT 4: Market Intelligence
            t0 = time.perf_counter()
            if injected_snapshots is not None:
                mkt = injected_snapshots.get(ver_event.primary_ticker)
            else:
                mkt = await self.market.get_snapshot(
                    ver_event.primary_ticker, spy_intraday_pct=spy_chg
                )
            dt_ms = int((time.perf_counter() - t0) * 1000)
            if mkt is None:
                self._record_decision(
                    db,
                    run_id=run_row.id,
                    agent_name="MarketIntelligenceAgent",
                    stage_order=4,
                    verdict="NO_DATA",
                    confidence=Decimal(0),
                    output_dict={"error": "Unable to fetch valid market snapshot."},
                    latency_ms=dt_ms,
                )
                run_row.status = "COMPLETED"
                run_row.final_action = "NO_MARKET_DATA"
                run_row.completed_at = datetime.now(UTC)
                result.evaluated_candidates.append(
                    EvaluatedCandidate(
                        symbol=ver_event.primary_ticker,
                        news_event_id=ver_event.news_event_id,
                        thesis_id="",
                        conviction=Decimal(0),
                        proposal=None,
                        risk_verdict=None,
                        status="NO_MARKET_DATA",
                    )
                )
                continue

            self._record_decision(
                db,
                run_id=run_row.id,
                agent_name="MarketIntelligenceAgent",
                stage_order=4,
                verdict="CONFIRMED" if mkt.market_confirmation_score >= 60 else "WEAK",
                confidence=mkt.market_confirmation_score,
                output_dict=mkt.model_dump(mode="json"),
                latency_ms=dt_ms,
            )

            # AGENT 5: Bull Case
            t0 = time.perf_counter()
            bull, bull_llm = await self.bull.build_case(ver_event, fund, mkt)
            dt_ms = int((time.perf_counter() - t0) * 1000)
            tk, mc = self._record_decision(
                db,
                run_id=run_row.id,
                agent_name="BullCaseAgent",
                stage_order=5,
                verdict="BULL_THESIS",
                confidence=fund.expected_business_impact_score,
                output_dict=bull.model_dump(mode="json"),
                latency_ms=dt_ms,
                llm_res=bull_llm,
                trace_id=run_trace,
            )
            run_tokens += tk
            run_micro += mc

            # AGENT 6: Bear Case
            t0 = time.perf_counter()
            bear, bear_penalty, bear_llm = await self.bear.challenge(ver_event, fund, mkt, bull)
            dt_ms = int((time.perf_counter() - t0) * 1000)
            tk, mc = self._record_decision(
                db,
                run_id=run_row.id,
                agent_name="BearCaseAgent",
                stage_order=6,
                verdict=f"PENALTY_{bear_penalty}",
                confidence=Decimal(100) - bear_penalty * Decimal(5),
                output_dict={**bear.model_dump(mode="json"), "severity_penalty": str(bear_penalty)},
                latency_ms=dt_ms,
                llm_res=bear_llm,
                trace_id=run_trace,
            )
            run_tokens += tk
            run_micro += mc

            # AGENT 7: Quantitative Scoring
            t0 = time.perf_counter()
            cat_mult = category_multipliers.get(ver_event.event_category.value, Decimal("1.00"))
            quant, sl_pct, tp_pct = QuantitativeScoringAgent.score(
                event=ver_event,
                fundamental=fund,
                market=mkt,
                bull=bull,
                bear_penalty=bear_penalty,
                rules=rules,
                category_weight_multiplier=cat_mult,
            )
            dt_ms = int((time.perf_counter() - t0) * 1000)
            self._record_decision(
                db,
                run_id=run_row.id,
                agent_name="QuantitativeScoringAgent",
                stage_order=7,
                verdict="PASS" if quant.composite_conviction >= rules.min_conviction_score else "SKIP",
                confidence=quant.composite_conviction,
                output_dict=quant.model_dump(mode="json"),
                latency_ms=dt_ms,
            )

            # AGENT 8: Portfolio Manager
            t0 = time.perf_counter()
            thesis_id = str(uuid4())
            proposal = PortfolioManagerAgent.build_proposal(
                event=ver_event,
                fundamental=fund,
                market=mkt,
                bull=bull,
                bear=bear,
                quant=quant,
                stop_loss_pct=sl_pct,
                take_profit_pct=tp_pct,
                portfolio=portfolio,
                rules=rules,
                thesis_id=thesis_id,
            )
            dt_ms = int((time.perf_counter() - t0) * 1000)
            self._record_decision(
                db,
                run_id=run_row.id,
                agent_name="PortfolioManagerAgent",
                stage_order=8,
                verdict="PROPOSE_BUY" if proposal else "NO_TRADE",
                confidence=quant.composite_conviction,
                output_dict=proposal.model_dump(mode="json") if proposal else {"reason": "Below threshold or non-positive catalyst"},
                latency_ms=dt_ms,
            )

            if proposal is None:
                run_row.status = "COMPLETED"
                run_row.final_action = "BELOW_THRESHOLD"
                run_row.total_tokens = run_tokens
                run_row.total_cost_cents = round(run_micro / 10_000)
                run_row.completed_at = datetime.now(UTC)
                result.total_llm_tokens += run_tokens
                result.total_llm_micro_usd += run_micro
                result.evaluated_candidates.append(
                    EvaluatedCandidate(
                        symbol=ver_event.primary_ticker,
                        news_event_id=ver_event.news_event_id,
                        thesis_id="",
                        conviction=quant.composite_conviction,
                        proposal=None,
                        risk_verdict=None,
                        status="BELOW_THRESHOLD",
                    )
                )
                continue

            # Persist auditable TradeThesisRow BEFORE Risk Manager review
            entry_date = ny_now(now).date()
            max_exit_dt = compute_max_exit_date(
                entry_date,
                rules.max_holding_trading_days,
                pilot_end_date=self.settings.pilot_end_date,
                close_all_at_pilot_end=rules.close_all_at_pilot_end,
            )
            sl_cents = max(1, mkt.last_price_cents - int(mkt.last_price_cents * float(sl_pct) / 100))
            tp_cents = mkt.last_price_cents + int(mkt.last_price_cents * float(tp_pct) / 100)

            thesis_row = TradeThesisRow(
                id=thesis_id,
                run_id=run_row.id,
                news_event_id=ver_event.news_event_id,
                symbol=ver_event.primary_ticker,
                sector=ver_event.sector,
                direction="LONG",
                event_category=ver_event.event_category.value,
                bull_case_json=bull.model_dump(mode="json"),
                bear_case_json=bear.model_dump(mode="json"),
                fundamental_impact_json=fund.model_dump(mode="json"),
                market_confirmation_json=mkt.model_dump(mode="json"),
                quant_score_json=quant.model_dump(mode="json"),
                composite_conviction=quant.composite_conviction,
                suggested_entry_cents=mkt.last_price_cents,
                stop_loss_cents=sl_cents,
                take_profit_cents=tp_cents,
                max_exit_trading_date=max_exit_dt,
                written_rationale=proposal.written_rationale,
                supporting_links_json=[
                    {
                        "url": ver_event.canonical_url,
                        "source": ver_event.source_key,
                        "http_status": ver_event.http_status,
                        "verified": ver_event.url_verified,
                        "published_at": ver_event.published_at.isoformat(),
                    }
                ],
                status="PROPOSED",
            )
            db.add(thesis_row)
            db.flush()

            # AGENT 9: Deterministic Risk Manager (Final Veto)
            t0 = time.perf_counter()
            verdict = self.risk.evaluate_order(proposal, portfolio, rules, mkt, now_utc=now)
            dt_ms = int((time.perf_counter() - t0) * 1000)

            self._record_decision(
                db,
                run_id=run_row.id,
                agent_name="RiskManagerAgent",
                stage_order=9,
                verdict=verdict.action.value,
                confidence=Decimal(100),
                output_dict=verdict.model_dump(mode="json"),
                latency_ms=dt_ms,
            )

            db.add(
                RiskCheckRow(
                    thesis_id=thesis_id,
                    idempotency_key=proposal.idempotency_key,
                    symbol=proposal.symbol,
                    side=proposal.side.value,
                    pilot_config_version=rules.version,
                    action=verdict.action.value,
                    approved=verdict.approved,
                    requested_notional_cents=proposal.requested_notional_cents,
                    approved_notional_cents=verdict.approved_notional_cents,
                    rejection_codes_json=verdict.rejection_codes,
                    rule_results_json=[r.model_dump(mode="json") for r in verdict.rule_results],
                    portfolio_snapshot_json={
                        "equity_cents": portfolio.equity_cents,
                        "cash_cents": portfolio.cash_cents,
                        "open_positions": len(portfolio.open_positions),
                    },
                )
            )

            thesis_row.status = "RISK_APPROVED" if verdict.approved else "RISK_REJECTED"
            if verdict.approved and verdict.computed_stop_loss_cents and verdict.computed_take_profit_cents:
                thesis_row.stop_loss_cents = verdict.computed_stop_loss_cents
                thesis_row.take_profit_cents = verdict.computed_take_profit_cents
                if verdict.max_exit_trading_date:
                    thesis_row.max_exit_trading_date = verdict.max_exit_trading_date

            AuditLedger.record(
                db,
                event_type="RISK_APPROVED" if verdict.approved else "RISK_REJECTED",
                actor="RISK_MANAGER",
                entity_type="TRADE_THESIS",
                entity_id=thesis_id,
                severity="INFO" if verdict.approved else "WARN",
                summary=(
                    f"RiskManager {verdict.action.value} BUY {proposal.symbol} "
                    f"({verdict.approved_qty} sh, ${verdict.approved_notional_cents / 100:,.2f})"
                    if verdict.approved
                    else f"RiskManager REJECTED BUY {proposal.symbol}: {', '.join(verdict.rejection_codes)}"
                ),
                payload={
                    "symbol": proposal.symbol,
                    "conviction": str(proposal.conviction_score),
                    "rejection_codes": verdict.rejection_codes,
                    "news_url": ver_event.canonical_url,
                },
            )

            run_row.status = "COMPLETED"
            run_row.final_action = "RISK_APPROVED" if verdict.approved else "RISK_REJECTED"
            run_row.total_tokens = run_tokens
            run_row.total_cost_cents = round(run_micro / 10_000)
            run_row.completed_at = datetime.now(UTC)

            result.total_llm_tokens += run_tokens
            result.total_llm_micro_usd += run_micro
            result.evaluated_candidates.append(
                EvaluatedCandidate(
                    symbol=ver_event.primary_ticker,
                    news_event_id=ver_event.news_event_id,
                    thesis_id=thesis_id,
                    conviction=quant.composite_conviction,
                    proposal=proposal,
                    risk_verdict=verdict,
                    status="RISK_APPROVED" if verdict.approved else "RISK_REJECTED",
                )
            )
            if verdict.approved:
                # Immediately reserve cash/pending symbol inside in-memory portfolio state
                # so subsequent candidates in the same tick NEVER overspend cash or duplicate symbols!
                portfolio = portfolio.model_copy(
                    update={
                        "pending_buy_notional_cents": portfolio.pending_buy_notional_cents
                        + verdict.approved_notional_cents,
                        "pending_order_symbols": [*portfolio.pending_order_symbols, proposal.symbol],
                        "existing_idempotency_keys": portfolio.existing_idempotency_keys
                        | {proposal.idempotency_key},
                        "traded_news_event_ids": portfolio.traded_news_event_ids
                        | {proposal.news_event_id},
                        "new_trades_today": portfolio.new_trades_today + 1,
                    }
                )
                result.approved_proposals.append((proposal, verdict))

        db.flush()
        return result
