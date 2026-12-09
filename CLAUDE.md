# CLAUDE.md — Engineering Orientation for Claude Code

This file gives Claude Code (and human engineers) immediate, exact context on Anchorline Capital's architecture, commands, and non-negotiable safety invariants.

## Non-Negotiable Safety Invariants (NEVER VIOLATE)

1. **PAPER TRADING ONLY:** `ALPACA_BASE_URL` MUST remain `https://paper-api.alpaca.markets`. `assert_paper_trading_only()` checks both URL host AND Alpaca `account_number` prefix (`PA*`). Never relax or bypass this guard.
2. **NO LLM OVERRIDE OF RISK:** `anchorline/risk/manager.py` (`RiskManager`) is 100% deterministic Python using `Decimal` and integer cents. Never let an LLM output skip or override `RiskManager.evaluate_order()` or `evaluate_mandatory_exits()`.
3. **ZERO FLOAT DRIFT ON MONEY:** All USD balances, notionals, prices, and P&L are stored in integer cents (`BigInteger`) and computed via `anchorline/domain/money.py` with `ROUND_DOWN` share sizing.
4. **VERIFIED NEWS LINKS ONLY:** Every BUY entry must have `all_supporting_urls_verified == True` (real HTTP 200 check) and a >= 80-character written rationale.
5. **THREE-TRADING-DAY MAX HOLD (INCLUSIVE):** `compute_max_exit_date()` uses inclusive NYSE trading days (`Mon entry -> Wed EOD mandatory exit`, clamped to `PILOT_END_DATE = 2026-12-18`), satisfying both inclusive and elapsed grading interpretations.
6. **STRICT FAMILY ISOLATION:** `/api/dashboards/family` exposes `FAM-01` as the representative pilot view; all other 13 families require a valid `X-Family-Token` matching `access_token_hash`, and responses must NEVER include other families or Karthik's internal operating costs.
7. **NO FABRICATED METRICS:** Never display mock/fake trades as live Alpaca paper trades. Any dry-run/backtest record must be explicitly tagged `data_source = "SIMULATION"`.

## Repository Layout

- `backend/anchorline/config/` — `settings.py` (paper-only env guard) & `pilot_rules.py` (dynamic Karthik rules + immutable safety bounds).
- `backend/anchorline/domain/` — `money.py`, `calendar.py` (EST/EDT <-> IST + NYSE holidays), `schemas.py` (all 12-agent Pydantic v2 contracts).
- `backend/anchorline/db/` — `models.py` (16 normalized tables), `session.py` (Postgres/SQLite + distributed DB worker leases), `seed.py` (14 families, v1 config, 10 public sources).
- `backend/anchorline/risk/` — `manager.py` (Agent 9 deterministic risk engine + mandatory exits).
- `backend/anchorline/execution/` — `alpaca_client.py` (Agent 10 idempotent Alpaca Paper REST client).
- `backend/anchorline/audit/` — `ledger.py` (Agent 12 SHA-256 hash-chained ledger) & `costs.py` (LLM + daily infra cost tracker).
- `backend/anchorline/api/` — `main.py` (FastAPI app).
- `backend/anchorline/agents/`, `news/`, `learning/`, `email_automation/`, `scheduler/` — Milestones 2–4 modules (all complete).
- `frontend/` — Next.js 15 institutional 3-audience dashboard (Milestone 5, complete; `src/lib/server-data.ts` reads `ANCHORLINE_API_URL` or `DATABASE_URL` directly).
- `deploy/github-workflows/` — `ci`, `autonomous-tick`, `daily-report` YAMLs; move to `.github/workflows/` once `gh auth refresh -s workflow` is done.

## Status

- **Milestones 1–5 complete** (see CHANGELOG.md): 44/44 pytest, 0 ruff errors, frontend `tsc` + `next build` clean, live at https://anchorline-capital.vercel.app (scope `ysl16`).
- **Milestone 6 (live activation) in progress:** connect prod Postgres, Alpaca paper keys, Gmail App Password, LLM key (local `.env`, Vercel env, GitHub Secrets); `init-db`, `verify-alpaca`, paper-order dry-run, email round-trip; enable cron workflows; purge all `SIMULATION` rows from prod before Dec 14.
- CLI: `.venv/Scripts/python.exe -m anchorline.cli [init-db|simulate|verify-alpaca|tick|poll-email|send-daily-report]`.

## Verification Commands

```bash
# Backend tests + lint (Windows)
cd backend
.venv/Scripts/python.exe -m pytest -v
.venv/Scripts/ruff.exe check anchorline tests

# Start API locally
.venv/Scripts/python.exe -m uvicorn anchorline.api.main:app --reload --port 8000
```

## Key Assignment Authority

Primary source of truth: `C:\Users\sison\Downloads\ai end term 2.pdf` (summarized verbatim in `REQUIREMENTS.md`).
- Pilot window: **December 14–18, 2026** (Submission deadline: **December 13, 2026 EoD**).
- Karthik email endpoint (reports TO & condition changes FROM): **`squad_1@pg27.mesaschool.co`**.
