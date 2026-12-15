"""Realistic 5-Day Pilot Simulation Harness (Explicitly Tagged data_source='SIMULATION').

Exercises the ENTIRE 12-agent pipeline across Dec 14-18, 2026 BEFORE connecting
to live Alpaca paper credentials, verifying:
  - >= 20 selective completed round-trip trades
  - Zero breaches of 10% single-stock cap
  - Zero cash depletion (cash strictly positive at every tick)
  - Zero breaches of 3-trading-day holding cap
  - Mid-week Karthik rule tightening (applied live on Day 3)
  - Bayesian source credibility decay on an intentionally noisy source
  - Intact SHA-256 hash-chained audit ledger
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from anchorline.agents.pipeline import InvestmentPipelineOrchestrator
from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import PilotRules, apply_rule_changes
from anchorline.config.settings import Settings
from anchorline.db.models import NewsSourceRow, PilotConfigRow, PositionRow
from anchorline.domain.calendar import NY_TZ
from anchorline.domain.money import cents_to_decimal, order_notional_cents, usd_to_cents
from anchorline.domain.schemas import DiscoveredNewsItem, MarketSnapshot
from anchorline.execution.lifecycle import ExecutionLifecycleEngine
from anchorline.learning.engine import PerformanceLearningEngine
from anchorline.news.universe import lookup_equity


class SimulatedPaperBroker:
    """In-memory deterministic broker matching PaperBrokerProtocol for isolated simulations."""

    def __init__(self, *, initial_cash_cents: int = 10_000_000) -> None:
        self.cash_cents = initial_cash_cents
        self.prices_cents: dict[str, int] = {}
        self.positions: dict[str, Decimal] = {}
        self.orders_by_client_id: dict[str, dict[str, Any]] = {}

    def set_prices(self, prices_cents: dict[str, int]) -> None:
        self.prices_cents.update({k.upper(): v for k, v in prices_cents.items()})

    async def verify_paper_account(self) -> dict[str, Any]:
        mkt_val = sum(
            order_notional_cents(qty, self.prices_cents.get(sym, 0))
            for sym, qty in self.positions.items()
        )
        equity = self.cash_cents + mkt_val
        return {
            "account_number": "PASIM00001",
            "status": "ACTIVE",
            "cash": str(cents_to_decimal(self.cash_cents)),
            "equity": str(cents_to_decimal(equity)),
        }

    async def get_positions(self) -> list[dict[str, Any]]:
        return [
            {
                "symbol": sym,
                "qty": str(qty),
                "current_price": str(cents_to_decimal(self.prices_cents.get(sym, 0))),
            }
            for sym, qty in self.positions.items()
            if qty > 0
        ]

    async def list_orders(self, status: str = "all", limit: int = 100) -> list[dict[str, Any]]:
        return list(self.orders_by_client_id.values())[:limit]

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
    ) -> dict[str, Any]:
        if client_order_id in self.orders_by_client_id:
            return self.orders_by_client_id[client_order_id]

        sym = symbol.upper()
        px = self.prices_cents[sym]
        notional = order_notional_cents(qty, px)
        if side.lower() == "buy":
            if notional > self.cash_cents:
                raise RuntimeError(f"Simulated cash underflow for {sym}: {notional} > {self.cash_cents}")
            self.cash_cents -= notional
            self.positions[sym] = self.positions.get(sym, Decimal(0)) + qty
        else:
            held = self.positions.get(sym, Decimal(0))
            if qty > held:
                raise RuntimeError(f"Simulated sell exceeds held shares for {sym}")
            self.cash_cents += notional
            remaining = held - qty
            if remaining <= 0:
                self.positions.pop(sym, None)
            else:
                self.positions[sym] = remaining

        order = {
            "id": f"sim-{uuid4().hex[:12]}",
            "client_order_id": client_order_id,
            "symbol": sym,
            "side": side.lower(),
            "qty": str(qty),
            "filled_qty": str(qty),
            "filled_avg_price": str(cents_to_decimal(px)),
            "status": "filled",
        }
        self.orders_by_client_id[client_order_id] = order
        return order

    async def get_order_by_client_id(self, client_order_id: str):
        return self.orders_by_client_id.get(client_order_id)


@dataclass
class SimulationReport:
    completed_trades: int
    open_positions_at_end: int
    final_equity_usd: float
    min_cash_usd: float
    max_single_position_pct: float
    max_days_held: int
    audit_chain_verified: bool
    source_credibilities: dict[str, float]
    analytics: dict[str, Any]


# Deterministic 5-day realistic catalyst tape (Dec 14-18, 2026)
# Format: (day_index 0..4, symbol, source_key, headline, entry_px_usd, outcome_pct)
SIMULATION_SCRIPT: list[tuple[int, str, str, str, float, float]] = [
    # Day 1 (Mon Dec 14) — 5 catalysts (4 winners, 1 noisy yahoo loss)
    (0, "MSFT", "sec_edgar_8k", "Microsoft awarded $4.2B federal cloud infrastructure contract in Item 1.01 filing", 458.0, +4.1),
    (0, "LLY", "fda_press", "Eli Lilly wins FDA approval for $3.4B metabolic therapy ahead of schedule", 812.0, +4.4),
    (0, "JPM", "cnbc_earnings", "JPMorgan beats Q4 EPS estimates and raises full-year net interest outlook by 6%", 242.0, +3.9),
    (0, "AVGO", "businesswire", "Broadcom wins $2.8B multi-year AI networking supply agreement with hyperscaler", 184.0, +4.2),
    (0, "INTC", "yahoo_finance", "Intel launches server platform and wins regional contract expansion", 24.0, -2.8),
    # Day 2 (Tue Dec 15) — 5 catalysts (3 winners, 2 yahoo losses to test Bayesian decay!)
    (1, "NVDA", "sec_edgar_8k", "NVIDIA raises guidance on $9.5B sovereign AI cluster supply agreement", 142.0, +4.6),
    (1, "UNH", "reuters_business", "UnitedHealth beats estimates and raises full-year operating margin outlook", 585.0, +2.4),
    (1, "LMT", "prnewswire", "Lockheed Martin awarded $3.1B Department of Defense aerospace contract", 522.0, +3.9),
    (1, "PYPL", "yahoo_finance", "PayPal launches merchant checkout expansion across European markets", 86.0, -2.6),
    (1, "SBUX", "yahoo_finance", "Starbucks unveils store turnaround strategic partnership and raises outlook", 98.0, -2.9),
    # Day 3 (Wed Dec 16) — Karthik tightens max_position_pct -> 8.5% & blocks Energy; 5 catalysts
    (2, "GOOGL", "sec_edgar_8k", "Alphabet beats cloud revenue estimates and announces $15B buyback expansion", 192.0, +4.2),
    (2, "AMZN", "businesswire", "Amazon AWS awarded $3.6B multi-year enterprise cloud migration contract", 224.0, +4.0),
    (2, "ABBV", "fda_press", "AbbVie wins FDA approval for immunology indication with $2.1B peak sales", 188.0, +4.1),
    (2, "XOM", "prnewswire", "Exxon Mobil wins $1.9B offshore LNG supply agreement", 118.0, +3.0),  # Blocked by Karthik Energy rule!
    (2, "CRM", "nasdaq_earnings", "Salesforce beats EPS estimates and raises full-year AI agent outlook by 9%", 348.0, +3.9),
    (2, "NKE", "yahoo_finance", "Nike unveils wholesale retail partnership and raises revenue forecast", 81.0, -2.7),
    # Day 4 (Thu Dec 17) — 5 catalysts
    (3, "META", "sec_edgar_8k", "Meta Platforms beats advertising revenue estimates and lifts Q1 guidance by 11%", 618.0, +4.3),
    (3, "MA", "reuters_business", "Mastercard wins multi-year global banking payment network contract", 528.0, +3.9),
    (3, "GE", "prnewswire", "GE Aerospace awarded $2.9B commercial jet engine supply agreement", 182.0, +4.1),
    (3, "MRK", "fda_press", "Merck wins FDA approval for oncology combination therapy ahead of PDUFA", 104.0, +3.8),
    (3, "COST", "cnbc_earnings", "Costco Wholesale beats quarterly EPS estimates on 8.5% comparable sales growth", 965.0, +2.6),
    # Day 5 (Fri Dec 18) — 4 intraday catalysts + end-of-pilot orderly closeout
    (4, "ORCL", "sec_edgar_8k", "Oracle awarded $3.2B multi-year AI database cloud infrastructure contract", 186.0, +3.9),
    (4, "V", "businesswire", "Visa beats payment volume estimates and announces $12B share repurchase", 312.0, +2.1),
    (4, "ISRG", "fda_press", "Intuitive Surgical wins FDA clearance for next-generation robotic platform", 538.0, +4.0),
    (4, "HD", "reuters_business", "Home Depot raises full-year revenue outlook on pro-contractor contract wins", 418.0, +1.8),
]


def _make_snapshot(symbol: str, price_usd: float, chg_pct: float, ts: datetime) -> MarketSnapshot:
    eq = lookup_equity(symbol)
    return MarketSnapshot(
        symbol=symbol,
        last_price_cents=usd_to_cents(price_usd),
        quote_timestamp=ts,
        intraday_change_pct=Decimal(str(round(chg_pct, 2))),
        relative_volume=Decimal("1.9"),
        avg_daily_volume_usd=Decimal(eq.approx_adv_usd if eq else 800_000_000),
        market_cap_usd=Decimal(eq.approx_market_cap_usd if eq else 120_000_000_000),
        atr_pct=Decimal("2.0"),
        spread_bps=Decimal("1.8"),
        spy_intraday_pct=Decimal("0.3"),
        market_confirmation_score=Decimal("88.0"),
    )


async def run_five_day_pilot_simulation(
    db: Session,
    settings: Settings,
) -> SimulationReport:
    """Execute a realistic 5-day Dec 14-18 simulation through the real agents & Risk Manager."""
    pilot_days = [date(2026, 12, d) for d in range(14, 19)]
    broker = SimulatedPaperBroker(initial_cash_cents=usd_to_cents(settings.pilot_initial_capital_usd))
    orchestrator = InvestmentPipelineOrchestrator(settings)
    lifecycle = ExecutionLifecycleEngine(settings)

    min_cash_cents = broker.cash_cents
    max_pos_pct_seen = 0.0
    outcome_by_symbol: dict[str, tuple[float, float]] = {}

    for day_idx, trading_day in enumerate(pilot_days):
        # Day 3 morning: simulate Karthik emailing a live condition change (8.5% cap + block Energy)!
        if day_idx == 2:
            active_row = db.execute(
                select(PilotConfigRow)
                .where(PilotConfigRow.is_active.is_(True))
                .order_by(desc(PilotConfigRow.version))
                .limit(1)
            ).scalar_one()
            current_rules = PilotRules.model_validate(active_row.rules_json)
            patched = apply_rule_changes(
                current_rules,
                {"max_position_pct": 8.5, "add_blocked_sectors": ["Energy"]},
                source="KARTHIK_EMAIL",
                effective_from=datetime(2026, 12, 16, 13, 30, tzinfo=UTC),
            )
            assert patched.accepted
            active_row.is_active = False
            db.add(
                PilotConfigRow(
                    version=patched.new_rules.version,
                    is_active=True,
                    source="KARTHIK_EMAIL",
                    effective_from=patched.new_rules.effective_from,
                    rules_json=patched.new_rules.model_dump(mode="json"),
                    diff_json=patched.applied_changes,
                )
            )
            db.flush()

        active_rules = InvestmentPipelineOrchestrator._load_active_rules(db)
        open_dt = datetime(trading_day.year, trading_day.month, trading_day.day, 10, 15, tzinfo=NY_TZ).astimezone(UTC)
        midday_dt = datetime(trading_day.year, trading_day.month, trading_day.day, 13, 30, tzinfo=NY_TZ).astimezone(UTC)
        eod_dt = datetime(trading_day.year, trading_day.month, trading_day.day, 15, 48, tzinfo=NY_TZ).astimezone(UTC)

        # Morning entry session: build today's news items & entry snapshots
        day_events = [row for row in SIMULATION_SCRIPT if row[0] == day_idx]
        items: list[DiscoveredNewsItem] = []
        snaps: dict[str, MarketSnapshot] = {"SPY": _make_snapshot("SPY", 600.0, 0.35, open_dt)}
        prices_open: dict[str, int] = {}

        for _d, sym, src_key, headline, px, outcome_pct in day_events:
            outcome_by_symbol[sym] = (px, outcome_pct)
            prices_open[sym] = usd_to_cents(px)
            snaps[sym] = _make_snapshot(sym, px, 2.2, open_dt)
            items.append(
                DiscoveredNewsItem(
                    source_key=src_key,
                    source_name=src_key,
                    headline=headline,
                    summary=f"Verified filing/wire release: {headline}. Raises revenue outlook with multi-year demand.",
                    canonical_url=f"https://www.sec.gov/Archives/edgar/sim/{sym.lower()}-{trading_day.isoformat()}.htm",
                    published_at=open_dt - timedelta(minutes=30),
                    tickers=[sym],
                )
            )
        broker.set_prices(prices_open)

        portfolio = await lifecycle.build_portfolio_state(db, broker=broker, now_utc=open_dt)
        cycle = await orchestrator.run_discovery_to_risk_cycle(
            db,
            portfolio,
            injected_items=items,
            injected_snapshots=snaps,
            verify_http_live=False,
            now_utc=open_dt,
        )
        for proposal, verdict in cycle.approved_proposals:
            await lifecycle.execute_approved_buy(
                db,
                proposal=proposal,
                verdict=verdict,
                market=snaps[proposal.symbol],
                broker=broker,
                now_utc=open_dt,
                data_source="SIMULATION",
            )

        portfolio_post_buy = await lifecycle.build_portfolio_state(db, broker=broker, now_utc=open_dt)
        snap_row = lifecycle.capture_portfolio_snapshot(
            db, portfolio_post_buy, active_rules, now_utc=open_dt, data_source="SIMULATION"
        )
        min_cash_cents = min(min_cash_cents, portfolio_post_buy.cash_cents)
        max_pos_pct_seen = max(max_pos_pct_seen, float(snap_row.max_single_position_pct))

        # Midday price evolution: move open positions toward realized catalyst outcome (triggers SL/TP)
        midday_prices: dict[str, int] = {}
        midday_snaps: dict[str, MarketSnapshot] = {}
        for sym, (base_px, out_pct) in outcome_by_symbol.items():
            moved_px = round(base_px * (1.0 + out_pct / 100.0), 2)
            midday_prices[sym] = usd_to_cents(moved_px)
            midday_snaps[sym] = _make_snapshot(sym, moved_px, out_pct, midday_dt)
        broker.set_prices(midday_prices)

        await lifecycle.monitor_and_execute_exits(
            db,
            rules=active_rules,
            snapshots_by_symbol=midday_snaps,
            broker=broker,
            now_utc=midday_dt,
            data_source="SIMULATION",
        )

        # EOD exit window (15:48 ET): triggers 3-day hold deadline & Fri Dec 18 pilot-end closeouts
        eod_snaps = {
            sym: snap.model_copy(update={"quote_timestamp": eod_dt})
            for sym, snap in midday_snaps.items()
        }
        await lifecycle.monitor_and_execute_exits(
            db,
            rules=active_rules,
            snapshots_by_symbol=eod_snaps,
            broker=broker,
            now_utc=eod_dt,
            data_source="SIMULATION",
        )

        portfolio_eod = await lifecycle.build_portfolio_state(db, broker=broker, now_utc=eod_dt)
        eod_snap = lifecycle.capture_portfolio_snapshot(
            db, portfolio_eod, active_rules, now_utc=eod_dt, data_source="SIMULATION"
        )
        min_cash_cents = min(min_cash_cents, portfolio_eod.cash_cents)
        max_pos_pct_seen = max(max_pos_pct_seen, float(eod_snap.max_single_position_pct))

    # Final accounting & compliance audit
    all_positions = list(db.execute(select(PositionRow)).scalars())
    closed_positions = [p for p in all_positions if p.status == "CLOSED"]
    open_positions = [p for p in all_positions if p.status == "OPEN"]
    max_days = max((p.trading_days_held for p in all_positions), default=0)
    chain_ok, _ = AuditLedger.verify_chain(db)
    sources = list(db.execute(select(NewsSourceRow)).scalars())
    final_acct = await broker.verify_paper_account()
    analytics = PerformanceLearningEngine.compute_performance_analytics(db)

    return SimulationReport(
        completed_trades=len(closed_positions),
        open_positions_at_end=len(open_positions),
        final_equity_usd=float(final_acct["equity"]),
        min_cash_usd=float(cents_to_decimal(min_cash_cents)),
        max_single_position_pct=max_pos_pct_seen,
        max_days_held=max_days,
        audit_chain_verified=chain_ok,
        source_credibilities={s.source_key: float(s.credibility_score) for s in sources},
        analytics=analytics,
    )
