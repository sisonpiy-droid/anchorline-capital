# SYSTEM_ARCHITECTURE.md — Anchorline Capital

## 1. Architectural Philosophy

Anchorline Capital strictly separates **probabilistic reasoning (LLM-assisted where valuable)** from **deterministic control (pure Python math, risk vetoes, broker execution, accounting, and audit logging)**:

- **LLMs NEVER place orders, calculate share quantities, or override risk rules.**
- Every inter-agent handoff passes validated Pydantic v2 schemas (`backend/anchorline/domain/schemas.py`).
- Every monetary calculation uses integer cents (`BigInteger`) and `Decimal` with `ROUND_DOWN` sizing (`backend/anchorline/domain/money.py`).
- Every external dependency degrades safely: if LLM API keys are absent or rate-limited, the structured deterministic quantitative & rule-based reasoning path continues operating with honest `DETERMINISTIC_FALLBACK` telemetry and `$0.00` LLM cost.

## 2. System & Multi-Agent Interaction Diagram

```text
                       +-------------------------------------------+
                       |      EXTERNAL PUBLIC DATA & BROKER        |
                       |  SEC EDGAR 8-K/4 · Alpaca News · Reuters  |
                       |  PRNewswire · GlobeNewswire · CNBC · FDA  |
                       |  Alpaca Data Quotes · Gmail IMAP/SMTP     |
                       +---------------------+---------------------+
                                             |
                                             v
+-----------------------------------------------------------------------------------------+
|                         AUTONOMOUS ORCHESTRATION LAYER                                  |
|    GitHub Actions Cron (10-15m) + Optional APScheduler | Distributed DB Lease Lock      |
|    NYSE Calendar (America/New_York <-> Asia/Kolkata)   | Crash-Safe Restart Recovery    |
+-----+--------------------------------------+--------------------------------------+-----+
      |                                      |                                      |
      | (Every 10m, 24/7)                    | (During US Market Hours / Pre-Open)  | (08:45 ET / 19:15 IST)
      v                                      v                                      v
+---------------------------+  +----------------------------------------+  +----------------------+
| EMAIL INTELLIGENCE MODULE |  |      12-AGENT INVESTMENT PIPELINE      |  | DAILY REPORT ENGINE  |
| - Poll Gmail IMAP         |  |                                        |  | - Yesterday's trades |
| - Verify sender == Karthik|  |  [1] News Discovery Agent (Code)       |  | - Verified news URLs |
| - Ignore noise/spam/other |  |       |                                |  | - Earlier outcomes   |
| - Extract rule patch      |  |       v                                |  | - Quiet-day reasons  |
| - Validate HARD_BOUNDS    |  |  [2] News Verification & HTTP-200 Link |  | - Daily AI/Infra cost|
| - Version PilotConfig     |  |      Credibility Check (Code)          |  | - Send via SMTP to   |
| - Reply confirmation SMTP |  |       |                                |  |   squad_1@pg27...    |
+-------------+-------------+  |       +-------------------+            |  +----------------------+
              |                |       v                   v            |
              |                |  [3] Fundamental     [4] Market        |
              |                |      Impact Agent        Intelligence  |
              |                |      (LLM+Rules)         Agent (Code)  |
              |                |       |                   |            |
              |                |       +---------+---------+            |
              |                |                 v                      |
              |                |       +-------------------+            |
              |                |       v                   v            |
              |                |  [5] Bull Case      [6] Bear Case      |
              |                |      Agent (LLM)        Agent (LLM)    |
              |                |       |                   |            |
              |                |       +---------+---------+            |
              |                |                 v                      |
              |                |  [7] Quantitative Scoring Agent (Code) |
              |                |                 |                      |
              |                |                 v                      |
              |                |  [8] Portfolio Manager Agent (Code)    |
              |                |                 |                      |
              |                |                 v  (FINAL VETO)        |
              +--------------->|  [9] DETERMINISTIC RISK MANAGER (Code) |
                               |      - Paper-only URL + PA* check      |
                               |      - <= 10% stock cap + floor qty    |
                               |      - >= 8% cash floor / zero margin  |
                               |      - <= 3 trading day exit engine    |
                               |      - Dynamic Karthik email rules     |
                               |                 |                      |
                               |       +---------+---------+            |
                               |       | REJECT            | APPROVE    |
                               |       v                   v            |
                               |  Log Rejection    [10] Execution Agent |
                               |  (risk_checks)         Alpaca PAPER v2 |
                               |                        (idempotent)    |
                               |                           |            |
                               |                           v (On Close) |
                               |                   [11] Performance &   |
                               |                        Bayesian Source |
                               |                        Learning Agent  |
                               +---------------------------+------------+
                                                           |
                                                           v
                     +-----------------------------------------------------------+
                     |    [12] AUDIT & COMPLIANCE AGENT (SHA-256 Hash Chain)     |
                     |         + DAILY OPERATING COST LEDGER                     |
                     +-----------------------------+-----------------------------+
                                                   |
                                                   v
                     +-----------------------------------------------------------+
                     |    SHARED POSTGRESQL (NEON / SUPABASE) — 16 TABLES        |
                     |    (SQLite local dev/test parity via SQLAlchemy 2.0)      |
                     +-----------------------------+-----------------------------+
                                                   |
                           +-----------------------+-----------------------+
                           v                       v                       v
                 +-------------------+   +-------------------+   +-------------------+
                 | KARTHIK DASHBOARD |   | FAMILY REP VIEW   |   | MR ANAND SUMMARY  |
                 | Investment Head   |   | 1 of 14 Families  |   | Owner Boardroom   |
                 | Full audit, links |   | Pro-rata share    |   | Equity curve, P&L |
                 | sources & AI cost |   | Strict isolation  |   | Risk & AI brief   |
                 +-------------------+   +-------------------+   +-------------------+
```

## 3. News-to-Trade Investment Decision Framework

Every candidate trade traverses 11 deterministic-plus-reasoning gates:

1. **Discovery (Agent 1):** Polls SEC EDGAR Form 8-K / Form 4 Atom feeds, Alpaca/Benzinga news API, PR Newswire, GlobeNewswire, Reuters/CNBC/Yahoo Finance RSS, and Federal Reserve / FDA feeds across liquid US equities (`market_cap >= $2B`, `ADV >= $20M`).
2. **Verification & Link Integrity (Agent 2):** Deduplicates by normalized title+ticker+date hash, drops stale stories (`> 18h` for earnings/filings, `> 6h` for intraday wires), filters rumor/unconfirmed phrasing, classifies event category (`EARNINGS_SURPRISE`, `GUIDANCE_CHANGE`, `MERGER_ACQUISITION`, `REGULATORY_DECISION`, `PRODUCT_LAUNCH`, `MAJOR_CONTRACT`, `MANAGEMENT_CHANGE`, `MACROECONOMIC`, `ANALYST_ACTION`, `LEGAL_LITIGATION`), and **executes a live HTTP check confirming `200 OK` reachability** of the canonical public URL before proceeding.
3. **Fundamental Impact (Agent 3):** Evaluates directional effect on revenue, gross/operating margins, competitive moat, and catalyst durability (`INTRADAY` / `MULTI_DAY` / `STRUCTURAL`).
4. **Market Intelligence (Agent 4):** Fetches real Alpaca quote/bars/volume to check intraday price confirmation (avoiding exhausted +15% gap chases or falling knives), relative volume (`RVOL`), bid-ask spread (`bps`), ATR volatility, and SPY benchmark regime.
5. **Adversarial Bull / Bear Debate (Agents 5 & 6):** Produces structured opposing arguments (`headline_claim`, `key_points`, `key_risks`, `invalidation_trigger`) so no trade is approved on a single positive headline.
6. **Explainable Quantitative Scoring (Agent 7):** Computes an auditable 0–100 composite conviction score:
   - `20%` News Significance (event materiality + dollar magnitude)
   - `18%` Source Reliability (dynamic Bayesian credibility score from `news_sources`)
   - `14%` Expected Business Impact (Agent 3 output)
   - `14%` Market Confirmation (Agent 4 price/RVOL alignment, penalizing overextended moves)
   - `10%` Event Novelty (freshness + non-consensus surprise)
   - `10%` Risk/Reward Ratio (calibrated take-profit vs stop-loss asymmetry)
   - `8%` Liquidity Score (ADV + tight spread)
   - `6%` Volatility Fit (ATR within optimal 1–3 day catalyst band)
   - Plus Bear-Case Severity Penalty (`-0` to `-15` points) if Bear Agent flags severe thesis invalidators.
7. **Portfolio Manager (Agent 8):** Ranks opportunities above `min_conviction_score` (default `68.0`), sizes target allocation by conviction tier (`5.0%`–`9.5%` of equity, inversely scaled by volatility), checks sector diversification, and synthesizes the complete auditable written thesis.
8. **Deterministic Risk Manager (Agent 9):** Final non-overridable gate (see `AGENTS.md` & `risk/manager.py`).
9. **Alpaca Paper Execution (Agent 10):** Submits idempotent paper orders via `client_order_id`, polls fill status, handles partial fills/rejections, and reconciles positions against Alpaca `/v2/positions`.
10. **Position Lifecycle & Exit Engine:** Monitors open positions every tick for Stop-Loss (`-2.25%`), Take-Profit (`+3.75%`), Trailing Stop (`-1.25%` after `+2.0%` gain), Policy Liquidation (Karthik email), and mandatory 3-trading-day / pilot-end closeouts.
11. **Post-Trade Bayesian Learning (Agent 11):** Updates `news_sources` Beta(alpha, beta) parameters and category weights upon every trade close, recording every delta in `source_learning_events`.

## 4. Deployment Topologies (Zero-Cost & Dedicated Supported)

- **Primary Zero-Cost Production Topology:**
  - **Frontend Dashboard:** Next.js 15 App Router deployed on **Vercel** (`HTTP 200`, never sleeps, zero cold-start spin-down).
  - **Database:** **Neon or Supabase PostgreSQL** (shared durable relational store across dashboard & trading engine).
  - **Autonomous Worker:** **GitHub Actions** scheduled workflows (`autonomous-tick.yml` every 10–15m during US market hours + email checks; `daily-report.yml` pre-market safety net) running the exact Python `anchorline` package directly against Postgres, Alpaca Paper, and Gmail.
- **Alternative Dedicated Backend Topology:**
  - FastAPI + embedded `APScheduler` deployed via `render.yaml` or `docker-compose.yml` pointing to the same Postgres DB; distributed DB lease locks (`scheduler_locks`) guarantee zero duplicate execution even if both run simultaneously.
