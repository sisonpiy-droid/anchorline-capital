"""Email-safe HTML (tables + inline CSS) shared by the daily report and confirmation emails.

Palette matches the dashboard: navy #16243b, gold #c9a24a, paper #f5f3ec.
Every dynamic value is escaped here, so callers pass raw strings.
"""

from __future__ import annotations

from html import escape as _e

NAVY, GOLD, PAPER, INK, MUTED, LINE = "#16243b", "#c9a24a", "#f5f3ec", "#1f2937", "#6b7280", "#e7e3d8"
GREEN, RED, AMBER = "#047857", "#b91c1c", "#b45309"
FONT = "-apple-system,'Segoe UI',Helvetica,Arial,sans-serif"
SERIF = "Georgia,'Times New Roman',serif"
DASHBOARD_URL = "https://anchorline-capital.vercel.app"


def chip(text: str, color: str = NAVY, bg: str = "#eef1f6") -> str:
    return (
        f"<span style=\"display:inline-block;padding:2px 8px;border-radius:999px;background:{bg};"
        f"color:{color};font-size:11px;font-weight:600;letter-spacing:.3px\">{_e(text)}</span>"
    )


def pnl_color(v: float) -> str:
    return GREEN if v >= 0 else RED


def kpi_row(items: list[tuple[str, str, str]]) -> str:
    """items = (label, value, sub) -> evenly spaced stat cards."""
    w = int(100 / max(1, len(items)))
    cells = "".join(
        f"<td width=\"{w}%\" valign=\"top\" style=\"padding:4px\">"
        f"<div style=\"background:#fff;border:1px solid {LINE};border-radius:10px;padding:12px 14px\">"
        f"<div style=\"font-size:10px;letter-spacing:1px;text-transform:uppercase;color:{MUTED}\">{_e(label)}</div>"
        f"<div style=\"font-size:19px;font-weight:700;color:{NAVY};margin-top:4px;font-family:{SERIF}\">{_e(value)}</div>"
        f"<div style=\"font-size:11px;color:{MUTED};margin-top:2px\">{sub}</div></div></td>"
        for label, value, sub in items
    )
    return f"<table role=\"presentation\" width=\"100%\" cellspacing=\"0\" cellpadding=\"0\"><tr>{cells}</tr></table>"


def section(title: str, inner: str) -> str:
    return (
        f"<div style=\"margin:22px 0 8px;font-size:11px;letter-spacing:1.4px;text-transform:uppercase;"
        f"color:{GOLD};font-weight:700\">{_e(title)}</div>{inner}"
    )


def callout(title: str, body_html: str, tone: str = "amber") -> str:
    bg, bd, fg = {"amber": ("#fffbeb", "#fde68a", AMBER), "red": ("#fef2f2", "#fecaca", RED), "green": ("#ecfdf5", "#a7f3d0", GREEN)}[tone]
    return (
        f"<div style=\"background:{bg};border:1px solid {bd};border-radius:10px;padding:14px 16px;margin:12px 0\">"
        f"<div style=\"font-weight:700;color:{fg};margin-bottom:4px\">{_e(title)}</div>"
        f"<div style=\"font-size:13px;line-height:1.55;color:{INK}\">{body_html}</div></div>"
    )


def button(label: str, url: str) -> str:
    return (
        f"<a href=\"{_e(url, quote=True)}\" style=\"display:inline-block;background:{NAVY};color:#fff;text-decoration:none;"
        f"font-size:12px;font-weight:600;padding:8px 14px;border-radius:8px\">{_e(label)}</a>"
    )


def position_card(*, symbol: str, headline: str, category: str, qty: str, price: str, exit_by: str, why: str, link: str) -> str:
    link_html = button("Read the news source", link) if link.startswith("http") else ""
    return (
        f"<div style=\"background:#fff;border:1px solid {LINE};border-left:4px solid {GOLD};border-radius:10px;padding:14px 16px;margin:8px 0\">"
        f"<table role=\"presentation\" width=\"100%\"><tr>"
        f"<td style=\"font-family:{SERIF};font-size:18px;font-weight:700;color:{NAVY}\">BUY {_e(symbol)}</td>"
        f"<td align=\"right\">{chip(category.replace('_', ' ').title())}</td></tr></table>"
        f"<div style=\"font-size:12px;color:{MUTED};margin:2px 0 8px\">{_e(qty)} shares @ {_e(price)} · must exit by {_e(exit_by)}</div>"
        f"<div style=\"font-size:13px;line-height:1.55;color:{INK}\">{_e(why)}</div>"
        f"<div style=\"margin-top:10px\">{link_html}</div></div>"
    )


def table(headers: list[str], rows: list[list[str]]) -> str:
    """rows contain ready HTML cells (already escaped by the caller via chip/_e)."""
    head = "".join(
        f"<th align=\"left\" style=\"padding:8px 10px;font-size:10px;letter-spacing:1px;text-transform:uppercase;color:{MUTED};"
        f"border-bottom:1px solid {LINE}\">{_e(h)}</th>"
        for h in headers
    )
    body = "".join(
        "<tr>" + "".join(f"<td style=\"padding:9px 10px;font-size:13px;color:{INK};border-bottom:1px solid {LINE}\">{c}</td>" for c in r) + "</tr>"
        for r in rows
    )
    return (
        f"<table role=\"presentation\" width=\"100%\" cellspacing=\"0\" cellpadding=\"0\" "
        f"style=\"background:#fff;border:1px solid {LINE};border-radius:10px;border-collapse:separate;overflow:hidden\">"
        f"<tr>{head}</tr>{body}</table>"
    )


def shell(*, title: str, subtitle: str, body_html: str, footer_note: str = "") -> str:
    return (
        f"<!DOCTYPE html><html><body style=\"margin:0;padding:0;background:{PAPER}\">"
        f"<table role=\"presentation\" width=\"100%\" cellspacing=\"0\" cellpadding=\"0\" style=\"background:{PAPER};padding:24px 12px\"><tr><td align=\"center\">"
        f"<table role=\"presentation\" width=\"640\" cellspacing=\"0\" cellpadding=\"0\" style=\"max-width:640px;width:100%;font-family:{FONT};color:{INK}\">"
        f"<tr><td style=\"background:{NAVY};border-radius:14px 14px 0 0;padding:22px 26px\">"
        f"<div style=\"font-size:10px;letter-spacing:2px;color:{GOLD};text-transform:uppercase\">Anchorline Capital · Paper trading only</div>"
        f"<div style=\"font-family:{SERIF};font-size:24px;color:#fff;margin-top:6px\">{_e(title)}</div>"
        f"<div style=\"font-size:12px;color:#aab4c5;margin-top:4px\">{_e(subtitle)}</div></td></tr>"
        f"<tr><td style=\"background:{PAPER};border:1px solid {LINE};border-top:0;border-radius:0 0 14px 14px;padding:18px 22px 24px\">"
        f"{body_html}"
        f"<div style=\"margin-top:26px;padding-top:16px;border-top:1px solid {LINE};font-size:12px;color:{MUTED};line-height:1.6\">"
        f"{footer_note}<div style=\"margin-top:10px\">{button('Open live dashboard', DASHBOARD_URL)}</div>"
        f"<div style=\"margin-top:10px;font-size:11px\">Autonomous AI system · every trade is recorded in a SHA-256 tamper-evident audit ledger · "
        f"practice money only, not investment advice.</div></div>"
        f"</td></tr></table></td></tr></table></body></html>"
    )
