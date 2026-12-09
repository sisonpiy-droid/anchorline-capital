"""Liquid US equity universe, GICS sector map, and strict company/ticker extraction.

Prevents classic financial NLP false positives where common English words
(e.g., 'ALL', 'NOW', 'ON', 'LOW', 'COST', 'KEY', 'FAST', 'CAT', 'ARM')
are mistakenly parsed as stock tickers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class EquityInfo:
    symbol: str
    company_name: str
    sector: str
    aliases: tuple[str, ...]
    approx_market_cap_usd: int
    approx_adv_usd: int


# Curated liquid US large/mid-cap universe across all 11 GICS sectors.
LIQUID_US_UNIVERSE: tuple[EquityInfo, ...] = (
    # Technology
    EquityInfo("AAPL", "Apple Inc.", "Technology", ("apple", "iphone maker"), 3_400_000_000_000, 12_000_000_000),
    EquityInfo("MSFT", "Microsoft Corporation", "Technology", ("microsoft", "azure"), 3_100_000_000_000, 9_500_000_000),
    EquityInfo("NVDA", "NVIDIA Corporation", "Technology", ("nvidia",), 3_200_000_000_000, 28_000_000_000),
    EquityInfo("AVGO", "Broadcom Inc.", "Technology", ("broadcom",), 820_000_000_000, 4_500_000_000),
    EquityInfo("ORCL", "Oracle Corporation", "Technology", ("oracle",), 480_000_000_000, 2_200_000_000),
    EquityInfo("CRM", "Salesforce Inc.", "Technology", ("salesforce",), 310_000_000_000, 2_000_000_000),
    EquityInfo("AMD", "Advanced Micro Devices", "Technology", ("advanced micro devices",), 240_000_000_000, 7_000_000_000),
    EquityInfo("ADBE", "Adobe Inc.", "Technology", ("adobe",), 230_000_000_000, 1_900_000_000),
    EquityInfo("QCOM", "Qualcomm Inc.", "Technology", ("qualcomm",), 190_000_000_000, 1_800_000_000),
    EquityInfo("INTC", "Intel Corporation", "Technology", ("intel",), 100_000_000_000, 1_800_000_000),
    EquityInfo("INTU", "Intuit Inc.", "Technology", ("intuit",), 185_000_000_000, 1_100_000_000),
    EquityInfo("NOW", "ServiceNow Inc.", "Technology", ("servicenow",), 210_000_000_000, 1_200_000_000),
    EquityInfo("PANW", "Palo Alto Networks", "Technology", ("palo alto networks",), 130_000_000_000, 1_300_000_000),
    EquityInfo("CRWD", "CrowdStrike Holdings", "Technology", ("crowdstrike",), 90_000_000_000, 1_400_000_000),
    EquityInfo("MU", "Micron Technology", "Technology", ("micron technology", "micron"), 120_000_000_000, 2_400_000_000),
    EquityInfo("TXN", "Texas Instruments", "Technology", ("texas instruments",), 180_000_000_000, 1_100_000_000),
    EquityInfo("AMAT", "Applied Materials", "Technology", ("applied materials",), 160_000_000_000, 1_300_000_000),
    EquityInfo("LRCX", "Lam Research", "Technology", ("lam research",), 105_000_000_000, 950_000_000),
    EquityInfo("KLAC", "KLA Corporation", "Technology", ("kla corp", "kla corporation"), 100_000_000_000, 750_000_000),
    EquityInfo("IBM", "International Business Machines", "Technology", ("ibm",), 210_000_000_000, 1_100_000_000),
    EquityInfo("CSCO", "Cisco Systems", "Technology", ("cisco",), 230_000_000_000, 1_200_000_000),
    EquityInfo("PLTR", "Palantir Technologies", "Technology", ("palantir",), 140_000_000_000, 3_500_000_000),
    EquityInfo("SNOW", "Snowflake Inc.", "Technology", ("snowflake",), 58_000_000_000, 900_000_000),
    EquityInfo("DELL", "Dell Technologies", "Technology", ("dell technologies",), 90_000_000_000, 1_100_000_000),
    EquityInfo("ARM", "Arm Holdings", "Technology", ("arm holdings",), 145_000_000_000, 1_200_000_000),
    EquityInfo("MRVL", "Marvell Technology", "Technology", ("marvell technology", "marvell"), 85_000_000_000, 1_100_000_000),
    # Communication Services
    EquityInfo("GOOGL", "Alphabet Inc.", "Communication Services", ("alphabet", "google"), 2_200_000_000_000, 5_500_000_000),
    EquityInfo("META", "Meta Platforms Inc.", "Communication Services", ("meta platforms", "facebook"), 1_500_000_000_000, 7_500_000_000),
    EquityInfo("NFLX", "Netflix Inc.", "Communication Services", ("netflix",), 360_000_000_000, 3_200_000_000),
    EquityInfo("DIS", "Walt Disney Company", "Communication Services", ("walt disney", "disney"), 200_000_000_000, 1_300_000_000),
    EquityInfo("TMUS", "T-Mobile US", "Communication Services", ("t-mobile",), 260_000_000_000, 1_000_000_000),
    EquityInfo("VZ", "Verizon Communications", "Communication Services", ("verizon",), 180_000_000_000, 850_000_000),
    EquityInfo("T", "AT&T Inc.", "Communication Services", ("at&t",), 160_000_000_000, 800_000_000),
    EquityInfo("CMCSA", "Comcast Corporation", "Communication Services", ("comcast",), 165_000_000_000, 850_000_000),
    EquityInfo("SPOT", "Spotify Technology", "Communication Services", ("spotify",), 95_000_000_000, 850_000_000),
    # Consumer Discretionary
    EquityInfo("AMZN", "Amazon.com Inc.", "Consumer Discretionary", ("amazon", "aws"), 2_100_000_000_000, 9_000_000_000),
    EquityInfo("TSLA", "Tesla Inc.", "Consumer Discretionary", ("tesla",), 1_100_000_000_000, 22_000_000_000),
    EquityInfo("HD", "Home Depot Inc.", "Consumer Discretionary", ("home depot",), 410_000_000_000, 1_500_000_000),
    EquityInfo("MCD", "McDonald's Corporation", "Consumer Discretionary", ("mcdonald's", "mcdonalds"), 215_000_000_000, 950_000_000),
    EquityInfo("NKE", "Nike Inc.", "Consumer Discretionary", ("nike",), 120_000_000_000, 1_100_000_000),
    EquityInfo("SBUX", "Starbucks Corporation", "Consumer Discretionary", ("starbucks",), 110_000_000_000, 950_000_000),
    EquityInfo("LOW", "Lowe's Companies", "Consumer Discretionary", ("lowe's", "lowes"), 155_000_000_000, 750_000_000),
    EquityInfo("BKNG", "Booking Holdings", "Consumer Discretionary", ("booking holdings", "booking.com"), 170_000_000_000, 1_100_000_000),
    EquityInfo("UBER", "Uber Technologies", "Consumer Discretionary", ("uber technologies", "uber"), 160_000_000_000, 1_800_000_000),
    EquityInfo("ABNB", "Airbnb Inc.", "Consumer Discretionary", ("airbnb",), 90_000_000_000, 850_000_000),
    EquityInfo("GM", "General Motors", "Consumer Discretionary", ("general motors",), 60_000_000_000, 700_000_000),
    EquityInfo("F", "Ford Motor Company", "Consumer Discretionary", ("ford motor",), 45_000_000_000, 650_000_000),
    EquityInfo("CMG", "Chipotle Mexican Grill", "Consumer Discretionary", ("chipotle",), 82_000_000_000, 700_000_000),
    # Consumer Staples
    EquityInfo("WMT", "Walmart Inc.", "Consumer Staples", ("walmart",), 680_000_000_000, 1_600_000_000),
    EquityInfo("COST", "Costco Wholesale", "Consumer Staples", ("costco",), 410_000_000_000, 1_700_000_000),
    EquityInfo("PG", "Procter & Gamble", "Consumer Staples", ("procter & gamble", "procter and gamble"), 400_000_000_000, 1_200_000_000),
    EquityInfo("KO", "Coca-Cola Company", "Consumer Staples", ("coca-cola", "coca cola"), 280_000_000_000, 1_000_000_000),
    EquityInfo("PEP", "PepsiCo Inc.", "Consumer Staples", ("pepsico",), 225_000_000_000, 900_000_000),
    EquityInfo("TGT", "Target Corporation", "Consumer Staples", ("target corp", "target corporation"), 70_000_000_000, 750_000_000),
    # Financials
    EquityInfo("JPM", "JPMorgan Chase & Co.", "Financials", ("jpmorgan", "jp morgan"), 680_000_000_000, 2_500_000_000),
    EquityInfo("BAC", "Bank of America", "Financials", ("bank of america",), 350_000_000_000, 1_600_000_000),
    EquityInfo("WFC", "Wells Fargo & Company", "Financials", ("wells fargo",), 240_000_000_000, 1_200_000_000),
    EquityInfo("GS", "Goldman Sachs Group", "Financials", ("goldman sachs",), 185_000_000_000, 1_300_000_000),
    EquityInfo("MS", "Morgan Stanley", "Financials", ("morgan stanley",), 210_000_000_000, 1_100_000_000),
    EquityInfo("C", "Citigroup Inc.", "Financials", ("citigroup", "citi"), 135_000_000_000, 950_000_000),
    EquityInfo("V", "Visa Inc.", "Financials", ("visa inc",), 600_000_000_000, 1_900_000_000),
    EquityInfo("MA", "Mastercard Inc.", "Financials", ("mastercard",), 480_000_000_000, 1_500_000_000),
    EquityInfo("AXP", "American Express", "Financials", ("american express",), 210_000_000_000, 900_000_000),
    EquityInfo("BLK", "BlackRock Inc.", "Financials", ("blackrock",), 155_000_000_000, 750_000_000),
    EquityInfo("SCHW", "Charles Schwab", "Financials", ("charles schwab", "schwab"), 140_000_000_000, 800_000_000),
    EquityInfo("PYPL", "PayPal Holdings", "Financials", ("paypal",), 85_000_000_000, 950_000_000),
    EquityInfo("COIN", "Coinbase Global", "Financials", ("coinbase",), 75_000_000_000, 2_500_000_000),
    # Healthcare
    EquityInfo("LLY", "Eli Lilly and Company", "Healthcare", ("eli lilly", "lilly"), 780_000_000_000, 3_000_000_000),
    EquityInfo("UNH", "UnitedHealth Group", "Healthcare", ("unitedhealth",), 540_000_000_000, 2_200_000_000),
    EquityInfo("JNJ", "Johnson & Johnson", "Healthcare", ("johnson & johnson", "johnson and johnson"), 380_000_000_000, 1_300_000_000),
    EquityInfo("ABBV", "AbbVie Inc.", "Healthcare", ("abbvie",), 330_000_000_000, 1_100_000_000),
    EquityInfo("MRK", "Merck & Co.", "Healthcare", ("merck",), 260_000_000_000, 1_100_000_000),
    EquityInfo("PFE", "Pfizer Inc.", "Healthcare", ("pfizer",), 155_000_000_000, 1_000_000_000),
    EquityInfo("TMO", "Thermo Fisher Scientific", "Healthcare", ("thermo fisher",), 210_000_000_000, 850_000_000),
    EquityInfo("AMGN", "Amgen Inc.", "Healthcare", ("amgen",), 165_000_000_000, 850_000_000),
    EquityInfo("GILD", "Gilead Sciences", "Healthcare", ("gilead",), 115_000_000_000, 700_000_000),
    EquityInfo("VRTX", "Vertex Pharmaceuticals", "Healthcare", ("vertex pharmaceuticals",), 120_000_000_000, 700_000_000),
    EquityInfo("REGN", "Regeneron Pharmaceuticals", "Healthcare", ("regeneron",), 90_000_000_000, 650_000_000),
    EquityInfo("MRNA", "Moderna Inc.", "Healthcare", ("moderna",), 25_000_000_000, 600_000_000),
    EquityInfo("ISRG", "Intuitive Surgical", "Healthcare", ("intuitive surgical",), 190_000_000_000, 900_000_000),
    EquityInfo("BMY", "Bristol-Myers Squibb", "Healthcare", ("bristol-myers", "bristol myers"), 115_000_000_000, 750_000_000),
    # Industrials
    EquityInfo("GE", "GE Aerospace", "Industrials", ("ge aerospace", "general electric"), 195_000_000_000, 1_100_000_000),
    EquityInfo("CAT", "Caterpillar Inc.", "Industrials", ("caterpillar",), 190_000_000_000, 1_000_000_000),
    EquityInfo("RTX", "RTX Corporation", "Industrials", ("rtx corp", "raytheon"), 165_000_000_000, 750_000_000),
    EquityInfo("HON", "Honeywell International", "Industrials", ("honeywell",), 150_000_000_000, 800_000_000),
    EquityInfo("UNP", "Union Pacific", "Industrials", ("union pacific",), 145_000_000_000, 700_000_000),
    EquityInfo("BA", "Boeing Company", "Industrials", ("boeing",), 115_000_000_000, 1_400_000_000),
    EquityInfo("LMT", "Lockheed Martin", "Industrials", ("lockheed martin", "lockheed"), 125_000_000_000, 750_000_000),
    EquityInfo("DE", "Deere & Company", "Industrials", ("deere & company", "john deere"), 120_000_000_000, 650_000_000),
    EquityInfo("UPS", "United Parcel Service", "Industrials", ("united parcel service",), 110_000_000_000, 700_000_000),
    EquityInfo("FDX", "FedEx Corporation", "Industrials", ("fedex",), 70_000_000_000, 600_000_000),
    EquityInfo("DAL", "Delta Air Lines", "Industrials", ("delta air lines",), 42_000_000_000, 600_000_000),
    EquityInfo("UAL", "United Airlines", "Industrials", ("united airlines",), 32_000_000_000, 650_000_000),
    # Energy
    EquityInfo("XOM", "Exxon Mobil", "Energy", ("exxon mobil", "exxonmobil", "exxon"), 520_000_000_000, 1_900_000_000),
    EquityInfo("CVX", "Chevron Corporation", "Energy", ("chevron",), 285_000_000_000, 1_200_000_000),
    EquityInfo("COP", "ConocoPhillips", "Energy", ("conocophillips",), 130_000_000_000, 750_000_000),
    EquityInfo("SLB", "Schlumberger (SLB)", "Energy", ("schlumberger",), 65_000_000_000, 550_000_000),
    EquityInfo("OXY", "Occidental Petroleum", "Energy", ("occidental petroleum",), 50_000_000_000, 500_000_000),
    # Materials, Utilities, Real Estate & Macro ETFs
    EquityInfo("LIN", "Linde plc", "Materials", ("linde",), 220_000_000_000, 800_000_000),
    EquityInfo("FCX", "Freeport-McMoRan", "Materials", ("freeport-mcmoran", "freeport"), 65_000_000_000, 700_000_000),
    EquityInfo("NEM", "Newmont Corporation", "Materials", ("newmont",), 55_000_000_000, 650_000_000),
    EquityInfo("NEE", "NextEra Energy", "Utilities", ("nextera energy", "nextera"), 160_000_000_000, 750_000_000),
    EquityInfo("CEG", "Constellation Energy", "Utilities", ("constellation energy",), 80_000_000_000, 850_000_000),
    EquityInfo("VST", "Vistra Corp.", "Utilities", ("vistra",), 52_000_000_000, 800_000_000),
    EquityInfo("AMT", "American Tower", "Real Estate", ("american tower",), 100_000_000_000, 550_000_000),
    EquityInfo("PLD", "Prologis Inc.", "Real Estate", ("prologis",), 110_000_000_000, 550_000_000),
    # Broad Liquid Sector / Index ETFs (for Macroeconomic / Fed catalysts)
    EquityInfo("SPY", "SPDR S&P 500 ETF", "Broad Market", ("s&p 500",), 600_000_000_000, 35_000_000_000),
    EquityInfo("QQQ", "Invesco QQQ Trust", "Technology", ("nasdaq 100", "nasdaq-100"), 310_000_000_000, 18_000_000_000),
    EquityInfo("XLF", "Financial Select Sector SPDR", "Financials", ("financial sector",), 50_000_000_000, 2_000_000_000),
    EquityInfo("XLE", "Energy Select Sector SPDR", "Energy", ("energy sector",), 40_000_000_000, 1_800_000_000),
    EquityInfo("XLV", "Health Care Select Sector SPDR", "Healthcare", ("healthcare sector",), 42_000_000_000, 1_400_000_000),
)

UNIVERSE_BY_SYMBOL: dict[str, EquityInfo] = {e.symbol: e for e in LIQUID_US_UNIVERSE}

# Short/ambiguous symbols that MUST ONLY match via explicit exchange/cashtag syntax ($NOW, NASDAQ: NOW)
AMBIGUOUS_SYMBOLS: frozenset[str] = frozenset(
    {"A", "C", "F", "T", "V", "NOW", "LOW", "COST", "CAT", "ARM", "DE", "GE", "BA", "MU", "MA", "HD", "PG", "KO", "GS", "MS", "GM", "LIN"}
)

_EXPLICIT_TICKER_RE = re.compile(
    r"(?:\$([A-Z]{1,5})\b|\((?:NYSE|NASDAQ|Nasdaq|AMEX)\s*:\s*([A-Z]{1,5})\))"
)


def lookup_equity(symbol: str) -> EquityInfo | None:
    return UNIVERSE_BY_SYMBOL.get(symbol.strip().upper())


def extract_tickers_from_text(
    headline: str,
    summary: str = "",
    supplied_tickers: list[str] | None = None,
) -> list[str]:
    """Extract verified liquid US tickers from explicit tags and company names.

    Avoids matching plain English words against ambiguous ticker symbols.
    """
    found: list[str] = []
    seen: set[str] = set()

    def _add(sym: str) -> None:
        up = sym.strip().upper()
        if up in UNIVERSE_BY_SYMBOL and up not in seen:
            seen.add(up)
            found.append(up)

    # 1. Explicit tickers supplied by structured feed (e.g. Alpaca News API)
    for raw in supplied_tickers or []:
        _add(raw)

    combined = f"{headline} {summary}"
    # 2. Cashtags ($NVDA) or exchange qualifiers ((NASDAQ: MSFT))
    for match in _EXPLICIT_TICKER_RE.finditer(combined):
        sym = match.group(1) or match.group(2)
        if sym:
            _add(sym)

    # 3. Unambiguous all-caps 3-5 letter symbols in headline only
    for token in re.findall(r"\b([A-Z]{3,5})\b", headline):
        if token in UNIVERSE_BY_SYMBOL and token not in AMBIGUOUS_SYMBOLS:
            _add(token)

    # 4. Company name & alias word-boundary matching across headline + summary
    lower_text = combined.lower()
    for eq in LIQUID_US_UNIVERSE:
        if eq.symbol in seen:
            continue
        for alias in eq.aliases:
            if re.search(rf"\b{re.escape(alias)}\b", lower_text):
                _add(eq.symbol)
                break

    return found
