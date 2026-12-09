# CHANGELOG.md — Anchorline Capital Milestone Log

## [0.6.0-rc] — Milestone 6: Live activation hardening (2026-12-09)

### Fixed (found by running against live news / live LLM / repeated emails)
- Duplicate `agent_runs.trace_id` when two events in one cycle shared a ticker crashed the tick.
- `gemini-2.5-flash` is retired for new keys (HTTP 404), so every agent silently ran deterministic. Default is now `gemini-3.5-flash` with fallback to `gemini-3.5-flash-lite` / `gemini-flash-latest`.
- A second condition-change email while a future-dated config existed collided on `pilot_configs.version`; changes now stack on the newest version.
- Scheduler and daily report now do nothing but inbox polling outside Dec 14-18.
- Workflow secret-check step ran in a nonexistent `backend/` dir before checkout.
- `/api/health` no longer hardcodes `audit_chain_verified: true`; the runner verifies the SHA-256 chain each tick and the dashboard reports that.
- Candidates are ranked by catalyst type before evaluation (12 per tick).

## [0.5.0] — Milestone 5: Institutional 3-Audience Next.js 15 Dashboard & Production Deploy (2026-12-08)

### Completed & Verified
- Built institutional Next.js 15.5.29 App Router + TypeScript + Tailwind CSS v4 frontend (`frontend/`) with warm family-office editorial typography (`Newsreader` + `Inter` + `JetBrains Mono` tabular figures loaded via `<link>` for Vercel Linux compatibility).
- Implemented resilient dual-source server data layer (`frontend/src/lib/server-data.ts`): queries FastAPI backend via `ANCHORLINE_API_URL` OR shared PostgreSQL directly via `DATABASE_URL` (`pg.Pool` with TLS normalization & max pool 5) with honest pre-pilot fallback (zero fabricated trades).
- Built all three role-scoped views & direct routes (`/`, `/karthik`, `/family`, `/anand`):
  - **Karthik's Command Desk:** 6 KPI tiles, filterable Trades & Theses ledger, click-through **Auditable Trade Dossier Drawer** (written rationale, clickable HTTP-200 links, Bull vs Bear debate, deterministic Risk Manager checklist, multi-agent waterfall), Bayesian Source Credibility table, Risk Vetoes & Active Rules panel, Daily AI + Infra Operating Costs, Email Log, and SHA-256 Audit Trail.
  - **Client Family Representative Portal (`FAM-01`):** Pro-rata share capital, current value, cash/equities split, holdings, plain-English trade explanations, and interactive Privacy Isolation Verifier (`HTTP 403` for unauthorized `FAM-02`–`FAM-14`).
  - **Mr Anand's Boardroom Brief:** Hero equity & returns, responsive interactive SVG Equity Curve chart, cash/exposure bar, 4 Committee Safeguards compliance cards, Major Wins & Major Losses, and plain-English AI performance brief.
- Verified with `ruff check` (0 errors), `pytest -v` (44/44 passing), `tsc --noEmit` (0 errors), `next build` (0 errors), live HTTP probes (`200` on all views/APIs, `403` on unauthorized family), and headless Chromium visual inspection across all 3 views + trade dossier drawer.

## [0.4.0] — Milestone 4: Email Automation, Dynamic Conditions & Autonomous Scheduler (2026-12-08)

### Completed & Verified
- Implemented Gmail SSL SMTP/IMAP email transport + quoted-reply stripper (`anchorline/email_automation/transport.py`) with `InMemoryEmailTransport` test double.
- Implemented Karthik Email Condition Processor (`anchorline/email_automation/processor.py`) with strict `parseaddr` sender authentication (`squad_1@pg27.mesaschool.co`), `CONDITION_CHANGE`/`INFORMATIONAL`/`UNAUTHORIZED` classification, hybrid LLM + keyless deterministic NLP extractor (position cap, cash reserve, holding days, stop/take-profit, halts, sector/ticker/source blocks, effective-from scheduling), `HARD_SAFETY_BOUNDS` validation, versioned `PilotConfigRow` updates, and automated HTML/plain-text confirmation replies.
- Implemented Pre-Market Daily & Quiet-Day Email Reporter (`anchorline/email_automation/reporter.py`) with idempotent per-trading-day deduplication, clickable verified news links, closed-trade P&L/source-learning outcomes, explicit quiet-day rejection explanations, and daily AI/infra cost telemetry.
- Implemented lease-locked `AutonomousPilotRunner` (`anchorline/scheduler/runner.py`), operational CLI (`anchorline/cli.py`), authenticated `/api/ops/tick` and `/api/ops/simulate` endpoints, GitHub Actions autonomous workflows (`ci.yml`, `autonomous-tick.yml`, `daily-report.yml`), `backend/Dockerfile`, `docker-compose.yml`, and `render.yaml`.
- Verified **44/44 pytest tests** and **0 ruff lint errors**.

## [0.3.0] — Milestone 3: Bayesian Source Learning, Execution Lifecycle & 5-Day Simulation (2026-12-08)

### Completed & Verified
- Implemented Agent 11 Performance & Bayesian Source Learning Engine (`anchorline/learning/engine.py`) with Beta-Binomial shrinkage priors, asymmetric `1.25x` downside loss penalties, small-sample damping, automatic `PROBATION`/`BLOCKED` source transitions, bounded `[0.80, 1.15]` event-category multipliers wired back into Agent 7, and comprehensive performance analytics.
- Implemented `ExecutionLifecycleEngine` (`anchorline/execution/lifecycle.py`) connecting Agents 9–12: broker-authoritative `PortfolioState` reconciliation, idempotent BUY execution, continuous mark-to-market monitoring, mandatory exits (3-day hold, pilot-end closeout, stop-loss, take-profit, trailing stop, dynamic Karthik policy liquidation), immediate post-close learning triggers, and timestamped `PortfolioSnapshotRow` compliance logging.
- Implemented explicit `data_source="SIMULATION"` 5-day pilot harness (`anchorline/execution/simulator.py`), verified across Dec 14–18, 2026: **23 completed trades**, **0 open at end**, **$105,671.54 final equity**, **$53,230.46 min cash**, **9.41% max single-stock exposure**, **<=3 days held**, Day 3 Karthik Energy block enforced, Bayesian `yahoo_finance` credibility down-weighted `0.6200 -> 0.4030`, and verified SHA-256 audit chain.
- Added `/api/learning/analytics` and `/api/sources/{source_key}/history` endpoints.
- Verified **39/39 pytest tests** and **0 ruff lint errors**.

## [0.2.0] — Milestone 2: Live News Harvesters, Market Intelligence & Multi-Agent Engine (2026-12-08)

### Completed & Verified
- Implemented liquid US equity universe & safe company/ticker extractor (`anchorline/news/universe.py`) covering 110+ large/mid-cap tickers across all 11 GICS sectors while blocking English-word false positives (`NOW`, `LOW`, `COST`, `ALL`, `CAT`).
- Implemented Agent 1 News Discovery (`anchorline/news/harvester.py`) supporting 12 verified public feeds (SEC EDGAR 8-K & Form 4, Alpaca/Benzinga Wire, PR Newswire, GlobeNewswire, Business Wire, Nasdaq Earnings, Reuters, CNBC, Yahoo Finance, Federal Reserve, FDA) with live-verified HTTP 200 reachability.
- Implemented Agent 2 News Verification (`anchorline/news/verifier.py`) with SHA-256 + Jaccard deduplication, freshness decay, rumor/clickbait filtering, 10-category event taxonomy, SSRF/paywall blocking, and live HTTP-200 URL verification (`UrlVerifier`).
- Implemented dual-provider `LLMGateway` (`anchorline/agents/llm_gateway.py`: OpenRouter → Gemini Direct → Deterministic Fallback) with real token/micro-USD cost capture into `CostTracker`.
- Implemented Agent 4 Market Intelligence (`anchorline/agents/market_intel.py`: Alpaca Data v2 + Yahoo Finance public chart fallback) with tape confirmation scoring, exhausted-chase penalty, and falling-knife guard.
- Implemented Agents 3, 5, 6, 7, 8 (`anchorline/agents/research_and_decision.py`): Fundamental Impact, Adversarial Bull/Bear Debate, explainable 8-factor Quantitative Scoring, and conviction/volatility-tiered Portfolio Manager with auditable written rationales.
- Implemented central `InvestmentPipelineOrchestrator` (`anchorline/agents/pipeline.py`) orchestrating Agents 1 → 9 with full relational persistence (`news_events`, `agent_runs`, `agent_decisions`, `trade_theses`, `risk_checks`, `audit_logs`) and in-tick cash/symbol reservation.
- Added `/api/pipeline/runs`, `/api/news/events`, and `/api/trades/{position_id}` FastAPI endpoints.
- Verified **37/37 pytest tests**, **0 ruff lint issues**, and live public-feed + live quote smoke checks.

## [0.1.0] — Milestone 1: Foundation, Schema, Deterministic Risk & API Baseline (2026-12-08)

### Completed & Verified
- Extracted full official PDF specification (`ai end term 2.pdf`) into `REQUIREMENTS.md` with Requirement Traceability Matrix (REQ-01 through REQ-17) and flagged prompt-vs-PDF nuances.
- Authored full Claude-Code-ready documentation suite (`README.md`, `CLAUDE.md`, `SYSTEM_ARCHITECTURE.md`, `REQUIREMENTS.md`, `AGENTS.md`, `DATABASE_SCHEMA.md`, `API_DOCUMENTATION.md`, `TESTING.md`, `DEPLOYMENT.md`, `CHANGELOG.md`).
- Implemented strict PAPER-ONLY runtime settings (`anchorline/config/settings.py`) and `AlpacaPaperClient` (`anchorline/execution/alpaca_client.py`) blocking non-paper endpoints and non-`PA` account prefixes, with `client_order_id` idempotency.
- Implemented dynamic versioned `PilotRules` + immutable `HARD_SAFETY_BOUNDS` (`anchorline/config/pilot_rules.py`).
- Implemented exact integer-cent & Decimal financial math (`anchorline/domain/money.py`) and NYSE/IST trading calendar (`anchorline/domain/calendar.py`) with 2025–2027 holidays, early closes, and inclusive 3-trading-day exit deadline math.
- Implemented all 16 normalized SQLAlchemy 2.0 tables (`anchorline/db/models.py`), Postgres/SQLite engine + distributed DB worker lease locks (`anchorline/db/session.py`), and idempotent seeder (`anchorline/db/seed.py`: 14 Coimbatore client families summing to $100,000.00, v1 rules, 10 public news/filing sources).
- Implemented Agent 9 Deterministic Risk Manager (`anchorline/risk/manager.py`) with final veto authority and mandatory exit evaluator (3-day hold, pilot-end closeout, stop-loss, take-profit, trailing stop, dynamic policy liquidation).
- Implemented Agent 12 SHA-256 Hash-Chained Audit Ledger (`anchorline/audit/ledger.py`) and Daily AI/Infra Operating Cost Tracker (`anchorline/audit/costs.py`).
- Implemented FastAPI baseline (`anchorline/api/main.py`) with `/api/health`, `/api/pilot/rules`, `/api/audit/verify`, and role-scoped `/api/dashboards/karthik`, `/api/dashboards/anand`, and strictly isolated `/api/dashboards/family`.
- Verified **26/26 automated pytest tests passing**.

### Unfinished Work (Upcoming Milestones)
- **Milestone 2:** Public News & SEC EDGAR harvesters, HTTP-200 URL verifier, Market Intelligence adapter, and Agents 1–8 investment decision pipeline + LLM gateway with deterministic fallback.
- **Milestone 3:** Agent 11 Bayesian Source Credibility & Signal-Weight Learning Engine + Alpaca Paper order execution/reconciliation lifecycle + 5-day realistic simulation harness.
- **Milestone 4:** Gmail SMTP/IMAP Email Automation (pre-market daily/quiet-day reports + Karthik condition-change parser/applier/confirmation) + Autonomous Scheduler & GitHub Actions workflows.
- **Milestone 5:** Next.js 15 3-Audience Institutional Dashboard (Karthik, Representative Family, Mr Anand) + Vercel + Postgres deployment.
- **Milestone 6:** Live Alpaca paper dry-run, live email round-trip verification, adversarial QA, and Dec 13 submission audit.
