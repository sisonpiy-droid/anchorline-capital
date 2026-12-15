"""Execution, Position Monitoring, Reconciliation & Exit Lifecycle Service (Agents 9-12)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import uuid4

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import Settings
from anchorline.db.models import (
    NewsEventRow,
    OrderRow,
    PortfolioSnapshotRow,
    PositionRow,
    RiskCheckRow,
    TradeThesisRow,
)
from anchorline.domain.calendar import ny_now, trading_days_held_inclusive
from anchorline.domain.money import (
    bps_between,
    order_notional_cents,
    usd_to_cents,
)
from anchorline.domain.schemas import (
    EventCategory,
    MarketSnapshot,
    OrderProposal,
    OrderSide,
    PortfolioPositionState,
    PortfolioState,
    RiskVerdict,
)
from anchorline.learning.engine import PerformanceLearningEngine
from anchorline.risk.manager import RiskManager

TERMINAL_ORDER_STATUSES = ("FILLED", "CANCELED", "REJECTED", "EXPIRED")


class PaperBrokerProtocol(Protocol):
    async def get_order_by_client_id(self, client_order_id: str) -> dict[str, Any] | None: ...
    async def verify_paper_account(self) -> dict[str, Any]: ...
    async def get_positions(self) -> list[dict[str, Any]]: ...
    async def list_orders(self, status: str = "all", limit: int = 100) -> list[dict[str, Any]]: ...
    async def submit_paper_order(
        self,
        *,
        symbol: str,
        side: str,
        qty: Decimal,
        client_order_id: str,
        order_type: str = "market",
        time_in_force: str = "day",
        limit_price: Decimal | None = None,
    ) -> dict[str, Any]: ...


@dataclass
class ExitCycleSummary:
    positions_checked: int = 0
    exits_triggered: int = 0
    exits_completed: int = 0
    closed_position_ids: list[str] = field(default_factory=list)
    learning_updates: int = 0


class ExecutionLifecycleEngine:
    """Manages end-to-end order submission, fill reconciliation, exits, and snapshots."""

    def __init__(self, settings: Settings, risk_manager: RiskManager | None = None) -> None:
        self.settings = settings
        self.risk = risk_manager or RiskManager(
            alpaca_base_url=settings.alpaca_base_url,
            pilot_end_date=settings.pilot_end_date,
        )

    async def build_portfolio_state(
        self,
        db: Session,
        *,
        broker: PaperBrokerProtocol | None = None,
        now_utc: datetime | None = None,
        initial_capital_cents: int | None = None,
    ) -> PortfolioState:
        """Assemble exact PortfolioState combining DB positions/orders with live broker balances."""
        now = now_utc or datetime.now(UTC)
        init_cents = initial_capital_cents or usd_to_cents(self.settings.pilot_initial_capital_usd)
        today_et = ny_now(now).date()

        open_rows = list(
            db.execute(select(PositionRow).where(PositionRow.status == "OPEN")).scalars()
        )
        open_positions = [
            PortfolioPositionState(
                position_id=p.id,
                symbol=p.symbol,
                sector=p.sector,
                qty=p.qty,
                avg_entry_price_cents=p.avg_entry_price_cents,
                current_price_cents=p.current_price_cents,
                peak_price_cents=p.peak_price_cents,
                market_value_cents=order_notional_cents(p.qty, p.current_price_cents),
                entry_trading_date=p.entry_trading_date,
                max_exit_trading_date=p.max_exit_trading_date,
                primary_source_key=p.primary_source_id,
                event_category=p.event_category,
            )
            for p in open_rows
        ]

        pending_orders = list(
            db.execute(
                select(OrderRow).where(
                    OrderRow.status.not_in(TERMINAL_ORDER_STATUSES)
                )
            ).scalars()
        )
        pending_buy_notional = sum(
            o.requested_notional_cents for o in pending_orders if o.side == "BUY"
        )
        pending_symbols = [o.symbol for o in pending_orders]

        existing_idem = {
            row[0] for row in db.execute(select(OrderRow.idempotency_key)).all()
        }
        traded_events = {
            row[0]
            for row in db.execute(
                select(TradeThesisRow.news_event_id).where(
                    TradeThesisRow.status.in_(["EXECUTED", "RISK_APPROVED"])
                )
            ).all()
        }

        closed_today = list(
            db.execute(
                select(PositionRow).where(
                    PositionRow.status == "CLOSED",
                    PositionRow.closed_at.is_not(None),
                )
            ).scalars()
        )
        daily_realized = sum(
            p.realized_pnl_cents
            for p in closed_today
            if p.closed_at and ny_now(p.closed_at).date() == today_et
        )
        daily_unrealized = sum(p.unrealized_pnl_cents for p in open_rows)
        new_today = sum(1 for p in open_rows if p.entry_trading_date == today_et) + sum(
            1 for p in closed_today if p.entry_trading_date == today_et
        )

        # Broker-authoritative equity & cash if connected; else reconcile from DB ledger
        if broker is not None:
            acct = await broker.verify_paper_account()
            equity_cents = usd_to_cents(acct["equity"])
            cash_cents = usd_to_cents(acct["cash"])
        else:
            total_realized = int(
                db.execute(
                    select(func.coalesce(func.sum(PositionRow.realized_pnl_cents), 0)).where(
                        PositionRow.status == "CLOSED"
                    )
                ).scalar_one()
            )
            open_cost_basis = sum(
                order_notional_cents(p.qty, p.avg_entry_price_cents) for p in open_rows
            )
            open_mkt_value = sum(
                order_notional_cents(p.qty, p.current_price_cents) for p in open_rows
            )
            cash_cents = init_cents + total_realized - open_cost_basis
            equity_cents = cash_cents + open_mkt_value

        return PortfolioState(
            as_of=now,
            equity_cents=equity_cents,
            cash_cents=cash_cents,
            pending_buy_notional_cents=pending_buy_notional,
            pending_order_symbols=pending_symbols,
            existing_idempotency_keys=existing_idem,
            traded_news_event_ids=traded_events,
            open_positions=open_positions,
            daily_realized_pnl_cents=daily_realized,
            daily_unrealized_pnl_cents=daily_unrealized,
            new_trades_today=new_today,
        )

    async def execute_approved_buy(
        self,
        db: Session,
        *,
        proposal: OrderProposal,
        verdict: RiskVerdict,
        market: MarketSnapshot,
        broker: PaperBrokerProtocol,
        now_utc: datetime | None = None,
        data_source: str = "ALPACA_PAPER",
    ) -> PositionRow | None:
        """Submit a RiskManager-approved BUY order and open its PositionRow."""
        if not verdict.approved or verdict.approved_qty <= 0:
            return None
        now = now_utc or datetime.now(UTC)

        # Idempotency DB guard
        existing = db.execute(
            select(OrderRow).where(OrderRow.idempotency_key == proposal.idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            return None

        broker_resp = await broker.submit_paper_order(
            symbol=proposal.symbol,
            side="buy",
            qty=verdict.approved_qty,
            client_order_id=proposal.idempotency_key,
            order_type="market",
            time_in_force="day",
        )
        alpaca_status = str(broker_resp.get("status", "accepted")).upper()
        filled_qty = Decimal(str(broker_resp.get("filled_qty") or 0))
        fill_price_cents = (
            usd_to_cents(broker_resp["filled_avg_price"])
            if broker_resp.get("filled_avg_price")
            else market.last_price_cents
        )
        # A market order is usually still pending_new here; reconcile_pending_orders() opens
        # the position once Alpaca reports the real fill.
        is_filled = alpaca_status == "FILLED" and filled_qty > 0

        thesis = db.execute(
            select(TradeThesisRow).where(TradeThesisRow.id == proposal.thesis_id)
        ).scalar_one_or_none()
        news_ev = (
            db.execute(select(NewsEventRow).where(NewsEventRow.id == proposal.news_event_id)).scalar_one_or_none()
        )
        if thesis is None or news_ev is None:
            raise ValueError("Cannot open position without persisted TradeThesisRow and NewsEventRow.")

        pos_id = str(uuid4())
        entry_date = ny_now(now).date()
        max_exit = verdict.max_exit_trading_date or thesis.max_exit_trading_date
        sl_cents = verdict.computed_stop_loss_cents or thesis.stop_loss_cents
        tp_cents = verdict.computed_take_profit_cents or thesis.take_profit_cents

        position: PositionRow | None = None
        if is_filled:
            position = PositionRow(
                id=pos_id,
                symbol=proposal.symbol.upper(),
                sector=proposal.sector,
                status="OPEN",
                entry_thesis_id=thesis.id,
                primary_source_id=news_ev.source_id,
                event_category=proposal.event_category.value,
                qty=filled_qty,
                avg_entry_price_cents=fill_price_cents,
                current_price_cents=fill_price_cents,
                peak_price_cents=fill_price_cents,
                stop_loss_cents=sl_cents,
                take_profit_cents=tp_cents,
                unrealized_pnl_cents=0,
                realized_pnl_cents=0,
                entry_trading_date=entry_date,
                max_exit_trading_date=max_exit,
                opened_at=now,
                trading_days_held=1,
                data_source=data_source,
            )
            db.add(position)
            db.flush()

        order_row = OrderRow(
            idempotency_key=proposal.idempotency_key,
            alpaca_order_id=str(broker_resp.get("id") or f"sim-{uuid4().hex[:12]}"),
            thesis_id=thesis.id,
            position_id=position.id if position else None,
            symbol=proposal.symbol.upper(),
            side="BUY",
            order_type="market",
            time_in_force="day",
            qty=verdict.approved_qty,
            requested_notional_cents=verdict.approved_notional_cents,
            status="FILLED" if is_filled else alpaca_status,
            filled_qty=filled_qty if is_filled else Decimal(0),
            filled_avg_price_cents=fill_price_cents if is_filled else None,
            execution_env=data_source,
            submitted_at=now,
            filled_at=now if is_filled else None,
            raw_alpaca_payload_json=broker_resp,
        )
        db.add(order_row)
        thesis.status = "EXECUTED"

        AuditLedger.record(
            db,
            event_type="ORDER_FILLED_BUY" if is_filled else "ORDER_SUBMITTED_BUY",
            actor="EXECUTION_AGENT",
            entity_type="POSITION" if position else "ORDER",
            entity_id=position.id if position else order_row.idempotency_key,
            summary=(
                f"{'Executed' if is_filled else 'Submitted'} BUY {filled_qty if is_filled else verdict.approved_qty} "
                f"{proposal.symbol} @ ${fill_price_cents / 100:.2f} "
                f"(max exit {max_exit}, source={data_source})"
            ),
            payload={
                "symbol": proposal.symbol,
                "qty": str(filled_qty),
                "fill_price_cents": fill_price_cents,
                "alpaca_order_id": order_row.alpaca_order_id,
                "thesis_id": thesis.id,
            },
        )
        db.flush()
        return position

    def _apply_sell_fill(
        self, db: Session, pos: PositionRow, order: OrderRow, broker_resp: dict[str, Any], now: datetime
    ) -> None:
        exit_price_cents = usd_to_cents(broker_resp["filled_avg_price"])
        realized_pnl = order_notional_cents(pos.qty, exit_price_cents - pos.avg_entry_price_cents)
        ret_bps = bps_between(pos.avg_entry_price_cents, exit_price_cents)
        pos.status = "CLOSED"
        pos.current_price_cents = exit_price_cents
        pos.avg_exit_price_cents = exit_price_cents
        pos.unrealized_pnl_cents = 0
        pos.realized_pnl_cents = realized_pnl
        pos.realized_return_bps = ret_bps
        pos.closed_at = now
        pos.trading_days_held = trading_days_held_inclusive(pos.entry_trading_date, ny_now(now).date())
        order.status = "FILLED"
        order.filled_qty = pos.qty
        order.filled_avg_price_cents = exit_price_cents
        order.filled_at = now
        order.raw_alpaca_payload_json = broker_resp
        AuditLedger.record(
            db,
            event_type="POSITION_CLOSED",
            actor="EXECUTION_AGENT",
            entity_type="POSITION",
            entity_id=pos.id,
            summary=(
                f"Closed {pos.qty} {pos.symbol} @ ${exit_price_cents / 100:.2f} "
                f"({pos.exit_reason}, P&L ${realized_pnl / 100:+,.2f} / {ret_bps / 100:+.2f}%, "
                f"held {pos.trading_days_held}d)"
            ),
            payload={
                "symbol": pos.symbol,
                "exit_reason": pos.exit_reason,
                "realized_pnl_cents": realized_pnl,
                "return_bps": ret_bps,
                "trading_days_held": pos.trading_days_held,
            },
        )

    async def reconcile_pending_orders(
        self,
        db: Session,
        *,
        broker: PaperBrokerProtocol,
        now_utc: datetime | None = None,
        data_source: str = "ALPACA_PAPER",
    ) -> int:
        """Sync every non-terminal order with the broker: open positions on filled BUYs,
        close them on filled SELLs, and release theses whose orders died unfilled."""
        now = now_utc or datetime.now(UTC)
        pending = list(
            db.execute(
                select(OrderRow).where(
                    OrderRow.status.not_in(TERMINAL_ORDER_STATUSES),
                    OrderRow.execution_env == data_source,
                )
            ).scalars()
        )
        changed = 0
        for o in pending:
            resp = await broker.get_order_by_client_id(o.idempotency_key[:48])
            if not resp:
                continue
            status = str(resp.get("status", "")).upper()
            if status == o.status:
                continue
            changed += 1
            o.status = status
            o.raw_alpaca_payload_json = resp
            if status in ("CANCELED", "REJECTED", "EXPIRED"):
                thesis = db.get(TradeThesisRow, o.thesis_id)
                if o.side == "BUY" and thesis is not None:
                    thesis.status = "ORDER_UNFILLED"
                AuditLedger.record(
                    db, event_type="ORDER_NOT_FILLED", actor="EXECUTION_AGENT",
                    entity_type="ORDER", entity_id=o.idempotency_key,
                    summary=f"{o.side} {o.symbol} order ended {status} with no fill",
                    payload={"symbol": o.symbol, "status": status},
                )
                continue
            if status != "FILLED" or not resp.get("filled_avg_price"):
                continue
            fill_cents = usd_to_cents(resp["filled_avg_price"])
            fqty = Decimal(str(resp.get("filled_qty") or o.qty))
            filled_at = (
                datetime.fromisoformat(resp["filled_at"].replace("Z", "+00:00"))
                if resp.get("filled_at") else now
            )
            if o.side == "SELL":
                pos = db.get(PositionRow, o.position_id)
                if pos is not None and pos.status == "OPEN":
                    self._apply_sell_fill(db, pos, o, resp, filled_at)
                continue
            thesis = db.get(TradeThesisRow, o.thesis_id)
            news_ev = db.get(NewsEventRow, thesis.news_event_id) if thesis else None
            if thesis is None or news_ev is None:
                continue
            pos = PositionRow(
                id=str(uuid4()), symbol=o.symbol, sector=thesis.sector, status="OPEN",
                entry_thesis_id=thesis.id, primary_source_id=news_ev.source_id,
                event_category=thesis.event_category, qty=fqty,
                avg_entry_price_cents=fill_cents, current_price_cents=fill_cents,
                peak_price_cents=fill_cents, stop_loss_cents=thesis.stop_loss_cents,
                take_profit_cents=thesis.take_profit_cents, unrealized_pnl_cents=0,
                realized_pnl_cents=0, entry_trading_date=ny_now(filled_at).date(),
                max_exit_trading_date=thesis.max_exit_trading_date, opened_at=filled_at,
                trading_days_held=1, data_source=data_source,
            )
            db.add(pos)
            db.flush()
            o.position_id = pos.id
            o.filled_qty = fqty
            o.filled_avg_price_cents = fill_cents
            o.filled_at = filled_at
            AuditLedger.record(
                db, event_type="ORDER_FILLED_BUY", actor="EXECUTION_AGENT",
                entity_type="POSITION", entity_id=pos.id,
                summary=(f"Filled BUY {fqty} {o.symbol} @ ${fill_cents / 100:.2f} "
                         f"(max exit {pos.max_exit_trading_date}, source={data_source})"),
                payload={"symbol": o.symbol, "qty": str(fqty), "fill_price_cents": fill_cents,
                         "alpaca_order_id": o.alpaca_order_id, "thesis_id": thesis.id},
            )
        db.flush()
        return changed

    async def sync_position_marks(self, db: Session, *, broker: PaperBrokerProtocol) -> int:
        """Mark OPEN positions to the broker's own price so after-hours views match Alpaca."""
        open_rows = list(db.execute(select(PositionRow).where(PositionRow.status == "OPEN")).scalars())
        if not open_rows:
            return 0
        by_sym = {str(p["symbol"]).upper(): p for p in await broker.get_positions()}
        n = 0
        for pos in open_rows:
            bp = by_sym.get(pos.symbol.upper())
            if not bp or not bp.get("current_price"):
                continue
            px = usd_to_cents(bp["current_price"])
            pos.current_price_cents = px
            pos.peak_price_cents = max(pos.peak_price_cents, px)
            pos.unrealized_pnl_cents = order_notional_cents(pos.qty, px - pos.avg_entry_price_cents)
            n += 1
        db.flush()
        return n

    async def monitor_and_execute_exits(
        self,
        db: Session,
        *,
        rules: PilotRules,
        snapshots_by_symbol: dict[str, MarketSnapshot],
        broker: PaperBrokerProtocol,
        now_utc: datetime | None = None,
        data_source: str = "ALPACA_PAPER",
    ) -> ExitCycleSummary:
        """Mark-to-market open positions, enforce mandatory exits, close positions & run learning."""
        now = now_utc or datetime.now(UTC)
        today_et = ny_now(now).date()
        summary = ExitCycleSummary()

        open_rows = list(
            db.execute(select(PositionRow).where(PositionRow.status == "OPEN")).scalars()
        )
        summary.positions_checked = len(open_rows)
        if not open_rows:
            return summary

        # 1. Mark-to-market & update peak price + inclusive trading_days_held
        pos_states: list[PortfolioPositionState] = []
        rows_by_id: dict[str, PositionRow] = {}
        for pos in open_rows:
            snap = snapshots_by_symbol.get(pos.symbol.upper())
            if snap is not None and snap.last_price_cents > 0:
                pos.current_price_cents = snap.last_price_cents
                if snap.last_price_cents > pos.peak_price_cents:
                    pos.peak_price_cents = snap.last_price_cents
            pos.trading_days_held = trading_days_held_inclusive(pos.entry_trading_date, today_et)
            pos.unrealized_pnl_cents = order_notional_cents(
                pos.qty, pos.current_price_cents - pos.avg_entry_price_cents
            )
            rows_by_id[pos.id] = pos
            pos_states.append(
                PortfolioPositionState(
                    position_id=pos.id,
                    symbol=pos.symbol,
                    sector=pos.sector,
                    qty=pos.qty,
                    avg_entry_price_cents=pos.avg_entry_price_cents,
                    current_price_cents=pos.current_price_cents,
                    peak_price_cents=pos.peak_price_cents,
                    market_value_cents=order_notional_cents(pos.qty, pos.current_price_cents),
                    entry_trading_date=pos.entry_trading_date,
                    max_exit_trading_date=pos.max_exit_trading_date,
                    primary_source_key=pos.primary_source_id,
                    event_category=pos.event_category,
                )
            )
        db.flush()

        # 2. Evaluate mandatory exits (3-day rule, pilot-end, SL, TP, trailing stop, Karthik policy)
        mandatory_exits = self.risk.evaluate_mandatory_exits(pos_states, rules, now_utc=now)
        summary.exits_triggered = len(mandatory_exits)
        if not mandatory_exits:
            return summary

        portfolio_state = await self.build_portfolio_state(db, broker=broker, now_utc=now)

        pending_sell_pos = {
            r[0]
            for r in db.execute(
                select(OrderRow.position_id).where(
                    OrderRow.side == "SELL", OrderRow.status.not_in(TERMINAL_ORDER_STATUSES)
                )
            ).all()
        }
        for decision in mandatory_exits:
            pos = rows_by_id[decision.position_id]
            if pos.id in pending_sell_pos:
                continue
            snap = snapshots_by_symbol.get(pos.symbol.upper())
            if snap is None:
                continue

            idem_key = f"sell-{pos.symbol.lower()}-{pos.id[:12]}-{decision.reason.value.lower()}"
            sell_proposal = OrderProposal(
                idempotency_key=idem_key,
                thesis_id=pos.entry_thesis_id,
                news_event_id=pos.entry_thesis_id,
                symbol=pos.symbol,
                sector=pos.sector,
                side=OrderSide.SELL,
                requested_notional_cents=order_notional_cents(pos.qty, snap.last_price_cents),
                conviction_score=Decimal(100),
                source_key=pos.primary_source_id,
                source_credibility=Decimal("1.0"),
                event_category=EventCategory(pos.event_category)
                if pos.event_category in EventCategory._value2member_map_
                else EventCategory.OTHER,
                written_rationale=decision.detail,
                supporting_urls=[],
                all_supporting_urls_verified=True,
                suggested_stop_loss_pct=rules.stop_loss_pct,
                suggested_take_profit_pct=rules.take_profit_pct,
                exit_reason=decision.reason,
                position_id=pos.id,
            )
            verdict = self.risk.evaluate_order(
                sell_proposal, portfolio_state, rules, snap, now_utc=now
            )
            db.add(
                RiskCheckRow(
                    thesis_id=pos.entry_thesis_id,
                    idempotency_key=idem_key,
                    symbol=pos.symbol,
                    side="SELL",
                    pilot_config_version=rules.version,
                    action=verdict.action.value,
                    approved=verdict.approved,
                    requested_notional_cents=sell_proposal.requested_notional_cents,
                    approved_notional_cents=verdict.approved_notional_cents,
                    rejection_codes_json=verdict.rejection_codes,
                    rule_results_json=[r.model_dump(mode="json") for r in verdict.rule_results],
                )
            )
            if not verdict.approved:
                continue

            broker_resp = await broker.submit_paper_order(
                symbol=pos.symbol,
                side="sell",
                qty=pos.qty,
                client_order_id=idem_key,
                order_type="market",
                time_in_force="day",
            )
            status = str(broker_resp.get("status", "")).upper()
            filled = status == "FILLED" and broker_resp.get("filled_avg_price")
            sell_order = OrderRow(
                idempotency_key=idem_key,
                alpaca_order_id=str(broker_resp.get("id") or f"sim-sell-{uuid4().hex[:10]}"),
                thesis_id=pos.entry_thesis_id,
                position_id=pos.id,
                symbol=pos.symbol,
                side="SELL",
                order_type="market",
                time_in_force="day",
                qty=pos.qty,
                requested_notional_cents=order_notional_cents(pos.qty, snap.last_price_cents),
                status=status or "PENDING_NEW",
                filled_qty=Decimal(0),
                execution_env=data_source,
                submitted_at=now,
                raw_alpaca_payload_json=broker_resp,
            )
            db.add(sell_order)
            pos.exit_reason = decision.reason.value
            if not filled:
                continue  # closed by reconcile_pending_orders() once Alpaca reports the fill
            self._apply_sell_fill(db, pos, sell_order, broker_resp, now)
            summary.exits_completed += 1
            summary.closed_position_ids.append(pos.id)

        db.flush()

        # 3. Trigger Agent 11 Bayesian post-trade learning immediately on newly closed positions!
        if summary.exits_completed > 0:
            learn_res = PerformanceLearningEngine.process_closed_positions(db)
            summary.learning_updates = learn_res.events_created

        return summary

    def capture_portfolio_snapshot(
        self,
        db: Session,
        portfolio: PortfolioState,
        rules: PilotRules,
        *,
        now_utc: datetime | None = None,
        data_source: str = "ALPACA_PAPER",
    ) -> PortfolioSnapshotRow:
        """Persist a timestamped equity/cash/compliance point for equity curves & audits."""
        now = now_utc or datetime.now(UTC)
        init_cents = usd_to_cents(self.settings.pilot_initial_capital_usd)
        invested = sum(p.market_value_cents for p in portfolio.open_positions)
        max_pos_pct = (
            max(
                (Decimal(p.market_value_cents) * Decimal(100) / Decimal(portfolio.equity_cents))
                for p in portfolio.open_positions
            ).quantize(Decimal("0.01"))
            if portfolio.open_positions and portfolio.equity_cents > 0
            else Decimal("0.00")
        )
        completed_count = int(
            db.execute(
                select(func.count(PositionRow.id)).where(PositionRow.status == "CLOSED")
            ).scalar_one()
        )
        total_realized = int(
            db.execute(
                select(func.coalesce(func.sum(PositionRow.realized_pnl_cents), 0)).where(
                    PositionRow.status == "CLOSED"
                )
            ).scalar_one()
        )
        total_ret_bps = bps_between(init_cents, portfolio.equity_cents)
        compliance_ok = (
            portfolio.cash_cents > 0
            and max_pos_pct <= rules.max_position_pct + Decimal("0.50")
            and all(
                trading_days_held_inclusive(p.entry_trading_date, ny_now(now).date())
                <= rules.max_holding_trading_days
                for p in portfolio.open_positions
            )
        )
        snap = PortfolioSnapshotRow(
            captured_at=now,
            trading_date=ny_now(now).date(),
            equity_cents=portfolio.equity_cents,
            cash_cents=portfolio.cash_cents,
            invested_cents=invested,
            unrealized_pnl_cents=portfolio.daily_unrealized_pnl_cents,
            realized_pnl_cents=total_realized,
            daily_pnl_cents=portfolio.daily_realized_pnl_cents + portfolio.daily_unrealized_pnl_cents,
            total_return_bps=total_ret_bps,
            open_positions_count=len(portfolio.open_positions),
            completed_trades_count=completed_count,
            max_single_position_pct=max_pos_pct,
            compliance_ok=compliance_ok,
            data_source=data_source,
        )
        db.add(snap)
        db.flush()
        return snap


def latest_snapshot(db: Session) -> PortfolioSnapshotRow | None:
    return db.execute(
        select(PortfolioSnapshotRow).order_by(desc(PortfolioSnapshotRow.captured_at)).limit(1)
    ).scalar_one_or_none()
