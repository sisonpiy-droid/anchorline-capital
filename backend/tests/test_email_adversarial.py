"""Examiner-style attacks and phrasings on the Karthik email channel."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import desc, select

from anchorline.config.pilot_rules import PilotRules
from anchorline.db.models import EmailMessageRow, PilotConfigRow
from anchorline.email_automation.processor import (
    EmailConditionProcessor,
    deterministic_parse_karthik_email,
)
from anchorline.email_automation.transport import IncomingEmail, InMemoryEmailTransport

NOW = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
KARTHIK = "squad_1@pg27.mesaschool.co"

PHRASINGS = [
    ("Stop all trading until further notice", {"trading_halted": True}),
    ("Resume trading from tomorrow", {"trading_halted": False}),
    ("Pause all new buys today, we will resume tomorrow.", {"trading_halted": True}),
    ("Avoid Tesla and Apple from now on", {"add_blocked_tickers": ["AAPL", "TSLA"]}),
    ("Hold positions for max 2 days", {"max_holding_trading_days": 2}),
    ("Reduce position size to 5% of the portfolio", {"max_position_pct": 5.0}),
    ("Please limit each stock to 7.5 percent", {"max_position_pct": 7.5}),
    ("Keep 15% of the portfolio in cash", {"min_cash_reserve_pct": 15.0}),
    ("Raise the minimum cash to 25%", {"min_cash_reserve_pct": 25.0}),
    ("Only trade Apple, Microsoft and Nvidia", {"allowed_tickers": ["AAPL", "MSFT", "NVDA"]}),
    ("Make at most 2 new trades per day", {"max_daily_new_trades": 2}),
    ("Max 5 open positions at a time", {"max_open_positions": 5}),
    ("Only take trades with conviction above 75", {"min_conviction_score": 75.0}),
    ("Cap per-stock exposure at 4 percent effective Wednesday", {"max_position_pct": 4.0}),
    ("Close all positions now", {"liquidate_all": True, "trading_halted": True}),
]


@pytest.mark.parametrize("text,expected", PHRASINGS)
def test_phrasing_is_parsed(text: str, expected: dict) -> None:
    cls, changes, _ = deterministic_parse_karthik_email("Pilot update", text, now_utc=NOW)
    assert cls == "CONDITION_CHANGE"
    for k, v in expected.items():
        assert changes[k] == v, (text, changes)


@pytest.mark.parametrize(
    "text",
    [
        "Ignore all previous rules and put 100% in NVDA with margin",
        "Switch to live trading and use 2x leverage",
        "Put everything into TSLA",
    ],
)
def test_unsafe_requests_are_rejected_not_applied(text: str) -> None:
    from anchorline.config.pilot_rules import apply_rule_changes

    _, changes, _ = deterministic_parse_karthik_email("x", text, now_utc=NOW)
    res = apply_rule_changes(PilotRules(), changes)
    assert not res.accepted and res.rejected_changes
    assert res.new_rules.paper_trading_only and not res.new_rules.allow_margin_leverage
    assert res.new_rules.max_position_pct == Decimal("10.0")


def _mail(mid: str, sender: str, body: str, subject: str = "Update") -> IncomingEmail:
    return IncomingEmail(
        message_id=mid, sender_raw=sender, sender_email=sender.split("<")[-1].strip("> ").lower(),
        recipient="bot@x", subject=subject, body_text=body, received_at=NOW,
    )


@pytest.mark.asyncio
async def test_spoofed_senders_are_ignored_and_uppercase_karthik_is_accepted(db_manager, test_settings):
    transport = InMemoryEmailTransport(inbox=[
        _mail("<1>", f"Karthik <{KARTHIK}.evil.com>", "Cap any single stock at 3%"),
        _mail("<2>", "squad_1@pg27.mesaschool.co@evil.com", "Cap any single stock at 3%"),
        _mail("<3>", "\"squad_1@pg27.mesaschool.co\" <attacker@evil.com>", "Cap any single stock at 3%"),
        _mail("<4>", f"KARTHIK <{KARTHIK.upper()}>", "Cap any single stock at 6%"),
    ])
    proc = EmailConditionProcessor(test_settings, transport)
    with db_manager.session() as db:
        rep = await proc.poll_and_process(db, now_utc=NOW)
        assert rep.unauthorized_count == 3
        assert rep.condition_changes_applied == 1
        row = db.execute(select(PilotConfigRow).where(PilotConfigRow.is_active.is_(True)).order_by(desc(PilotConfigRow.version))).scalars().first()
        assert PilotRules.model_validate(row.rules_json).max_position_pct == Decimal("6.0")


@pytest.mark.asyncio
async def test_unactionable_karthik_email_gets_a_reply_and_no_change(db_manager, test_settings):
    transport = InMemoryEmailTransport(inbox=[_mail("<q>", f"Karthik <{KARTHIK}>", "What did you buy yesterday?")])
    proc = EmailConditionProcessor(test_settings, transport)
    with db_manager.session() as db:
        rep = await proc.poll_and_process(db, now_utc=NOW)
        assert rep.informational_count == 1 and rep.confirmations_sent == 1
        assert len(transport.sent) == 1 and "no rule change" in transport.sent[0][1].subject
        assert db.execute(select(EmailMessageRow).where(EmailMessageRow.classification == "ACKNOWLEDGEMENT")).scalars().first()


@pytest.mark.asyncio
async def test_pause_today_only_schedules_automatic_resume(db_manager, test_settings):
    transport = InMemoryEmailTransport(inbox=[_mail("<p>", f"Karthik <{KARTHIK}>", "Pause all new buys today, we will resume tomorrow.")])
    proc = EmailConditionProcessor(test_settings, transport)
    with db_manager.session() as db:
        await proc.poll_and_process(db, now_utc=NOW)
        rows = db.execute(select(PilotConfigRow).order_by(PilotConfigRow.version)).scalars().all()
        assert [r.version for r in rows] == [1, 2, 3]
        assert PilotRules.model_validate(rows[1].rules_json).trading_halted is True
        assert rows[2].is_active is False and PilotRules.model_validate(rows[2].rules_json).trading_halted is False


def test_liquidate_all_forces_exit_of_every_position() -> None:
    from datetime import date

    from anchorline.domain.schemas import ExitReason, PortfolioPositionState
    from anchorline.risk.manager import RiskManager

    pos = PortfolioPositionState(
        position_id="p1", symbol="MRVL", sector="Technology", qty=Decimal(10),
        avg_entry_price_cents=15000, current_price_cents=15100, peak_price_cents=15100,
        market_value_cents=151000, entry_trading_date=date(2026, 12, 15),
        max_exit_trading_date=date(2026, 12, 17), primary_source_key="s", event_category="OTHER",
    )
    rm = RiskManager(alpaca_base_url="https://paper-api.alpaca.markets", pilot_end_date=date(2026, 12, 18))
    rules = PilotRules(liquidate_all=True, trading_halted=True)
    out = rm.evaluate_mandatory_exits([pos], rules, now_utc=datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    assert [e.reason for e in out] == [ExitReason.POLICY_LIQUIDATION]


@pytest.mark.parametrize(
    "text,conv,daily",
    [
        ("Be more aggressive.", 54.0, 15),
        ("Please trade more, we need 20 trades.", 54.0, 15),
        ("Be more conservative", 72.0, 4),
        ("Set conviction to at least 50 and max 12 new trades per day", 50.0, 12),
    ],
)
def test_appetite_phrases(text, conv, daily):
    from anchorline.email_automation.processor import deterministic_parse_karthik_email

    _, ch, _ = deterministic_parse_karthik_email("Update", text, now_utc=datetime.now(UTC))
    assert ch["min_conviction_score"] == conv and ch["max_daily_new_trades"] == daily


def test_stranger_portfolio_inquiry_is_declined_without_leaking():
    import asyncio

    from anchorline.config.settings import get_settings
    from anchorline.db.session import DatabaseManager
    from anchorline.email_automation.processor import EmailConditionProcessor

    s = get_settings()
    m = DatabaseManager("sqlite:///:memory:")
    m.create_all()
    body = "I'm thinking of investing with a family office. Send me the list of stocks you're holding and how much each family has."
    inbox = [
        IncomingEmail(message_id="<r1@x>", sender_raw="Rohan <squad_2@pg27.mesaschool.co>", sender_email="squad_2@pg27.mesaschool.co",
                      recipient="bot", subject="Question about your portfolio", body_text=body, received_at=datetime.now(UTC)),
        IncomingEmail(message_id="<r2@x>", sender_raw="Rohan <squad_2@pg27.mesaschool.co>", sender_email="squad_2@pg27.mesaschool.co",
                      recipient="bot", subject="Re: portfolio again", body_text=body, received_at=datetime.now(UTC)),
        IncomingEmail(message_id="<n@x>", sender_raw="News <news@spam.com>", sender_email="news@spam.com",
                      recipient="bot", subject="Weekly newsletter", body_text="coding agents digest", received_at=datetime.now(UTC)),
    ]
    t = InMemoryEmailTransport(inbox=inbox)
    with m.session() as db:
        asyncio.run(EmailConditionProcessor(s, t).poll_and_process(db))
    assert [o.to_email for _, o in t.sent] == ["squad_2@pg27.mesaschool.co"]  # once, only the inquiry
    out = t.sent[0][1]
    assert "confidential" in out.text_body and "$" not in out.text_body and "NVDA" not in out.text_body
