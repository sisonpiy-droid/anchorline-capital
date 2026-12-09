# Anchorline Capital — Autonomous News-Driven AI Trading System

> **AI with Mihirr Sose — Term 2 End-Term Build**
> **ABSOLUTE RULE: PAPER TRADING ONLY.** Never connect a live Alpaca brokerage account or real money.

Anchorline Capital is a Coimbatore family office managing the savings of 14 client families. This repository implements a production-grade, fully autonomous multi-agent paper-trading system operating a **$100,000 Alpaca Paper** US equities portfolio during the **December 14–18, 2026** pilot window (NYSE regular hours: 09:30–16:00 EST / 20:00–02:30 IST).

## Key Capabilities

- **12-Agent Coordinated Pipeline:** News Discovery → Verification & HTTP Link Audit → Fundamental Impact → Market Intelligence → Bull/Bear Adversarial Debate → Quantitative Scoring → Portfolio Manager → **Deterministic Risk Manager (Final Veto)** → Alpaca Paper Execution → Bayesian Post-Trade Source Learning → SHA-256 Hash-Chained Audit Ledger.
- **Hard Deterministic Risk Controls (Zero LLM Override):**
  - Strictly enforces `https://paper-api.alpaca.markets` and Alpaca `PA*` paper account prefix.
  - Maximum 10% portfolio exposure per single stock (with 0.35% slippage buffer + floor whole-share sizing).
  - Positive cash reserve floor (default 8%); strictly long-only, zero margin, never runs out of cash.
  - Three-trading-day inclusive maximum holding period (`Mon entry -> Wed EOD forced close`) + pilot-end orderly closeout.
  - Idempotent order keys (`client_order_id`), distributed DB worker lease locks, and verified HTTP-200 news provenance on every entry.
- **Adaptive Source Credibility Engine:** Bayesian Beta-Binomial + return-weighted credibility scoring that down-weights news sources repeatedly causing losing trades, with full historical adjustment logs.
- **Email Automation & Dynamic Pilot Rules:** Sends pre-market daily reports (including quiet-day explanations) to `squad_1@pg27.mesaschool.co` before US market open (~19:15 IST / 08:45 EST) and monitors incoming emails from `squad_1@pg27.mesaschool.co` for live pilot condition changes, validated against immutable safety bounds with confirmation replies.
- **Three Role-Scoped Institutional Dashboards:**
  1. **Karthik (Investment Head):** Full portfolio, trades, rationales, verified news links, agent traces, risk rejections, source credibility, daily AI & infra operating costs, email log, and hash-verified audit trail.
  2. **Client Family Representative (1 of 14 Families):** Isolated pro-rata share view (`FAM-01` representative default; other 13 families token-gated with zero cross-family leakage).
  3. **Mr Anand (Owner):** Executive summary, equity curve, exposure vs. cash, major wins/losses, compliance status, and plain-English performance brief.

## Repository Documentation (Claude Code Ready)

| Document | Purpose |
|---|---|
| [`CLAUDE.md`](./CLAUDE.md) | Fast architectural orientation, commands, and safety invariants for Claude Code |
| [`REQUIREMENTS.md`](./REQUIREMENTS.md) | Complete PDF requirement extraction + Requirement Traceability Matrix (RTM) |
| [`SYSTEM_ARCHITECTURE.md`](./SYSTEM_ARCHITECTURE.md) | End-to-end architecture, agent interaction DAG, deployment topologies |
| [`AGENTS.md`](./AGENTS.md) | Input/output contracts, scoring math, and LLM-vs-code boundaries for all 12 agents |
| [`DATABASE_SCHEMA.md`](./DATABASE_SCHEMA.md) | 16 normalized SQLAlchemy tables (PostgreSQL + SQLite) |
| [`API_DOCUMENTATION.md`](./API_DOCUMENTATION.md) | REST endpoints, role isolation headers, and response contracts |
| [`TESTING.md`](./TESTING.md) | Automated test suites, simulation harness, and verification gates |
| [`DEPLOYMENT.md`](./DEPLOYMENT.md) | Zero-cost autonomous deployment (Vercel + Neon/Supabase Postgres + GitHub Actions / Render) |
| [`CHANGELOG.md`](./CHANGELOG.md) | Milestone progress and unfinished work tracker |

## Quick Start (Local Backend)

```bash
cd backend
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"   # Windows
# uv pip install --python .venv/bin/python -e ".[dev]"       # macOS/Linux

# Run automated test suite
.venv/Scripts/python.exe -m pytest -v

# Start FastAPI server (auto-seeds SQLite dev DB with 14 families, v1 rules & 10 news sources)
.venv/Scripts/python.exe -m uvicorn anchorline.api.main:app --reload --port 8000
```

## Milestone Status

- **Milestone 1 (Complete & Verified):** Foundation, 16-table normalized schema, strict Paper-Only Alpaca client, integer-cent math, NYSE/IST calendar, deterministic Risk Manager, dynamic PilotRules, SHA-256 Audit Ledger, Cost Tracker, role-scoped FastAPI baseline.
- **Milestone 2 (Complete & Verified):** 11 live-verified public news & SEC EDGAR harvesters (`HTTP 200`), HTTP-200 URL verifier, Market Intelligence adapter, dual-provider LLM gateway with deterministic fallback, and Agents 1–9 orchestrated pipeline.
- **Milestone 3 (Complete & Verified):** Bayesian Source Credibility & Event-Category Learning Engine, full Paper Execution & Exit Reconciliation lifecycle, and 5-day Dec 14–18 simulation harness (23 completed trades, 9.41% max single stock, $53.2k min cash, <=3d hold, verified learning decay).
- **Milestone 4 (Complete & Verified):** Gmail SSL SMTP/IMAP pre-market daily & quiet-day reports, authenticated Karthik condition-change parser/applier/confirmer, lease-locked autonomous runner, CLI, GitHub Actions workflows, Docker & Render manifests.
- **Milestone 5 (Complete & Verified):** Institutional Next.js 15 3-Audience Dashboard (Karthik, Client Family Representative, Mr Anand) + Trade Dossier Drawer + public GitHub repo + live Vercel deployment.
- **Milestone 6 (Final Pre-Pilot Activation — Requires Live Credentials):** Connect your Alpaca Paper API key pair, dedicated Gmail + App Password, and Neon/Supabase PostgreSQL `DATABASE_URL` into GitHub Secrets & Vercel Env Vars, then run live paper dry-run + live email round-trip verification before Dec 13 EoD.
