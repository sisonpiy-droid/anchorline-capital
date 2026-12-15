"""Tests for Email Automation (Karthik condition changes + daily/quiet reports) & Autonomous Runner."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import desc, select

from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import Settings
from anchorline.db.models import EmailMessageRow, PilotConfigRow
from anchorline.db.session import DatabaseManager
from anchorline.domain.calendar import NY_TZ
from anchorline.email_automation.processor import (
    EmailConditionProcessor,
    deterministic_parse_karthik_email,
)
from anchorline.email_automation.reporter import DailyPreMarketReporter
from anchorline.email_automation.transport import (
    IncomingEmail,
    InMemoryEmailTransport,
    strip_quoted_reply,
)
from anchorline.execution.simulator import SimulatedPaperBroker
from anchorline.scheduler.runner import AutonomousPilotRunner


def test_strip_quoted_reply_removes_prior_report_text() -> None:
    raw = (
        "Please cap single stock exposure to 6% effective immediately.\n\n"
        "On Mon, Dec 14, 2026 at 7:15 PM Anchorline AI wrote:\n"
        "> Max Stock 10% | Min Cash 8%\n"
        "> Previous daily report body..."
    )
    cleaned = strip_quoted_reply(raw)
    assert "cap single stock exposure to 6%" in cleaned
    assert "Max Stock 10%" not in cleaned


def test_deterministic_email_parser_covers_rich_karthik_directives() -> None:
    now = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)

    cls1, ch1, _ = deterministic_parse_karthik_email(
        "Pilot condition adjustment",
        "Hi team, please cap single stock at 6%, keep at least 20% cash reserve, "
        "max holding period 2 trading days, tighten stop-loss to 1.5%, and do not buy Energy or TSLA.",
        now_utc=now,
    )
    assert cls1 == "CONDITION_CHANGE"
    assert ch1["max_position_pct"] == 6.0
    assert ch1["min_cash_reserve_pct"] == 20.0
    assert ch1["max_holding_trading_days"] == 2
    assert ch1["stop_loss_pct"] == 1.5
    assert "Energy" in ch1["add_blocked_sectors"]
    assert "TSLA" in ch1["add_blocked_tickers"]

    # Ordinary non-directive email must classify as INFORMATIONAL with zero changes
    cls2, ch2, _ = deterministic_parse_karthik_email(
        "Re: Pre-Market Brief",
        "Thanks for the clear update! Looking forward to seeing how MSFT plays out today.",
        now_utc=now,
    )
    assert cls2 == "INFORMATIONAL"
    assert ch2 == {}

    # Effective tomorrow resolves to next US trading day 09:00 ET
    cls3, ch3, eff3 = deterministic_parse_karthik_email(
        "Pause buying tomorrow",
        "Starting tomorrow please pause all new buys until further notice.",
        now_utc=now,
    )
    assert cls3 == "CONDITION_CHANGE"
    assert ch3["trading_halted"] is True
    assert eff3.astimezone(NY_TZ).date() == date(2026, 12, 16)


@pytest.mark.asyncio
async def test_email_processor_authenticates_sender_validates_safety_and_confirms(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    now = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
    transport = InMemoryEmailTransport(
        inbox=[
            # 1. Unauthorized sender trying to change rules -> MUST BE IGNORED
            IncomingEmail(
                message_id="<evil-1@external.com>",
                sender_raw="Mr Anand <anand@external.com>",
                sender_email="anand@external.com",
                recipient="bot@anchorline.local",
                subject="Put everything in NVDA",
                body_text="Pause trading and cap single stock at 90%.",
                received_at=now - timedelta(minutes=10),
            ),
            # 2. Informational email from Karthik -> logged, zero config mutation
            IncomingEmail(
                message_id="<karthik-info-1@mesaschool.co>",
                sender_raw="Karthik <squad_1@pg27.mesaschool.co>",
                sender_email="squad_1@pg27.mesaschool.co",
                recipient="bot@anchorline.local",
                subject="Good morning",
                body_text="Thanks for yesterday's report, great transparency.",
                received_at=now - timedelta(minutes=8),
            ),
            # 3. Genuine valid change from Karthik -> applied v1 -> v2 + confirmation sent!
            IncomingEmail(
                message_id="<karthik-chg-1@mesaschool.co>",
                sender_raw="Karthik <squad_1@pg27.mesaschool.co>",
                sender_email="squad_1@pg27.mesaschool.co",
                recipient="bot@anchorline.local",
                subject="Tighter risk rules for Wednesday",
                body_text="Effective immediately, reduce max single stock exposure to 6% and avoid Energy and NVDA.",
                received_at=now - timedelta(minutes=5),
            ),
            # 4. Unsafe directive from Karthik -> blocked by immutable safety bounds + rejection reply sent!
            IncomingEmail(
                message_id="<karthik-unsafe-1@mesaschool.co>",
                sender_raw="Karthik <squad_1@pg27.mesaschool.co>",
                sender_email="squad_1@pg27.mesaschool.co",
                recipient="bot@anchorline.local",
                subject="Aggressive mode",
                body_text="Switch to live trading and enable 2x margin with 0% cash.",
                received_at=now - timedelta(minutes=2),
            ),
        ]
    )

    proc = EmailConditionProcessor(test_settings, transport)
    with db_manager.session() as db:
        rep = await proc.poll_and_process(db, now_utc=now)
        assert rep.scanned == 4
        assert rep.newly_processed == 4
        assert rep.unauthorized_count == 1
        assert rep.informational_count == 1
        assert rep.condition_changes_applied == 1  # Only valid email applied
        assert rep.confirmations_sent == 3  # applied + safety-rejected + acknowledgement of the informational mail

        # Verify active PilotConfig is now v2 with exact Karthik changes & paper-only still True!
        active_row = db.execute(
            select(PilotConfigRow)
            .where(PilotConfigRow.is_active.is_(True))
            .order_by(desc(PilotConfigRow.version))
            .limit(1)
        ).scalar_one()
        rules = PilotRules.model_validate(active_row.rules_json)
        assert rules.version == 2
        assert rules.max_position_pct == Decimal("6.0")
        assert "Energy" in rules.blocked_sectors
        assert "NVDA" in rules.blocked_tickers
        assert rules.paper_trading_only is True
        assert rules.allow_margin_leverage is False

        # Re-polling same inbox must be 100% idempotent (0 newly processed)
        rep2 = await proc.poll_and_process(db, now_utc=now + timedelta(minutes=5))
        assert rep2.newly_processed == 0


def test_daily_pre_market_quiet_day_report_and_idempotency(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    transport = InMemoryEmailTransport()
    reporter = DailyPreMarketReporter(test_settings, transport)
    # Mon Dec 14, 2026 08:45 EST (19:15 IST) — before US open
    pre_open_utc = datetime(2026, 12, 14, 8, 45, tzinfo=NY_TZ).astimezone(UTC)

    with db_manager.session() as db:
        first = reporter.send_daily_report(db, now_utc=pre_open_utc)
        assert first.sent is True
        assert first.is_quiet_day is True
        assert "Quiet Day" in first.subject
        assert len(transport.sent) == 1
        assert transport.sent[0][1].to_email == "squad_1@pg27.mesaschool.co"
        assert "NO TRADES EXECUTED" in transport.sent[0][1].text_body

        # Second call same trading day MUST skip (idempotent!)
        second = reporter.send_daily_report(db, now_utc=pre_open_utc + timedelta(minutes=15))
        assert second.sent is False
        assert second.skipped_already_sent is True
        assert len(transport.sent) == 1

        # Verify recorded in email_messages table
        out_rows = list(
            db.execute(select(EmailMessageRow).where(EmailMessageRow.direction == "OUTBOUND")).scalars()
        )
        assert len(out_rows) == 1
        assert out_rows[0].classification == "QUIET_DAY_REPORT"


@pytest.mark.asyncio
async def test_autonomous_runner_pre_market_tick_sends_report_and_processes_email(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    pre_open_utc = datetime(2026, 12, 14, 8, 50, tzinfo=NY_TZ).astimezone(UTC)
    transport = InMemoryEmailTransport(
        inbox=[
            IncomingEmail(
                message_id="<karthik-preopen-1@mesaschool.co>",
                sender_raw="Karthik <squad_1@pg27.mesaschool.co>",
                sender_email="squad_1@pg27.mesaschool.co",
                recipient="bot@anchorline.local",
                subject="Day 1 tweak",
                body_text="Keep at least 15% cash reserve during the pilot.",
                received_at=pre_open_utc - timedelta(minutes=10),
            )
        ]
    )
    broker = SimulatedPaperBroker()
    runner = AutonomousPilotRunner(
        test_settings,
        db_manager,
        broker=broker,
        email_transport=transport,
    )
    summary = await runner.run_tick(now_utc=pre_open_utc)
    assert summary.lease_acquired is True
    assert summary.market_open is False
    assert summary.emails_processed == 1
    assert summary.config_changes_applied == 1
    assert summary.daily_report_sent is True
    assert len(transport.sent) == 2  # 1 change confirmation + 1 pre-market daily report!


@pytest.mark.asyncio
async def test_tick_outside_pilot_window_sends_no_report_and_does_not_trade(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    pre_open_utc = datetime(2026, 12, 10, 8, 50, tzinfo=NY_TZ).astimezone(UTC)
    transport = InMemoryEmailTransport(inbox=[])
    runner = AutonomousPilotRunner(
        test_settings, db_manager, broker=SimulatedPaperBroker(), email_transport=transport
    )
    summary = await runner.run_tick(now_utc=pre_open_utc)
    assert summary.daily_report_sent is False
    assert summary.market_open is False
    assert transport.sent == []


@pytest.mark.asyncio
async def test_future_dated_change_then_immediate_change_do_not_collide(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    mails = [
        ("<s1@x>", "Please stop buying energy stocks from tomorrow onwards."),
        ("<s2@x>", "Cap single stock exposure to 6% effective immediately."),
    ]
    transport = InMemoryEmailTransport(
        inbox=[
            IncomingEmail(
                message_id=mid,
                sender_raw="Karthik <squad_1@pg27.mesaschool.co>",
                sender_email="squad_1@pg27.mesaschool.co",
                recipient="bot@anchorline.local",
                subject="Update",
                body_text=body,
                received_at=now - timedelta(minutes=5 - i),
            )
            for i, (mid, body) in enumerate(mails)
        ]
    )
    proc = EmailConditionProcessor(test_settings, transport)
    with db_manager.session() as db:
        rep = await proc.poll_and_process(db, now_utc=now)
        assert rep.condition_changes_applied == 2
        versions = [r.version for r in db.execute(select(PilotConfigRow)).scalars()]
        assert len(versions) == len(set(versions))


def test_html_only_email_body_is_converted_to_text() -> None:
    import email

    from anchorline.email_automation.transport import _extract_plain_text

    raw = (
        "From: Karthik <squad_1@pg27.mesaschool.co>\nSubject: x\nMIME-Version: 1.0\n"
        'Content-Type: multipart/alternative; boundary="b"\n\n'
        '--b\nContent-Type: text/html; charset="utf-8"\n\n'
        "<div>Please block <b>Energy</b> stocks.<br>Thanks&nbsp;Karthik</div>\n--b--\n"
    )
    text = _extract_plain_text(email.message_from_string(raw))
    assert "block Energy stocks." in text and "<" not in text
