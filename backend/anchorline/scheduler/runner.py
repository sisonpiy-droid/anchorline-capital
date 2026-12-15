"""Autonomous Pilot Runner — crash-safe, lease-locked end-to-end trading & email orchestrator."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from anchorline.agents.llm_gateway import LLMGateway
from anchorline.agents.market_intel import MarketIntelligenceAgent
from anchorline.agents.pipeline import InvestmentPipelineOrchestrator
from anchorline.audit.costs import CostTracker
from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import Settings, assert_paper_trading_only
from anchorline.db.models import PilotConfigRow, PositionRow
from anchorline.db.session import (
    DatabaseManager,
    acquire_scheduler_lease,
    release_scheduler_lease,
)
from anchorline.domain.calendar import is_us_market_open, is_us_trading_day, ny_now
from anchorline.email_automation.processor import EmailConditionProcessor
from anchorline.email_automation.reporter import DailyPreMarketReporter
from anchorline.email_automation.transport import (
    EmailTransportProtocol,
    GmailSmtpImapTransport,
)
from anchorline.execution.alpaca_client import AlpacaPaperClient
from anchorline.execution.lifecycle import ExecutionLifecycleEngine, PaperBrokerProtocol
from anchorline.learning.engine import PerformanceLearningEngine


@dataclass
class TickExecutionSummary:
    lease_acquired: bool
    holder_id: str
    market_open: bool
    emails_processed: int = 0
    config_changes_applied: int = 0
    scheduled_config_activated: int = 0
    daily_report_sent: bool = False
    exits_completed: int = 0
    buys_executed: int = 0
    news_discovered: int = 0
    news_verified: int = 0
    errors: list[str] = field(default_factory=list)


class AutonomousPilotRunner:
    """Top-level autonomous loop invoked by GitHub Actions cron, APScheduler, or CLI."""

    def __init__(
        self,
        settings: Settings,
        db_manager: DatabaseManager,
        *,
        broker: PaperBrokerProtocol | None = None,
        email_transport: EmailTransportProtocol | None = None,
        market_agent: MarketIntelligenceAgent | None = None,
        orchestrator: InvestmentPipelineOrchestrator | None = None,
    ) -> None:
        assert_paper_trading_only(settings.alpaca_base_url)
        self.settings = settings
        self.db_manager = db_manager
        self.llm = LLMGateway(settings)
        self.broker: PaperBrokerProtocol | None = broker or (
            AlpacaPaperClient.from_settings(settings) if settings.alpaca_configured else None
        )
        self.email_transport: EmailTransportProtocol = email_transport or GmailSmtpImapTransport(settings)
        self.email_processor = EmailConditionProcessor(settings, self.email_transport, self.llm)
        self.daily_reporter = DailyPreMarketReporter(settings, self.email_transport)
        self.market = market_agent or MarketIntelligenceAgent(
            settings,
            alpaca_client=self.broker if isinstance(self.broker, AlpacaPaperClient) else None,
        )
        self.orchestrator = orchestrator or InvestmentPipelineOrchestrator(
            settings,
            market_agent=self.market,
            llm_gateway=self.llm,
        )
        self.lifecycle = ExecutionLifecycleEngine(settings)

    @staticmethod
    def _active_rules(db: Session) -> PilotRules:
        row = db.execute(
            select(PilotConfigRow)
            .where(PilotConfigRow.is_active.is_(True))
            .order_by(desc(PilotConfigRow.version))
            .limit(1)
        ).scalar_one_or_none()
        return PilotRules.model_validate(row.rules_json) if row else PilotRules()

    @staticmethod
    def _is_pre_market_report_window(now_utc: datetime, rules: PilotRules) -> bool:
        et = ny_now(now_utc)
        if not is_us_trading_day(et.date()):
            return False
        window_start = time(max(0, rules.daily_report_hour_et), rules.daily_report_minute_et)
        window_end = time(9, 28)
        return window_start <= et.time() <= window_end

    async def run_tick(
        self,
        *,
        now_utc: datetime | None = None,
        force_market_open: bool = False,
        force_daily_report: bool = False,
        lease_ttl_seconds: int = 300,
    ) -> TickExecutionSummary:
        """Execute one full lease-locked autonomous cycle (restart-safe)."""
        now = now_utc or datetime.now(UTC)
        holder_id = f"runner-{uuid4().hex[:10]}"

        with self.db_manager.session() as db:
            acquired = acquire_scheduler_lease(
                db,
                lock_name="autonomous_pilot_tick",
                holder_id=holder_id,
                ttl_seconds=lease_ttl_seconds,
                now_utc=now,
            )
            if not acquired:
                return TickExecutionSummary(
                    lease_acquired=False,
                    holder_id=holder_id,
                    market_open=is_us_market_open(now),
                )

        summary = TickExecutionSummary(
            lease_acquired=True,
            holder_id=holder_id,
            market_open=force_market_open or is_us_market_open(now),
        )
        status = "SUCCEEDED"
        try:
            with self.db_manager.session() as db:
                CostTracker.ensure_daily_infra_cost(
                    db,
                    cost_date=ny_now(now).date(),
                    daily_fixed_usd=self.settings.daily_infra_fixed_cost_usd,
                )

                # 1. Always promote any scheduled Karthik config whose effective_from arrived
                summary.scheduled_config_activated = self.email_processor.activate_scheduled_configs(
                    db, now_utc=now
                )

                # 2. Always poll Karthik's inbox (24/7) if email transport configured or in-memory
                if self.settings.email_configured or not isinstance(
                    self.email_transport, GmailSmtpImapTransport
                ):
                    try:
                        email_res = await self.email_processor.poll_and_process(db, now_utc=now)
                        summary.emails_processed = email_res.newly_processed
                        summary.config_changes_applied = email_res.condition_changes_applied
                    except Exception as exc:
                        summary.errors.append(f"email_poll: {type(exc).__name__}")

                rules = self._active_rules(db)
                # Outside Dec 14-18 only inbox polling runs: no reports, no trades (unless forced).
                in_pilot = (
                    self.settings.pilot_start_date
                    <= ny_now(now).date()
                    <= self.settings.pilot_end_date
                )

                # 3. Pre-market daily report (idempotent; runs once before US open each trading day)
                should_report = force_daily_report or (
                    in_pilot and self._is_pre_market_report_window(now, rules)
                )
                if should_report and (
                    self.settings.email_configured
                    or not isinstance(self.email_transport, GmailSmtpImapTransport)
                ):
                    try:
                        rep = self.daily_reporter.send_daily_report(
                            db, now_utc=now, force=force_daily_report
                        )
                        summary.daily_report_sent = rep.sent
                    except Exception as exc:
                        summary.errors.append(f"daily_report: {type(exc).__name__}")

                # 4. Determine true US market open state (check Alpaca clock if live-paper connected)
                market_open = force_market_open or (in_pilot and is_us_market_open(now))
                if isinstance(self.broker, AlpacaPaperClient) and not force_market_open:
                    try:
                        clk = await self.broker.get_clock()
                        market_open = in_pilot and bool(clk.get("is_open", market_open))
                    except Exception as exc:
                        summary.errors.append(f"alpaca_clock: {type(exc).__name__}")
                summary.market_open = market_open

                if self.broker is not None:
                    await self.lifecycle.reconcile_pending_orders(
                        db,
                        broker=self.broker,
                        now_utc=now,
                        data_source=(
                            "ALPACA_PAPER" if isinstance(self.broker, AlpacaPaperClient) else "SIMULATION"
                        ),
                    )

                if self.broker is not None:
                    await self.lifecycle.sync_position_marks(db, broker=self.broker)
                    # Sells confirmed by reconcile close positions outside the exit cycle; learn from them.
                    PerformanceLearningEngine.process_closed_positions(db)

                # 5. Trading session execution: exits FIRST (free cash + honor 3d cap), then new entries
                if market_open and self.broker is not None:
                    data_source = (
                        "ALPACA_PAPER"
                        if isinstance(self.broker, AlpacaPaperClient)
                        else "SIMULATION"
                    )
                    open_rows = list(
                        db.execute(select(PositionRow).where(PositionRow.status == "OPEN")).scalars()
                    )
                    open_snaps = {}
                    for pos in open_rows:
                        snap = await self.market.get_snapshot(pos.symbol)
                        if snap is not None:
                            open_snaps[pos.symbol.upper()] = snap

                    exit_res = await self.lifecycle.monitor_and_execute_exits(
                        db,
                        rules=rules,
                        snapshots_by_symbol=open_snaps,
                        broker=self.broker,
                        now_utc=now,
                        data_source=data_source,
                    )
                    summary.exits_completed = exit_res.exits_completed

                    # Refresh portfolio state after exits before evaluating new buys
                    portfolio = await self.lifecycle.build_portfolio_state(
                        db, broker=self.broker, now_utc=now
                    )
                    if not rules.trading_halted:
                        cycle = await self.orchestrator.run_discovery_to_risk_cycle(
                            db,
                            portfolio,
                            now_utc=now,
                        )
                        summary.news_discovered = cycle.discovered_count
                        summary.news_verified = cycle.verified_count
                        for proposal, verdict in cycle.approved_proposals:
                            mkt = await self.market.get_snapshot(proposal.symbol)
                            if mkt is None:
                                continue
                            opened = await self.lifecycle.execute_approved_buy(
                                db,
                                proposal=proposal,
                                verdict=verdict,
                                market=mkt,
                                broker=self.broker,
                                now_utc=now,
                                data_source=data_source,
                            )
                            if opened is not None:
                                summary.buys_executed += 1

                    final_port = await self.lifecycle.build_portfolio_state(
                        db, broker=self.broker, now_utc=now
                    )
                    self.lifecycle.capture_portfolio_snapshot(
                        db, final_port, rules, now_utc=now, data_source=data_source
                    )
                elif self.broker is not None:
                    # Outside market hours: keep dashboard valuation synced with Alpaca paper account
                    data_source = (
                        "ALPACA_PAPER"
                        if isinstance(self.broker, AlpacaPaperClient)
                        else "SIMULATION"
                    )
                    try:
                        port = await self.lifecycle.build_portfolio_state(
                            db, broker=self.broker, now_utc=now
                        )
                        self.lifecycle.capture_portfolio_snapshot(
                            db, port, rules, now_utc=now, data_source=data_source
                        )
                    except Exception as exc:
                        summary.errors.append(f"offhours_sync: {type(exc).__name__}")

                AuditLedger.record(
                    db,
                    event_type="AUTONOMOUS_TICK_COMPLETED",
                    actor="SCHEDULER",
                    entity_type="TICK",
                    entity_id=holder_id,
                    severity="WARN" if summary.errors else "INFO",
                    summary=(
                        f"Tick completed (market_open={summary.market_open}, "
                        f"emails={summary.emails_processed}, exits={summary.exits_completed}, "
                        f"buys={summary.buys_executed}, report={summary.daily_report_sent})"
                    ),
                    payload={
                        "errors": summary.errors,
                        "news_discovered": summary.news_discovered,
                        "news_verified": summary.news_verified,
                    },
                )
        except Exception as exc:
            status = "FAILED"
            summary.errors.append(f"tick_fatal: {type(exc).__name__}")
            raise
        finally:
            with self.db_manager.session() as db:
                chain_ok, chain_len = AuditLedger.verify_chain(db)
                release_scheduler_lease(
                    db,
                    lock_name="autonomous_pilot_tick",
                    holder_id=holder_id,
                    status=status,
                    metadata={
                        "market_open": summary.market_open,
                        "buys": summary.buys_executed,
                        "exits": summary.exits_completed,
                        "emails": summary.emails_processed,
                        "errors": summary.errors,
                        # Evidence for the dashboard's /api/health (it holds no secrets itself)
                        "audit_chain_verified": chain_ok,
                        "audit_entries": chain_len,
                        "alpaca_paper_configured": isinstance(self.broker, AlpacaPaperClient),
                        "email_configured": self.settings.email_configured,
                        "llm_configured": self.settings.llm_configured,
                    },
                )
        return summary


def format_tick_summary(summary: TickExecutionSummary) -> dict[str, Any]:
    return {
        "lease_acquired": summary.lease_acquired,
        "holder_id": summary.holder_id,
        "market_open": summary.market_open,
        "emails_processed": summary.emails_processed,
        "config_changes_applied": summary.config_changes_applied,
        "scheduled_config_activated": summary.scheduled_config_activated,
        "daily_report_sent": summary.daily_report_sent,
        "news_discovered": summary.news_discovered,
        "news_verified": summary.news_verified,
        "exits_completed": summary.exits_completed,
        "buys_executed": summary.buys_executed,
        "errors": summary.errors,
    }
