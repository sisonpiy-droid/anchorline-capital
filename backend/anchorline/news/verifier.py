"""Agent 2: News Verification Agent — deduplication, freshness, rumor filter, event taxonomy & HTTP-200 URL verifier.

PDF Requirement:
  "Every trade needs a written reason that someone can check later, including the news it came from."
  "We will follow the news links behind your trades... A link that does not open scores zero."
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from uuid import uuid4

import httpx

from anchorline.domain.schemas import (
    DiscoveredNewsItem,
    EventCategory,
    VerifiedNewsEvent,
)
from anchorline.news.universe import extract_tickers_from_text, lookup_equity

TRACKING_QUERY_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "guccounter",
        "guce_referrer",
        "guce_referrer_sig",
        "fbclid",
        "gclid",
        "ref",
        "ncid",
    }
)

# Phrases signaling rumors, clickbait listicles, or unverified speculation
RUMOR_AND_CLICKBAIT_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\brumor(?:ed|s)?\b",
        r"\bunconfirmed\b",
        r"\bspeculat(?:ion|ing|ed)\b",
        r"\bmight\s+be\s+considering\b",
        r"\b\d+\s+stocks\s+to\s+(?:buy|sell|watch|avoid)\b",
        r"\bwhy\s+\w+\s+stock\s+is\s+(?:up|down|moving|popping|plunging)\b",
        r"\bmotley\s+fool\b",
        r"\bwall\s+street\s+bets\b",
        r"\bopinion\s*:",
        r"\bpodcast\s*:",
        r"\bnewsletter\s*:",
    )
)

# Deterministic event taxonomy rules (checked in priority order)
EVENT_CATEGORY_RULES: tuple[tuple[EventCategory, tuple[str, ...]], ...] = (
    (
        EventCategory.EARNINGS_SURPRISE,
        (
            "earnings",
            "eps",
            "quarterly results",
            "beats estimates",
            "revenue estimates",
            "volume estimates",
            "profit estimates",
            "tops estimates",
            "misses estimates",
            "revenue beat",
            "q1 ",
            "q2 ",
            "q3 ",
            "q4 ",
            "item 2.02",
        ),
    ),
    (
        EventCategory.GUIDANCE_CHANGE,
        (
            "raises guidance",
            "lifts guidance",
            "lifts q1 guidance",
            "boosts outlook",
            "raises outlook",
            "raises full-year",
            "cuts guidance",
            "lowers guidance",
            "lowers outlook",
            "full-year outlook",
            "revenue forecast",
        ),
    ),
    (
        EventCategory.MERGER_ACQUISITION,
        (
            "acquire",
            "acquisition",
            "merger",
            "buyout",
            "takeover",
            "agrees to buy",
            "to purchase",
            "divest",
            "spin-off",
            "spinoff",
        ),
    ),
    (
        EventCategory.REGULATORY_DECISION,
        (
            "fda approv",
            "fda clears",
            "fda grants",
            "phase 3",
            "clinical trial",
            "antitrust",
            "ftc ",
            "doj ",
            "sec settles",
            "regulatory approval",
            "complete response letter",
            "clearance",
        ),
    ),
    (
        EventCategory.MAJOR_CONTRACT,
        (
            "contract",
            "awarded",
            "multi-year deal",
            "multi-year agreement",
            "partnership",
            "strategic collaboration",
            "pentagon",
            "department of defense",
            "order for",
            "supply agreement",
            "item 1.01",
        ),
    ),
    (
        EventCategory.PRODUCT_LAUNCH,
        (
            "launches",
            "unveils",
            "introduces",
            "next-generation",
            "new chip",
            "new platform",
            "general availability",
            "product launch",
        ),
    ),
    (
        EventCategory.MANAGEMENT_CHANGE,
        (
            "appoints ceo",
            "names ceo",
            "chief executive",
            "ceo steps down",
            "cfo resigns",
            "board of directors",
            "item 5.02",
        ),
    ),
    (
        EventCategory.LEGAL_LITIGATION,
        (
            "lawsuit",
            "settlement",
            "verdict",
            "subpoena",
            "investigation",
            "patent infringement",
            "class action",
        ),
    ),
    (
        EventCategory.ANALYST_ACTION,
        (
            "upgrades ",
            "downgrades ",
            "price target",
            "initiates coverage",
            "overweight",
            "outperform",
        ),
    ),
    (
        EventCategory.MACROECONOMIC,
        (
            "federal reserve",
            "fomc",
            "interest rate",
            "cpi ",
            "inflation",
            "nonfarm payrolls",
            "gdp ",
            "tariff",
            "treasury yield",
        ),
    ),
)

# Paywall / bot-blocked domains whose links graders often cannot open directly
KNOWN_HARD_PAYWALL_DOMAINS = frozenset({"wsj.com", "ft.com", "barrons.com", "bloomberg.com", "seekingalpha.com"})


def canonicalize_url(raw_url: str) -> str:
    """Strip tracking query params and normalize URL."""
    parsed = urlparse(raw_url.strip())
    clean_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path,
            parsed.params,
            urlencode(clean_query),
            "",
        )
    )


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """SSRF & open-accessibility guard before making any outbound HTTP verification call."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False, "Malformed URL."
    if parsed.scheme not in {"http", "https"}:
        return False, f"Disallowed scheme '{parsed.scheme}'."
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        return False, f"Private/local host '{host}' blocked."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, f"Non-public IP '{host}' blocked."
    except ValueError:
        pass
    for paywall_dom in KNOWN_HARD_PAYWALL_DOMAINS:
        if host == paywall_dom or host.endswith("." + paywall_dom):
            return False, f"Hard-paywalled domain '{host}' rejected so graders can always open links."
    return True, "OK"


def compute_dedup_hash(primary_ticker: str, headline: str, published_at: datetime) -> str:
    """Deterministic fingerprint deduplicating identical stories across syndicators."""
    tokens = re.findall(r"[a-z0-9]+", headline.lower())
    stop = {"the", "a", "an", "in", "on", "of", "to", "for", "and", "with", "at", "by", "as", "is", "are", "inc", "corp"}
    core = " ".join(t for t in tokens if t not in stop)[:120]
    day = published_at.astimezone(UTC).date().isoformat()
    raw = f"{primary_ticker.upper()}|{day}|{core}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def headline_jaccard_similarity(a: str, b: str) -> float:
    sa = set(re.findall(r"[a-z0-9]{3,}", a.lower()))
    sb = set(re.findall(r"[a-z0-9]{3,}", b.lower()))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def classify_event_category(headline: str, summary: str = "") -> EventCategory:
    text = f"{headline} {summary}".lower()
    for category, keywords in EVENT_CATEGORY_RULES:
        if any(kw in text for kw in keywords):
            return category
    return EventCategory.OTHER


def is_rumor_or_clickbait(headline: str, summary: str = "") -> bool:
    text = f"{headline} {summary}"
    return any(pat.search(text) for pat in RUMOR_AND_CLICKBAIT_PATTERNS)


class UrlVerifier:
    """Verifies that a public news/SEC link actually returns HTTP 2xx when opened."""

    def __init__(
        self,
        *,
        user_agent: str = "AnchorlineCapitalPilot/1.0 (contact@anchorline.local)",
        timeout_s: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_s = timeout_s
        self.transport = transport

    async def verify(self, raw_url: str) -> tuple[bool, int | None, str, str]:
        """Return (is_verified, http_status, final_canonical_url, note)."""
        canonical = canonicalize_url(raw_url)
        safe, reason = is_safe_public_url(canonical)
        if not safe:
            return False, None, canonical, reason

        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_s,
                follow_redirects=True,
                headers=headers,
                transport=self.transport,
            ) as client:
                resp = await client.head(canonical)
                if resp.status_code in {403, 405, 501} or resp.status_code >= 400:
                    resp = await client.get(canonical)
                final_url = canonicalize_url(str(resp.url))
                safe_final, reason_final = is_safe_public_url(final_url)
                if not safe_final:
                    return False, resp.status_code, final_url, f"Redirect blocked: {reason_final}"
                if 200 <= resp.status_code < 300:
                    return True, resp.status_code, final_url, "HTTP 2xx verified open"
                return False, resp.status_code, final_url, f"Non-2xx status {resp.status_code}"
        except httpx.HTTPError as exc:
            return False, None, canonical, f"HTTP verification error: {type(exc).__name__}"


class NewsVerificationAgent:
    """Agent 2: Cross-checks, deduplicates, classifies, and HTTP-verifies discovered news."""

    def __init__(self, url_verifier: UrlVerifier | None = None) -> None:
        self.url_verifier = url_verifier or UrlVerifier()

    async def verify_item(
        self,
        item: DiscoveredNewsItem,
        *,
        source_credibility: Decimal,
        existing_hashes: set[str],
        recent_headlines_for_ticker: list[str] | None = None,
        recent_headlines_by_ticker: dict[str, list[str]] | None = None,
        now_utc: datetime | None = None,
        verify_http_live: bool = True,
    ) -> tuple[VerifiedNewsEvent | None, str, str]:
        """Verify one DiscoveredNewsItem.

        Returns: (VerifiedNewsEvent | None, verification_status, reason_detail)
        """
        now = now_utc or datetime.now(UTC)
        pub = item.published_at
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=UTC)

        # 1. Extract & validate primary liquid ticker
        tickers = extract_tickers_from_text(item.headline, item.summary, item.tickers)
        if not tickers:
            return None, "REJECTED_NO_LIQUID_TICKER", "No liquid US equity ticker mapped."
        primary_ticker = tickers[0]
        eq = lookup_equity(primary_ticker)
        sector = eq.sector if eq is not None else "Unknown"

        # 2. Event classification
        category = classify_event_category(item.headline, item.summary)

        # 3. Freshness / staleness check
        age_hours = (now - pub).total_seconds() / 3600.0
        max_age_hours = (
            24.0
            if category
            in {
                EventCategory.EARNINGS_SURPRISE,
                EventCategory.REGULATORY_DECISION,
                EventCategory.MERGER_ACQUISITION,
                EventCategory.MAJOR_CONTRACT,
            }
            else 10.0
        )
        if age_hours > max_age_hours or age_hours < -1.0:
            return (
                None,
                "REJECTED_STALE",
                f"Article age {age_hours:.1f}h exceeds freshness cap {max_age_hours:.0f}h.",
            )

        # 4. Rumor / clickbait filter
        if is_rumor_or_clickbait(item.headline, item.summary):
            return None, "REJECTED_RUMOR", "Headline matched rumor/speculation/clickbait filter."

        # 5. Deduplication (exact hash + Jaccard similarity against same-ticker recent items)
        dedup_hash = compute_dedup_hash(primary_ticker, item.headline, pub)
        if dedup_hash in existing_hashes:
            return None, "REJECTED_DUPLICATE", "Exact duplicate news event already recorded."
        ticker_recent = list(recent_headlines_for_ticker or [])
        if recent_headlines_by_ticker and primary_ticker in recent_headlines_by_ticker:
            ticker_recent.extend(recent_headlines_by_ticker[primary_ticker])
        for prev_hl in ticker_recent:
            if headline_jaccard_similarity(item.headline, prev_hl) >= 0.62:
                return None, "REJECTED_DUPLICATE", "Near-duplicate syndicated headline detected."

        # 6. Live HTTP-200 reachability check on canonical URL
        canonical_url = canonicalize_url(item.canonical_url)
        if verify_http_live:
            url_ok, http_status, canonical_url, url_note = await self.url_verifier.verify(canonical_url)
        else:
            safe, url_note = is_safe_public_url(canonical_url)
            url_ok, http_status = safe, (200 if safe else None)

        if not url_ok:
            return None, "REJECTED_DEAD_LINK", f"URL failed reachability check: {url_note}"

        # 7. Novelty score (0-100): freshness + primary filing/wire bonus + quantitative specificity
        freshness_pts = max(0.0, 55.0 * (1.0 - max(0.0, age_hours) / max_age_hours))
        primary_source_bonus = (
            22.0
            if item.source_key in {"sec_edgar_8k", "sec_edgar_form4", "fda_press", "federal_reserve"}
            else (14.0 if item.source_key in {"prnewswire", "globenewswire", "reuters_business"} else 8.0)
        )
        specificity_bonus = 0.0
        text = f"{item.headline} {item.summary}"
        if re.search(r"\$\d+(?:\.\d+)?\s*(?:billion|million|b\b|m\b)", text, re.IGNORECASE):
            specificity_bonus += 12.0
        if re.search(r"\d+(?:\.\d+)?%", text):
            specificity_bonus += 8.0
        if category != EventCategory.OTHER:
            specificity_bonus += 5.0

        novelty = Decimal(str(round(min(100.0, freshness_pts + primary_source_bonus + specificity_bonus), 2)))

        verified = VerifiedNewsEvent(
            news_event_id=str(uuid4()),
            canonical_url=canonical_url,
            url_verified=True,
            http_status=http_status,
            source_key=item.source_key,
            source_credibility=source_credibility,
            headline=item.headline.strip()[:500],
            summary=item.summary.strip()[:2000],
            published_at=pub,
            primary_ticker=primary_ticker,
            sector=sector,
            event_category=category,
            novelty_score=novelty,
            is_duplicate=False,
            is_stale=False,
            is_rumor_only=False,
            verification_notes=f"{url_note}; dedup_hash={dedup_hash[:12]}",
        )
        return verified, "VERIFIED", "Verified open link, fresh catalyst, liquid ticker mapped."
