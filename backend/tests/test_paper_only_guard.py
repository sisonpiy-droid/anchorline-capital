"""Tests for strict PAPER-TRADING-ONLY enforcement across settings and Alpaca client."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from anchorline.config.settings import (
    PaperTradingViolationError,
    Settings,
    assert_paper_trading_only,
)
from anchorline.execution.alpaca_client import AlpacaPaperClient


def test_settings_rejects_live_alpaca_url() -> None:
    with pytest.raises(PaperTradingViolationError):
        Settings(alpaca_base_url="https://api.alpaca.markets")


def test_settings_rejects_live_mode() -> None:
    with pytest.raises(PaperTradingViolationError):
        Settings(anchorline_mode="LIVE")


def test_assert_rejects_non_pa_account_number() -> None:
    assert_paper_trading_only("https://paper-api.alpaca.markets", account_number="PA3X99812")
    with pytest.raises(PaperTradingViolationError):
        assert_paper_trading_only("https://paper-api.alpaca.markets", account_number="LIVE99812")


@pytest.mark.asyncio
async def test_alpaca_paper_client_verifies_pa_account_and_is_idempotent() -> None:
    submitted_orders: dict[str, dict] = {}
    post_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_count
        if request.url.path == "/v2/account":
            return httpx.Response(
                200,
                json={
                    "id": "acct-1",
                    "account_number": "PA12345678",
                    "status": "ACTIVE",
                    "equity": "100000.00",
                    "cash": "100000.00",
                },
            )
        if request.url.path == "/v2/orders:by_client_order_id":
            cid = request.url.params.get("client_order_id", "")
            if cid in submitted_orders:
                return httpx.Response(200, json=submitted_orders[cid])
            return httpx.Response(404, json={"message": "order not found"})
        if request.url.path == "/v2/orders" and request.method == "POST":
            post_count += 1
            body = httpx.Response(200, content=request.content).json()
            order = {
                "id": f"alpaca-ord-{post_count}",
                "client_order_id": body["client_order_id"],
                "symbol": body["symbol"],
                "qty": body["qty"],
                "side": body["side"],
                "status": "accepted",
            }
            submitted_orders[body["client_order_id"]] = order
            return httpx.Response(200, json=order)
        return httpx.Response(404)

    client = AlpacaPaperClient(
        api_key="PKTEST123",
        secret_key="SKTEST456",
        base_url="https://paper-api.alpaca.markets",
        transport=httpx.MockTransport(handler),
    )

    first = await client.submit_paper_order(
        symbol="MSFT", side="buy", qty=Decimal("20"), client_order_id="idem-msft-01"
    )
    second = await client.submit_paper_order(
        symbol="MSFT", side="buy", qty=Decimal("20"), client_order_id="idem-msft-01"
    )
    assert first["id"] == second["id"]
    assert post_count == 1  # Idempotent retry did NOT submit a duplicate order!


@pytest.mark.asyncio
async def test_alpaca_paper_client_blocks_live_account_number_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"account_number": "123456789", "status": "ACTIVE"}
        )

    client = AlpacaPaperClient(
        api_key="PKTEST",
        secret_key="SKTEST",
        base_url="https://paper-api.alpaca.markets",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PaperTradingViolationError):
        await client.verify_paper_account()
