"""Agent 11: Performance & Adaptive Bayesian Learning Engine.

Dynamically updates source credibility and event-category signal weights after
every completed trade closes, using Beta-Binomial shrinkage priors so small
samples never cause erratic swings while repeated poor signals steadily erode trust.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from math import sqrt
from statistics import mean, stdev
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from anchorline.audit.ledger import AuditLedger
from anchorline.db.models import NewsSourceRow, PositionRow, SourceLearningEventRow

MIN_CREDIBILITY = Decimal("0.1500")
MAX_CREDIBILITY = Decimal("0.9500")
FORGETTING_FACTOR = Decimal("0.97")
DOWNSIDE_PENALTY_MULTIPLIER = Decimal("1.25")
PROBATION_MIN_TRADES = 4
PROBATION_THRESHOLD = Decimal("0.4500")
BLOCK_MIN_TRADES = 5
BLOCK_THRESHOLD = Decimal("0.3000")
RESTORE_THRESHOLD = Decimal("0.5500")


@dataclass(frozen=True)
class LearningUpdateSummary:
    positions_processed: int
    events_created: int
    sources_demoted: list[str]
    sources_blocked: list[str]


class PerformanceLearningEngine:
    """Evaluates closed trades, updates source credibility, and tracks signal analytics."""

    @staticmethod
    def _clip_decimal(val: Decimal, lo: Decimal, hi: Decimal) -> Decimal:
        return max(lo, min(hi, val))

    @classmethod
    def process_closed_positions(cls, db: Session) -> LearningUpdateSummary:
        """Process all CLOSED positions with learning_processed == False."""
        closed_positions = list(
            db.execute(
                select(PositionRow)
                .where(PositionRow.status == "CLOSED", PositionRow.learning_processed.is_(False))
                .order_by(PositionRow.closed_at.asc())
            ).scalars()
        )
        if not closed_positions:
            return LearningUpdateSummary(0, 0, [], [])

        sources_by_id = {
            s.id: s for s in db.execute(select(NewsSourceRow)).scalars()
        }
        demoted: list[str] = []
        blocked: list[str] = []
        events_created = 0

        for pos in closed_positions:
            src = sources_by_id.get(pos.primary_source_id)
            if src is None:
                pos.learning_processed = True
                continue

            ret_bps = int(pos.realized_return_bps or 0)
            ret_pct = Decimal(ret_bps) / Decimal(100)
            prev_alpha = Decimal(str(src.alpha_prior))
            prev_beta = Decimal(str(src.beta_prior))
            prev_cred = Decimal(str(src.credibility_score))

            src.total_closed_trades += 1
            src.cumulative_return_bps += ret_bps
            sample_size = src.total_closed_trades

            # Classify outcome: > +10 bps = win, < -10 bps = loss, inside [-10, +10] = flat scratch
            was_win = ret_bps > 10
            was_loss = ret_bps < -10
            if was_win:
                src.winning_trades += 1
            elif was_loss:
                src.losing_trades += 1
                if ret_bps <= -150:
                    src.false_positive_count += 1

            # Magnitude-scaled Bayesian update weight in [0.50, 2.00]
            mag_weight = cls._clip_decimal(
                Decimal("0.50") + (abs(ret_pct) / Decimal("3.0")),
                Decimal("0.50"),
                Decimal("2.00"),
            )

            # Apply gentle forgetting once sample_size >= 3 so persistent underperformance dominates priors
            decay = FORGETTING_FACTOR if sample_size >= 3 else Decimal("1.00")
            new_alpha = prev_alpha * decay
            new_beta = prev_beta * decay

            if was_win:
                new_alpha += mag_weight
                reason = (
                    f"Closed WIN on {pos.symbol} ({ret_bps / 100:+.2f}%, {pos.event_category}): "
                    f"added +{mag_weight:.2f} alpha evidence."
                )
            elif was_loss:
                penalty = (mag_weight * DOWNSIDE_PENALTY_MULTIPLIER).quantize(Decimal("0.0001"))
                new_beta += penalty
                reason = (
                    f"Closed LOSS on {pos.symbol} ({ret_bps / 100:+.2f}%, {pos.event_category}): "
                    f"applied +{penalty:.2f} asymmetric beta penalty."
                )
            else:
                reason = (
                    f"Closed FLAT scratch on {pos.symbol} ({ret_bps / 100:+.2f}%): "
                    "no material credibility shift."
                )

            new_alpha = new_alpha.quantize(Decimal("0.0001"))
            new_beta = new_beta.quantize(Decimal("0.0001"))
            raw_cred = (new_alpha / (new_alpha + new_beta)).quantize(Decimal("0.0001"))
            new_cred = cls._clip_decimal(raw_cred, MIN_CREDIBILITY, MAX_CREDIBILITY)

            src.alpha_prior = new_alpha
            src.beta_prior = new_beta
            src.credibility_score = new_cred

            # Status transitions with minimum-observation guards (avoid knee-jerk small-sample bans)
            prev_status = src.status
            if sample_size >= BLOCK_MIN_TRADES and new_cred < BLOCK_THRESHOLD:
                src.status = "BLOCKED"
                if prev_status != "BLOCKED":
                    blocked.append(src.source_key)
            elif sample_size >= PROBATION_MIN_TRADES and new_cred < PROBATION_THRESHOLD:
                src.status = "PROBATION"
                if prev_status != "PROBATION":
                    demoted.append(src.source_key)
            elif prev_status == "PROBATION" and new_cred >= RESTORE_THRESHOLD:
                src.status = "ACTIVE"

            db.add(
                SourceLearningEventRow(
                    position_id=pos.id,
                    source_id=src.id,
                    event_category=pos.event_category,
                    realized_return_bps=ret_bps,
                    was_win=was_win,
                    prev_credibility=prev_cred,
                    new_credibility=new_cred,
                    prev_alpha=prev_alpha,
                    new_alpha=new_alpha,
                    prev_beta=prev_beta,
                    new_beta=new_beta,
                    sample_size=sample_size,
                    adjustment_applied=(was_win or was_loss),
                    reason=reason,
                )
            )
            AuditLedger.record(
                db,
                event_type="SOURCE_CREDIBILITY_UPDATED",
                actor="LEARNING_ENGINE",
                entity_type="NEWS_SOURCE",
                entity_id=src.source_key,
                severity="WARN" if src.status in {"PROBATION", "BLOCKED"} else "INFO",
                summary=(
                    f"{src.source_key} credibility {prev_cred:.4f} -> {new_cred:.4f} "
                    f"(n={sample_size}, status={src.status})"
                ),
                payload={
                    "position_id": pos.id,
                    "symbol": pos.symbol,
                    "return_bps": ret_bps,
                    "prev_credibility": str(prev_cred),
                    "new_credibility": str(new_cred),
                    "status": src.status,
                },
            )
            pos.learning_processed = True
            events_created += 1

        db.flush()
        return LearningUpdateSummary(
            positions_processed=len(closed_positions),
            events_created=events_created,
            sources_demoted=demoted,
            sources_blocked=blocked,
        )

    @staticmethod
    def compute_category_multipliers(db: Session, *, min_observations: int = 4) -> dict[str, Decimal]:
        """Return bounded [0.80, 1.15] signal-weight multipliers per EventCategory once n >= min_observations."""
        rows = list(
            db.execute(select(PositionRow).where(PositionRow.status == "CLOSED")).scalars()
        )
        by_cat: dict[str, list[int]] = {}
        for pos in rows:
            by_cat.setdefault(pos.event_category, []).append(int(pos.realized_return_bps or 0))

        multipliers: dict[str, Decimal] = {}
        for cat, rets in by_cat.items():
            if len(rets) < min_observations:
                multipliers[cat] = Decimal("1.00")
                continue
            avg_bps = mean(rets)
            # +100 bps avg -> ~1.06x; -100 bps avg -> ~0.92x; bounded strictly in [0.80, 1.15]
            raw = 1.0 + (avg_bps / 1500.0)
            clamped = max(0.80, min(1.15, raw))
            multipliers[cat] = Decimal(str(round(clamped, 3)))
        return multipliers

    @staticmethod
    def compute_performance_analytics(db: Session) -> dict[str, Any]:
        """Aggregate trade win rate, average return, profit factor, risk-adjusted score & source/category tables."""
        closed = list(
            db.execute(select(PositionRow).where(PositionRow.status == "CLOSED")).scalars()
        )
        sources = list(db.execute(select(NewsSourceRow)).scalars())
        src_by_id = {s.id: s for s in sources}

        returns_pct = [(p.realized_return_bps or 0) / 100.0 for p in closed]
        wins = [p for p in closed if (p.realized_pnl_cents or 0) > 0]
        losses = [p for p in closed if (p.realized_pnl_cents or 0) < 0]
        gross_win_cents = sum(p.realized_pnl_cents for p in wins)
        gross_loss_cents = abs(sum(p.realized_pnl_cents for p in losses))
        profit_factor = (
            round(gross_win_cents / gross_loss_cents, 2)
            if gross_loss_cents > 0
            else (round(gross_win_cents / 100.0, 2) if gross_win_cents > 0 else 0.0)
        )
        avg_ret = round(mean(returns_pct), 2) if returns_pct else 0.0
        vol = stdev(returns_pct) if len(returns_pct) >= 2 else 0.0
        risk_adj = round((avg_ret / vol) * sqrt(len(returns_pct)), 2) if vol > 0 else 0.0

        by_category: dict[str, dict[str, Any]] = {}
        for p in closed:
            entry = by_category.setdefault(
                p.event_category,
                {"category": p.event_category, "trades": 0, "wins": 0, "total_pnl_usd": 0.0, "returns": []},
            )
            entry["trades"] += 1
            if p.realized_pnl_cents > 0:
                entry["wins"] += 1
            entry["total_pnl_usd"] = round(entry["total_pnl_usd"] + p.realized_pnl_cents / 100.0, 2)
            entry["returns"].append((p.realized_return_bps or 0) / 100.0)

        cat_summary = [
            {
                "category": v["category"],
                "trades": v["trades"],
                "win_rate_pct": round((v["wins"] / v["trades"]) * 100.0, 1) if v["trades"] else 0.0,
                "avg_return_pct": round(mean(v["returns"]), 2) if v["returns"] else 0.0,
                "total_pnl_usd": v["total_pnl_usd"],
            }
            for v in by_category.values()
        ]
        cat_summary.sort(key=lambda x: x["total_pnl_usd"], reverse=True)

        source_summary = [
            {
                "source_key": s.source_key,
                "display_name": s.display_name,
                "source_type": s.source_type,
                "credibility_score": float(s.credibility_score),
                "status": s.status,
                "total_closed_trades": s.total_closed_trades,
                "winning_trades": s.winning_trades,
                "losing_trades": s.losing_trades,
                "win_rate_pct": (
                    round((s.winning_trades / s.total_closed_trades) * 100.0, 1)
                    if s.total_closed_trades > 0
                    else None
                ),
                "avg_return_pct": (
                    round((s.cumulative_return_bps / s.total_closed_trades) / 100.0, 2)
                    if s.total_closed_trades > 0
                    else None
                ),
                "false_positive_count": s.false_positive_count,
            }
            for s in sorted(sources, key=lambda x: float(x.credibility_score), reverse=True)
        ]

        return {
            "completed_trades": len(closed),
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate_pct": round((len(wins) / len(closed)) * 100.0, 1) if closed else 0.0,
            "avg_return_pct": avg_ret,
            "profit_factor": profit_factor,
            "risk_adjusted_score": risk_adj,
            "total_realized_pnl_usd": round(sum(p.realized_pnl_cents for p in closed) / 100.0, 2),
            "by_category": cat_summary,
            "by_source": source_summary,
            "active_sources_count": sum(1 for s in src_by_id.values() if s.status == "ACTIVE"),
        }
