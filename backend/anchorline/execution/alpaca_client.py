"""Agent 10: Execution Agent — Strictly PAPER-ONLY Alpaca Trading API Client.

Security invariants:
  1. Hard-checks base_url == https://paper-api.alpaca.markets on init AND before every call.
  2. Verifies Alpaca account_number carries the 'PA' paper prefix before placing any order.
  3. Sends deterministic client_order_id (idempotency_key) so network retries never double-fill.
  4. Never exposes API secret keys in exceptions or logs.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import httpx

from anchorline.config.settings import Settings, assert_paper_trading_only


class AlpacaPaperError(RuntimeError):
    """Sanitized Alpaca API error (secrets stripped)."""


class AlpacaPaperClient:
    """Async REST client for Alpaca Paper Trading v2 & Market Data APIs."""

    def __init__(
        self,
        *,
        api_key: str,
        secret_key: str,
        base_url: str = "https://paper-api.alpaca.markets",
        data_url: str = "https://data.alpaca.markets",
        timeout_s: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        assert_paper_trading_only(base_url)
        self._api_key = api_key.strip()
        self._secret_key = secret_key.strip()
        self.base_url = base_url.strip().rstrip("/")
        self.data_url = data_url.strip().rstrip("/")
        self._timeout = timeout_s
        self._transport = transport
        self._verified_paper_account_id: str | None = None

    @classmethod
    def from_settings(cls, settings: Settings) -> AlpacaPaperClient:
        return cls(
            api_key=settings.alpaca_api_key,
            secret_key=settings.alpaca_secret_key,
            base_url=settings.alpaca_base_url,
            data_url=settings.alpaca_data_url,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self._api_key,
            "APCA-API-SECRET-KEY": self._secret_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        max_retries: int = 3,
        enforce_paper_host: bool = True,
    ) -> Any:
        if enforce_paper_host:
            assert_paper_trading_only(self.base_url)
        if not self._api_key or not self._secret_key:
            raise AlpacaPaperError("Alpaca paper API credentials are not configured.")

        last_err: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self._timeout, headers=self._headers(), transport=self._transport
        ) as client:
            for attempt in range(max_retries):
                try:
                    resp = await client.request(method, url, params=params, json=json_body)
                    if resp.status_code in {429, 500, 502, 503, 504} and attempt < max_retries - 1:
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    if resp.status_code >= 400:
                        safe_msg = resp.text[:300].replace(self._secret_key, "[REDACTED]")
                        raise AlpacaPaperError(
                            f"Alpaca API {method} {url} failed ({resp.status_code}): {safe_msg}"
                        )
                    if not resp.content:
                        return {}
                    return resp.json()
                except httpx.HTTPError as exc:
                    last_err = exc
                    if attempt < max_retries - 1:
                        await asyncio.sleep(0.5 * (2**attempt))
                        continue
                    raise AlpacaPaperError(f"Alpaca network error: {type(exc).__name__}") from exc
        raise AlpacaPaperError(f"Alpaca request failed after retries: {last_err}")

    async def verify_paper_account(self) -> dict[str, Any]:
        """Fetch /v2/account and strictly verify paper prefix + active status."""
        account = await self._request("GET", f"{self.base_url}/v2/account")
        acct_num = str(account.get("account_number", ""))
        assert_paper_trading_only(self.base_url, account_number=acct_num)
        if str(account.get("status", "")).upper() != "ACTIVE":
            raise AlpacaPaperError(f"Alpaca paper account status is '{account.get('status')}'.")
        self._verified_paper_account_id = acct_num
        return account

    async def get_clock(self) -> dict[str, Any]:
        return await self._request("GET", f"{self.base_url}/v2/clock")

    async def get_positions(self) -> list[dict[str, Any]]:
        data = await self._request("GET", f"{self.base_url}/v2/positions")
        return list(data) if isinstance(data, list) else []

    async def list_orders(self, status: str = "all", limit: int = 100) -> list[dict[str, Any]]:
        data = await self._request(
            "GET",
            f"{self.base_url}/v2/orders",
            params={"status": status, "limit": limit, "direction": "desc"},
        )
        return list(data) if isinstance(data, list) else []

    async def get_order_by_client_id(self, client_order_id: str) -> dict[str, Any] | None:
        try:
            return await self._request(
                "GET",
                f"{self.base_url}/v2/orders:by_client_order_id",
                params={"client_order_id": client_order_id},
                max_retries=1,
            )
        except AlpacaPaperError as exc:
            if "(404)" in str(exc):
                return None
            raise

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
        """Submit an idempotent paper-only equity order after verifying paper account."""
        if self._verified_paper_account_id is None:
            await self.verify_paper_account()

        # Check idempotency first so retries after partial timeouts never double-submit
        existing = await self.get_order_by_client_id(client_order_id)
        if existing is not None:
            return existing

        payload: dict[str, Any] = {
            "symbol": symbol.upper(),
            "qty": str(qty),
            "side": side.lower(),
            "type": order_type.lower(),
            "time_in_force": time_in_force.lower(),
            "client_order_id": client_order_id[:48],
        }
        if order_type.lower() == "limit" and limit_price is not None:
            payload["limit_price"] = f"{limit_price:.2f}"

        return await self._request("POST", f"{self.base_url}/v2/orders", json_body=payload)

    async def get_latest_news(self, symbols: list[str] | None = None, limit: int = 50) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit, "sort": "desc"}
        if symbols:
            params["symbols"] = ",".join(s.upper() for s in symbols)
        data = await self._request(
            "GET",
            f"{self.data_url}/v1beta1/news",
            params=params,
            enforce_paper_host=False,
        )
        return list(data.get("news", [])) if isinstance(data, dict) else []

    async def get_latest_quote(self, symbol: str) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"{self.data_url}/v2/stocks/{symbol.upper()}/quotes/latest",
            enforce_paper_host=False,
        )
