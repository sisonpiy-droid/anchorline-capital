"""Idempotent database seeder for initial PilotConfig, 14 families, and news sources."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from anchorline.config.pilot_rules import default_pilot_rules
from anchorline.db.models import ClientFamilyRow, NewsSourceRow, PilotConfigRow
from anchorline.domain.money import allocate_proportional_cents, usd_to_cents

# 14 client families of Anchorline Capital (Coimbatore).
# Allocations sum to exactly 10,000 bps (100.0000%) of the $100,000 pilot pool.
DEFAULT_CLIENT_FAMILIES: list[tuple[str, str, str, int, bool]] = [
    ("FAM-01", "Subramanian Family Office", "Meenakshi Subramanian", 850, True),
    ("FAM-02", "Natarajan Holdings", "Raghavan Natarajan", 800, False),
    ("FAM-03", "Krishnamurthy Trust", "Lakshmi Krishnamurthy", 750, False),
    ("FAM-04", "Sundaram Textiles Trust", "Arvind Sundaram", 750, False),
    ("FAM-05", "Balasubramanian Capital", "Prakash Balasubramanian", 750, False),
    ("FAM-06", "Venkatesan Family Trust", "Deepa Venkatesan", 700, False),
    ("FAM-07", "Ramachandran Partners", "Suresh Ramachandran", 700, False),
    ("FAM-08", "Gopalakrishnan Estate", "Kavitha Gopalakrishnan", 700, False),
    ("FAM-09", "Shanmugam Holdings", "Karthikeyan Shanmugam", 700, False),
    ("FAM-10", "Rajagopal Family Pool", "Anitha Rajagopal", 700, False),
    ("FAM-11", "Srinivasan Ventures Trust", "Vikram Srinivasan", 650, False),
    ("FAM-12", "Perumal Industrial Family", "Harini Perumal", 650, False),
    ("FAM-13", "Muthukrishnan Trust", "Senthil Muthukrishnan", 650, False),
    ("FAM-14", "Chidambaram Family Pool", "Nandini Chidambaram", 650, False),
]

# Initial public news & regulatory filing sources with principled Bayesian priors.
DEFAULT_NEWS_SOURCES: list[dict[str, Any]] = [
    {
        "source_key": "sec_edgar_8k",
        "display_name": "SEC EDGAR Form 8-K (Material Events)",
        "source_type": "REGULATORY",
        "feed_url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&output=atom",
        "alpha": Decimal("9.0"),
        "beta": Decimal("1.0"),
    },
    {
        "source_key": "sec_edgar_form4",
        "display_name": "SEC EDGAR Form 4 (Insider Filings)",
        "source_type": "REGULATORY",
        "feed_url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=4&output=atom",
        "alpha": Decimal("8.0"),
        "beta": Decimal("2.0"),
    },
    {
        "source_key": "alpaca_news",
        "display_name": "Alpaca / Benzinga Market Wire",
        "source_type": "WIRE",
        "feed_url": "https://data.alpaca.markets/v1beta1/news",
        "alpha": Decimal("7.2"),
        "beta": Decimal("2.8"),
    },
    {
        "source_key": "reuters_business",
        "display_name": "Reuters Business & Markets",
        "source_type": "MEDIA",
        "feed_url": "https://news.google.com/rss/search?q=site:reuters.com+US+stocks+earnings+OR+acquisition&hl=en-US&gl=US&ceid=US:en",
        "alpha": Decimal("8.4"),
        "beta": Decimal("1.6"),
    },
    {
        "source_key": "prnewswire",
        "display_name": "PR Newswire (Corporate Press Releases)",
        "source_type": "WIRE",
        "feed_url": "https://www.prnewswire.com/rss/financial-services-latest-news/financial-services-latest-news-list.rss",
        "alpha": Decimal("7.6"),
        "beta": Decimal("2.4"),
    },
    {
        "source_key": "cnbc_earnings",
        "display_name": "CNBC Earnings & Corporate Results",
        "source_type": "WIRE",
        "feed_url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839135",
        "alpha": Decimal("7.6"),
        "beta": Decimal("2.4"),
    },
    {
        "source_key": "businesswire",
        "display_name": "Business Wire (Corporate Releases)",
        "source_type": "WIRE",
        "feed_url": "https://feed.businesswire.com/rss/home/?rss=G1QFDERJXkJeGVtQXg==",
        "alpha": Decimal("7.8"),
        "beta": Decimal("2.2"),
    },
    {
        "source_key": "nasdaq_earnings",
        "display_name": "Nasdaq Earnings & Equity Wire",
        "source_type": "WIRE",
        "feed_url": "https://www.nasdaq.com/feed/rssoutbound?category=Earnings",
        "alpha": Decimal("7.3"),
        "beta": Decimal("2.7"),
    },
    {
        "source_key": "cnbc_markets",
        "display_name": "CNBC Top Business & Markets",
        "source_type": "MEDIA",
        "feed_url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
        "alpha": Decimal("6.8"),
        "beta": Decimal("3.2"),
    },
    {
        "source_key": "yahoo_finance",
        "display_name": "Yahoo Finance Equity News",
        "source_type": "MEDIA",
        "feed_url": "https://feeds.finance.yahoo.com/rss/2.0/headline?s=AAPL,MSFT,NVDA,AMZN,GOOGL,META,TSLA,JPM,LLY,UNH,AVGO,ORCL,CRM,AMD,NFLX&region=US&lang=en-US",
        "alpha": Decimal("6.2"),
        "beta": Decimal("3.8"),
    },
    {
        "source_key": "federal_reserve",
        "display_name": "Federal Reserve Press Releases",
        "source_type": "MACRO",
        "feed_url": "https://www.federalreserve.gov/feeds/press_all.xml",
        "alpha": Decimal("8.8"),
        "beta": Decimal("1.2"),
    },
    {
        "source_key": "fda_press",
        "display_name": "FDA Press Announcements",
        "source_type": "REGULATORY",
        "feed_url": "https://news.google.com/rss/search?q=site:fda.gov/news-events/press-announcements+approval+OR+clearance&hl=en-US&gl=US&ceid=US:en",
        "alpha": Decimal("8.5"),
        "beta": Decimal("1.5"),
    },
]


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def seed_initial_state(db: Session, *, initial_capital_usd: float = 100_000.00) -> dict[str, int]:
    """Idempotently seed v1 PilotConfig, 14 client families, and default news sources."""
    counts = {"pilot_configs": 0, "client_families": 0, "news_sources": 0}

    # 1. PilotConfig v1
    existing_cfg = db.execute(select(func.count(PilotConfigRow.id))).scalar_one()
    if existing_cfg == 0:
        rules = default_pilot_rules()
        db.add(
            PilotConfigRow(
                version=1,
                is_active=True,
                source="INITIAL",
                effective_from=rules.effective_from,
                rules_json=rules.model_dump(mode="json"),
                diff_json={},
            )
        )
        counts["pilot_configs"] = 1

    # 2. 14 Client Families
    existing_fams = db.execute(select(func.count(ClientFamilyRow.id))).scalar_one()
    if existing_fams == 0:
        total_cents = usd_to_cents(initial_capital_usd)
        weights = [row[3] for row in DEFAULT_CLIENT_FAMILIES]
        allocations_cents = allocate_proportional_cents(total_cents, weights)
        for (code, name, contact, bps, is_default), cap_cents in zip(
            DEFAULT_CLIENT_FAMILIES, allocations_cents, strict=True
        ):
            db.add(
                ClientFamilyRow(
                    family_code=code,
                    display_name=name,
                    contact_name=contact,
                    city="Coimbatore",
                    allocation_bps=bps,
                    initial_capital_cents=cap_cents,
                    access_token_hash=_hash_token(f"anchorline-family-{code.lower()}"),
                    is_representative_default=is_default,
                )
            )
        counts["client_families"] = len(DEFAULT_CLIENT_FAMILIES)

    # 3. Curated Public News & Filing Sources
    existing_sources = {
        row[0] for row in db.execute(select(NewsSourceRow.source_key)).all()
    }
    for src in DEFAULT_NEWS_SOURCES:
        if src["source_key"] not in existing_sources:
            alpha = src["alpha"]
            beta = src["beta"]
            cred = (alpha / (alpha + beta)).quantize(Decimal("0.0001"))
            db.add(
                NewsSourceRow(
                    source_key=src["source_key"],
                    display_name=src["display_name"],
                    source_type=src["source_type"],
                    feed_url=src["feed_url"],
                    alpha_prior=alpha,
                    beta_prior=beta,
                    credibility_score=cred,
                    status="ACTIVE",
                )
            )
            counts["news_sources"] += 1

    db.flush()
    return counts
