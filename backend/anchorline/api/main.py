"""FastAPI application for Anchorline Capital — role-scoped APIs & operational telemetry."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from anchorline import __version__
from anchorline.audit.costs import CostTracker
from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import HARD_SAFETY_BOUNDS, IMMUTABLE_SAFETY_FLAGS, PilotRules
from anchorline.config.settings import Settings, assert_paper_trading_only, get_settings
from anchorline.db.models import (
    AgentDecisionRow,
    AgentRunRow,
    AuditLogRow,
    ClientFamilyRow,
    EmailMessageRow,
    NewsEventRow,
    NewsSourceRow,
    OrderRow,
    PilotConfigRow,
    PortfolioSnapshotRow,
    PositionRow,
    RiskCheckRow,
    SourceLearningEventRow,
    TradeThesisRow,
)
from anchorline.db.seed import seed_initial_state
from anchorline.db.session import DatabaseManager
from anchorline.domain.calendar import is_us_market_open, ist_now, ny_now
from anchorline.domain.money import cents_to_decimal, usd_to_cents
from anchorline.execution.simulator import run_five_day_pilot_simulation
from anchorline.learning.engine import PerformanceLearningEngine
from anchorline.scheduler.runner import AutonomousPilotRunner, format_tick_summary


def _client_friendly_explanation(rationale: str | None, symbol: str, exit_reason: str | None) -> str:
    if not rationale:
        return f"News-driven US equity position in {symbol}."
    if "Catalyst:" in rationale:
        after = rationale.split("Catalyst:", 1)[1].strip()
        first_sentence = after.split(" (Source:", 1)[0].split(". Bull thesis:", 1)[0].strip().rstrip(".")
        if first_sentence:
            exit_note = f" Exited via {exit_reason.replace('_', ' ').lower()}." if exit_reason else ""
            return f"{first_sentence}.{exit_note}"
    return rationale[:200].rsplit(" ", 1)[0] + "."


def _active_rules(db: Session) -> PilotRules:
    row = db.execute(
        select(PilotConfigRow)
        .where(PilotConfigRow.is_active.is_(True))
        .order_by(desc(PilotConfigRow.version))
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        return PilotRules()
    return PilotRules.model_validate(row.rules_json)


def _latest_portfolio_metrics(db: Session, initial_capital_cents: int) -> dict[str, Any]:
    snap = db.execute(
        select(PortfolioSnapshotRow).order_by(desc(PortfolioSnapshotRow.captured_at)).limit(1)
    ).scalar_one_or_none()
    if snap is not None:
        return {
            "has_live_snapshot": True,
            "data_source": snap.data_source,
            "captured_at": snap.captured_at.isoformat(),
            "equity_cents": snap.equity_cents,
            "cash_cents": snap.cash_cents,
            "invested_cents": snap.invested_cents,
            "unrealized_pnl_cents": snap.unrealized_pnl_cents,
            "realized_pnl_cents": snap.realized_pnl_cents,
            "daily_pnl_cents": snap.daily_pnl_cents,
            "total_return_bps": snap.total_return_bps,
            "open_positions_count": snap.open_positions_count,
            "completed_trades_count": snap.completed_trades_count,
            "max_single_position_pct": float(snap.max_single_position_pct),
            "compliance_ok": snap.compliance_ok,
        }
    return {
        "has_live_snapshot": False,
        "data_source": "AWAITING_ALPACA_SYNC",
        "captured_at": None,
        "equity_cents": initial_capital_cents,
        "cash_cents": initial_capital_cents,
        "invested_cents": 0,
        "unrealized_pnl_cents": 0,
        "realized_pnl_cents": 0,
        "daily_pnl_cents": 0,
        "total_return_bps": 0,
        "open_positions_count": 0,
        "completed_trades_count": 0,
        "max_single_position_pct": 0.0,
        "compliance_ok": True,
    }


def create_app(settings: Settings | None = None, db_manager: DatabaseManager | None = None) -> FastAPI:
    cfg = settings or get_settings()
    assert_paper_trading_only(cfg.alpaca_base_url)
    manager = db_manager or DatabaseManager(cfg.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        manager.create_all()
        with manager.session() as db:
            seeded = seed_initial_state(db, initial_capital_usd=cfg.pilot_initial_capital_usd)
            if any(seeded.values()):
                AuditLedger.record(
                    db,
                    event_type="SYSTEM_BOOTSTRAPPED",
                    actor="SYSTEM",
                    entity_type="PILOT",
                    entity_id="anchorline-pilot",
                    summary="Initialized Anchorline Capital pilot database, 14 families, and news sources.",
                    payload={"seeded": seeded, "mode": cfg.anchorline_mode},
                )
        yield
        if db_manager is None:
            manager.dispose()

    app = FastAPI(
        title="Anchorline Capital — Autonomous AI Trading API",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db_manager = manager

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        s: Settings = request.app.state.settings
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            rules = _active_rules(db)
            chain_ok, audit_count = AuditLedger.verify_chain(db)
            source_count = len(db.execute(select(NewsSourceRow.id)).all())
            family_count = len(db.execute(select(ClientFamilyRow.id)).all())
        et = ny_now()
        ist = ist_now()
        return {
            "status": "ok",
            "service": "anchorline-capital",
            "version": __version__,
            "mode": s.anchorline_mode,
            "paper_trading_only": True,
            "alpaca_base_url": s.alpaca_base_url,
            "integrations": {
                "alpaca_paper_configured": s.alpaca_configured,
                "email_configured": s.email_configured,
                "llm_configured": s.llm_configured,
                "llm_mode": "LIVE_LLM" if s.llm_configured else "DETERMINISTIC_FALLBACK",
            },
            "market_clock": {
                "us_market_open": is_us_market_open(),
                "ny_time": et.isoformat(),
                "ist_time": ist.isoformat(),
                "pilot_window": f"{s.pilot_start_date.isoformat()} to {s.pilot_end_date.isoformat()}",
            },
            "pilot_config_version": rules.version,
            "trading_halted": rules.trading_halted,
            "seeded_sources": source_count,
            "seeded_families": family_count,
            "audit_chain_verified": chain_ok,
            "audit_entries": audit_count,
        }

    @app.get("/api/pilot/rules")
    def get_pilot_rules(request: Request) -> dict[str, Any]:
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            rules = _active_rules(db)
            history = list(
                db.execute(
                    select(PilotConfigRow).order_by(desc(PilotConfigRow.version)).limit(20)
                ).scalars()
            )
            return {
                "active": rules.model_dump(mode="json"),
                "immutable_safety_flags": IMMUTABLE_SAFETY_FLAGS,
                "hard_safety_bounds": HARD_SAFETY_BOUNDS,
                "history": [
                    {
                        "version": h.version,
                        "source": h.source,
                        "effective_from": h.effective_from.isoformat(),
                        "diff": h.diff_json,
                        "created_at": h.created_at.isoformat(),
                    }
                    for h in history
                ],
            }

    @app.get("/api/audit/verify")
    def verify_audit(request: Request) -> dict[str, Any]:
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            ok, count = AuditLedger.verify_chain(db)
            return {"verified": ok, "entry_count": count}

    @app.get("/api/dashboards/karthik")
    def karthik_dashboard(request: Request) -> dict[str, Any]:
        """Full Investment Head dashboard: portfolio, trades, rationales, risk, sources, costs, audit."""
        s: Settings = request.app.state.settings
        mgr: DatabaseManager = request.app.state.db_manager
        init_cents = usd_to_cents(s.pilot_initial_capital_usd)
        with mgr.session() as db:
            rules = _active_rules(db)
            metrics = _latest_portfolio_metrics(db, init_cents)
            positions = list(
                db.execute(select(PositionRow).order_by(desc(PositionRow.opened_at)).limit(100)).scalars()
            )
            theses_by_id = {
                t.id: t
                for t in db.execute(select(TradeThesisRow).order_by(desc(TradeThesisRow.created_at)).limit(100)).scalars()
            }
            sources = list(
                db.execute(select(NewsSourceRow).order_by(desc(NewsSourceRow.credibility_score))).scalars()
            )
            risk_checks = list(
                db.execute(select(RiskCheckRow).order_by(desc(RiskCheckRow.created_at)).limit(50)).scalars()
            )
            emails = list(
                db.execute(select(EmailMessageRow).order_by(desc(EmailMessageRow.processed_at)).limit(30)).scalars()
            )
            audits = list(
                db.execute(select(AuditLogRow).order_by(desc(AuditLogRow.id)).limit(50)).scalars()
            )
            daily_costs = CostTracker.summarize_by_day(db)

            trades_payload = []
            for p in positions:
                thesis = theses_by_id.get(p.entry_thesis_id)
                trades_payload.append(
                    {
                        "position_id": p.id,
                        "symbol": p.symbol,
                        "sector": p.sector,
                        "status": p.status,
                        "qty": str(p.qty),
                        "avg_entry_usd": float(cents_to_decimal(p.avg_entry_price_cents)),
                        "current_price_usd": float(cents_to_decimal(p.current_price_cents)),
                        "avg_exit_usd": (
                            float(cents_to_decimal(p.avg_exit_price_cents))
                            if p.avg_exit_price_cents is not None
                            else None
                        ),
                        "unrealized_pnl_usd": float(cents_to_decimal(p.unrealized_pnl_cents)),
                        "realized_pnl_usd": float(cents_to_decimal(p.realized_pnl_cents)),
                        "realized_return_pct": (
                            round(p.realized_return_bps / 100.0, 2)
                            if p.realized_return_bps is not None
                            else None
                        ),
                        "entry_trading_date": p.entry_trading_date.isoformat(),
                        "max_exit_trading_date": p.max_exit_trading_date.isoformat(),
                        "trading_days_held": p.trading_days_held,
                        "exit_reason": p.exit_reason,
                        "event_category": p.event_category,
                        "written_rationale": thesis.written_rationale if thesis else "",
                        "supporting_links": thesis.supporting_links_json if thesis else [],
                        "composite_conviction": float(thesis.composite_conviction) if thesis else None,
                    }
                )

            return {
                "audience": "KARTHIK_INVESTMENT_HEAD",
                "portfolio": metrics,
                "active_rules": rules.model_dump(mode="json"),
                "positions_and_trades": trades_payload,
                "sources": [
                    {
                        "source_key": src.source_key,
                        "display_name": src.display_name,
                        "source_type": src.source_type,
                        "credibility_score": float(src.credibility_score),
                        "total_closed_trades": src.total_closed_trades,
                        "winning_trades": src.winning_trades,
                        "losing_trades": src.losing_trades,
                        "status": src.status,
                    }
                    for src in sources
                ],
                "risk_checks": [
                    {
                        "id": rc.id,
                        "symbol": rc.symbol,
                        "side": rc.side,
                        "action": rc.action,
                        "approved": rc.approved,
                        "rejection_codes": rc.rejection_codes_json,
                        "created_at": rc.created_at.isoformat(),
                    }
                    for rc in risk_checks
                ],
                "daily_operating_costs": daily_costs,
                "recent_emails": [
                    {
                        "id": em.id,
                        "direction": em.direction,
                        "sender": em.sender,
                        "subject": em.subject,
                        "classification": em.classification,
                        "applied_config_version": em.applied_config_version,
                        "processed_at": em.processed_at.isoformat(),
                    }
                    for em in emails
                ],
                "audit_trail": [
                    {
                        "id": a.id,
                        "event_type": a.event_type,
                        "actor": a.actor,
                        "severity": a.severity,
                        "summary": a.summary,
                        "created_at": a.created_at.isoformat(),
                    }
                    for a in audits
                ],
            }

    @app.get("/api/dashboards/anand")
    def anand_dashboard(request: Request) -> dict[str, Any]:
        """Owner executive summary view: portfolio value, returns, curve, wins/losses, risk."""
        s: Settings = request.app.state.settings
        mgr: DatabaseManager = request.app.state.db_manager
        init_cents = usd_to_cents(s.pilot_initial_capital_usd)
        with mgr.session() as db:
            rules = _active_rules(db)
            metrics = _latest_portfolio_metrics(db, init_cents)
            # Newest pilot-period snapshots (oldest first), thinned to <= 500 evenly spaced points.
            snapshots = list(
                db.execute(
                    select(PortfolioSnapshotRow)
                    .where(PortfolioSnapshotRow.trading_date >= s.pilot_start_date)
                    .order_by(PortfolioSnapshotRow.captured_at.desc())
                    .limit(4000)
                ).scalars()
            )[::-1]
            if len(snapshots) > 500:
                step = (len(snapshots) - 1) / 499
                snapshots = [snapshots[round(i * step)] for i in range(500)]
            closed = list(
                db.execute(
                    select(PositionRow)
                    .where(PositionRow.status == "CLOSED")
                    .order_by(desc(PositionRow.realized_pnl_cents))
                ).scalars()
            )
            top_wins = [
                {
                    "symbol": p.symbol,
                    "realized_pnl_usd": float(cents_to_decimal(p.realized_pnl_cents)),
                    "return_pct": round((p.realized_return_bps or 0) / 100.0, 2),
                    "event_category": p.event_category,
                }
                for p in closed[:3]
                if p.realized_pnl_cents > 0
            ]
            top_losses = [
                {
                    "symbol": p.symbol,
                    "realized_pnl_usd": float(cents_to_decimal(p.realized_pnl_cents)),
                    "return_pct": round((p.realized_return_bps or 0) / 100.0, 2),
                    "event_category": p.event_category,
                }
                for p in reversed(closed[-3:])
                if p.realized_pnl_cents < 0
            ]
            equity_usd = float(cents_to_decimal(metrics["equity_cents"]))
            cash_usd = float(cents_to_decimal(metrics["cash_cents"]))
            invested_usd = float(cents_to_decimal(metrics["invested_cents"]))
            total_pnl_cents = metrics["equity_cents"] - init_cents
            return {
                "audience": "MR_ANAND_OWNER",
                "summary": {
                    "portfolio_value_usd": equity_usd,
                    "initial_capital_usd": float(cents_to_decimal(init_cents)),
                    "total_return_usd": float(cents_to_decimal(total_pnl_cents)),
                    "total_return_pct": round(metrics["total_return_bps"] / 100.0, 2),
                    "cash_usd": cash_usd,
                    "invested_usd": invested_usd,
                    "exposure_pct": round((invested_usd / equity_usd) * 100.0, 2) if equity_usd > 0 else 0.0,
                    "completed_trades": metrics["completed_trades_count"],
                    "target_trades": rules.target_completed_trades,
                    "data_source": metrics["data_source"],
                },
                "risk_indicators": {
                    "paper_trading_locked": True,
                    "single_stock_cap_pct": float(rules.max_position_pct),
                    "max_observed_position_pct": metrics["max_single_position_pct"],
                    "cash_positive": metrics["cash_cents"] > 0,
                    "max_holding_days": rules.max_holding_trading_days,
                    "trading_halted": rules.trading_halted,
                    "overall_compliance": metrics["compliance_ok"],
                },
                "major_wins": top_wins,
                "major_losses": top_losses,
                "performance_series": [
                    {
                        "timestamp": sn.captured_at.isoformat(),
                        "equity_usd": float(cents_to_decimal(sn.equity_cents)),
                        "cash_usd": float(cents_to_decimal(sn.cash_cents)),
                    }
                    for sn in snapshots
                ],
                "plain_english_brief": (
                    "The Anchorline autonomous paper-trading pilot is initialized and enforcing all "
                    "committee safety rules (10% single-stock cap, positive cash reserve, 3-day exit window)."
                    if not metrics["has_live_snapshot"]
                    else (
                        f"Portfolio stands at ${equity_usd:,.2f} "
                        f"({metrics['total_return_bps'] / 100.0:+.2f}%) with "
                        f"{metrics['completed_trades_count']} completed trades and "
                        f"${cash_usd:,.2f} held safely in cash."
                    )
                ),
            }

    @app.get("/api/dashboards/family")
    def family_dashboard(
        request: Request,
        family_code: str = Query(default="FAM-01", description="Representative family code"),
        x_family_token: str | None = Header(default=None, alias="X-Family-Token"),
    ) -> dict[str, Any]:
        """Strictly isolated Client Family Representative view (zero cross-family leakage)."""
        s: Settings = request.app.state.settings
        mgr: DatabaseManager = request.app.state.db_manager
        init_cents = usd_to_cents(s.pilot_initial_capital_usd)
        code_upper = family_code.strip().upper()

        with mgr.session() as db:
            family = db.execute(
                select(ClientFamilyRow).where(ClientFamilyRow.family_code == code_upper)
            ).scalar_one_or_none()
            if family is None:
                raise HTTPException(status_code=404, detail="Family account not found.")

            # Representative default family (FAM-01) is viewable directly for pilot evaluation;
            # all other 13 families strictly require their private family access token.
            if not family.is_representative_default:
                if not x_family_token:
                    raise HTTPException(
                        status_code=403,
                        detail="Access denied: private family dashboards require a valid family token.",
                    )
                provided_hash = hashlib.sha256(x_family_token.encode("utf-8")).hexdigest()
                if provided_hash != family.access_token_hash:
                    raise HTTPException(
                        status_code=403,
                        detail="Access denied: invalid family credentials.",
                    )

            metrics = _latest_portfolio_metrics(db, init_cents)
            share_ratio = family.allocation_bps / 10_000.0
            family_value_cents = int(round(metrics["equity_cents"] * share_ratio))
            family_cash_cents = int(round(metrics["cash_cents"] * share_ratio))
            family_invested_cents = int(round(metrics["invested_cents"] * share_ratio))
            family_return_cents = family_value_cents - family.initial_capital_cents

            positions = list(
                db.execute(select(PositionRow).order_by(desc(PositionRow.opened_at)).limit(50)).scalars()
            )
            theses = {
                t.id: t
                for t in db.execute(select(TradeThesisRow).order_by(desc(TradeThesisRow.created_at)).limit(50)).scalars()
            }

            holdings = []
            trade_history = []
            for p in positions:
                thesis = theses.get(p.entry_thesis_id)
                pro_rata_val_cents = int(round(float(p.qty) * p.current_price_cents * share_ratio))
                pro_rata_pnl_cents = int(
                    round(
                        (p.realized_pnl_cents if p.status == "CLOSED" else p.unrealized_pnl_cents)
                        * share_ratio
                    )
                )
                item = {
                    "symbol": p.symbol,
                    "sector": p.sector,
                    "status": p.status,
                    "family_position_value_usd": float(cents_to_decimal(pro_rata_val_cents)),
                    "family_pnl_usd": float(cents_to_decimal(pro_rata_pnl_cents)),
                    "entry_date": p.entry_trading_date.isoformat(),
                    "exit_reason": p.exit_reason,
                    "simple_explanation": _client_friendly_explanation(
                        thesis.written_rationale if thesis else None, p.symbol, p.exit_reason
                    ),
                }
                if p.status == "OPEN":
                    holdings.append(item)
                else:
                    trade_history.append(item)

            return {
                "audience": "CLIENT_FAMILY_REPRESENTATIVE",
                "family": {
                    "family_code": family.family_code,
                    "display_name": family.display_name,
                    "contact_name": family.contact_name,
                    "city": family.city,
                    "pool_share_pct": round(family.allocation_bps / 100.0, 2),
                },
                "summary": {
                    "invested_capital_usd": float(cents_to_decimal(family.initial_capital_cents)),
                    "current_value_usd": float(cents_to_decimal(family_value_cents)),
                    "cash_share_usd": float(cents_to_decimal(family_cash_cents)),
                    "equities_share_usd": float(cents_to_decimal(family_invested_cents)),
                    "total_return_usd": float(cents_to_decimal(family_return_cents)),
                    "total_return_pct": round(metrics["total_return_bps"] / 100.0, 2),
                    "data_source": metrics["data_source"],
                },
                "holdings": holdings,
                "trade_history": trade_history,
                "performance_note": (
                    f"Your family holds a {family.allocation_bps / 100.0:.2f}% share of the "
                    "Anchorline US News-Driven Pilot. Every position is backed by verified public "
                    "news, capped at 10% of the pool, and closed within three trading days."
                ),
            }

    @app.get("/api/pipeline/runs")
    def list_pipeline_runs(
        request: Request,
        limit: int = Query(default=25, ge=1, le=100),
    ) -> dict[str, Any]:
        """Return recent multi-agent pipeline traces with per-agent stage telemetry."""
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            runs = list(
                db.execute(select(AgentRunRow).order_by(desc(AgentRunRow.started_at)).limit(limit)).scalars()
            )
            run_ids = [r.id for r in runs]
            decisions = (
                list(
                    db.execute(
                        select(AgentDecisionRow)
                        .where(AgentDecisionRow.run_id.in_(run_ids))
                        .order_by(AgentDecisionRow.stage_order.asc())
                    ).scalars()
                )
                if run_ids
                else []
            )
            by_run: dict[str, list[dict[str, Any]]] = {}
            for dec in decisions:
                by_run.setdefault(dec.run_id, []).append(
                    {
                        "agent_name": dec.agent_name,
                        "stage_order": dec.stage_order,
                        "execution_mode": dec.execution_mode,
                        "model_used": dec.model_used,
                        "verdict": dec.verdict,
                        "confidence": float(dec.confidence),
                        "latency_ms": dec.latency_ms,
                        "prompt_tokens": dec.prompt_tokens,
                        "completion_tokens": dec.completion_tokens,
                    }
                )
            return {
                "runs": [
                    {
                        "id": r.id,
                        "trace_id": r.trace_id,
                        "cycle_type": r.cycle_type,
                        "symbol": r.symbol,
                        "status": r.status,
                        "final_action": r.final_action,
                        "total_tokens": r.total_tokens,
                        "total_cost_usd": round(r.total_cost_cents / 100.0, 4),
                        "started_at": r.started_at.isoformat(),
                        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                        "stages": by_run.get(r.id, []),
                    }
                    for r in runs
                ]
            }

    @app.get("/api/news/events")
    def list_news_events(
        request: Request,
        limit: int = Query(default=40, ge=1, le=200),
    ) -> dict[str, Any]:
        """Return verified public news & filing events with HTTP reachability proof."""
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            sources_by_id = {
                s.id: s for s in db.execute(select(NewsSourceRow)).scalars()
            }
            rows = list(
                db.execute(
                    select(NewsEventRow).order_by(desc(NewsEventRow.published_at)).limit(limit)
                ).scalars()
            )
            return {
                "events": [
                    {
                        "id": ev.id,
                        "source_key": sources_by_id[ev.source_id].source_key if ev.source_id in sources_by_id else "unknown",
                        "source_name": sources_by_id[ev.source_id].display_name if ev.source_id in sources_by_id else "Unknown",
                        "primary_ticker": ev.primary_ticker,
                        "sector": ev.sector,
                        "event_category": ev.event_category,
                        "headline": ev.headline,
                        "canonical_url": ev.canonical_url,
                        "url_verified": ev.url_verified,
                        "http_status": ev.http_status,
                        "novelty_score": float(ev.novelty_score),
                        "published_at": ev.published_at.isoformat(),
                        "verification_status": ev.verification_status,
                    }
                    for ev in rows
                ]
            }

    @app.get("/api/trades/{position_id}")
    def get_trade_dossier(request: Request, position_id: str) -> dict[str, Any]:
        """Complete auditable dossier for one trade: thesis, bull/bear, quant, risk, orders, links."""
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            pos = db.execute(select(PositionRow).where(PositionRow.id == position_id)).scalar_one_or_none()
            if pos is None:
                raise HTTPException(status_code=404, detail="Position not found.")
            thesis = db.execute(
                select(TradeThesisRow).where(TradeThesisRow.id == pos.entry_thesis_id)
            ).scalar_one_or_none()
            risk_checks = (
                list(
                    db.execute(
                        select(RiskCheckRow)
                        .where(RiskCheckRow.thesis_id == thesis.id)
                        .order_by(RiskCheckRow.created_at.asc())
                    ).scalars()
                )
                if thesis
                else []
            )
            orders = list(
                db.execute(
                    select(OrderRow)
                    .where(OrderRow.position_id == pos.id)
                    .order_by(OrderRow.submitted_at.asc())
                ).scalars()
            )
            decisions = (
                list(
                    db.execute(
                        select(AgentDecisionRow)
                        .where(AgentDecisionRow.run_id == thesis.run_id)
                        .order_by(AgentDecisionRow.stage_order.asc())
                    ).scalars()
                )
                if thesis and thesis.run_id
                else []
            )
            return {
                "position": {
                    "id": pos.id,
                    "symbol": pos.symbol,
                    "sector": pos.sector,
                    "status": pos.status,
                    "qty": str(pos.qty),
                    "avg_entry_usd": float(cents_to_decimal(pos.avg_entry_price_cents)),
                    "current_price_usd": float(cents_to_decimal(pos.current_price_cents)),
                    "avg_exit_usd": float(cents_to_decimal(pos.avg_exit_price_cents)) if pos.avg_exit_price_cents else None,
                    "realized_pnl_usd": float(cents_to_decimal(pos.realized_pnl_cents)),
                    "unrealized_pnl_usd": float(cents_to_decimal(pos.unrealized_pnl_cents)),
                    "entry_trading_date": pos.entry_trading_date.isoformat(),
                    "max_exit_trading_date": pos.max_exit_trading_date.isoformat(),
                    "trading_days_held": pos.trading_days_held,
                    "exit_reason": pos.exit_reason,
                    "event_category": pos.event_category,
                },
                "thesis": (
                    {
                        "id": thesis.id,
                        "written_rationale": thesis.written_rationale,
                        "composite_conviction": float(thesis.composite_conviction),
                        "bull_case": thesis.bull_case_json,
                        "bear_case": thesis.bear_case_json,
                        "fundamental_impact": thesis.fundamental_impact_json,
                        "market_confirmation": thesis.market_confirmation_json,
                        "quant_score": thesis.quant_score_json,
                        "supporting_links": thesis.supporting_links_json,
                    }
                    if thesis
                    else None
                ),
                "risk_checks": [
                    {
                        "id": rc.id,
                        "action": rc.action,
                        "approved": rc.approved,
                        "rejection_codes": rc.rejection_codes_json,
                        "rule_results": rc.rule_results_json,
                    }
                    for rc in risk_checks
                ],
                "orders": [
                    {
                        "id": o.id,
                        "alpaca_order_id": o.alpaca_order_id,
                        "side": o.side,
                        "qty": str(o.qty),
                        "filled_qty": str(o.filled_qty),
                        "filled_avg_usd": float(cents_to_decimal(o.filled_avg_price_cents)) if o.filled_avg_price_cents else None,
                        "status": o.status,
                        "submitted_at": o.submitted_at.isoformat(),
                    }
                    for o in orders
                ],
                "agent_trace": [
                    {
                        "agent_name": d.agent_name,
                        "stage_order": d.stage_order,
                        "execution_mode": d.execution_mode,
                        "model_used": d.model_used,
                        "verdict": d.verdict,
                        "confidence": float(d.confidence),
                        "latency_ms": d.latency_ms,
                    }
                    for d in decisions
                ],
            }

    @app.get("/api/learning/analytics")
    def learning_analytics(request: Request) -> dict[str, Any]:
        """Return Bayesian source credibility, category weights & closed-trade performance analytics."""
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            analytics = PerformanceLearningEngine.compute_performance_analytics(db)
            multipliers = PerformanceLearningEngine.compute_category_multipliers(db)
            recent_events = list(
                db.execute(
                    select(SourceLearningEventRow)
                    .order_by(desc(SourceLearningEventRow.created_at))
                    .limit(40)
                ).scalars()
            )
            sources_by_id = {s.id: s.source_key for s in db.execute(select(NewsSourceRow)).scalars()}
            return {
                **analytics,
                "category_multipliers": {k: float(v) for k, v in multipliers.items()},
                "recent_adjustments": [
                    {
                        "id": ev.id,
                        "source_key": sources_by_id.get(ev.source_id, "unknown"),
                        "position_id": ev.position_id,
                        "event_category": ev.event_category,
                        "return_pct": round(ev.realized_return_bps / 100.0, 2),
                        "was_win": ev.was_win,
                        "prev_credibility": float(ev.prev_credibility),
                        "new_credibility": float(ev.new_credibility),
                        "sample_size": ev.sample_size,
                        "reason": ev.reason,
                        "created_at": ev.created_at.isoformat(),
                    }
                    for ev in recent_events
                ],
            }

    @app.get("/api/sources/{source_key}/history")
    def source_credibility_history(request: Request, source_key: str) -> dict[str, Any]:
        """Return historical Bayesian credibility evolution for a single news source."""
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            src = db.execute(
                select(NewsSourceRow).where(NewsSourceRow.source_key == source_key)
            ).scalar_one_or_none()
            if src is None:
                raise HTTPException(status_code=404, detail="News source not found.")
            events = list(
                db.execute(
                    select(SourceLearningEventRow)
                    .where(SourceLearningEventRow.source_id == src.id)
                    .order_by(SourceLearningEventRow.created_at.asc())
                ).scalars()
            )
            return {
                "source": {
                    "source_key": src.source_key,
                    "display_name": src.display_name,
                    "credibility_score": float(src.credibility_score),
                    "status": src.status,
                    "total_closed_trades": src.total_closed_trades,
                },
                "history": [
                    {
                        "timestamp": ev.created_at.isoformat(),
                        "prev_credibility": float(ev.prev_credibility),
                        "new_credibility": float(ev.new_credibility),
                        "return_pct": round(ev.realized_return_bps / 100.0, 2),
                        "sample_size": ev.sample_size,
                        "reason": ev.reason,
                    }
                    for ev in events
                ],
            }

    @app.post("/api/ops/tick")
    async def trigger_autonomous_tick(
        request: Request,
        x_cron_secret: str | None = Header(default=None, alias="X-Cron-Secret"),
        force_market: bool = Query(default=False),
        force_report: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Authenticated trigger for one lease-locked autonomous trading & email tick."""
        s: Settings = request.app.state.settings
        if not x_cron_secret or x_cron_secret != s.scheduler_cron_secret:
            raise HTTPException(status_code=401, detail="Unauthorized: invalid X-Cron-Secret.")
        mgr: DatabaseManager = request.app.state.db_manager
        runner = AutonomousPilotRunner(s, mgr)
        summary = await runner.run_tick(
            force_market_open=force_market,
            force_daily_report=force_report,
        )
        return format_tick_summary(summary)

    @app.post("/api/ops/simulate")
    async def run_sandbox_simulation(
        request: Request,
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> dict[str, Any]:
        """Run the explicitly tagged data_source='SIMULATION' 5-day dry-run into the database."""
        s: Settings = request.app.state.settings
        if not x_admin_token or x_admin_token != s.api_admin_token:
            raise HTTPException(status_code=401, detail="Unauthorized: invalid X-Admin-Token.")
        mgr: DatabaseManager = request.app.state.db_manager
        with mgr.session() as db:
            rep = await run_five_day_pilot_simulation(db, s)
        return {
            "data_source": "SIMULATION",
            "completed_trades": rep.completed_trades,
            "open_positions_at_end": rep.open_positions_at_end,
            "final_equity_usd": rep.final_equity_usd,
            "min_cash_usd": rep.min_cash_usd,
            "max_single_position_pct": rep.max_single_position_pct,
            "max_days_held": rep.max_days_held,
            "audit_chain_verified": rep.audit_chain_verified,
            "source_credibilities": rep.source_credibilities,
        }

    return app


app = create_app()
