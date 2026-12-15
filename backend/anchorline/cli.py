"""Command-line operational interface for Anchorline Capital autonomous workflows.

Usage:
    python -m anchorline.cli init-db
    python -m anchorline.cli tick [--force-market] [--force-report]
    python -m anchorline.cli poll-email
    python -m anchorline.cli send-daily-report [--force]
    python -m anchorline.cli simulate
    python -m anchorline.cli verify-alpaca
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from anchorline.config.settings import get_settings
from anchorline.db.seed import seed_initial_state
from anchorline.db.session import DatabaseManager
from anchorline.domain.calendar import is_us_trading_day, ny_now
from anchorline.email_automation.processor import EmailConditionProcessor
from anchorline.email_automation.reporter import DailyPreMarketReporter
from anchorline.email_automation.transport import GmailSmtpImapTransport
from anchorline.execution.alpaca_client import AlpacaPaperClient
from anchorline.execution.simulator import run_five_day_pilot_simulation
from anchorline.scheduler.runner import AutonomousPilotRunner, format_tick_summary


async def _cmd_init_db() -> int:
    settings = get_settings()
    mgr = DatabaseManager(settings.database_url)
    mgr.create_all()
    with mgr.session() as db:
        seeded = seed_initial_state(db, initial_capital_usd=settings.pilot_initial_capital_usd)
    mgr.dispose()
    print(json.dumps({"status": "ok", "seeded": seeded}, indent=2))
    return 0


async def _cmd_tick(force_market: bool, force_report: bool) -> int:
    settings = get_settings()
    mgr = DatabaseManager(settings.database_url)
    mgr.create_all()
    with mgr.session() as db:
        seed_initial_state(db, initial_capital_usd=settings.pilot_initial_capital_usd)
    runner = AutonomousPilotRunner(settings, mgr)
    summary = await runner.run_tick(
        force_market_open=force_market,
        force_daily_report=force_report,
    )
    mgr.dispose()
    print(json.dumps(format_tick_summary(summary), indent=2))
    return 0 if not summary.errors else 1


async def _cmd_poll_email() -> int:
    settings = get_settings()
    mgr = DatabaseManager(settings.database_url)
    mgr.create_all()
    with mgr.session() as db:
        seed_initial_state(db, initial_capital_usd=settings.pilot_initial_capital_usd)
        proc = EmailConditionProcessor(settings, GmailSmtpImapTransport(settings))
        rep = await proc.poll_and_process(db)
    mgr.dispose()
    print(
        json.dumps(
            {
                "scanned": rep.scanned,
                "newly_processed": rep.newly_processed,
                "condition_changes_applied": rep.condition_changes_applied,
                "informational": rep.informational_count,
                "unauthorized": rep.unauthorized_count,
                "confirmations_sent": rep.confirmations_sent,
            },
            indent=2,
        )
    )
    return 0


async def _cmd_send_daily_report(force: bool) -> int:
    settings = get_settings()
    today = ny_now().date()
    if not force and not settings.pilot_start_date <= today <= settings.pilot_end_date:
        print(json.dumps({"sent": False, "skipped": "outside pilot window"}))
        return 0
    et = ny_now()
    # Safety net only: the report is a pre-market brief (08:45 ET = 19:15 IST), never an early-morning one.
    if not force and (not is_us_trading_day(et.date()) or (et.hour, et.minute) < (8, 45)):
        print(json.dumps({"sent": False, "skipped": "before report time or non-trading day"}))
        return 0
    mgr = DatabaseManager(settings.database_url)
    mgr.create_all()
    with mgr.session() as db:
        seed_initial_state(db, initial_capital_usd=settings.pilot_initial_capital_usd)
        reporter = DailyPreMarketReporter(settings, GmailSmtpImapTransport(settings))
        res = reporter.send_daily_report(db, force=force)
    mgr.dispose()
    print(
        json.dumps(
            {
                "sent": res.sent,
                "skipped_already_sent": res.skipped_already_sent,
                "is_quiet_day": res.is_quiet_day,
                "subject": res.subject,
                "report_trading_date": res.report_trading_date.isoformat(),
            },
            indent=2,
        )
    )
    return 0


async def _cmd_simulate() -> int:
    settings = get_settings()
    mgr = DatabaseManager(settings.database_url)
    mgr.create_all()
    with mgr.session() as db:
        seed_initial_state(db, initial_capital_usd=settings.pilot_initial_capital_usd)
        rep = await run_five_day_pilot_simulation(db, settings)
    mgr.dispose()
    print(
        json.dumps(
            {
                "mode": "SIMULATION",
                "completed_trades": rep.completed_trades,
                "open_positions_at_end": rep.open_positions_at_end,
                "final_equity_usd": rep.final_equity_usd,
                "min_cash_usd": rep.min_cash_usd,
                "max_single_position_pct": rep.max_single_position_pct,
                "max_days_held": rep.max_days_held,
                "audit_chain_verified": rep.audit_chain_verified,
                "source_credibilities": rep.source_credibilities,
            },
            indent=2,
        )
    )
    return 0


async def _cmd_verify_alpaca() -> int:
    settings = get_settings()
    client = AlpacaPaperClient.from_settings(settings)
    acct = await client.verify_paper_account()
    clk = await client.get_clock()
    print(
        json.dumps(
            {
                "paper_verified": True,
                "account_number": acct.get("account_number"),
                "status": acct.get("status"),
                "equity": acct.get("equity"),
                "cash": acct.get("cash"),
                "market_open": clk.get("is_open"),
            },
            indent=2,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="anchorline", description="Anchorline Capital Autonomous CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db")
    p_tick = sub.add_parser("tick")
    p_tick.add_argument("--force-market", action="store_true")
    p_tick.add_argument("--force-report", action="store_true")
    sub.add_parser("poll-email")
    p_rep = sub.add_parser("send-daily-report")
    p_rep.add_argument("--force", action="store_true")
    sub.add_parser("simulate")
    sub.add_parser("verify-alpaca")

    args = parser.parse_args(argv)
    if args.command == "init-db":
        return asyncio.run(_cmd_init_db())
    if args.command == "tick":
        return asyncio.run(_cmd_tick(args.force_market, args.force_report))
    if args.command == "poll-email":
        return asyncio.run(_cmd_poll_email())
    if args.command == "send-daily-report":
        return asyncio.run(_cmd_send_daily_report(args.force))
    if args.command == "simulate":
        return asyncio.run(_cmd_simulate())
    if args.command == "verify-alpaca":
        return asyncio.run(_cmd_verify_alpaca())
    return 2


if __name__ == "__main__":
    sys.exit(main())
