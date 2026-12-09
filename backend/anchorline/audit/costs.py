"""Daily AI token & infrastructure operating cost tracker for Karthik's dashboard."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from anchorline.db.models import OperatingCostRow
from anchorline.domain.calendar import ny_now

# Reference pricing in USD per 1M tokens (input, output)
MODEL_PRICING_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "google/gemini-2.5-flash": (Decimal("0.15"), Decimal("0.60")),
    "google/gemini-2.5-flash-lite": (Decimal("0.075"), Decimal("0.30")),
    "google/gemini-2.5-pro": (Decimal("1.25"), Decimal("10.00")),
    "gemini-2.5-flash": (Decimal("0.15"), Decimal("0.60")),
    "deterministic": (Decimal("0.0"), Decimal("0.0")),
}


class CostTracker:
    """Records exact micro-USD operating costs (LLM calls + daily fixed infra)."""

    @staticmethod
    def estimate_llm_micro_usd(model: str, tokens_in: int, tokens_out: int) -> int:
        in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (Decimal("0.20"), Decimal("0.80")))
        # 1 USD = 1_000_000 micro-USD, so per 1M tokens the rate equals micro-USD per token!
        micro = (Decimal(tokens_in) * in_rate) + (Decimal(tokens_out) * out_rate)
        return int(micro.quantize(Decimal("1")))

    @classmethod
    def record_llm_usage(
        cls,
        db: Session,
        *,
        provider: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        trace_id: str | None = None,
        cost_date: date | None = None,
        notes: str = "",
    ) -> OperatingCostRow:
        micro = cls.estimate_llm_micro_usd(model, tokens_in, tokens_out)
        row = OperatingCostRow(
            cost_date=cost_date or ny_now().date(),
            category="LLM_API",
            provider=provider,
            model_or_service=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_micro_usd=micro,
            trace_id=trace_id,
            notes=notes,
        )
        db.add(row)
        db.flush()
        return row

    @classmethod
    def ensure_daily_infra_cost(
        cls,
        db: Session,
        *,
        cost_date: date | None = None,
        daily_fixed_usd: float = 0.15,
    ) -> OperatingCostRow | None:
        """Record the daily fixed hosting/scheduler amortized cost once per trading day."""
        target_date = cost_date or ny_now().date()
        existing = db.execute(
            select(OperatingCostRow).where(
                OperatingCostRow.cost_date == target_date,
                OperatingCostRow.category == "HOSTING",
            )
        ).scalar_one_or_none()
        if existing is not None:
            return None
        row = OperatingCostRow(
            cost_date=target_date,
            category="HOSTING",
            provider="Vercel + Postgres + GitHub Actions",
            model_or_service="pilot-infra-amortized",
            tokens_in=0,
            tokens_out=0,
            cost_micro_usd=int(Decimal(str(daily_fixed_usd)) * Decimal("1000000")),
            notes="Amortized daily hosting, database, and scheduler cost.",
        )
        db.add(row)
        db.flush()
        return row

    @classmethod
    def summarize_by_day(cls, db: Session) -> list[dict[str, object]]:
        rows = db.execute(
            select(
                OperatingCostRow.cost_date,
                OperatingCostRow.category,
                func.sum(OperatingCostRow.cost_micro_usd),
                func.sum(OperatingCostRow.tokens_in),
                func.sum(OperatingCostRow.tokens_out),
            )
            .group_by(OperatingCostRow.cost_date, OperatingCostRow.category)
            .order_by(OperatingCostRow.cost_date.desc())
        ).all()
        by_day: dict[str, dict[str, object]] = {}
        for cdate, cat, micro, tin, tout in rows:
            key = cdate.isoformat()
            entry = by_day.setdefault(
                key,
                {
                    "date": key,
                    "total_usd": 0.0,
                    "llm_usd": 0.0,
                    "infra_usd": 0.0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                },
            )
            usd = float(micro or 0) / 1_000_000.0
            entry["total_usd"] = round(float(entry["total_usd"]) + usd, 6)
            if cat == "LLM_API":
                entry["llm_usd"] = round(float(entry["llm_usd"]) + usd, 6)
            else:
                entry["infra_usd"] = round(float(entry["infra_usd"]) + usd, 6)
            entry["tokens_in"] = int(entry["tokens_in"]) + int(tin or 0)
            entry["tokens_out"] = int(entry["tokens_out"]) + int(tout or 0)
        return list(by_day.values())
