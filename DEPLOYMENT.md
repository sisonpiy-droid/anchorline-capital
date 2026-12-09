# DEPLOYMENT.md — Autonomous Production Deployment Guide

## Recommended Zero-Cost Architecture (Always-On, Zero Sleep)

To guarantee the submission URL **always opens (`HTTP 200`)** and the trading engine runs **100% autonomously during US market hours (20:00–02:30 IST, Dec 14–18, 2026)** on free tiers:

1. **Database — Neon or Supabase PostgreSQL (Free Tier)**
   - Provision a managed Postgres instance (`DATABASE_URL` with SSL).
   - Both the Vercel dashboard and the autonomous Python trading runner connect to this single source of truth.
2. **Live Dashboard — Next.js 15 on Vercel (`ysl16` team)**
   - Always warm, zero cold-start spin-down, global CDN.
   - Serves Karthik, Representative Client Family (`FAM-01`), and Mr Anand views cleanly over the shared Postgres database / FastAPI API.
3. **Autonomous Scheduler — GitHub Actions Cron (Free on Public Repo)**
   - `.github/workflows/autonomous-tick.yml`: Runs every 10–15 minutes during US market hours (Mon–Fri 13:00–22:00 UTC) and polls Karthik's inbox 24/7.
   - `.github/workflows/daily-report.yml`: Triggers pre-market report window at ~13:30 UTC (08:30 EST / 19:00 IST) Mon–Fri; idempotent `report_trading_date` guard prevents duplicate sends.
   - Distributed DB lease (`scheduler_locks`) guarantees overlapping ticks safely no-op.
4. **Optional Dedicated Always-On Backend — Render / Railway / Docker Compose**
   - Included `render.yaml` and `docker-compose.yml` allow running FastAPI + embedded `APScheduler` as a persistent Python service if preferred.

## Required Secrets & Credentials Checklist

Set in GitHub Actions Secrets, Vercel Environment Variables, and local `.env` (NEVER commit `.env`):

| Variable | Required For | Notes |
|---|---|---|
| `ALPACA_API_KEY` | Paper trading & market data | Paper account ONLY (`PK...`); **never live keys** |
| `ALPACA_SECRET_KEY` | Paper trading & market data | Paper account ONLY |
| `ALPACA_BASE_URL` | Safety assertion | MUST be `https://paper-api.alpaca.markets` |
| `DATABASE_URL` | Persistent shared DB | Neon or Supabase PostgreSQL URI |
| `SYSTEM_EMAIL_ADDRESS` | Daily reports & Karthik inbox | Dedicated Gmail address (shared on submission form) |
| `SYSTEM_EMAIL_APP_PASSWORD` | Gmail SMTP + IMAP | 16-char Google App Password (requires 2FA enabled) |
| `KARTHIK_EMAIL_ADDRESS` | Authorized controller | `squad_1@pg27.mesaschool.co` |
| `OPENROUTER_API_KEY` or `GEMINI_API_KEY` | LLM research/debate/email parsing | Recommended for rich Bull/Bear debate & NLP; deterministic fallback runs if absent |
| `FINNHUB_API_KEY` | Optional supplemental news | Free tier; SEC EDGAR + Alpaca News + RSS work without it |
| `API_ADMIN_TOKEN` / `SCHEDULER_CRON_SECRET` | Protected ops endpoints | High-entropy random strings |
