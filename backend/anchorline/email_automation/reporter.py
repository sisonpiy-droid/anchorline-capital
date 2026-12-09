"""Pre-Market Daily & Quiet-Day Email Reporter for Karthik (squad_1@pg27.mesaschool.co).

PDF Requirement:
  "Each evening before the US market opens, Karthik expects a short email report on
   what the system bought or sold, why, and what happened to earlier trades. On a
   quiet day he still expects to hear that nothing was done, and why."
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from anchorline.audit.costs import CostTracker
from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import PilotRules
from anchorline.config.settings import Settings
from anchorline.db.models import (
    AgentDecisionRow,
    AgentRunRow,
    EmailMessageRow,
    PilotConfigRow,
    PortfolioSnapshotRow,
    PositionRow,
    RiskCheckRow,
    SourceLearningEventRow,
    TradeThesisRow,
)
from anchorline.domain.calendar import ist_now, ny_now
from anchorline.domain.money import cents_to_usd_str, usd_to_cents
from anchorline.email_automation.transport import EmailTransportProtocol, OutboundEmail


@dataclass(frozen=True)
class DailyReportResult:
    sent: bool
    skipped_already_sent: bool
    is_quiet_day: bool
    message_id: str | None
    subject: str
    report_trading_date: date


class DailyPreMarketReporter:
    """Builds and idempotently sends Karthik's pre-market briefing before US open."""

    def __init__(self, settings: Settings, transport: EmailTransportProtocol) -> None:
        self.settings = settings
        self.transport = transport

    def send_daily_report(
        self,
        db: Session,
        *,
        now_utc: datetime | None = None,
        force: bool = False,
    ) -> DailyReportResult:
        now = now_utc or datetime.now(UTC)
        et = ny_now(now)
        ist = ist_now(now)
        report_day = et.date()

        # Idempotent guard: never send duplicate daily reports for the same US trading day
        if not force:
            already = db.execute(
                select(EmailMessageRow).where(
                    EmailMessageRow.direction == "OUTBOUND",
                    EmailMessageRow.classification.in_(["DAILY_REPORT", "QUIET_DAY_REPORT"]),
                    EmailMessageRow.report_trading_date == report_day,
                )
            ).scalar_one_or_none()
            if already is not None:
                return DailyReportResult(
                    sent=False,
                    skipped_already_sent=True,
                    is_quiet_day=(already.classification == "QUIET_DAY_REPORT"),
                    message_id=already.message_id_header,
                    subject=already.subject,
                    report_trading_date=report_day,
                )

        # Gather portfolio, recent 36h trades, closed outcomes, rejections & daily costs
        cutoff = now - timedelta(hours=36)
        cfg_row = db.execute(
            select(PilotConfigRow)
            .where(PilotConfigRow.is_active.is_(True))
            .order_by(desc(PilotConfigRow.version))
            .limit(1)
        ).scalar_one_or_none()
        rules = PilotRules.model_validate(cfg_row.rules_json) if cfg_row else PilotRules()

        snap = db.execute(
            select(PortfolioSnapshotRow).order_by(desc(PortfolioSnapshotRow.captured_at)).limit(1)
        ).scalar_one_or_none()
        init_cents = usd_to_cents(self.settings.pilot_initial_capital_usd)
        equity_cents = snap.equity_cents if snap else init_cents
        cash_cents = snap.cash_cents if snap else init_cents
        total_ret_pct = (snap.total_return_bps / 100.0) if snap else 0.0
        completed_total = snap.completed_trades_count if snap else 0

        all_positions = list(
            db.execute(select(PositionRow).order_by(desc(PositionRow.opened_at)).limit(100)).scalars()
        )
        theses_by_id = {
            t.id: t
            for t in db.execute(select(TradeThesisRow).order_by(desc(TradeThesisRow.created_at)).limit(100)).scalars()
        }

        recent_buys = [p for p in all_positions if p.opened_at and _as_utc(p.opened_at) >= cutoff]
        recent_closes = [
            p
            for p in all_positions
            if p.status == "CLOSED" and p.closed_at and _as_utc(p.closed_at) >= cutoff
        ]
        open_positions = [p for p in all_positions if p.status == "OPEN"]

        recent_rejections = list(
            db.execute(
                select(RiskCheckRow)
                .where(RiskCheckRow.approved.is_(False))
                .order_by(desc(RiskCheckRow.created_at))
                .limit(8)
            ).scalars()
        )
        recent_learning = list(
            db.execute(
                select(SourceLearningEventRow)
                .order_by(desc(SourceLearningEventRow.created_at))
                .limit(6)
            ).scalars()
        )
        daily_costs = CostTracker.summarize_by_day(db)
        latest_cost_usd = float(daily_costs[0]["total_usd"]) if daily_costs else self.settings.daily_infra_fixed_cost_usd

        # What the system actually reviewed, so a quiet day is explained with evidence.
        reviewed = db.execute(
            select(AgentRunRow.symbol, AgentDecisionRow.confidence)
            .join(AgentDecisionRow, AgentDecisionRow.run_id == AgentRunRow.id)
            .where(
                AgentRunRow.started_at >= cutoff,
                AgentDecisionRow.agent_name == "QuantitativeScoringAgent",
            )
            .order_by(desc(AgentDecisionRow.confidence))
        ).all()
        reviewed_line = ""
        if reviewed:
            top = ", ".join(f"{sym} ({float(conf):.0f})" for sym, conf in reviewed[:3])
            reviewed_line = (
                f"Reviewed {len(reviewed)} verified news candidates in the last 36h; "
                f"closest to the bar (conviction): {top}."
            )

        is_quiet_day = len(recent_buys) == 0 and len(recent_closes) == 0
        classification = "QUIET_DAY_REPORT" if is_quiet_day else "DAILY_REPORT"
        day_label = report_day.strftime("%a, %d %b %Y")
        status_tag = "Quiet Day — No Trades Placed" if is_quiet_day else f"{len(recent_buys)} Buy(s), {len(recent_closes)} Close(s)"
        subject = f"Anchorline Capital Pre-Market Brief ({day_label}) — {status_tag}"

        text_lines = [
            f"ANCHORLINE CAPITAL — PRE-MARKET PILOT REPORT ({day_label})",
            f"Prepared: {ist.strftime('%H:%M IST')} / {et.strftime('%H:%M EST')} (Before US Market Open)",
            f"Mode: PAPER TRADING ONLY | Active Rules: v{rules.version}"
            + (" | STATUS: TRADING HALTED" if rules.trading_halted else ""),
            "",
            "PORTFOLIO SNAPSHOT",
            f"  Portfolio Equity : {cents_to_usd_str(equity_cents)} ({total_ret_pct:+.2f}%)",
            f"  Available Cash   : {cents_to_usd_str(cash_cents)}",
            f"  Open Positions   : {len(open_positions)} | Completed Trades: {completed_total} / {rules.target_completed_trades}",
            f"  Daily Run Cost   : ${latest_cost_usd:.4f} USD (LLM + Infrastructure)",
            "",
        ]

        if is_quiet_day:
            text_lines.append("QUIET DAY SUMMARY — NO TRADES EXECUTED")
            if rules.trading_halted:
                text_lines.append(f"  Reason: Trading is paused under active halt ({rules.halt_reason or 'Karthik directive'}).")
            else:
                text_lines.append(
                    f"  Reason: No verified public news event cleared Anchorline's selectivity gate "
                    f"(conviction >= {rules.min_conviction_score}) and deterministic risk controls."
                )
            if reviewed_line:
                text_lines.append(f"  {reviewed_line}")
            if recent_rejections:
                text_lines.append("  Notable Rejected Candidates:")
                for rc in recent_rejections[:5]:
                    codes = ", ".join(rc.rejection_codes_json or ["RISK_VETO"])
                    text_lines.append(f"    - {rc.symbol} ({rc.side}): {codes}")
            text_lines.append("")
        else:
            if recent_buys:
                text_lines.append("NEW POSITIONS OPENED")
                for p in recent_buys:
                    th = theses_by_id.get(p.entry_thesis_id)
                    link = (th.supporting_links_json[0]["url"] if th and th.supporting_links_json else "N/A")
                    rationale = (th.written_rationale[:280] if th else "News-driven entry")
                    text_lines.append(
                        f"  - BUY {p.qty} {p.symbol} @ {cents_to_usd_str(p.avg_entry_price_cents)} "
                        f"[{p.event_category}] (Max Exit: {p.max_exit_trading_date.isoformat()})"
                    )
                    text_lines.append(f"    Why : {rationale}")
                    text_lines.append(f"    Link: {link}")
                text_lines.append("")

            if recent_closes:
                text_lines.append("EARLIER TRADES CLOSED & OUTCOMES")
                for p in recent_closes:
                    ret_pct = (p.realized_return_bps or 0) / 100.0
                    text_lines.append(
                        f"  - SELL {p.qty} {p.symbol} | Entry {cents_to_usd_str(p.avg_entry_price_cents)} -> "
                        f"Exit {cents_to_usd_str(p.avg_exit_price_cents or p.current_price_cents)} | "
                        f"P&L {cents_to_usd_str(p.realized_pnl_cents)} ({ret_pct:+.2f}%) | "
                        f"{p.exit_reason} ({p.trading_days_held}d held)"
                    )
                text_lines.append("")

        if open_positions:
            text_lines.append("CURRENT OPEN POSITIONS")
            for p in open_positions:
                text_lines.append(
                    f"  - {p.symbol}: {p.qty} sh | Entry {cents_to_usd_str(p.avg_entry_price_cents)} | "
                    f"Mark {cents_to_usd_str(p.current_price_cents)} | "
                    f"Unrealized {cents_to_usd_str(p.unrealized_pnl_cents)} | Exit by {p.max_exit_trading_date.isoformat()}"
                )
            text_lines.append("")

        if recent_learning:
            text_lines.append("ADAPTIVE SOURCE CREDIBILITY UPDATES")
            for ev in recent_learning[:4]:
                text_lines.append(
                    f"  - {ev.prev_credibility} -> {ev.new_credibility} (n={ev.sample_size}): {ev.reason}"
                )
            text_lines.append("")

        text_lines.append(
            f"Active Constraints: Max Stock {rules.max_position_pct}% | Min Cash {rules.min_cash_reserve_pct}% | "
            f"Max Hold {rules.max_holding_trading_days}d | Blocked Sectors: {', '.join(rules.blocked_sectors) or 'None'}"
        )
        text_body = "\n".join(text_lines)

        # Clean institutional HTML version
        buys_html = ""
        if recent_buys:
            items_html = []
            for p in recent_buys:
                th = theses_by_id.get(p.entry_thesis_id)
                link = (th.supporting_links_json[0]["url"] if th and th.supporting_links_json else "")
                rationale = th.written_rationale[:280] if th else ""
                link_tag = f"<a href='{link}' style='color:#0f766e'>Verified News Source</a>" if link else ""
                items_html.append(
                    f"<li style='margin-bottom:10px'><strong>BUY {p.qty} {p.symbol}</strong> @ {cents_to_usd_str(p.avg_entry_price_cents)} "
                    f"<span style='color:#6b7280'>({p.event_category}, exit by {p.max_exit_trading_date.isoformat()})</span><br/>"
                    f"<span style='font-size:13px;color:#374151'>{rationale}</span><br/>{link_tag}</li>"
                )
            buys_html = f"<h3>New Positions Opened</h3><ul>{''.join(items_html)}</ul>"

        closes_html = ""
        if recent_closes:
            rows = []
            for p in recent_closes:
                ret_pct = (p.realized_return_bps or 0) / 100.0
                color = "#047857" if p.realized_pnl_cents >= 0 else "#b91c1c"
                rows.append(
                    f"<tr><td style='padding:6px;border:1px solid #e5e7eb'><strong>{p.symbol}</strong></td>"
                    f"<td style='padding:6px;border:1px solid #e5e7eb'>{cents_to_usd_str(p.avg_entry_price_cents)}</td>"
                    f"<td style='padding:6px;border:1px solid #e5e7eb'>{cents_to_usd_str(p.avg_exit_price_cents or p.current_price_cents)}</td>"
                    f"<td style='padding:6px;border:1px solid #e5e7eb;color:{color}'><strong>{cents_to_usd_str(p.realized_pnl_cents)} ({ret_pct:+.2f}%)</strong></td>"
                    f"<td style='padding:6px;border:1px solid #e5e7eb'>{p.exit_reason} ({p.trading_days_held}d)</td></tr>"
                )
            closes_html = (
                "<h3>Completed Trades & Outcomes</h3>"
                "<table style='border-collapse:collapse;width:100%;font-size:13px'>"
                "<tr style='background:#f9fafb'><th style='padding:6px;border:1px solid #e5e7eb;text-align:left'>Ticker</th>"
                "<th style='padding:6px;border:1px solid #e5e7eb;text-align:left'>Entry</th>"
                "<th style='padding:6px;border:1px solid #e5e7eb;text-align:left'>Exit</th>"
                "<th style='padding:6px;border:1px solid #e5e7eb;text-align:left'>Realized P&L</th>"
                "<th style='padding:6px;border:1px solid #e5e7eb;text-align:left'>Exit Reason</th></tr>"
                f"{''.join(rows)}</table>"
            )

        quiet_html = (
            "<div style='background:#fffbeb;border:1px solid #fde68a;padding:12px 16px;border-radius:6px;margin:12px 0'>"
            "<strong>Quiet Day — No Trades Placed:</strong> "
            + (
                f"Trading halt active ({rules.halt_reason})."
                if rules.trading_halted
                else f"No verified public catalyst cleared our conviction threshold ({rules.min_conviction_score}) and committee risk controls."
            )
            + (f"<br/><small>{reviewed_line}</small>" if reviewed_line else "")
            + "</div>"
            if is_quiet_day
            else ""
        )

        html_body = (
            "<div style='font-family:Inter,Arial,sans-serif;color:#111827;max-width:680px'>"
            f"<h2 style='margin:0 0 4px'>Anchorline Capital — Pre-Market Pilot Brief</h2>"
            f"<p style='color:#6b7280;margin:0 0 14px'>{day_label} · {ist.strftime('%H:%M IST')} / {et.strftime('%H:%M EST')} · Paper Account Only · Rules v{rules.version}</p>"
            "<table style='border-collapse:collapse;width:100%;margin-bottom:14px;background:#f8fafc'>"
            f"<tr><td style='padding:10px;border:1px solid #e2e8f0'><small>Equity</small><br/><strong>{cents_to_usd_str(equity_cents)} ({total_ret_pct:+.2f}%)</strong></td>"
            f"<td style='padding:10px;border:1px solid #e2e8f0'><small>Cash</small><br/><strong>{cents_to_usd_str(cash_cents)}</strong></td>"
            f"<td style='padding:10px;border:1px solid #e2e8f0'><small>Completed Trades</small><br/><strong>{completed_total} / {rules.target_completed_trades}</strong></td>"
            f"<td style='padding:10px;border:1px solid #e2e8f0'><small>Daily AI+Infra Cost</small><br/><strong>${latest_cost_usd:.4f}</strong></td></tr></table>"
            f"{quiet_html}{buys_html}{closes_html}"
            f"<p style='font-size:12px;color:#6b7280;margin-top:18px'>Reply directly from {self.settings.karthik_email_address} to modify pilot conditions.</p></div>"
        )

        msg_id = self.transport.send_email(
            OutboundEmail(
                to_email=self.settings.karthik_email_address,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
            )
        )
        db.add(
            EmailMessageRow(
                direction="OUTBOUND",
                message_id_header=msg_id,
                sender=self.settings.system_email_address or "anchorline-ai@local",
                recipient=self.settings.karthik_email_address,
                subject=subject,
                body_text=text_body,
                classification=classification,
                report_trading_date=report_day,
                processed_at=now,
            )
        )
        AuditLedger.record(
            db,
            event_type="DAILY_EMAIL_SENT",
            actor="DAILY_REPORTER",
            entity_type="EMAIL",
            entity_id=msg_id[:64],
            summary=f"Sent {classification} to {self.settings.karthik_email_address} for {report_day}.",
            payload={"is_quiet_day": is_quiet_day, "buys": len(recent_buys), "closes": len(recent_closes)},
        )
        db.flush()
        return DailyReportResult(
            sent=True,
            skipped_already_sent=False,
            is_quiet_day=is_quiet_day,
            message_id=msg_id,
            subject=subject,
            report_trading_date=report_day,
        )


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
