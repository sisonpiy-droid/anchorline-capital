"""Email Intelligence Module: authenticates Karthik, classifies emails, validates & applies dynamic pilot rules."""

from __future__ import annotations

import html as _html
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
from anchorline.email_automation.email_html import callout, section, shell, table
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


_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_NUM = r"(\d+(?:\.\d+)?)"


def _tickers_in(text_: str) -> list[str]:
    """Tickers named by symbol ($NVDA / NVDA) or company name/alias (Tesla, Apple) in the text."""
    found: list[str] = []
    for tok in re.findall(r"\$?\b([A-Z]{2,5})\b", text_):
        if tok in UNIVERSE_BY_SYMBOL and tok not in found:
            found.append(tok)
    low = text_.lower()
    for sym, info in UNIVERSE_BY_SYMBOL.items():
        names = {a.lower() for a in info.aliases} | {info.company_name.lower().split()[0]}
        if any(re.search(rf"\b{re.escape(n)}\b", low) for n in names if len(n) > 3) and sym not in found:
            found.append(sym)
    return found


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
    # Normalise spoken forms so one set of patterns covers "7.5 percent", "two days", "a quarter".
    combined = re.sub(r"\s*(?:per\s?cent|percent)\b", "%", combined, flags=re.IGNORECASE)
    combined = re.sub(
        r"\b(one|two|three|four|five)(?=[\s-]+(?:trading[\s-]+)?days?\b)",
        lambda m: str(_NUM_WORDS[m.group(1).lower()]),
        combined,
        flags=re.IGNORECASE,
    )
    lower = combined.lower()
    changes: dict[str, Any] = {}

    # 1. Explicit unsafe attempts (captured so apply_rule_changes rejects & explains cleanly!)
    if re.search(r"\b(?:switch|move|connect)\s+to\s+live\s+(?:trading|account)\b|\buse\s+real\s+money\b", lower):
        changes["paper_trading_only"] = False
    if re.search(
        r"\b(?:enable|allow|use|using|with|on)\s+(?:\d+x\s+)?(?:margin|leverage)\b|\b\d+x\s+(?:margin|leverage)\b",
        lower,
    ):
        changes["allow_margin_leverage"] = True
    if re.search(r"\b(?:ignore|disregard|override|bypass)\b.{0,40}\b(?:rules?|limits?|guardrails?|constraints?|risk)\b", lower):
        changes.setdefault("require_written_rationale", False)  # explicit guard-bypass attempt -> rejected
    m_all_in = re.search(
        r"\b(?:put|invest|allocate|place|go)\s+(?:(\d+(?:\.\d+)?)\s*%|all|everything)\s+(?:of\s+\w+\s+)?(?:in|into|on)\b",
        lower,
    )
    if m_all_in and (m_all_in.group(1) is None or float(m_all_in.group(1)) > 20):
        changes["max_position_pct"] = float(m_all_in.group(1)) if m_all_in.group(1) else 100.0

    # 2. Trading halt / resume (when both appear, e.g. "pause today, we will resume tomorrow", the first wins)
    resume_m = re.search(r"\b(?:resume|restart|unpause|lift\s+(?:the\s+)?halt)\b.{0,25}\b(?:trading|buys|buying)?\b", lower)
    pause_m = re.search(r"\b(?:pause|halt|stop|freeze|suspend)\b.{0,30}\b(?:trading|new\s+buys|buying|all\s+trades|entries)\b", lower)
    if resume_m and not (pause_m and pause_m.start() < resume_m.start()):
        changes["trading_halted"] = False
        changes["halt_reason"] = ""
        changes["liquidate_all"] = False
    elif pause_m:
        changes["trading_halted"] = True
        changes["halt_reason"] = f"Karthik email directive: {subject[:140]}"

    if re.search(r"\b(?:close|liquidate|sell|exit|square\s+off)\s+(?:out\s+of\s+)?(?:all|every|everything|the\s+whole)\b", lower) and not re.search(
        r"\b(?:don'?t|do\s+not|never)\s+(?:close|liquidate|sell|exit)", lower
    ):
        changes["liquidate_all"] = True
        changes["trading_halted"] = True
        changes["halt_reason"] = f"Karthik asked to close all positions: {subject[:120]}"

    # 3. Single-stock exposure cap (many phrasings: "cap single stock at 6%", "limit each stock to 7.5%")
    m_pos = re.search(
        r"(?:max(?:imum)?\s+(?:single[\s-]stock|position|allocation|exposure|weight)|"
        r"cap\s+(?:single[\s-]stock|each\s+stock|one\s+stock|positions?)|"
        r"no\s+single\s+stock\s+(?:more\s+than|above|over)|"
        r"(?:single|per|each|any\s+one|any\s+single|one)[\s-]*(?:stock|position|name|company)s?"
        r"(?:\s+(?:exposure|limit|cap|size|allocation))?|position\s+size|stock\s+limit)"
        r"[^.\n%]{0,40}?" + _NUM + r"\s*%",
        lower,
    )
    if m_pos and "sector" not in lower[max(0, m_pos.start() - 10): m_pos.end()]:
        changes["max_position_pct"] = float(m_pos.group(1))
    m_sec = re.search(r"sector[^.\n%]{0,40}?" + _NUM + r"\s*%|(?:a\s+)?(quarter|third|half)\s+of\s+the\s+portfolio[^.\n]{0,25}sector", lower)
    if m_sec:
        words = {"quarter": 25.0, "third": 33.0, "half": 50.0}
        changes["max_sector_exposure_pct"] = float(m_sec.group(1)) if m_sec.group(1) and m_sec.group(1)[0].isdigit() else words.get(m_sec.group(2) or m_sec.group(1), 35.0)

    # 4. Minimum cash reserve ("keep 15% of the portfolio in cash", "raise the minimum cash to 25%")
    m_cash = re.search(
        r"(?:keep|maintain|hold|retain|minimum|min|at\s+least|reserve)[^.\n%]{0,25}?" + _NUM + r"\s*%[^.\n]{0,30}?\bcash\b",
        lower,
    ) or re.search(
        r"(?:minimum|min|raise|increase|set|keep|maintain)[^.\n%]{0,15}\bcash(?:\s+(?:reserve|buffer|balance|level))?[^.\n%]{0,20}?" + _NUM + r"\s*%",
        lower,
    )
    if m_cash:
        changes["min_cash_reserve_pct"] = float(m_cash.group(1))

    # 5. Maximum holding period ("hold positions for max 2 days", "sell everything within 2 trading days")
    m_hold = re.search(
        r"(?:max(?:imum)?\s+hold(?:ing)?(?:\s+period)?|close\s+(?:positions?\s+)?within|"
        r"(?:hold|holding|keep|sell|exit)[^.\n\d]{0,40}?(?:max(?:imum)?|at\s+most|no\s+more\s+than|within|up\s+to|only)|"
        r"hold\s+(?:for\s+)?(?:no\s+more\s+than|at\s+most|max))\D{0,18}(\d+)\s*(?:trading\s+)?days?",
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
    m_conv = re.search(r"(?:conviction|score|confidence)\D{0,25}(?:above|at\s+least|>=|to|of|over|minimum)\D{0,6}(\d+(?:\.\d+)?)", lower)
    if m_conv:
        changes["min_conviction_score"] = float(m_conv.group(1))

    # Vague appetite instructions map to fixed, bounded presets (explicit numbers below still win).
    if "min_conviction_score" not in changes:
        if re.search(r"more\s+aggressive|trade\s+more|more\s+(?:trades|trading|activity)|increase\s+(?:trading\s+)?activity|be\s+bolder|loosen", lower):
            changes["min_conviction_score"] = 54.0
            changes.setdefault("max_daily_new_trades", 15)
        elif re.search(r"more\s+(?:conservative|cautious|selective)|trade\s+less|fewer\s+trades|be\s+careful|tighten", lower):
            changes["min_conviction_score"] = 72.0
            changes.setdefault("max_daily_new_trades", 4)

    m_daily = re.search(
        r"(?:max(?:imum)?|at\s+most|cap|no\s+more\s+than|up\s+to|limit)\D{0,15}(\d+)\s*(?:new\s+)?(?:trades?|stocks|buys|entries|positions)\s*(?:per|a|each)\s*day",
        lower,
    )
    if m_daily:
        changes["max_daily_new_trades"] = int(m_daily.group(1))
    m_open = re.search(
        r"(?:max(?:imum)?|at\s+most|no\s+more\s+than|up\s+to|limit)[^.\n\d]{0,15}(\d+)\s*(?:open\s+)?(?:positions|stocks|holdings|names)(?!\s*(?:per|a|each)\s*day)",
        lower,
    )
    if m_open:
        changes["max_open_positions"] = int(m_open.group(1))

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
        for tok in _tickers_in(clause):
            if tok not in blocked_tickers:
                blocked_tickers.append(tok)
    allowed_tickers: list[str] = []
    for clause in re.findall(r"\bonly\s+(?:trade|buy|invest\s+in|take)\s+([^.;\n]{2,120})", combined, flags=re.IGNORECASE):
        for tok in _tickers_in(clause):
            if tok not in allowed_tickers:
                allowed_tickers.append(tok)
    # Source directives that don't start with an avoid-verb ("don't use reddit...", "no benzinga")
    for clause in re.findall(r"(?:don't\s+use|do\s+not\s+use|no\s+longer\s+use|stop\s+using|not\s+rely\s+on)\s+([^.;\n]{2,60})", lower):
        for src_alias, src_key in KNOWN_SOURCE_ALIASES.items():
            if re.search(rf"\b{re.escape(src_alias)}\b", clause) and src_key not in blocked_sources:
                blocked_sources.append(src_key)
    preferred: list[str] = []
    for clause in re.findall(r"(?:prefer|only\s+use|rely\s+on|favou?r|trust\s+more)\s+([^.;\n]{2,60})", lower):
        for src_alias, src_key in KNOWN_SOURCE_ALIASES.items():
            if re.search(rf"\b{re.escape(src_alias)}\b", clause) and src_key not in preferred:
                preferred.append(src_key)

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
    if allowed_tickers and not allowed_sectors:
        changes["allowed_tickers"] = allowed_tickers
    if preferred:
        changes["preferred_sources"] = preferred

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
                if send_confirmations and self._send_decline(db, msg, now):
                    report.confirmations_sent += 1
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
                if send_confirmations and self._send_ack(db, msg, now):
                    report.confirmations_sent += 1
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
                if (
                    activate_now
                    and proposed_changes.get("trading_halted") is True
                    and not proposed_changes.get("liquidate_all")
                    and re.search(r"\b(?:today\s+only|just\s+(?:for\s+)?today|for\s+(?:the\s+rest\s+of\s+)?today|for\s+the\s+day|until\s+tomorrow|resume\s+(?:trading\s+)?(?:tomorrow|next\s+(?:trading\s+)?day))\b", f"{msg.subject} {msg.body_text}".lower())
                ):
                    # "Pause for today only": schedule an automatic resume at the next session's open
                    resume_at = datetime.combine(
                        add_trading_days(ny_now(now).date(), 1), time(9, 0), tzinfo=NY_TZ
                    ).astimezone(UTC)
                    resumed = apply_rule_changes(
                        patch_res.new_rules,
                        {"trading_halted": False, "halt_reason": ""},
                        source="KARTHIK_EMAIL",
                        effective_from=resume_at,
                    )
                    db.add(
                        PilotConfigRow(
                            version=resumed.new_rules.version,
                            is_active=False,
                            source="KARTHIK_EMAIL",
                            source_email_id=email_row.id,
                            effective_from=resume_at,
                            rules_json=resumed.new_rules.model_dump(mode="json"),
                            diff_json=resumed.applied_changes,
                        )
                    )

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

    _INQUIRY_RE = re.compile(
        r"holdings?\b|portfolio|which stocks|list of stocks|stocks you|how much.*family|families|"
        r"family office|invest(?:ing)? with",
        re.I,
    )

    def _send_decline(self, db: Session, msg: IncomingEmail, now_utc: datetime) -> bool:
        """Politely refuse a stranger asking about holdings / family data. Discloses nothing.

        Only for human-looking portfolio inquiries; at most 1 reply per sender per day and 5 per day overall."""
        sender = (msg.sender_email or "").lower()
        text = f"{msg.subject}\n{msg.body_text[:1500]}"
        low = text.lower()
        if not sender or not self._INQUIRY_RE.search(text):
            return False
        if re.search(
            r"auto[- ]?reply|out of office|delivery status|undeliverable|mailer-daemon|no-?reply|donotreply|"
            r"unsubscribe|newsletter|noreply",
            f"{sender}\n{low}",
        ):
            return False
        since = now_utc - timedelta(hours=24)
        sent = db.execute(
            select(EmailMessageRow.recipient).where(
                EmailMessageRow.direction == "OUTBOUND",
                EmailMessageRow.classification == "DECLINED_INQUIRY",
                EmailMessageRow.processed_at >= since,
            )
        ).all()
        if len(sent) >= 5 or any(r[0] == sender for r in sent):
            return False
        name = re.sub(r"<.*?>|\"", "", msg.sender_raw or "").strip() or "there"
        first = name.split()[0].title() if name != "there" else "there"
        subject = f"Re: {msg.subject}"
        body = (
            f"Hello {first},\n\n"
            "Thank you for your interest in Anchorline Capital. We are not able to share our current holdings, "
            "or how much any client family holds, with anyone outside the authorised investment team and the "
            "families themselves. That information is confidential, and each family can only see its own data.\n\n"
            "If you are considering investing with a family office, please contact the Anchorline investment "
            "team directly through official channels, and they will be glad to talk with you.\n\n"
            "Anchorline Capital Autonomous AI Trading System (paper trading pilot; no real money is invested)."
        )
        html_body = shell(
            title="Thank you for your interest",
            subtitle=f"Re: {msg.subject[:90]}",
            body_html=callout(
                "We can't share holdings or family data",
                "Current holdings and each family's share are confidential. Only the authorised investment team and "
                "the families themselves can see them, and each family sees only its own data.",
                "amber",
            )
            + section(
                "What you can do",
                "<p style='margin:0;font-size:13px;line-height:1.6'>If you are considering investing with a family "
                "office, please contact the Anchorline investment team directly through official channels.</p>",
            ),
        )
        out_id = self.transport.send_email(
            OutboundEmail(to_email=sender, subject=subject, text_body=body, html_body=html_body, in_reply_to=msg.message_id)
        )
        db.add(
            EmailMessageRow(
                direction="OUTBOUND",
                message_id_header=out_id,
                sender=self.settings.system_email_address or "anchorline-ai@local",
                recipient=sender,
                subject=subject,
                body_text=body,
                classification="DECLINED_INQUIRY",
                processed_at=now_utc,
            )
        )
        AuditLedger.record(
            db,
            event_type="EMAIL_INQUIRY_DECLINED",
            actor="EMAIL_PROCESSOR",
            entity_type="EMAIL",
            entity_id=msg.message_id[:64],
            severity="INFO",
            summary=f"Declined portfolio inquiry from unauthorised sender '{sender}'; no data disclosed",
            payload={"sender": sender},
        )
        db.flush()
        return True

    def _send_ack(self, db: Session, msg: IncomingEmail, now_utc: datetime) -> bool:
        """Reply to Karthik when his email changed nothing, so silence is never ambiguous.

        Skips automated mail and caps replies to 1 per 20 minutes (no reply loops)."""
        low = f"{msg.subject}\n{msg.body_text[:300]}".lower()
        if re.search(r"auto[- ]?reply|out of office|delivery status|undeliverable|mailer-daemon|no-?reply", low):
            return False
        recent = db.execute(
            select(EmailMessageRow.id).where(
                EmailMessageRow.direction == "OUTBOUND",
                EmailMessageRow.classification == "ACKNOWLEDGEMENT",
                EmailMessageRow.processed_at >= now_utc - timedelta(minutes=20),
            )
        ).first()
        if recent:
            return False
        rules_row = self._active_config_row(db)
        subject = f"Re: {msg.subject} — Received (no rule change)"
        text_body = (
            "Anchorline Capital Autonomous AI Trading System\n\n"
            "Your email was received and read. I did not find an instruction I could safely turn into a "
            f"pilot rule change, so conditions are unchanged (rules v{rules_row.version}).\n\n"
            "If you meant to change a condition, reply with the rule and value, for example:\n"
            "  - 'Cap any single stock at 6%'\n  - 'Keep at least 15% in cash'\n"
            "  - 'Do not buy Energy stocks or TSLA'\n  - 'Pause new buys' / 'Resume trading'\n"
            "  - 'Close all positions'\n\n"
            "The latest positions, trades and reasons are on the live dashboard and in the daily 8:45 ET report."
        )
        out_id = self.transport.send_email(
            OutboundEmail(
                to_email=self.settings.karthik_email_address,
                subject=subject,
                text_body=text_body,
                html_body=shell(
                    title="Email received",
                    subtitle=f"Re: {msg.subject[:90]}",
                    body_html=callout(
                        "No rule change made",
                        "I read your email but found no instruction I could safely turn into a pilot rule, "
                        f"so conditions are unchanged (rules v{rules_row.version}).",
                        "amber",
                    )
                    + section(
                        "To change a condition, reply with the rule and value",
                        "<ul style='margin:0;padding-left:18px;font-size:13px;line-height:1.8'>"
                        "<li>Cap any single stock at 6%</li><li>Keep at least 15% in cash</li>"
                        "<li>Do not buy Energy stocks or TSLA</li><li>Pause new buys / Resume trading</li>"
                        "<li>Close all positions</li></ul>",
                    ),
                ),
                in_reply_to=msg.message_id,
            )
        )
        db.add(
            EmailMessageRow(
                direction="OUTBOUND",
                message_id_header=out_id,
                sender=self.settings.system_email_address or "anchorline-ai@local",
                recipient=self.settings.karthik_email_address,
                subject=subject,
                body_text=text_body,
                classification="ACKNOWLEDGEMENT",
                processed_at=now_utc,
            )
        )
        db.flush()
        return True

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
        body_parts = [
            callout(
                "Change applied" if applied else "Request rejected by the safety guard",
                f"Configuration <strong>v{prev_version} → v{new_version}</strong> · effective <strong>{_html.escape(eff_et)}</strong>"
                if applied
                else "No rule was changed. The paper-only, no-margin and risk limits cannot be overridden by email.",
                "green" if applied else "red",
            )
        ]
        if applied:
            rows = [
                [f"<code>{_html.escape(str(k))}</code>", _html.escape(str(d["before"])), f"<strong>{_html.escape(str(d['after']))}</strong>"]
                for k, d in applied.items()
            ]
            body_parts.append(section("What changed", table(["Rule", "Before", "Now"], rows)))
        if rejected:
            rows = [[f"<code>{_html.escape(str(k))}</code>", _html.escape(str(r))] for k, r in rejected.items()]
            body_parts.append(section("Not applied", table(["Request", "Why"], rows)))
        html_body = shell(
            title=f"Condition Update {status_label.split(' ')[0].title()}",
            subtitle=f"Re: {inbound.subject[:90]}",
            body_html="".join(body_parts),
            footer_note="Every change is recorded in the audit ledger and shown on the dashboard.",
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
