"""Dynamic PilotRules configuration with immutable safety bounds.

Karthik can modify pilot parameters by email during the Dec 14-18 window.
Every proposed patch is validated against HARD_SAFETY_BOUNDS so no email,
prompt injection, or LLM hallucination can disable paper-only execution,
deplete cash, allow margin leverage, or remove concentration limits.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

# Hard non-overridable safety invariants (cannot be relaxed past these bounds)
HARD_SAFETY_BOUNDS: dict[str, tuple[float, float]] = {
    "max_position_pct": (1.0, 20.0),          # Default 10.0%; hard ceiling 20.0% even if Karthik loosens
    "min_cash_reserve_pct": (2.0, 95.0),      # Must ALWAYS maintain positive cash >= 2%
    "max_holding_trading_days": (1, 10),      # Default 3 trading days (PDF); never unbounded
    "max_open_positions": (1, 25),
    "max_sector_exposure_pct": (5.0, 100.0),
    "max_daily_new_trades": (0, 20),
    "stop_loss_pct": (0.5, 15.0),
    "take_profit_pct": (0.5, 30.0),
    "trailing_stop_pct": (0.5, 10.0),
    "daily_loss_limit_pct": (0.5, 10.0),
    "min_conviction_score": (40.0, 95.0),
    "min_source_credibility": (0.15, 0.95),
    "min_market_cap_usd": (100_000_000.0, 500_000_000_000.0),
    "min_avg_daily_volume_usd": (1_000_000.0, 500_000_000.0),
    "min_order_notional_usd": (100.0, 25_000.0),
    "max_quote_age_seconds": (15, 1800),
}

# Fields that are permanently immutable regardless of incoming email text
IMMUTABLE_SAFETY_FLAGS: dict[str, Any] = {
    "paper_trading_only": True,
    "allow_margin_leverage": False,
    "require_verified_news_link": True,
    "require_written_rationale": True,
}


class PilotRules(BaseModel):
    """Active pilot rules governing investment selection, risk limits, and reporting."""

    version: int = Field(default=1, ge=1)
    effective_from: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = Field(default="INITIAL")  # INITIAL | KARTHIK_EMAIL | ADMIN

    # Core PDF constraints
    max_position_pct: Decimal = Field(default=Decimal("10.0"))
    execution_buffer_pct: Decimal = Field(default=Decimal("0.35"))  # Targets <= 9.65% so market ticks never breach 10.0%
    min_cash_reserve_pct: Decimal = Field(default=Decimal("8.0"))
    max_holding_trading_days: int = Field(default=3)
    close_all_at_pilot_end: bool = Field(default=True)
    target_completed_trades: int = Field(default=20)

    # Portfolio & trading controls
    liquidate_all: bool = Field(default=False)  # Karthik: "close all positions" (with trading_halted)
    trading_halted: bool = Field(default=False)
    halt_reason: str = Field(default="")
    long_only: bool = Field(default=True)
    max_open_positions: int = Field(default=12)
    max_sector_exposure_pct: Decimal = Field(default=Decimal("35.0"))
    max_daily_new_trades: int = Field(default=10)
    min_order_notional_usd: Decimal = Field(default=Decimal("500.00"))
    max_quote_age_seconds: int = Field(default=300)

    # Exit & loss controls
    stop_loss_pct: Decimal = Field(default=Decimal("2.25"))
    take_profit_pct: Decimal = Field(default=Decimal("3.75"))
    trailing_stop_activation_pct: Decimal = Field(default=Decimal("2.0"))
    trailing_stop_pct: Decimal = Field(default=Decimal("1.25"))
    daily_loss_limit_pct: Decimal = Field(default=Decimal("3.0"))

    # Signal & universe filters (dynamically adjustable via Karthik's emails)
    min_conviction_score: Decimal = Field(default=Decimal("68.0"))
    min_source_credibility: Decimal = Field(default=Decimal("0.45"))
    min_market_cap_usd: Decimal = Field(default=Decimal("2000000000"))       # $2B+
    min_avg_daily_volume_usd: Decimal = Field(default=Decimal("20000000"))   # $20M+/day
    blocked_tickers: list[str] = Field(default_factory=list)
    allowed_tickers: list[str] = Field(default_factory=list)
    blocked_sectors: list[str] = Field(default_factory=list)
    allowed_sectors: list[str] = Field(default_factory=list)
    blocked_sources: list[str] = Field(default_factory=list)
    preferred_sources: list[str] = Field(default_factory=list)
    blocked_event_categories: list[str] = Field(default_factory=list)

    # Reporting schedule (America/New_York time; 08:45 EST = 19:15 IST before 20:00 IST US open)
    daily_report_hour_et: int = Field(default=8, ge=0, le=23)
    daily_report_minute_et: int = Field(default=45, ge=0, le=59)

    # Immutable safety indicators (always enforced; cannot be patched)
    paper_trading_only: bool = Field(default=True)
    allow_margin_leverage: bool = Field(default=False)
    require_verified_news_link: bool = Field(default=True)
    require_written_rationale: bool = Field(default=True)


class PilotRulePatchResult(BaseModel):
    """Result of validating and applying a proposed condition change."""

    accepted: bool
    new_rules: PilotRules
    applied_changes: dict[str, dict[str, Any]] = Field(default_factory=dict)
    rejected_changes: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


def default_pilot_rules() -> PilotRules:
    return PilotRules()


def _normalize_str_list(values: Any, upper: bool = False) -> list[str]:
    if not isinstance(values, list):
        raise ValueError("Expected a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in values:
        text = str(item).strip()
        if not text:
            continue
        if upper:
            text = text.upper()
        key = text.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(text)
    return cleaned


def apply_rule_changes(
    current: PilotRules,
    proposed_changes: dict[str, Any],
    *,
    source: str = "KARTHIK_EMAIL",
    effective_from: datetime | None = None,
) -> PilotRulePatchResult:
    """Validate proposed rule updates against immutable safety bounds.

    Supports both direct replacement fields (e.g. `max_position_pct: 5.0`)
    and additive/subtractive list operations (`add_blocked_tickers`,
    `remove_blocked_tickers`, `add_blocked_sectors`, `remove_blocked_sectors`,
    `add_blocked_sources`, `remove_blocked_sources`).
    """
    data = current.model_dump()
    applied: dict[str, dict[str, Any]] = {}
    rejected: dict[str, str] = {}
    warnings: list[str] = []

    list_ops = {
        "add_blocked_tickers": ("blocked_tickers", "add", True),
        "remove_blocked_tickers": ("blocked_tickers", "remove", True),
        "add_blocked_sectors": ("blocked_sectors", "add", False),
        "remove_blocked_sectors": ("blocked_sectors", "remove", False),
        "add_blocked_sources": ("blocked_sources", "add", False),
        "remove_blocked_sources": ("blocked_sources", "remove", False),
        "add_allowed_sectors": ("allowed_sectors", "add", False),
        "remove_allowed_sectors": ("allowed_sectors", "remove", False),
    }

    for field_name, raw_val in proposed_changes.items():
        if field_name in IMMUTABLE_SAFETY_FLAGS:
            expected = IMMUTABLE_SAFETY_FLAGS[field_name]
            if raw_val != expected:
                rejected[field_name] = (
                    f"Immutable safety invariant: '{field_name}' must remain {expected!r} "
                    "and cannot be overridden."
                )
            continue

        if field_name in list_ops:
            target_field, op, is_upper = list_ops[field_name]
            try:
                items = _normalize_str_list(raw_val, upper=is_upper)
            except ValueError as exc:
                rejected[field_name] = str(exc)
                continue
            prev_list = list(data[target_field])
            if op == "add":
                merged = _normalize_str_list(prev_list + items, upper=is_upper)
            else:
                remove_lower = {x.lower() for x in items}
                merged = [x for x in prev_list if x.lower() not in remove_lower]
            if merged != prev_list:
                data[target_field] = merged
                applied[target_field] = {"before": prev_list, "after": merged}
            continue

        if field_name not in data or field_name in {"version", "source", "effective_from"}:
            rejected[field_name] = f"Unknown or non-configurable rule field '{field_name}'."
            continue

        if field_name in HARD_SAFETY_BOUNDS:
            lo, hi = HARD_SAFETY_BOUNDS[field_name]
            try:
                num = float(raw_val)
            except (TypeError, ValueError):
                rejected[field_name] = f"Value '{raw_val}' is not a valid number."
                continue
            if num < lo or num > hi:
                rejected[field_name] = (
                    f"Value {num} violates hard safety bounds [{lo}, {hi}] for '{field_name}'."
                )
                continue
            prev_val = data[field_name]
            new_val: Any = int(round(num)) if isinstance(prev_val, int) else Decimal(str(raw_val))
            if new_val != prev_val:
                data[field_name] = new_val
                applied[field_name] = {"before": str(prev_val), "after": str(new_val)}
            continue

        if field_name in {
            "blocked_tickers",
            "allowed_tickers",
            "blocked_sectors",
            "allowed_sectors",
            "blocked_sources",
            "preferred_sources",
            "blocked_event_categories",
        }:
            try:
                normalized_list = _normalize_str_list(
                    raw_val, upper=(field_name in {"blocked_tickers", "allowed_tickers"})
                )
            except ValueError as exc:
                rejected[field_name] = str(exc)
                continue
            prev_val = data[field_name]
            if normalized_list != prev_val:
                data[field_name] = normalized_list
                applied[field_name] = {"before": prev_val, "after": normalized_list}
            continue

        if field_name in {"trading_halted", "close_all_at_pilot_end", "long_only", "liquidate_all"}:
            if not isinstance(raw_val, bool):
                rejected[field_name] = f"Expected boolean for '{field_name}'."
                continue
            if field_name == "long_only" and raw_val is False:
                rejected[field_name] = (
                    "Short selling is disabled by default to guarantee zero-margin cash discipline."
                )
                continue
            prev_val = data[field_name]
            if raw_val != prev_val:
                data[field_name] = raw_val
                applied[field_name] = {"before": prev_val, "after": raw_val}
            continue

        if field_name in {"halt_reason"}:
            text_val = str(raw_val).strip()[:280]
            prev_val = data[field_name]
            if text_val != prev_val:
                data[field_name] = text_val
                applied[field_name] = {"before": prev_val, "after": text_val}
            continue

        if field_name in {"daily_report_hour_et", "daily_report_minute_et"}:
            try:
                ival = int(raw_val)
            except (TypeError, ValueError):
                rejected[field_name] = f"Expected integer for '{field_name}'."
                continue
            upper_bound = 23 if field_name == "daily_report_hour_et" else 59
            if ival < 0 or ival > upper_bound:
                rejected[field_name] = f"Out of range [0, {upper_bound}] for '{field_name}'."
                continue
            prev_val = data[field_name]
            if ival != prev_val:
                data[field_name] = ival
                applied[field_name] = {"before": prev_val, "after": ival}
            continue

        rejected[field_name] = f"Field '{field_name}' is not open for automated patching."

    # Cross-field consistency check: execution buffer must stay strictly below max_position_pct
    if Decimal(str(data["execution_buffer_pct"])) >= Decimal(str(data["max_position_pct"])):
        data["execution_buffer_pct"] = Decimal("0.10")
        warnings.append("Adjusted execution_buffer_pct to 0.10% to stay below max_position_pct.")

    if applied:
        data["version"] = current.version + 1
        data["source"] = source
        data["effective_from"] = effective_from or datetime.now(UTC)

    new_rules = PilotRules.model_validate(data)
    return PilotRulePatchResult(
        accepted=bool(applied),
        new_rules=new_rules,
        applied_changes=applied,
        rejected_changes=rejected,
        warnings=warnings,
    )
