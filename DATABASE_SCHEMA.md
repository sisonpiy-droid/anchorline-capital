# DATABASE_SCHEMA.md — Normalized Relational Schema (16 Tables)

Implemented in `backend/anchorline/db/models.py` using SQLAlchemy 2.0. Fully compatible with **PostgreSQL (Neon/Supabase)** in production and **SQLite (WAL + foreign keys)** in local development/testing.

## Financial Precision & Integrity Conventions

- **Money:** Stored as integer cents (`BigInteger`), e.g. `$100,000.00` = `10_000_000`.
- **AI Costs:** Stored as integer micro-USD (`BigInteger`, `1 USD = 1_000_000 micro-USD`) to capture sub-cent LLM token charges accurately without float error.
- **Share Quantities & Credibility Scores:** Stored as fixed-precision `Numeric(18, 6)` and `Numeric(6, 4)`.
- **Timestamps:** Timezone-aware UTC (`DateTime(timezone=True)`), converted to `America/New_York` (ET) and `Asia/Kolkata` (IST) via `zoneinfo`.
- **Immutability:** `audit_logs`, `risk_checks`, `source_learning_events`, and `email_messages` are append-only ledgers.

## Table Reference

| # | Table Name | Purpose | Key Columns & Constraints |
|---|---|---|---|
| 1 | `pilot_configs` | Versioned dynamic pilot rules | `version` (UNIQUE), `is_active`, `source` (`INITIAL`/`KARTHIK_EMAIL`/`ADMIN`), `source_email_id` FK, `effective_from`, `rules_json`, `diff_json` |
| 2 | `news_sources` | Monitored public news/filing sources | `source_key` (UNIQUE), `source_type`, `alpha_prior`, `beta_prior`, `credibility_score`, `total_closed_trades`, `winning_trades`, `losing_trades`, `status` |
| 3 | `news_events` | Discovered & verified public events | `source_id` FK, `dedup_hash` (UNIQUE), `canonical_url`, `url_verified`, `http_status`, `published_at`, `primary_ticker`, `event_category`, `verification_status` |
| 4 | `agent_runs` | Per-cycle / per-opportunity pipeline traces | `trace_id` (UNIQUE), `cycle_type`, `news_event_id` FK, `symbol`, `status`, `final_action`, `total_tokens`, `total_cost_cents` |
| 5 | `agent_decisions` | Per-agent structured outputs & telemetry | `run_id` FK, `agent_name`, `stage_order`, `execution_mode`, `model_used`, `prompt_tokens`, `completion_tokens`, `latency_ms`, `structured_output_json` |
| 6 | `trade_theses` | Full written investment dossiers | `news_event_id` FK, `symbol`, `bull_case_json`, `bear_case_json`, `fundamental_impact_json`, `quant_score_json`, `composite_conviction`, `written_rationale`, `supporting_links_json`, `max_exit_trading_date` |
| 7 | `risk_checks` | Every Risk Manager approval & veto | `thesis_id` FK, `idempotency_key`, `pilot_config_version`, `action` (`APPROVE`/`APPROVE_RESIZED`/`REJECT`), `approved`, `rejection_codes_json`, `rule_results_json` |
| 8 | `orders` | Idempotent Alpaca Paper orders | `idempotency_key` (UNIQUE), `alpaca_order_id` (UNIQUE), `thesis_id` FK, `risk_check_id` FK, `position_id` FK, `symbol`, `side`, `qty`, `filled_qty`, `filled_avg_price_cents`, `status` |
| 9 | `positions` | Full trade lifecycle (open -> closed) | `symbol`, `status` (`OPEN`/`CLOSED`), `entry_thesis_id` FK, `primary_source_id` FK, `qty`, `avg_entry_price_cents`, `peak_price_cents`, `avg_exit_price_cents`, `realized_pnl_cents`, `entry_trading_date`, `max_exit_trading_date`, `exit_reason`, `learning_processed` |
| 10 | `portfolio_snapshots` | Time-series equity curve & compliance | `captured_at`, `trading_date`, `equity_cents`, `cash_cents`, `invested_cents`, `total_return_bps`, `completed_trades_count`, `max_single_position_pct`, `compliance_ok`, `data_source` |
| 11 | `client_families` | 14 Coimbatore client families | `family_code` (`FAM-01`..`FAM-14`, UNIQUE), `allocation_bps` (sum = `10000`), `initial_capital_cents` (sum = `10_000_000`), `access_token_hash`, `is_representative_default` |
| 12 | `source_learning_events` | Historical source-weight adjustments | `position_id` FK, `source_id` FK, `realized_return_bps`, `was_win`, `prev_credibility`, `new_credibility`, `sample_size`, `adjustment_applied`, `reason` |
| 13 | `email_messages` | Inbound & outbound email archive | `direction`, `message_id_header` (UNIQUE), `sender`, `recipient`, `subject`, `body_text`, `classification`, `parsed_changes_json`, `applied_config_version`, `report_trading_date` |
| 14 | `operating_costs` | Daily LLM & infrastructure cost log | `cost_date`, `category` (`LLM_API`/`HOSTING`/etc.), `provider`, `model_or_service`, `tokens_in`, `tokens_out`, `cost_micro_usd`, `trace_id` |
| 15 | `audit_logs` | Tamper-evident SHA-256 chained log | `id` (auto-inc), `event_type`, `actor`, `entity_type`, `entity_id`, `severity`, `summary`, `payload_json`, `prev_hash`, `entry_hash` (UNIQUE) |
| 16 | `scheduler_locks` | Distributed worker leases & checkpoints | `lock_name` (PK), `holder_id`, `acquired_at`, `expires_at`, `last_completed_at`, `last_status`, `metadata_json` |
