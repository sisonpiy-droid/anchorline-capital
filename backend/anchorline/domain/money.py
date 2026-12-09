"""Deterministic integer-cent and Decimal financial math.

Avoids binary floating-point rounding drift across portfolio accounting,
position sizing, family share attribution, and risk-limit enforcement.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

HUNDRED = Decimal("100")
TEN_THOUSAND = Decimal("10000")


def decimal_to_cents(amount: Decimal) -> int:
    """Convert a USD Decimal to integer cents using standard half-up rounding."""
    return int((amount * HUNDRED).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def usd_to_cents(amount: int | float | str | Decimal) -> int:
    """Convert any USD scalar cleanly to integer cents."""
    if isinstance(amount, Decimal):
        dec = amount
    else:
        dec = Decimal(str(amount))
    return decimal_to_cents(dec)


def cents_to_decimal(cents: int) -> Decimal:
    """Convert integer cents to a 2-decimal-place USD Decimal."""
    return (Decimal(cents) / HUNDRED).quantize(Decimal("0.01"))


def cents_to_usd_str(cents: int) -> str:
    """Format integer cents in standard en-US USD notation (e.g., $100,000.00)."""
    sign = "-" if cents < 0 else ""
    abs_dec = cents_to_decimal(abs(cents))
    return f"{sign}${abs_dec:,.2f}"


def pct_of_cents(base_cents: int, pct: Decimal | float | str, *, round_down: bool = True) -> int:
    """Compute a percentage of an integer-cent value.

    Defaults to ROUND_DOWN (floor) for risk caps so exposure ceilings are never
    exceeded due to rounding up by 1 cent.
    """
    pct_dec = pct if isinstance(pct, Decimal) else Decimal(str(pct))
    raw = (Decimal(base_cents) * pct_dec) / HUNDRED
    mode = ROUND_DOWN if round_down else ROUND_HALF_UP
    return int(raw.quantize(Decimal("1"), rounding=mode))


def floor_share_qty(notional_cents: int, price_cents: int, *, fractional: bool = False) -> Decimal:
    """Compute maximum share quantity whose notional does not exceed notional_cents.

    Always uses ROUND_DOWN so order notional <= notional_cents strictly.
    """
    if notional_cents <= 0 or price_cents <= 0:
        return Decimal("0")
    raw_qty = Decimal(notional_cents) / Decimal(price_cents)
    if fractional:
        return raw_qty.quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
    return raw_qty.quantize(Decimal("1"), rounding=ROUND_DOWN)


def order_notional_cents(qty: Decimal, price_cents: int) -> int:
    """Calculate exact integer-cent notional for a share quantity and price in cents."""
    return int((qty * Decimal(price_cents)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def bps_between(entry_cents: int, exit_cents: int) -> int:
    """Return basis points (100 bps = 1.00%) from entry to exit price."""
    if entry_cents <= 0:
        return 0
    delta = Decimal(exit_cents - entry_cents) * TEN_THOUSAND / Decimal(entry_cents)
    return int(delta.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def allocate_proportional_cents(total_cents: int, weights_bps: list[int]) -> list[int]:
    """Allocate integer cents across participants whose weights sum to 10,000 bps.

    Uses largest-remainder apportionment so sum(result) == total_cents exactly.
    """
    if sum(weights_bps) != 10_000:
        raise ValueError(f"Family weights must sum to 10000 bps, got {sum(weights_bps)}.")
    exact = [Decimal(total_cents) * Decimal(w) / TEN_THOUSAND for w in weights_bps]
    floored = [int(x.to_integral_value(rounding=ROUND_DOWN)) for x in exact]
    remainder = total_cents - sum(floored)
    if remainder != 0:
        step = 1 if remainder > 0 else -1
        order = sorted(
            range(len(weights_bps)),
            key=lambda i: abs(exact[i] - Decimal(floored[i])),
            reverse=True,
        )
        for idx in order[: abs(remainder)]:
            floored[idx] += step
    return floored
