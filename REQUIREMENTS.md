# REQUIREMENTS.md — Assignment Specification & Traceability Matrix

**Primary Authority:** *AI with Mihirr Sose — Term 2 End-Term Build: Anchorline Capital* (`ai end term 2.pdf`).
Whenever prompt guidance and the PDF could conflict, the PDF governs and is explicitly noted below.

## 1. Complete Requirement Breakdown (From Official PDF)

| ID | Category | Requirement (Verbatim / Exact Meaning from PDF) | Enforcement Mechanism |
|---|---|---|---|
| **REQ-01** | Broker & Capital | $100,000 practice portfolio in a free Alpaca **paper-trading** account. **Never** open/use a live trading account or real money. | `Settings` & `assert_paper_trading_only()` lock host to `paper-api.alpaca.markets` and require `PA*` account prefix. |
| **REQ-02** | Pilot Window | Runs on every US trading day from **14 to 18 December 2026** (5 US trading days; 09:30–16:00 EST / 20:00–02:30 IST). | `calendar.py` (`America/New_York` + `Asia/Kolkata`, NYSE holidays) + Alpaca `/v2/clock`. |
| **REQ-03** | Full Autonomy | Works entirely on its own without an analyst or human pressing buttons during US market hours (India night). | Scheduled autonomous worker (GitHub Actions cron + optional APScheduler/Render) with DB lease locks & restart recovery. |
| **REQ-04** | Objective | Grow the initial $100,000 by as much as possible while protecting against single-decision catastrophe. | Multi-agent event-driven investment engine + deterministic Risk Manager + dynamic stop/take-profit/trailing exits. |
| **REQ-05** | News Origination | Every position MUST be opened because of a **specific news event** (company announcements, SEC filings, economic/macro news). | `RiskManager` rejects any BUY lacking `news_event_id`, verified HTTP-200 URL, and >=80-char written rationale. |
| **REQ-06** | Max Holding Period | Every position MUST be **sold within three trading days**. | `compute_max_exit_date()` enforces inclusive 3 trading days (`Mon -> Wed EOD`), clamped to Dec 18 pilot closeout. |
| **REQ-07** | Concentration Limit | **No single stock may be more than 10% of the portfolio.** | `RiskManager` enforces `<= max_position_pct` (10.0%) minus 0.35% slippage buffer with floor whole-share sizing. |
| **REQ-08** | Cash Discipline | **The account must never run out of cash.** | Long-only, zero-margin `RiskManager` enforces positive `min_cash_reserve_pct` (default 8%) minus pending buys. |
| **REQ-09** | Trade Count vs Selectivity | Target **at least 20 completed trades** by end of pilot, without forcing trades lacking a good reason (quiet days allowed). | Broad liquid US news/SEC scanning + event-calibrated 0.5–2.5d exits + strict conviction gate (`>= 68`); quiet days logged & reported. |
| **REQ-10** | Written Auditability & Live Links | Every trade needs a written reason someone can check later, including clickable news links. *"A link that does not open scores zero."* | `TradeThesisRow` stores structured bull/bear/rationale + HTTP-200 verified canonical public URLs (SEC EDGAR, Reuters, AP, PRNewswire, etc.). |
| **REQ-11** | Source Selection & Post-Trade Learning | System chooses which public news/filings to follow, sets trust per source, and **learns after trades close** so poor sources count for less over time. | `NewsSourceRow` Bayesian Beta(alpha, beta) + return-weighted updates in `SourceLearningEventRow` with min-observation shrinkage. |
| **REQ-12** | Dynamic Condition Changes via Email | During the week, Karthik emails changes to pilot conditions from `squad_1@pg27.mesaschool.co`; other non-directive or external emails may also arrive. | IMAP poller filters sender, classifies (`CONDITION_CHANGE` / `INFORMATIONAL` / `UNAUTHORIZED`), validates against `HARD_SAFETY_BOUNDS`, versions `PilotConfigRow`, applies at effective time, and emails confirmation. |
| **REQ-13** | Daily Pre-Market Email Report | Each evening before US market opens (~19:15 IST / 08:45 EST), email `squad_1@pg27.mesaschool.co` what was bought/sold, why, earlier trade outcomes, or on a quiet day why nothing was done. | Pre-market email job with idempotent `report_trading_date` guard; includes clickable verified news links + quiet-day rejection summary. |
| **REQ-14** | Dashboard — Karthik | Full picture: every trade, written rationale, news links, positions, P&L, cash/exposure, agent decisions, risk alerts, source reliability, **daily running cost**, audit history. | `/api/dashboards/karthik` + Karthik Command View in Next.js dashboard. |
| **REQ-15** | Dashboard — Client Family Rep | View of **one representative family's share** of the 14-family portfolio (invested capital, value, returns, holdings, trade history, plain-English explanations), isolated from other 13 families. | `/api/dashboards/family` (`FAM-01` representative default; other 13 token-gated `HTTP 403`; zero leakage of other families or internal costs). |
| **REQ-16** | Dashboard — Mr Anand | High-level summary of overall portfolio performance (value, returns, curve, exposure, major wins/losses, risk compliance, plain-English AI brief). | `/api/dashboards/anand` + Executive Boardroom View in Next.js dashboard. |
| **REQ-17** | Submission Deliverables | Deadline: **13 Dec 2026 EoD**. Submit: (1) Live dashboard URL (`HTTP 200`), (2) Public GitHub repo, (3) Alpaca paper API key pair (in form), (4) System email address. | Vercel always-on production URL + public `sisonpiy-droid/anchorline-capital` repo + tested live dry-run. |

## 2. Prompt-vs-PDF Nuances Flagged & Resolved

1. **Long-Only Cash Discipline:** PDF says *"opened because of a specific news event, and sold within three trading days"* and *"never run out of cash"*. Short selling uses broker margin and can cause negative cash or margin calls. Resolution: **strictly long-only, cash-funded positions** (`long_only=True`, `allow_margin_leverage=False`).
2. **14 Client Families Allocation:** PDF specifies 14 families sharing the $100,000 pilot pool with 1 representative dashboard sufficient, without prescribing weights. Resolution: 14 Coimbatore families seeded with explicit pilot pool shares summing to exactly `10,000 bps` ($100,000.00 to the exact cent), `FAM-01` exposed as the representative view, and all other 13 families strictly token-isolated (`HTTP 403`).
3. **3-Trading-Day Ambiguity:** "Within three trading days" could be read inclusively (`Mon -> Wed`) or by elapsed days (`Mon -> Thu`). Resolution: enforce **inclusive 3-trading-day exit** (`Mon entry -> Wed EOD close`, clamped to Dec 18 pilot closeout), which strictly passes BOTH interpretations and increases safe capital turnover toward the 20-trade target.
4. **Zero-Cost Reliable Autonomy:** Vercel Hobby only permits once-daily crons. Resolution: pair **Vercel (always-warm Next.js dashboard)** + **Neon/Supabase Postgres (shared durable DB)** + **GitHub Actions scheduled workflows (every 10–15 min, free on public repos, 6-hour max runtime)** AND include `render.yaml` / `APScheduler` / `docker-compose.yml` for dedicated-server hosting if desired.

## 3. Requirement Traceability Matrix (RTM)

| Req ID | Code Module(s) | Database Table(s) | Automated Test(s) | Milestone & Status |
|---|---|---|---|---|
| REQ-01 | `config/settings.py`, `execution/alpaca_client.py`, `risk/manager.py` | `orders`, `positions`, `portfolio_snapshots` | `test_paper_only_guard.py` | **M1 — Implemented & Verified** |
| REQ-02 | `domain/calendar.py`, `scheduler/` | `scheduler_locks`, `portfolio_snapshots` | `test_money_and_calendar.py` | **M1 — Implemented & Verified** (Scheduler loop M4) |
| REQ-03 | `db/session.py` (leases), `scheduler/`, `.github/workflows/` | `scheduler_locks`, `agent_runs` | `test_restart_recovery_and_locks.py` | M1 Leases Done; Full Loop M4 |
| REQ-04 | `agents/`, `risk/manager.py` | `trade_theses`, `positions`, `portfolio_snapshots` | `test_risk_manager.py`, M2/M3 sims | M1 Risk Done; Agents M2 |
| REQ-05 | `news/`, `risk/manager.py` | `news_events`, `trade_theses`, `risk_checks` | `test_risk_manager.py`, M2 verifier tests | M1 Guard Done; Harvesters M2 |
| REQ-06 | `domain/calendar.py`, `risk/manager.py` | `positions`, `orders` | `test_money_and_calendar.py`, `test_risk_manager.py` | **M1 — Implemented & Verified** |
| REQ-07 | `domain/money.py`, `risk/manager.py` | `risk_checks`, `orders`, `positions` | `test_money_and_calendar.py`, `test_risk_manager.py` | **M1 — Implemented & Verified** |
| REQ-08 | `risk/manager.py`, `config/pilot_rules.py` | `risk_checks`, `portfolio_snapshots` | `test_risk_manager.py`, `test_pilot_config_and_audit.py` | **M1 — Implemented & Verified** |
| REQ-09 | `agents/`, `news/`, `risk/manager.py` | `positions`, `trade_theses`, `email_messages` | M2/M3 multi-day simulation tests | M2–M3 |
| REQ-10 | `news/` (HTTP verifier), `audit/ledger.py`, `api/main.py` | `news_events`, `trade_theses`, `audit_logs` | `test_risk_manager.py`, `test_pilot_config_and_audit.py` | M1 Schema/Ledger Done; URL Verifier M2 |
| REQ-11 | `learning/`, `db/seed.py` | `news_sources`, `source_learning_events` | M3 learning convergence tests | M1 Schema/Seed Done; Engine M3 |
| REQ-12 | `config/pilot_rules.py`, `email_automation/` | `pilot_configs`, `email_messages`, `audit_logs` | `test_pilot_config_and_audit.py`, M4 email tests | M1 Rule Validator Done; IMAP/Parser M4 |
| REQ-13 | `email_automation/`, `scheduler/` | `email_messages`, `positions`, `operating_costs` | M4 daily & quiet-day report tests | M4 |
| REQ-14 | `api/main.py`, `audit/costs.py`, `frontend/` | All Karthik tables | `test_api_health_and_roles.py`, M5 UI checks | M1 API Done; M5 Frontend |
| REQ-15 | `api/main.py`, `db/seed.py`, `frontend/` | `client_families`, `positions`, `portfolio_snapshots` | `test_api_health_and_roles.py`, `test_money_and_calendar.py` | M1 API & Isolation Done; M5 Frontend |
| REQ-16 | `api/main.py`, `frontend/` | `portfolio_snapshots`, `positions`, `pilot_configs` | `test_api_health_and_roles.py`, M5 UI checks | M1 API Done; M5 Frontend |
| REQ-17 | `DEPLOYMENT.md`, Vercel + GitHub + Live Paper Dry-Run | Production PostgreSQL | M6 live end-to-end verification | M5–M6 |
