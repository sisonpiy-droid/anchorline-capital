from anchorline.email_automation.processor import (
    EmailConditionProcessor,
    EmailProcessingReport,
    deterministic_parse_karthik_email,
)
from anchorline.email_automation.reporter import DailyPreMarketReporter, DailyReportResult
from anchorline.email_automation.transport import (
    EmailTransportProtocol,
    GmailSmtpImapTransport,
    IncomingEmail,
    InMemoryEmailTransport,
    OutboundEmail,
    strip_quoted_reply,
)

__all__ = [
    "DailyPreMarketReporter",
    "DailyReportResult",
    "EmailConditionProcessor",
    "EmailProcessingReport",
    "EmailTransportProtocol",
    "GmailSmtpImapTransport",
    "InMemoryEmailTransport",
    "IncomingEmail",
    "OutboundEmail",
    "deterministic_parse_karthik_email",
    "strip_quoted_reply",
]
