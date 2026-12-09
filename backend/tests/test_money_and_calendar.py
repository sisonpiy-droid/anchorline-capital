"""Tests for exact integer-cent math and NYSE/IST trading calendar rules."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from anchorline.domain.calendar import (
    IST_TZ,
    NY_TZ,
    add_trading_days,
    compute_max_exit_date,
    is_in_forced_exit_window,
    is_us_market_open,
    is_us_trading_day,
    trading_days_held_inclusive,
)
from anchorline.domain.money import (
    allocate_proportional_cents,
    bps_between,
    cents_to_usd_str,
    floor_share_qty,
    order_notional_cents,
    pct_of_cents,
)


def test_family_apportionment_sums_exactly_to_100k() -> None:
    weights = [850, 800, 750, 750, 750, 700, 700, 700, 700, 700, 650, 650, 650, 650]
    assert len(weights) == 14
    assert sum(weights) == 10_000
    allocs = allocate_proportional_cents(10_000_000, weights)
    assert sum(allocs) == 10_000_000
    assert allocs[0] == 850_000  # $8,500.00


def test_floor_share_qty_never_exceeds_notional_cap() -> None:
    # Cap = $9,650.00 (965,000 cents), share price = $420.00 (42,000 cents)
    qty = floor_share_qty(965_000, 42_000, fractional=False)
    assert qty == Decimal("22")
    notional = order_notional_cents(qty, 42_000)
    assert notional == 924_000
    assert notional <= 965_000


def test_usd_formatting_and_bps() -> None:
    assert cents_to_usd_str(10_000_000) == "$100,000.00"
    assert cents_to_usd_str(-123_456) == "-$1,234.56"
    assert bps_between(10_000, 10_250) == 250
    assert pct_of_cents(10_000_000, Decimal("10.0")) == 1_000_000


def test_pilot_week_dec_14_to_18_2026_is_five_us_trading_days() -> None:
    days = [date(2026, 12, d) for d in range(14, 19)]
    assert all(is_us_trading_day(d) for d in days)
    assert not is_us_trading_day(date(2026, 12, 19))  # Saturday
    assert not is_us_trading_day(date(2026, 12, 20))  # Sunday
    assert not is_us_trading_day(date(2026, 12, 25))  # Christmas


def test_us_open_maps_to_8pm_ist_in_december() -> None:
    # Dec 14, 2026 09:30 EST == 20:00 IST
    open_ist = datetime(2026, 12, 14, 20, 0, tzinfo=IST_TZ)
    assert is_us_market_open(open_ist)
    pre_open_ist = datetime(2026, 12, 14, 19, 15, tzinfo=IST_TZ)
    assert not is_us_market_open(pre_open_ist)
    # 02:30 IST next morning == 16:00 EST close
    close_ist = datetime(2026, 12, 15, 2, 30, tzinfo=IST_TZ)
    assert not is_us_market_open(close_ist)


def test_three_trading_day_exit_deadline_inclusive_and_pilot_clamped() -> None:
    pilot_end = date(2026, 12, 18)
    # Opened Mon Dec 14 -> Mon(1), Tue(2), Wed(3) -> must exit by Wed Dec 16
    assert compute_max_exit_date(date(2026, 12, 14), 3, pilot_end_date=pilot_end) == date(2026, 12, 16)
    # Opened Tue Dec 15 -> Thu Dec 17
    assert compute_max_exit_date(date(2026, 12, 15), 3, pilot_end_date=pilot_end) == date(2026, 12, 17)
    # Opened Thu Dec 17 -> clamped to Fri Dec 18 pilot end
    assert compute_max_exit_date(date(2026, 12, 17), 3, pilot_end_date=pilot_end) == date(2026, 12, 18)
    # Over weekend: Fri Dec 11 + 2 trading days = Tue Dec 15
    assert add_trading_days(date(2026, 12, 11), 2) == date(2026, 12, 15)
    assert trading_days_held_inclusive(date(2026, 12, 14), date(2026, 12, 16)) == 3


def test_forced_exit_window_before_close() -> None:
    dt_before = datetime(2026, 12, 16, 15, 30, tzinfo=NY_TZ).astimezone(UTC)
    dt_inside = datetime(2026, 12, 16, 15, 45, tzinfo=NY_TZ).astimezone(UTC)
    assert not is_in_forced_exit_window(dt_before, minutes_before_close=20)
    assert is_in_forced_exit_window(dt_inside, minutes_before_close=20)


def test_apportionment_rejects_bad_weight_sum() -> None:
    with pytest.raises(ValueError):
        allocate_proportional_cents(10_000_000, [5000, 4000])
