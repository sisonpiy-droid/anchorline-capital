"""NYSE trading calendar, EST/EDT <-> IST conversions, and 3-trading-day exit math."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
IST_TZ = ZoneInfo("Asia/Kolkata")

# Observed NYSE full-day holidays (2025-2027)
NYSE_HOLIDAYS: frozenset[date] = frozenset(
    {
        # 2025
        date(2025, 1, 1),
        date(2025, 1, 9),   # National Day of Mourning (Jimmy Carter)
        date(2025, 1, 20),
        date(2025, 2, 17),
        date(2025, 4, 18),
        date(2025, 5, 26),
        date(2025, 6, 19),
        date(2025, 7, 4),
        date(2025, 9, 1),
        date(2025, 11, 27),
        date(2025, 12, 25),
        # 2026
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),   # Independence Day observed
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
        # 2027
        date(2027, 1, 1),
        date(2027, 1, 18),
        date(2027, 2, 15),
        date(2027, 3, 26),
        date(2027, 5, 31),
        date(2027, 6, 18),
        date(2027, 7, 5),
        date(2027, 9, 6),
        date(2027, 11, 25),
        date(2027, 12, 24),
    }
)

# Observed NYSE early-close (13:00 ET) days
NYSE_EARLY_CLOSES: frozenset[date] = frozenset(
    {
        date(2025, 7, 3),
        date(2025, 11, 28),
        date(2025, 12, 24),
        date(2026, 11, 27),
        date(2026, 12, 24),
        date(2027, 11, 26),
    }
)

MARKET_OPEN_TIME = time(9, 30)
MARKET_CLOSE_TIME = time(16, 0)
EARLY_CLOSE_TIME = time(13, 0)


def ny_now(now_utc: datetime | None = None) -> datetime:
    base = now_utc or datetime.now(UTC)
    if base.tzinfo is None:
        base = base.replace(tzinfo=UTC)
    return base.astimezone(NY_TZ)


def ist_now(now_utc: datetime | None = None) -> datetime:
    base = now_utc or datetime.now(UTC)
    if base.tzinfo is None:
        base = base.replace(tzinfo=UTC)
    return base.astimezone(IST_TZ)


def is_us_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in NYSE_HOLIDAYS


def market_close_time_et(day: date) -> time:
    return EARLY_CLOSE_TIME if day in NYSE_EARLY_CLOSES else MARKET_CLOSE_TIME


def is_us_market_open(at_dt: datetime | None = None) -> bool:
    et = ny_now(at_dt)
    if not is_us_trading_day(et.date()):
        return False
    close_t = market_close_time_et(et.date())
    return MARKET_OPEN_TIME <= et.time() < close_t


def is_in_forced_exit_window(at_dt: datetime | None = None, minutes_before_close: int = 20) -> bool:
    """Return True during the final N minutes before regular US market close."""
    et = ny_now(at_dt)
    if not is_us_trading_day(et.date()):
        return False
    close_dt = datetime.combine(et.date(), market_close_time_et(et.date()), tzinfo=NY_TZ)
    window_start = close_dt - timedelta(minutes=minutes_before_close)
    return window_start <= et < close_dt


def add_trading_days(start_day: date, delta_trading_days: int) -> date:
    """Advance forward by delta_trading_days NYSE trading days."""
    if delta_trading_days < 0:
        raise ValueError("delta_trading_days must be non-negative.")
    current = start_day
    while not is_us_trading_day(current):
        current += timedelta(days=1)
    remaining = delta_trading_days
    while remaining > 0:
        current += timedelta(days=1)
        if is_us_trading_day(current):
            remaining -= 1
    return current


def trading_days_held_inclusive(entry_date: date, current_date: date) -> int:
    """Count NYSE trading days held inclusive of entry_date and current_date.

    Example:
      - Bought Mon Dec 14, evaluated Mon Dec 14 -> 1 trading day
      - Bought Mon Dec 14, evaluated Tue Dec 15 -> 2 trading days
      - Bought Mon Dec 14, evaluated Wed Dec 16 -> 3 trading days (MUST EXIT by Wed close)
    """
    if current_date < entry_date:
        return 0
    count = 0
    cursor = entry_date
    while cursor <= current_date:
        if is_us_trading_day(cursor):
            count += 1
        cursor += timedelta(days=1)
    return count


def compute_max_exit_date(
    entry_date: date,
    max_holding_trading_days: int,
    *,
    pilot_end_date: date | None = None,
    close_all_at_pilot_end: bool = True,
) -> date:
    """Compute the strict mandatory exit date under inclusive trading-day counting.

    With max_holding_trading_days=3:
      - Entry Mon Dec 14 -> max exit Wed Dec 16 (3 inclusive trading days; satisfies BOTH
        inclusive and elapsed interpretations of 'within three trading days').
      - Clamped to pilot_end_date (Fri Dec 18) when close_all_at_pilot_end is True so no
        open position remains uncompleted at pilot end.
    """
    if max_holding_trading_days < 1:
        raise ValueError("max_holding_trading_days must be >= 1.")
    deadline = add_trading_days(entry_date, max_holding_trading_days - 1)
    if close_all_at_pilot_end and pilot_end_date is not None and deadline > pilot_end_date:
        return pilot_end_date
    return deadline
