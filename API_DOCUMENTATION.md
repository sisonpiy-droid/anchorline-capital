# API_DOCUMENTATION.md — Anchorline Capital REST API

Base URL (Local Dev): `http://127.0.0.1:8000`
Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

## Implemented Endpoints (Milestone 1)

### `GET /api/health`
Returns live system readiness, paper-only broker assertion, integration status (`alpaca_paper_configured`, `email_configured`, `llm_configured`), NYSE/IST market clock, active pilot config version, seeded counts, and cryptographic audit-chain integrity.

### `GET /api/pilot/rules`
Returns:
- `active`: Current `PilotRules` JSON (single-stock cap, cash reserve floor, max holding days, blocked/allowed tickers & sectors, halt status, reporting schedule).
- `immutable_safety_flags`: Permanently locked flags (`paper_trading_only: true`, `allow_margin_leverage: false`, `require_verified_news_link: true`, `require_written_rationale: true`).
- `hard_safety_bounds`: Min/max bounds enforced on any email condition change.
- `history`: Chronological list of versioned rule changes with before/after diffs.

### `GET /api/audit/verify`
Recomputes the SHA-256 hash chain across every row in `audit_logs` and returns `{ "verified": true, "entry_count": N }`.

### `GET /api/dashboards/karthik`
**Audience:** Karthik — Investment Head.
Returns full institutional picture:
- `portfolio` (equity, cash, invested, unrealized/realized/daily P&L, exposure, compliance status)
- `active_rules`
- `positions_and_trades` (every position & closed trade with `written_rationale`, `supporting_links`, `composite_conviction`, entry/exit dates, `trading_days_held`, `exit_reason`)
- `sources` (all monitored public sources with dynamic Bayesian `credibility_score`, wins/losses, status)
- `risk_checks` (every approval and rejection with rule-level codes)
- `daily_operating_costs` (exact daily LLM token + fixed hosting/infra USD cost breakdown)
- `recent_emails` (outbound reports + inbound Karthik instructions & applied config versions)
- `audit_trail` (latest hash-chained compliance entries)

### `GET /api/dashboards/anand`
**Audience:** Mr Anand — Owner.
Returns high-level boardroom summary:
- `summary` (portfolio value, initial capital, total return $ and %, cash vs. invested exposure, completed trades vs. 20-trade target)
- `risk_indicators` (paper lock, 10% cap compliance, cash-positive flag, 3-day hold rule, halt state)
- `major_wins` & `major_losses` (top 3 closed winners and losers)
- `performance_series` (equity & cash time series)
- `plain_english_brief`

### `GET /api/dashboards/family`
**Audience:** Client Family Representative (1 of 14 Coimbatore families).
- Query param: `family_code` (defaults to `FAM-01`, the representative pilot family).
- Header: `X-Family-Token` (required with matching private token for `FAM-02`..`FAM-14`; returns **`HTTP 403 Forbidden`** if missing or invalid).
- **Strict isolation guarantee:** Returns ONLY the scoped family's pro-rata capital, value, returns, holdings, trade history, and plain-English trade explanations. Never returns other families' names/balances or Karthik's internal AI cost/risk-admin data.

## Planned Endpoints (Milestones 2–4)

- `POST /api/pipeline/run-cycle` — Authenticated autonomous news-to-trade & exit monitoring tick (`X-Cron-Secret`).
- `POST /api/pipeline/simulate` — Runs an isolated realistic multi-day simulation tagged `data_source="SIMULATION"`.
- `POST /api/email/poll` — Polls Gmail IMAP for Karthik condition changes, applies validated diffs, sends confirmation.
- `POST /api/email/send-daily-report` — Sends idempotent pre-market daily/quiet-day email report to `squad_1@pg27.mesaschool.co`.
- `GET /api/trades/{position_id}` — Full drill-down dossier (Bull/Bear debate, Quant breakdown, Agent trace waterfall, Risk checks, Orders, Learning impact).
- `GET /api/sources/{source_key}/history` — Source credibility evolution curve (`source_learning_events`).
