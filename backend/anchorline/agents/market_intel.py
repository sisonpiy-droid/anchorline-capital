"""Agent 4: Market Intelligence Agent — live price, volume, ATR, spread & confirmation scoring.

Uses Alpaca Market Data v2 when configured, with Yahoo Finance v8 public chart
endpoint as a keyless real-market fallback. Never fabricates prices.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from statistics import mean
from typing import Any

import httpx

from anchorline.config.settings import Settings
from anchorline.domain.money import usd_to_cents
from anchorline.domain.schemas import MarketSnapshot
from anchorline.execution.alpaca_client import AlpacaPaperClient
from anchorline.news.universe import lookup_equity


def score_market_confirmation(
    *,
    intraday_change_pct: Decimal,
    relative_volume: Decimal,
    spread_bps: Decimal,
    atr_pct: Decimal,
    spy_intraday_pct: Decimal = Decimal(0),
) -> Decimal:
    """Compute a 0-100 market confirmation score for a bullish news catalyst.

    - Rewards healthy confirmation (+0.4% to +5.0% with RVOL >= 1.2x).
    - Penalizes exhausted gap chases (> +8.0% already priced in).
    - Strongly penalizes negative price divergence (< -2.5% contradicting positive news).
    """
    chg = float(intraday_change_pct)
    rvol = float(relative_volume)
    spread = float(spread_bps)
    atr = float(atr_pct)
    rel_strength = chg - float(spy_intraday_pct)

    # 1. Price reaction score (0-45 pts)
    if 0.4 <= chg <= 5.0:
        price_pts = 36.0 + min(9.0, chg * 2.0)
    elif 5.0 < chg <= 8.0:
        price_pts = 34.0 - (chg - 5.0) * 4.5  # Getting extended
    elif chg > 8.0:
        price_pts = max(5.0, 20.0 - (chg - 8.0) * 3.0)  # Exhausted chase penalty
    elif -0.8 <= chg < 0.4:
        price_pts = 26.0  # Early/pre-reaction neutral
    elif -2.5 <= chg < -0.8:
        price_pts = 15.0  # Mild fade
    else:
        price_pts = 4.0  # Falling knife / tape rejects news

    # 2. Relative volume confirmation (0-25 pts)
    if rvol >= 1.8:
        vol_pts = 25.0
    elif rvol >= 1.3:
        vol_pts = 20.0
    elif rvol >= 0.9:
        vol_pts = 14.0
    else:
        vol_pts = 8.0

    # 3. Relative strength vs SPY (0-15 pts)
    if rel_strength >= 1.0:
        rs_pts = 15.0
    elif rel_strength >= 0.0:
        rs_pts = 10.0 + rel_strength * 5.0
    else:
        rs_pts = max(2.0, 10.0 + rel_strength * 3.0)

    # 4. Execution quality: tight spread + healthy ATR band (0-15 pts)
    spread_pts = 8.0 if spread <= 5.0 else (5.0 if spread <= 15.0 else 1.5)
    atr_pts = 7.0 if 0.8 <= atr <= 4.5 else (4.0 if atr <= 7.0 else 1.5)

    total = max(0.0, min(100.0, price_pts + vol_pts + rs_pts + spread_pts + atr_pts))
    return Decimal(str(round(total, 2)))


class MarketIntelligenceAgent:
    """Agent 4: Fetches real market quotes/bars and evaluates tape confirmation."""

    def __init__(
        self,
        settings: Settings,
        *,
        alpaca_client: AlpacaPaperClient | None = None,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.alpaca_client = alpaca_client
        self.timeout_s = timeout_s
        self.transport = transport

    async def get_snapshot(
        self,
        symbol: str,
        *,
        spy_intraday_pct: Decimal = Decimal(0),
    ) -> MarketSnapshot | None:
        """Fetch live/recent market snapshot from Alpaca Data or Yahoo Finance public API."""
        sym = symbol.strip().upper()
        if self.alpaca_client is not None and self.settings.alpaca_configured:
            snap = await self._fetch_from_alpaca(sym, spy_intraday_pct=spy_intraday_pct)
            if snap is not None:
                return snap
        return await self._fetch_from_yahoo(sym, spy_intraday_pct=spy_intraday_pct)

    async def _fetch_from_alpaca(
        self, symbol: str, *, spy_intraday_pct: Decimal
    ) -> MarketSnapshot | None:
        assert self.alpaca_client is not None
        try:
            url = f"{self.settings.alpaca_data_url.rstrip('/')}/v2/stocks/{symbol}/snapshot"
            data = await self.alpaca_client._request(
                "GET", url, enforce_paper_host=False, max_retries=2
            )
            return self._parse_alpaca_snapshot(symbol, data, spy_intraday_pct=spy_intraday_pct)
        except Exception:
            return None

    def _parse_alpaca_snapshot(
        self, symbol: str, data: dict[str, Any], *, spy_intraday_pct: Decimal
    ) -> MarketSnapshot | None:
        latest_trade = data.get("latestTrade") or {}
        latest_quote = data.get("latestQuote") or {}
        daily_bar = data.get("dailyBar") or {}
        prev_bar = data.get("prevDailyBar") or {}

        last_price = float(latest_trade.get("p") or daily_bar.get("c") or 0.0)
        if last_price <= 0:
            return None

        prev_close = float(prev_bar.get("c") or daily_bar.get("o") or last_price)
        chg_pct = Decimal(str(round(((last_price - prev_close) / prev_close) * 100.0, 2))) if prev_close > 0 else Decimal(0)

        bid = float(latest_quote.get("bp") or last_price)
        ask = float(latest_quote.get("ap") or last_price)
        spread_bps = (
            Decimal(str(round(((ask - bid) / last_price) * 10_000.0, 2)))
            if ask > bid > 0
            else Decimal("2.0")
        )

        day_vol = float(daily_bar.get("v") or 0.0)
        prev_vol = float(prev_bar.get("v") or max(day_vol, 1.0))
        rvol = Decimal(str(round(max(0.2, min(10.0, day_vol / prev_vol)) if prev_vol > 0 else 1.0, 2)))

        high = float(daily_bar.get("h") or last_price)
        low = float(daily_bar.get("l") or last_price)
        atr_pct = Decimal(str(round(max(0.4, ((high - low) / last_price) * 100.0), 2)))

        ts_raw = str(latest_trade.get("t") or latest_quote.get("t") or "")
        try:
            quote_ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00")).astimezone(UTC)
        except ValueError:
            quote_ts = datetime.now(UTC)

        eq = lookup_equity(symbol)
        adv_usd = Decimal(str(round(max(day_vol, prev_vol) * last_price, 2)))
        if adv_usd <= 0 and eq is not None:
            adv_usd = Decimal(eq.approx_adv_usd)
        mkt_cap = Decimal(eq.approx_market_cap_usd) if eq is not None else Decimal(10_000_000_000)

        conf = score_market_confirmation(
            intraday_change_pct=chg_pct,
            relative_volume=rvol,
            spread_bps=spread_bps,
            atr_pct=atr_pct,
            spy_intraday_pct=spy_intraday_pct,
        )
        return MarketSnapshot(
            symbol=symbol,
            last_price_cents=usd_to_cents(last_price),
            quote_timestamp=quote_ts,
            intraday_change_pct=chg_pct,
            relative_volume=rvol,
            avg_daily_volume_usd=adv_usd,
            market_cap_usd=mkt_cap,
            atr_pct=atr_pct,
            spread_bps=spread_bps,
            spy_intraday_pct=spy_intraday_pct,
            market_confirmation_score=conf,
        )

    async def _fetch_from_yahoo(
        self, symbol: str, *, spy_intraday_pct: Decimal
    ) -> MarketSnapshot | None:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        headers = {"User-Agent": "Mozilla/5.0 (AnchorlineCapitalPilot/1.0)"}
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_s, headers=headers, transport=self.transport
            ) as client:
                resp = await client.get(url, params={"interval": "1d", "range": "10d"})
            if resp.status_code != 200:
                return None
            payload = resp.json()
            result = (payload.get("chart") or {}).get("result") or []
            if not result:
                return None
            entry = result[0]
            meta = entry.get("meta") or {}
            quote = ((entry.get("indicators") or {}).get("quote") or [{}])[0]
            closes = [c for c in (quote.get("close") or []) if c is not None]
            highs = [h for h in (quote.get("high") or []) if h is not None]
            lows = [lo for lo in (quote.get("low") or []) if lo is not None]
            volumes = [v for v in (quote.get("volume") or []) if v is not None and v > 0]

            last_price = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0.0))
            if last_price <= 0:
                return None
            prev_close = float(
                meta.get("previousClose")
                or (closes[-2] if len(closes) >= 2 else None)
                or meta.get("chartPreviousClose")
                or last_price
            )
            chg_pct = Decimal(str(round(((last_price - prev_close) / prev_close) * 100.0, 2))) if prev_close > 0 else Decimal(0)

            avg_vol = mean(volumes[:-1]) if len(volumes) >= 2 else (volumes[-1] if volumes else 0.0)
            latest_vol = volumes[-1] if volumes else avg_vol
            rvol = Decimal(str(round(max(0.2, min(10.0, latest_vol / avg_vol)) if avg_vol > 0 else 1.0, 2)))

            ranges = [
                ((h - lo) / c) * 100.0
                for h, lo, c in zip(highs[-5:], lows[-5:], closes[-5:], strict=False)
                if c > 0
            ]
            atr_pct = Decimal(str(round(mean(ranges) if ranges else 1.8, 2)))

            ts_epoch = meta.get("regularMarketTime")
            quote_ts = (
                datetime.fromtimestamp(int(ts_epoch), tz=UTC)
                if ts_epoch
                else datetime.now(UTC)
            )
            eq = lookup_equity(symbol)
            adv_usd = (
                Decimal(str(round(avg_vol * last_price, 2)))
                if avg_vol > 0
                else Decimal(eq.approx_adv_usd if eq else 50_000_000)
            )
            mkt_cap = Decimal(eq.approx_market_cap_usd) if eq is not None else Decimal(10_000_000_000)
            spread_bps = Decimal("2.5")

            conf = score_market_confirmation(
                intraday_change_pct=chg_pct,
                relative_volume=rvol,
                spread_bps=spread_bps,
                atr_pct=atr_pct,
                spy_intraday_pct=spy_intraday_pct,
            )
            return MarketSnapshot(
                symbol=symbol,
                last_price_cents=usd_to_cents(last_price),
                quote_timestamp=quote_ts,
                intraday_change_pct=chg_pct,
                relative_volume=rvol,
                avg_daily_volume_usd=adv_usd,
                market_cap_usd=mkt_cap,
                atr_pct=atr_pct,
                spread_bps=spread_bps,
                spy_intraday_pct=spy_intraday_pct,
                market_confirmation_score=conf,
            )
        except Exception:
            return None
