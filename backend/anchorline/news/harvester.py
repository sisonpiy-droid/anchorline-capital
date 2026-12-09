"""Agent 1: News Discovery Agent — live public SEC EDGAR, RSS/Atom wires, Alpaca News & Finnhub."""

from __future__ import annotations

import asyncio
import email.utils
from datetime import UTC, datetime
from typing import Any

import feedparser
import httpx

from anchorline.config.settings import Settings
from anchorline.domain.schemas import DiscoveredNewsItem
from anchorline.execution.alpaca_client import AlpacaPaperClient


def _parse_timestamp(raw_entry: Any) -> datetime:
    for field in ("published", "updated", "created"):
        val = raw_entry.get(field)
        if val:
            try:
                dt = email.utils.parsedate_to_datetime(str(val))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                return dt.astimezone(UTC)
            except (TypeError, ValueError):
                try:
                    dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    return dt.astimezone(UTC)
                except ValueError:
                    pass
    return datetime.now(UTC)


def parse_rss_atom_xml(
    xml_text: str,
    *,
    source_key: str,
    source_name: str,
    limit: int = 25,
) -> list[DiscoveredNewsItem]:
    """Parse an RSS or Atom XML feed into structured DiscoveredNewsItem records."""
    parsed = feedparser.parse(xml_text)
    items: list[DiscoveredNewsItem] = []
    for entry in (parsed.entries or [])[:limit]:
        headline = str(entry.get("title", "")).strip()
        link = str(entry.get("link", "")).strip()
        if not headline or not link:
            continue
        summary = str(entry.get("summary", "") or entry.get("description", "")).strip()
        # Strip minimal HTML tags from RSS summaries cleanly
        if "<" in summary and ">" in summary:
            import re

            summary = re.sub(r"<[^>]+>", " ", summary)
            summary = re.sub(r"\s+", " ", summary).strip()
        items.append(
            DiscoveredNewsItem(
                source_key=source_key,
                source_name=source_name,
                headline=headline[:500],
                summary=summary[:1500],
                canonical_url=link,
                published_at=_parse_timestamp(entry),
                tickers=[],
                raw_metadata={"feed_id": str(entry.get("id", ""))[:120]},
            )
        )
    return items


class NewsDiscoveryAgent:
    """Agent 1: Concurrently harvests public regulatory filings & news wires."""

    def __init__(
        self,
        settings: Settings,
        *,
        alpaca_client: AlpacaPaperClient | None = None,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.alpaca_client = alpaca_client
        self.timeout_s = timeout_s
        self.transport = transport

    async def _fetch_feed(
        self,
        client: httpx.AsyncClient,
        *,
        source_key: str,
        display_name: str,
        feed_url: str,
        limit_per_source: int,
    ) -> tuple[list[DiscoveredNewsItem], str | None]:
        if not feed_url or source_key == "alpaca_news":
            return [], None
        ua = (
            self.settings.sec_user_agent
            if "sec.gov" in feed_url.lower()
            else "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        try:
            resp = await client.get(feed_url, headers={"User-Agent": ua})
            if resp.status_code != 200:
                return [], f"{source_key}: HTTP {resp.status_code}"
            items = parse_rss_atom_xml(
                resp.text,
                source_key=source_key,
                source_name=display_name,
                limit=limit_per_source,
            )
            return items, None
        except httpx.HTTPError as exc:
            return [], f"{source_key}: {type(exc).__name__}"

    async def _fetch_alpaca_news(self, limit: int = 30) -> tuple[list[DiscoveredNewsItem], str | None]:
        if self.alpaca_client is None or not self.settings.alpaca_configured:
            return [], None
        try:
            raw_list = await self.alpaca_client.get_latest_news(limit=limit)
            items: list[DiscoveredNewsItem] = []
            for row in raw_list:
                url = str(row.get("url", "")).strip()
                headline = str(row.get("headline", "")).strip()
                if not url or not headline:
                    continue
                created = str(row.get("created_at", ""))
                try:
                    pub = datetime.fromisoformat(created.replace("Z", "+00:00")).astimezone(UTC)
                except ValueError:
                    pub = datetime.now(UTC)
                items.append(
                    DiscoveredNewsItem(
                        source_key="alpaca_news",
                        source_name="Alpaca / Benzinga Market Wire",
                        headline=headline[:500],
                        summary=str(row.get("summary", ""))[:1500],
                        canonical_url=url,
                        published_at=pub,
                        tickers=[str(s).upper() for s in (row.get("symbols") or [])],
                        raw_metadata={"alpaca_news_id": row.get("id"), "author": row.get("author")},
                    )
                )
            return items, None
        except Exception as exc:
            return [], f"alpaca_news: {type(exc).__name__}"

    async def discover(
        self,
        active_sources: list[dict[str, str]],
        *,
        limit_per_source: int = 20,
    ) -> tuple[list[DiscoveredNewsItem], list[str]]:
        """Harvest all active RSS/Atom feeds + Alpaca News concurrently."""
        headers = {
            "User-Agent": self.settings.sec_user_agent,
            "Accept": "application/atom+xml,application/rss+xml,application/xml,text/xml,*/*",
        }
        all_items: list[DiscoveredNewsItem] = []
        errors: list[str] = []

        async with httpx.AsyncClient(
            timeout=self.timeout_s,
            follow_redirects=True,
            headers=headers,
            transport=self.transport,
        ) as client:
            tasks = [
                self._fetch_feed(
                    client,
                    source_key=src["source_key"],
                    display_name=src["display_name"],
                    feed_url=src["feed_url"],
                    limit_per_source=limit_per_source,
                )
                for src in active_sources
                if src.get("feed_url") and src.get("source_key") != "alpaca_news"
            ]
            if any(src.get("source_key") == "alpaca_news" for src in active_sources):
                tasks.append(self._fetch_alpaca_news(limit=limit_per_source))

            results = await asyncio.gather(*tasks, return_exceptions=True)
            for res in results:
                if isinstance(res, Exception):
                    errors.append(f"harvester_exception: {type(res).__name__}")
                    continue
                items, err = res
                all_items.extend(items)
                if err:
                    errors.append(err)

        # Sort newest first
        all_items.sort(key=lambda x: x.published_at, reverse=True)
        return all_items, errors
