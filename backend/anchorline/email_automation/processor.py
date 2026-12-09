"""Email Intelligence Module: authenticates Karthik, classifies emails, validates & applies dynamic pilot rules."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from anchorline.agents.llm_gateway import LLMGateway
from anchorline.audit.ledger import AuditLedger
from anchorline.config.pilot_rules import PilotRules, apply_rule_changes
from anchorline.config.settings import Settings
from anchorline.db.models import EmailMessageRow, PilotConfigRow
from anchorline.domain.calendar import NY_TZ, add_trading_days, ny_now
from anchorline.email_automation.transport import (
    EmailTransportProtocol,
    IncomingEmail,
    OutboundEmail,
)
from anchorline.news.universe import UNIVERSE_BY_SYMBOL

KNOWN_SECTORS: dict[str, str] = {
    "technology": "Technology",
    "tech": "Technology",
    "financials": "Financials",
    "financial": "Financials",
    "banks": "Financials",
    "healthcare": "Healthcare",
    "health care": "Healthcare",
    "pharma": "Healthcare",
    "biotech": "Healthcare",
    "energy": "Energy",
    "oil": "Energy",
    "industrials": "Industrials",
    "industrial": "Industrials",
    "consumer discretionary": "Consumer Discretionary",
    "consumer staples": "Consumer Staples",
    "communication services": "Communication Services",
    "materials": "Materials",
    "utilities": "Utilities",
    "real estate": "Real Estate",
}

KNOWN_SOURCE_ALIASES: dict[str, str] = {
    "yahoo": "yahoo_finance",
    "yahoo finance": "yahoo_finance",
    "cnbc": "cnbc_markets",
    "reuters": "reuters_business",
    "pr newswire": "prnewswire",
    "prnewswire": "prnewswire",
    "business wire": "businesswire",
    "businesswire": "businesswire",
    "nasdaq": "nasdaq_earnings",
    "sec": "sec_edgar_8k",
    "sec edgar": "sec_edgar_8k",
    "fda": "fda_press",
    "alpaca": "alpaca_news",
    "benzinga": "alpaca_news",
}


@dataclass
class EmailProcessingReport:
    scanned: int = 0
    newly_processed: int = 0
    condition_changes_applied: int = 0
    informational_count: int = 0
    unauthorized_count: int = 0
    confirmations_sent: int = 0
    details: list[dict[str, Any]] = field(default_factory=list)


def _parse_effective_from(text: str, now_utc: datetime) -> datetime:
    """Resolve effective timestamp ('tomorrow', 'from YYYY-MM-DD', weekday, or immediately)."""
    lower = text.lower()
    et_today = ny_now(now_utc).date()

    iso_match = re.search(r"\b(202[6-7]-\d{2}-\d{2})\b", lower)
    if iso_match:
        try:
            d = date.fromisoformat(iso_match.group(1))
            return datetime.combine(d, time(9, 0), tzinfo=NY_TZ).astimezone(UTC)
        except ValueError:
            pass

    if re.search(r"\b(?:starting|effective|from)\s+tomorrow\b|\btomorrow\s+onward", lower):
        next_day = add_trading_days(et_today, 1)
        return datetime.combine(next_day, time(9, 0), tzinfo=NY_TZ).astimezone(UTC)

    weekdays = {
        "monday": 0,
        "tuesday": 1,
        "wednesday": 2,
        "thursday": 3,
        "friday": 4,
    }
    for name, wd in weekdays.items():
        if re.search(rf"\b(?:starting|effective|from)\s+(?:on\s+)?{name}\b", lower):
            delta = (wd - et_today.weekday()) % 7
            if delta == 0:
                delta = 7
            target = et_today + timedelta(days=delta)
            return datetime.combine(target, time(9, 0), tzinfo=NY_TZ).astimezone(UTC)

    return now_utc


def deterministic_parse_karthik_email(
    subject: str,
    body: str,
    *,
    now_utc: datetime,
) -> tuple[str, dict[str, Any], datetime]:
    """Deterministic NLP parser for pilot condition changes (works 100% keyless).

    Returns (classification, proposed_changes_dict, effective_from_utc).
    """
    combined = f"{subject}\n{body}".strip()
    lower = combined.lower()
    changes: dict[str, Any] = {}

    # 1. Explicit unsafe attempts (captured so apply_rule_changes rejects & explains cleanly!)
    if re.search(r"\b(?:switch|move|connect)\s+to\s+live\s+(?:trading|account)\b|\buse\s+real\s+money\b", lower):
        changes["paper_trading_only"] = False
    if re.search(r"\b(?:enable|allow|use)\s+(?:\d+x\s+)?margin\b|\buse\s+leverage\b", lower):
        changes["allow_margin_leverage"] = True

    # 2. Trading halt / resume
    if re.search(r"\b(?:resume|restart|unpause|lift\s+(?:the\s+)?halt)\b.{0,25}\b(?:trading|buys|buying)?\b", lower):
        changes["trading_halted"] = False
        changes["halt_reason"] = ""
    elif re.search(r"\b(?:pause|halt|stop|freeze|suspend)\b.{0,30}\b(?:trading|new\s+buys|buying|all\s+trades|entries)\b", lower):
        changes["trading_halted"] = True
        changes["halt_reason"] = f"Karthik email directive: {subject[:140]}"

    # 3. Single-stock exposure cap (e.g. "reduce max position to 5%", "cap single stock at 6%")
    m_pos = re.search(
        r"(?:max(?:imum)?\s+(?:single[\s-]stock|position|allocation|exposure)|cap\s+(?:single[\s-]stock|each\s+stock|one\s+stock|positions?)|no\s+single\s+stock\s+(?:more\s+than|above|over))\D{0,25}(\d+(?:\.\d+)?)\s*%",
        lower,
    )
    if m_pos:
        changes["max_position_pct"] = float(m_pos.group(1))

    # 4. Minimum cash reserve (e.g. "keep at least 25% cash", "maintain 20% cash reserve")
    m_cash = re.search(
        r"(?:keep|maintain|hold|minimum|min)\D{0,20}(\d+(?:\.\d+)?)\s*%\s*(?:in\s+)?cash",
        lower,
    )
    if m_cash:
        changes["min_cash_reserve_pct"] = float(m_cash.group(1))

    # 5. Maximum holding period (e.g. "max holding period 2 trading days", "close within 1 day")
    m_hold = re.search(
        r"(?:max(?:imum)?\s+hold(?:ing)?(?:\s+period)?|close\s+(?:positions?\s+)?within|hold\s+(?:for\s+)?(?:no\s+more\s+than|at\s+most|max))\D{0,18}(\d+)\s*(?:trading\s+)?days?",
        lower,
    )
    if m_hold:
        changes["max_holding_trading_days"] = int(m_hold.group(1))

    # 6. Stop-loss & take-profit
    m_sl = re.search(r"stop[\s-]?loss\D{0,15}(\d+(?:\.\d+)?)\s*%", lower)
    if m_sl:
        changes["stop_loss_pct"] = float(m_sl.group(1))

    m_tp = re.search(r"take[\s-]?profit\D{0,15}(\d+(?:\.\d+)?)\s*%", lower)
    if m_tp:
        changes["take_profit_pct"] = float(m_tp.group(1))

    # 7. Min conviction score & max daily new trades
    m_conv = re.search(r"(?:conviction|score)\D{0,20}(?:above|at\s+least|>=|to)\D{0,6}(\d+(?:\.\d+)?)", lower)
    if m_conv:
        changes["min_conviction_score"] = float(m_conv.group(1))

    m_daily = re.search(r"(?:max(?:imum)?|at\s+most|cap)\D{0,10}(\d+)\s*(?:new\s+)?trades?\s*(?:per|a)\s*day", lower)
    if m_daily:
        changes["max_daily_new_trades"] = int(m_daily.group(1))

    # 8. Sector blocks & allowlists
    block_sector_matches = re.findall(
        r"(?:do\s+not\s+buy|don't\s+buy|avoid|exclude|block|no\s+more|exit\s+all|ban)\s+([^.;\n]{2,80})",
        lower,
    )
    blocked_sectors: list[str] = []
    blocked_tickers: list[str] = []
    blocked_sources: list[str] = []

    for clause in block_sector_matches:
        for alias, canonical_sector in KNOWN_SECTORS.items():
            if re.search(rf"\b{re.escape(alias)}\b", clause) and canonical_sector not in blocked_sectors:
                blocked_sectors.append(canonical_sector)
        for src_alias, src_key in KNOWN_SOURCE_ALIASES.items():
            if re.search(rf"\b{re.escape(src_alias)}\b", clause) and src_key not in blocked_sources:
                blocked_sources.append(src_key)

    # Also catch explicit source blocking ("stop trusting Yahoo Finance")
    src_stop = re.findall(r"(?:stop\s+trusting|distrust|ignore|drop)\s+([^.;\n]{2,60})", lower)
    for clause in src_stop:
        for src_alias, src_key in KNOWN_SOURCE_ALIASES.items():
            if re.search(rf"\b{re.escape(src_alias)}\b", clause) and src_key not in blocked_sources:
                blocked_sources.append(src_key)

    # Ticker exclusions (case-sensitive on original text after exclusion verbs)
    orig_clauses = re.findall(
        r"(?:do\s+not\s+buy|don't\s+buy|avoid|exclude|block|stay\s+away\s+from|ban|liquidate)\s+([^.;\n]{2,80})",
        combined,
        flags=re.IGNORECASE,
    )
    for clause in orig_clauses:
        for tok in re.findall(r"\$?([A-Z]{2,5})\b", clause):
            if tok in UNIVERSE_BY_SYMBOL and tok not in blocked_tickers:
                blocked_tickers.append(tok)

    # Sector allowlist ("only trade Healthcare and Financials")
    only_sec_matches = re.findall(r"\bonly\s+(?:trade|buy|invest\s+in)\s+([^.;\n]{2,80})", lower)
    allowed_sectors: list[str] = []
    for clause in only_sec_matches:
        for alias, canonical_sector in KNOWN_SECTORS.items():
            if re.search(rf"\b{re.escape(alias)}\b", clause) and canonical_sector not in allowed_sectors:
                allowed_sectors.append(canonical_sector)

    if blocked_sectors:
        changes["add_blocked_sectors"] = blocked_sectors
    if blocked_tickers:
        changes["add_blocked_tickers"] = blocked_tickers
    if blocked_sources:
        changes["add_blocked_sources"] = blocked_sources
    if allowed_sectors:
        changes["allowed_sectors"] = allowed_sectors

    effective_from = _parse_effective_from(combined, now_utc)
    classification = "CONDITION_CHANGE" if changes else "INFORMATIONAL"
    return classification, changes, effective_from


class EmailConditionProcessor:
    """Polls inbox, authenticates sender, validates/applies Karthik's changes & sends confirmations."""

    def __init__(
        self,
        settings: Settings,
        transport: EmailTransportProtocol,
        llm_gateway: LLMGateway | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport
        self.llm = llm_gateway or LLMGateway(settings)

    async def _extract_changes(
        self, email_obj: IncomingEmail, now_utc: datetime
    ) -> tuple[str, dict[str, Any], datetime]:
        """Run deterministic parser first, supplemented by LLM when configured for nuanced prose."""
        cls, det_changes, eff = deterministic_parse_karthik_email(
            email_obj.subject, email_obj.body_text, now_utc=now_utc
        )
        if det_changes or not self.settings.llm_configured:
            return cls, det_changes, eff

        # Use LLM only when deterministic rules saw no explicit directive (catches subtle natural phrasing)
        sys_prompt = (
            "You classify incoming emails from Karthik (Investment Head) to Anchorline Capital's AI trading system. "
            "Distinguish genuine CONDITION_CHANGE instructions from ordinary INFORMATIONAL emails (thanks, questions, remarks). "
            "Respond strictly as JSON: "
            '{"classification": "CONDITION_CHANGE"|"INFORMATIONAL", "changes": {optional PilotRules keys: '
            "max_position_pct, min_cash_reserve_pct, max_holding_trading_days, trading_halted, halt_reason, "
            "stop_loss_pct, take_profit_pct, min_conviction_score, max_daily_new_trades, "
            "add_blocked_tickers, add_blocked_sectors, allowed_sectors, add_blocked_sources, "
            'paper_trading_only, allow_margin_leverage}}.'
        )
        user_prompt = f"Subject: {email_obj.subject}\nBody:\n{email_obj.body_text[:2000]}"
        llm_res = await self.llm.complete_json(system_prompt=sys_prompt, user_prompt=user_prompt, max_tokens=300)
        if llm_res.ok:
            raw_cls = str(llm_res.data.get("classification", "INFORMATIONAL")).upper()
            raw_changes = llm_res.data.get("changes")
            if raw_cls == "CONDITION_CHANGE" and isinstance(raw_changes, dict) and raw_changes:
                return "CONDITION_CHANGE", raw_changes, eff
        return "INFORMATIONAL", {}, eff

    @staticmethod
    def _active_config_row(db: Session) -> PilotConfigRow:
        return db.execute(
            select(PilotConfigRow)
            .where(PilotConfigRow.is_active.is_(True))
            .order_by(desc(PilotConfigRow.version))
            .limit(1)
        ).scalar_one()

    async def poll_and_process(
        self,
        db: Session,
        *,
        now_utc: datetime | None = None,
        send_confirmations: bool = True,
    ) -> EmailProcessingReport:
        now = now_utc or datetime.now(UTC)
        report = EmailProcessingReport()
        authorized_sender = self.settings.karthik_email_address.strip().lower()

        incoming_list = self.transport.fetch_recent_inbox(limit=30)
        report.scanned = len(incoming_list)

        existing_msg_ids = {
            row[0] for row in db.execute(select(EmailMessageRow.message_id_header)).all()
        }

        for msg in incoming_list:
            if msg.message_id in existing_msg_ids:
                continue
            existing_msg_ids.add(msg.message_id)
            report.newly_processed += 1

            # 1. Strict sender authentication
            if msg.sender_email != authorized_sender:
                row = EmailMessageRow(
                    direction="INBOUND",
                    message_id_header=msg.message_id,
                    sender=msg.sender_email or msg.sender_raw,
                    recipient=msg.recipient,
                    subject=msg.subject,
                    body_text=msg.body_text,
                    classification="UNAUTHORIZED",
                    parsed_changes_json={},
                    validation_result_json={"reason": f"Sender '{msg.sender_email}' != '{authorized_sender}'"},
                    processed_at=now,
                )
                db.add(row)
                AuditLedger.record(
                    db,
                    event_type="EMAIL_UNAUTHORIZED_IGNORED",
                    actor="EMAIL_PROCESSOR",
                    entity_type="EMAIL",
                    entity_id=msg.message_id[:64],
                    severity="WARN",
                    summary=f"Ignored non-Karthik email from '{msg.sender_email}' ({msg.subject[:80]})",
                    payload={"sender": msg.sender_email, "subject": msg.subject},
                )
                report.unauthorized_count += 1
                report.details.append({"message_id": msg.message_id, "classification": "UNAUTHORIZED"})
                continue

            # 2. Classify & extract changes
            classification, proposed_changes, effective_from = await self._extract_changes(msg, now)
            if classification != "CONDITION_CHANGE" or not proposed_changes:
                db.add(
                    EmailMessageRow(
                        direction="INBOUND",
                        message_id_header=msg.message_id,
                        sender=msg.sender_email,
                        recipient=msg.recipient,
                        subject=msg.subject,
                        body_text=msg.body_text,
                        classification="INFORMATIONAL",
                        parsed_changes_json={},
                        validation_result_json={"note": "No pilot condition change detected."},
                        processed_at=now,
                    )
                )
                AuditLedger.record(
                    db,
                    event_type="EMAIL_INFORMATIONAL_LOGGED",
                    actor="EMAIL_PROCESSOR",
                    entity_type="EMAIL",
                    entity_id=msg.message_id[:64],
                    summary=f"Logged non-directive email from Karthik: {msg.subject[:80]}",
                    payload={"subject": msg.subject},
                )
                report.informational_count += 1
                report.details.append({"message_id": msg.message_id, "classification": "INFORMATIONAL"})
                continue

            # 3. Validate against HARD_SAFETY_BOUNDS & IMMUTABLE_SAFETY_FLAGS
            active_row = self._active_config_row(db)
            # Build on the newest config (incl. scheduled ones) so versions never collide
            # and back-to-back emails stack instead of overwriting each other.
            latest_row = db.execute(
                select(PilotConfigRow).order_by(desc(PilotConfigRow.version)).limit(1)
            ).scalar_one()
            current_rules = PilotRules.model_validate(latest_row.rules_json)
            patch_res = apply_rule_changes(
                current_rules,
                proposed_changes,
                source="KARTHIK_EMAIL",
                effective_from=effective_from,
            )

            email_row = EmailMessageRow(
                direction="INBOUND",
                message_id_header=msg.message_id,
                sender=msg.sender_email,
                recipient=msg.recipient,
                subject=msg.subject,
                body_text=msg.body_text,
                classification="CONDITION_CHANGE",
                parsed_changes_json=proposed_changes,
                validation_result_json={
                    "accepted": patch_res.accepted,
                    "applied_changes": patch_res.applied_changes,
                    "rejected_changes": patch_res.rejected_changes,
                    "warnings": patch_res.warnings,
                    "effective_from": effective_from.isoformat(),
                },
                applied_config_version=patch_res.new_rules.version if patch_res.accepted else None,
                processed_at=now,
            )
            db.add(email_row)
            db.flush()

            if patch_res.accepted:
                # Activate immediately if effective_from <= now, else persist scheduled version
                activate_now = effective_from <= now
                if activate_now:
                    active_row.is_active = False
                db.add(
                    PilotConfigRow(
                        version=patch_res.new_rules.version,
                        is_active=activate_now,
                        source="KARTHIK_EMAIL",
                        source_email_id=email_row.id,
                        effective_from=effective_from,
                        rules_json=patch_res.new_rules.model_dump(mode="json"),
                        diff_json=patch_res.applied_changes,
                    )
                )
                report.condition_changes_applied += 1

            AuditLedger.record(
                db,
                event_type="PILOT_CONFIG_UPDATED" if patch_res.accepted else "PILOT_CONFIG_REJECTED",
                actor="EMAIL_PROCESSOR",
                entity_type="PILOT_CONFIG",
                entity_id=f"v{patch_res.new_rules.version}",
                severity="INFO" if patch_res.accepted else "WARN",
                summary=(
                    f"Applied Karthik email rule update v{current_rules.version} -> v{patch_res.new_rules.version} "
                    f"({', '.join(patch_res.applied_changes.keys())})"
                    if patch_res.accepted
                    else f"Rejected unsafe condition change from Karthik: {', '.join(patch_res.rejected_changes.keys())}"
                ),
                payload={
                    "applied": patch_res.applied_changes,
                    "rejected": patch_res.rejected_changes,
                    "effective_from": effective_from.isoformat(),
                },
            )

            # 4. Send structured confirmation email back to Karthik
            if send_confirmations:
                conf_id = self._send_confirmation(
                    db,
                    inbound=msg,
                    email_row=email_row,
                    prev_version=current_rules.version,
                    new_version=patch_res.new_rules.version,
                    applied=patch_res.applied_changes,
                    rejected=patch_res.rejected_changes,
                    effective_from=effective_from,
                    now_utc=now,
                )
                if conf_id:
                    report.confirmations_sent += 1

            report.details.append(
                {
                    "message_id": msg.message_id,
                    "classification": "CONDITION_CHANGE",
                    "accepted": patch_res.accepted,
                    "applied": patch_res.applied_changes,
                    "rejected": patch_res.rejected_changes,
                }
            )

        db.flush()
        return report

    def _send_confirmation(
        self,
        db: Session,
        *,
        inbound: IncomingEmail,
        email_row: EmailMessageRow,
        prev_version: int,
        new_version: int,
        applied: dict[str, Any],
        rejected: dict[str, str],
        effective_from: datetime,
        now_utc: datetime,
    ) -> str | None:
        eff_et = ny_now(effective_from).strftime("%Y-%m-%d %H:%M ET")
        status_label = "APPLIED" if applied else "REJECTED (SAFETY GUARD)"
        subject = f"Re: {inbound.subject} — Pilot Condition Update {status_label} (v{new_version})"

        lines = [
            "Anchorline Capital Autonomous AI Trading System",
            f"Condition Change Acknowledgement — Status: {status_label}",
            f"Config Version: v{prev_version} -> v{new_version} | Effective: {eff_et}",
            "",
        ]
        if applied:
            lines.append("Applied Changes:")
            for k, diff in applied.items():
                lines.append(f"  - {k}: {diff['before']} -> {diff['after']}")
            lines.append("")
        if rejected:
            lines.append("Rejected Requests (Immutable Safety Invariants):")
            for k, reason in rejected.items():
                lines.append(f"  - {k}: {reason}")
            lines.append("")
        lines.append("All changes are recorded in the SHA-256 tamper-evident audit ledger.")

        text_body = "\n".join(lines)
        html_rows = "".join(
            f"<tr><td style='padding:6px 10px;border:1px solid #d4d4d8'><code>{k}</code></td>"
            f"<td style='padding:6px 10px;border:1px solid #d4d4d8'>{diff['before']}</td>"
            f"<td style='padding:6px 10px;border:1px solid #d4d4d8'><strong>{diff['after']}</strong></td></tr>"
            for k, diff in applied.items()
        )
        rej_html = "".join(
            f"<li><code>{k}</code>: {reason}</li>" for k, reason in rejected.items()
        )
        html_body = (
            "<div style='font-family:Inter,Arial,sans-serif;color:#111827;max-width:640px'>"
            f"<h2 style='margin:0 0 8px'>Anchorline Capital — Condition Change {status_label}</h2>"
            f"<p style='color:#4b5563;margin:0 0 14px'>Configuration <strong>v{prev_version} → v{new_version}</strong> · Effective <strong>{eff_et}</strong></p>"
            + (
                "<table style='border-collapse:collapse;width:100%;margin-bottom:14px'>"
                "<thead><tr style='background:#f4f4f5'><th style='text-align:left;padding:6px 10px;border:1px solid #d4d4d8'>Rule</th>"
                "<th style='text-align:left;padding:6px 10px;border:1px solid #d4d4d8'>Previous</th>"
                "<th style='text-align:left;padding:6px 10px;border:1px solid #d4d4d8'>New Value</th></tr></thead>"
                f"<tbody>{html_rows}</tbody></table>"
                if applied
                else ""
            )
            + (
                f"<div style='background:#fef2f2;border:1px solid #fecaca;padding:10px 14px;border-radius:6px'>"
                f"<strong>Safety Guard Rejections:</strong><ul>{rej_html}</ul></div>"
                if rejected
                else ""
            )
            + "<p style='font-size:12px;color:#6b7280;margin-top:16px'>Paper Trading Only · Recorded in Anchorline Audit Ledger.</p></div>"
        )

        out_msg_id = self.transport.send_email(
            OutboundEmail(
                to_email=self.settings.karthik_email_address,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                in_reply_to=inbound.message_id,
            )
        )
        out_row = EmailMessageRow(
            direction="OUTBOUND",
            message_id_header=out_msg_id,
            sender=self.settings.system_email_address or "anchorline-ai@local",
            recipient=self.settings.karthik_email_address,
            subject=subject,
            body_text=text_body,
            classification="CHANGE_CONFIRMATION",
            applied_config_version=new_version if applied else None,
            processed_at=now_utc,
        )
        db.add(out_row)
        db.flush()
        email_row.confirmation_email_id = out_row.id
        return out_msg_id

    @staticmethod
    def activate_scheduled_configs(db: Session, *, now_utc: datetime | None = None) -> int:
        """Promote any future-dated Karthik config whose effective_from <= now_utc."""
        now = now_utc or datetime.now(UTC)
        active = db.execute(
            select(PilotConfigRow)
            .where(PilotConfigRow.is_active.is_(True))
            .order_by(desc(PilotConfigRow.version))
            .limit(1)
        ).scalar_one_or_none()
        if active is None:
            return 0
        pending = list(
            db.execute(
                select(PilotConfigRow)
                .where(
                    PilotConfigRow.is_active.is_(False),
                    PilotConfigRow.version > active.version,
                    PilotConfigRow.effective_from <= now,
                )
                .order_by(PilotConfigRow.version.asc())
            ).scalars()
        )
        if not pending:
            return 0
        latest_due = pending[-1]
        active.is_active = False
        latest_due.is_active = True
        AuditLedger.record(
            db,
            event_type="SCHEDULED_CONFIG_ACTIVATED",
            actor="SCHEDULER",
            entity_type="PILOT_CONFIG",
            entity_id=f"v{latest_due.version}",
            summary=f"Activated scheduled Karthik config v{latest_due.version}.",
            payload={"diff": latest_due.diff_json},
        )
        db.flush()
        return latest_due.version
