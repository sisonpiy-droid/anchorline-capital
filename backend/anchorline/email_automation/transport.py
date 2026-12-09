"""Email transport layer: Gmail SMTP/IMAP SSL implementation + InMemory test double."""

from __future__ import annotations

import email
import email.header
import email.utils
import imaplib
import re
import smtplib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import unescape
from typing import Protocol
from uuid import uuid4

from anchorline.config.settings import Settings


@dataclass(frozen=True)
class IncomingEmail:
    message_id: str
    sender_raw: str
    sender_email: str
    recipient: str
    subject: str
    body_text: str
    received_at: datetime


@dataclass(frozen=True)
class OutboundEmail:
    to_email: str
    subject: str
    text_body: str
    html_body: str
    in_reply_to: str | None = None


class EmailTransportProtocol(Protocol):
    def fetch_recent_inbox(self, *, limit: int = 30) -> list[IncomingEmail]: ...
    def send_email(self, message: OutboundEmail) -> str: ...


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts = email.header.decode_header(raw)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(str(chunk))
    return "".join(decoded).strip()


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", html)
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    return "\n".join(" ".join(line.split()) for line in text.splitlines()).strip()


def _extract_plain_text(msg: email.message.Message) -> str:
    if msg.is_multipart():
        plain_parts: list[str] = []
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition", "")).lower()
            if ctype == "text/plain" and "attachment" not in disp:
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    plain_parts.append(payload.decode(charset, errors="replace"))
        if plain_parts:
            return "\n".join(plain_parts).strip()
        # HTML-only multipart (common for composed Gmail/Outlook mail): convert the HTML part
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                html_bytes = part.get_payload(decode=True)
                if isinstance(html_bytes, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    return _html_to_text(html_bytes.decode(charset, errors="replace"))
        return ""
    payload = msg.get_payload(decode=True)
    if isinstance(payload, bytes):
        charset = msg.get_content_charset() or "utf-8"
        text = payload.decode(charset, errors="replace").strip()
        return _html_to_text(text) if msg.get_content_type() == "text/html" else text
    return str(msg.get_payload() or "").strip()


def strip_quoted_reply(body_text: str) -> str:
    """Remove quoted prior thread lines so old daily reports don't trigger false directives."""
    lines: list[str] = []
    for line in body_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(">"):
            continue
        if stripped.startswith("On ") and stripped.endswith("wrote:"):
            break
        if stripped in {"--- Original Message ---", "-----Original Message-----"}:
            break
        lines.append(line)
    return "\n".join(lines).strip()


class GmailSmtpImapTransport:
    """Production Gmail SSL transport using App Password authentication."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def fetch_recent_inbox(self, *, limit: int = 30) -> list[IncomingEmail]:
        if not self.settings.email_configured:
            return []
        results: list[IncomingEmail] = []
        with imaplib.IMAP4_SSL(self.settings.imap_host, self.settings.imap_port) as imap:
            imap.login(
                self.settings.system_email_address,
                self.settings.system_email_app_password,
            )
            imap.select("INBOX", readonly=True)
            status, data = imap.search(None, "ALL")
            if status != "OK" or not data or not data[0]:
                return []
            ids = data[0].split()[-limit:]
            # Also pull the controller's latest mail explicitly so a busy inbox can't bury it.
            f_st, f_data = imap.search(
                None, "FROM", f'"{self.settings.karthik_email_address.strip()}"'
            )
            if f_st == "OK" and f_data and f_data[0]:
                ids = sorted(set(ids) | set(f_data[0].split()[-limit:]), key=int)
            for msg_num in reversed(ids):
                f_status, msg_data = imap.fetch(msg_num, "(RFC822)")
                if f_status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                parsed = email.message_from_bytes(msg_data[0][1])
                raw_from = _decode_header_value(parsed.get("From"))
                _, addr = email.utils.parseaddr(raw_from)
                subject = _decode_header_value(parsed.get("Subject"))
                msg_id = (parsed.get("Message-ID") or f"<imap-{msg_num.decode()}>").strip()
                raw_date = parsed.get("Date")
                try:
                    dt = email.utils.parsedate_to_datetime(raw_date) if raw_date else datetime.now(UTC)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    dt = dt.astimezone(UTC)
                except (TypeError, ValueError):
                    dt = datetime.now(UTC)
                body = strip_quoted_reply(_extract_plain_text(parsed))
                results.append(
                    IncomingEmail(
                        message_id=msg_id[:250],
                        sender_raw=raw_from[:250],
                        sender_email=addr.strip().lower(),
                        recipient=self.settings.system_email_address.strip().lower(),
                        subject=subject[:500],
                        body_text=body[:8000],
                        received_at=dt,
                    )
                )
        return results

    def send_email(self, message: OutboundEmail) -> str:
        if not self.settings.email_configured:
            raise RuntimeError("Email credentials (SYSTEM_EMAIL_ADDRESS / APP_PASSWORD) are not configured.")
        mime = MIMEMultipart("alternative")
        msg_id = email.utils.make_msgid(domain="anchorline.capital")
        mime["Message-ID"] = msg_id
        mime["From"] = f"Anchorline Capital AI <{self.settings.system_email_address}>"
        mime["To"] = message.to_email
        mime["Subject"] = message.subject
        mime["Date"] = email.utils.format_datetime(datetime.now(UTC))
        if message.in_reply_to:
            mime["In-Reply-To"] = message.in_reply_to
            mime["References"] = message.in_reply_to

        mime.attach(MIMEText(message.text_body, "plain", "utf-8"))
        mime.attach(MIMEText(message.html_body, "html", "utf-8"))

        with smtplib.SMTP_SSL(self.settings.smtp_host, self.settings.smtp_port, timeout=20) as smtp:
            smtp.login(
                self.settings.system_email_address,
                self.settings.system_email_app_password,
            )
            smtp.sendmail(
                self.settings.system_email_address,
                [message.to_email],
                mime.as_string(),
            )
        return msg_id


@dataclass
class InMemoryEmailTransport:
    """Deterministic in-memory mail server for automated tests & dry-runs."""

    inbox: list[IncomingEmail] = field(default_factory=list)
    sent: list[tuple[str, OutboundEmail]] = field(default_factory=list)

    def fetch_recent_inbox(self, *, limit: int = 30) -> list[IncomingEmail]:
        return list(self.inbox[:limit])

    def send_email(self, message: OutboundEmail) -> str:
        msg_id = f"<sim-out-{uuid4().hex[:12]}@anchorline.capital>"
        self.sent.append((msg_id, message))
        return msg_id
