"""Tests for Agent 1 (News Discovery) and Agent 2 (News Verification & HTTP Link Audit)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from anchorline.domain.schemas import DiscoveredNewsItem, EventCategory
from anchorline.news.harvester import parse_rss_atom_xml
from anchorline.news.universe import extract_tickers_from_text
from anchorline.news.verifier import (
    NewsVerificationAgent,
    UrlVerifier,
    canonicalize_url,
    classify_event_category,
    is_rumor_or_clickbait,
    is_safe_public_url,
)


def test_ticker_extraction_avoids_common_english_word_false_positives() -> None:
    # 'NOW', 'LOW', 'COST', 'ALL', 'CAT' in plain prose must NOT match as tickers!
    assert extract_tickers_from_text("All costs are now low for small retailers") == []
    # Explicit cashtag, exchange tag, or full company name MUST match
    assert extract_tickers_from_text("ServiceNow raises full-year cloud revenue outlook") == ["NOW"]
    assert extract_tickers_from_text("Costco Wholesale beats Q4 estimates (NASDAQ: COST)") == ["COST"]
    assert extract_tickers_from_text("Eli Lilly wins FDA approval for new therapy") == ["LLY"]
    assert extract_tickers_from_text("$NVDA and Microsoft expand $3.5B AI datacenter deal") == [
        "NVDA",
        "MSFT",
    ]


def test_event_taxonomy_and_rumor_filter() -> None:
    assert classify_event_category("Microsoft beats Q2 EPS and revenue estimates") == EventCategory.EARNINGS_SURPRISE
    assert classify_event_category("Eli Lilly wins FDA approval for metabolic drug") == EventCategory.REGULATORY_DECISION
    assert classify_event_category("NVIDIA raises guidance for full-year outlook") == EventCategory.GUIDANCE_CHANGE
    assert classify_event_category("Lockheed Martin awarded $2.4B Pentagon contract") == EventCategory.MAJOR_CONTRACT
    assert classify_event_category("Adobe agrees to buy design startup in $1.5B acquisition") == EventCategory.MERGER_ACQUISITION

    assert is_rumor_or_clickbait("Unconfirmed rumor says Apple might be considering new car") is True
    assert is_rumor_or_clickbait("3 Stocks to Buy Now — Motley Fool") is True
    assert is_rumor_or_clickbait("Why NVDA stock is moving today") is True
    assert is_rumor_or_clickbait("Microsoft awarded $4.2B federal cloud infrastructure contract") is False


def test_url_canonicalization_and_ssrf_paywall_protection() -> None:
    raw = "https://www.sec.gov/Archives/edgar/data/789019/doc.htm?utm_source=twitter&id=42"
    assert canonicalize_url(raw) == "https://www.sec.gov/Archives/edgar/data/789019/doc.htm?id=42"
    assert is_safe_public_url("https://www.sec.gov/Archives/edgar/data/789019/doc.htm")[0] is True
    assert is_safe_public_url("http://127.0.0.1:8000/secret")[0] is False
    assert is_safe_public_url("http://169.254.169.254/latest/meta-data/")[0] is False
    assert is_safe_public_url("https://www.wsj.com/articles/paywalled-story")[0] is False
    assert is_safe_public_url("file:///etc/passwd")[0] is False


def test_rss_atom_parser_extracts_clean_entries() -> None:
    sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Test Wire</title>
      <item>
        <title>Microsoft awarded $4.2B federal cloud contract</title>
        <link>https://www.prnewswire.com/news-releases/msft-award-123.html</link>
        <description>&lt;p&gt;Multi-year agreement expands Azure government cloud.&lt;/p&gt;</description>
        <pubDate>Mon, 14 Dec 2026 14:15:00 GMT</pubDate>
      </item>
    </channel></rss>"""
    items = parse_rss_atom_xml(sample_rss, source_key="prnewswire", source_name="PR Newswire")
    assert len(items) == 1
    assert items[0].headline == "Microsoft awarded $4.2B federal cloud contract"
    assert "<p>" not in items[0].summary
    assert items[0].published_at.year == 2026


@pytest.mark.asyncio
async def test_news_verifier_enforces_http_200_dedup_and_freshness() -> None:
    def mock_http(request: httpx.Request) -> httpx.Response:
        if "dead-link" in str(request.url):
            return httpx.Response(404)
        if "head-blocked" in str(request.url):
            return httpx.Response(405) if request.method == "HEAD" else httpx.Response(200, text="ok")
        return httpx.Response(200, text="ok")

    verifier = NewsVerificationAgent(UrlVerifier(transport=httpx.MockTransport(mock_http)))
    now = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)

    # 1. Valid fresh item with HEAD->GET fallback 200 OK
    good_item = DiscoveredNewsItem(
        source_key="sec_edgar_8k",
        source_name="SEC EDGAR 8-K",
        headline="Microsoft awarded $4.2B federal cloud contract in Item 1.01 filing",
        summary="SEC 8-K confirms multi-year Azure agreement worth $4.2 billion.",
        canonical_url="https://www.sec.gov/Archives/edgar/data/789019/head-blocked.htm",
        published_at=now - timedelta(hours=1),
    )
    existing: set[str] = set()
    verified, status, _ = await verifier.verify_item(
        good_item, source_credibility=Decimal("0.90"), existing_hashes=existing, now_utc=now
    )
    assert status == "VERIFIED" and verified is not None
    assert verified.primary_ticker == "MSFT"
    assert verified.url_verified is True and verified.http_status == 200
    assert verified.novelty_score >= Decimal("75")

    # 2. Near-duplicate syndicated headline rejected
    dup_item = good_item.model_copy(
        update={
            "source_key": "yahoo_finance",
            "headline": "Microsoft awarded $4.2B federal cloud contract filing",
            "canonical_url": "https://finance.yahoo.com/news/msft-dup.html",
        }
    )
    v_dup, st_dup, _ = await verifier.verify_item(
        dup_item,
        source_credibility=Decimal("0.62"),
        existing_hashes=existing,
        recent_headlines_by_ticker={"MSFT": [good_item.headline]},
        now_utc=now,
    )
    assert v_dup is None and st_dup == "REJECTED_DUPLICATE"

    # 3. Dead 404 link rejected
    dead_item = good_item.model_copy(
        update={"canonical_url": "https://www.prnewswire.com/news-releases/dead-link.html"}
    )
    v_dead, st_dead, _ = await verifier.verify_item(
        dead_item, source_credibility=Decimal("0.76"), existing_hashes=set(), now_utc=now
    )
    assert v_dead is None and st_dead == "REJECTED_DEAD_LINK"

    # 4. Stale 36-hour-old item rejected
    stale_item = good_item.model_copy(update={"published_at": now - timedelta(hours=36)})
    v_stale, st_stale, _ = await verifier.verify_item(
        stale_item, source_credibility=Decimal("0.90"), existing_hashes=set(), now_utc=now
    )
    assert v_stale is None and st_stale == "REJECTED_STALE"
