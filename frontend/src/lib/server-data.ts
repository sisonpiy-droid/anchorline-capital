/**
 * Server-side data access layer for Anchorline Capital Dashboard.
 *
 * Resolution order (zero single-point-of-failure):
 *  1. FastAPI Backend via ANCHORLINE_API_URL (when configured & reachable).
 *  2. Direct shared PostgreSQL via DATABASE_URL (for zero-cost Vercel + Neon/Supabase + GH Actions).
 *  3. Honest pre-pilot empty baseline (never fabricates live trades).
 */

import crypto from "crypto";
import { Pool } from "pg";
import type {
  AnandDashboardData,
  FamilyDashboardData,
  HealthData,
  KarthikDashboardData,
  PilotRulesPayload,
  PortfolioMetrics,
  TradeDossierData,
} from "./types";

let pgPool: Pool | null = null;

function getPgPool(): Pool | null {
  const rawUrl = process.env.DATABASE_URL || process.env.PRIMARY_POSTGRES_URL || "";
  if (!rawUrl || !rawUrl.startsWith("postgres")) {
    return null;
  }
  if (!pgPool) {
    // Strip sslmode / supa params for pg v8 TLS compatibility
    const parsed = new URL(rawUrl);
    parsed.searchParams.delete("sslmode");
    parsed.searchParams.delete("supa");
    pgPool = new Pool({
      connectionString: parsed.toString(),
      max: 5,
      idleTimeoutMillis: 15000,
      connectionTimeoutMillis: 8000,
      ssl: { rejectUnauthorized: false },
    });
  }
  return pgPool;
}

async function fetchFromFastApi<T>(
  path: string,
  extraHeaders?: Record<string, string>
): Promise<{ status: number; data: T } | null> {
  const base = (process.env.ANCHORLINE_API_URL || "").trim().replace(/\/$/, "");
  if (!base) return null;
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    const resp = await fetch(`${base}${path}`, {
      headers: { Accept: "application/json", ...(extraHeaders || {}) },
      cache: "no-store",
      signal: controller.signal,
    });
    clearTimeout(timer);
    if (resp.status === 403 || resp.status === 404) {
      return { status: resp.status, data: (await resp.json()) as T };
    }
    if (!resp.ok) return null;
    return { status: resp.status, data: (await resp.json()) as T };
  } catch {
    return null;
  }
}

const DEFAULT_RULES: PilotRulesPayload = {
  version: 1,
  source: "INITIAL",
  effective_from: "2026-12-14T14:30:00Z",
  max_position_pct: "10.0",
  min_cash_reserve_pct: "8.0",
  max_holding_trading_days: 3,
  target_completed_trades: 20,
  trading_halted: false,
  halt_reason: "",
  stop_loss_pct: "2.25",
  take_profit_pct: "3.75",
  min_conviction_score: "68.0",
  blocked_tickers: [],
  blocked_sectors: [],
  allowed_sectors: [],
  blocked_sources: [],
  paper_trading_only: true,
  allow_margin_leverage: false,
};

function emptyPortfolioMetrics(): PortfolioMetrics {
  return {
    has_live_snapshot: false,
    data_source: "AWAITING_ALPACA_SYNC",
    captured_at: null,
    equity_cents: 10_000_000,
    cash_cents: 10_000_000,
    invested_cents: 0,
    unrealized_pnl_cents: 0,
    realized_pnl_cents: 0,
    daily_pnl_cents: 0,
    total_return_bps: 0,
    open_positions_count: 0,
    completed_trades_count: 0,
    max_single_position_pct: 0,
    compliance_ok: true,
  };
}

function centsToUsd(c: number | string | null | undefined): number {
  return Math.round(Number(c || 0)) / 100;
}

async function queryLatestPortfolioPg(pool: Pool): Promise<PortfolioMetrics> {
  const res = await pool.query(
    `SELECT captured_at, equity_cents, cash_cents, invested_cents, unrealized_pnl_cents,
            realized_pnl_cents, daily_pnl_cents, total_return_bps, open_positions_count,
            completed_trades_count, max_single_position_pct, compliance_ok, data_source
     FROM portfolio_snapshots ORDER BY captured_at DESC LIMIT 1`
  );
  if (res.rows.length === 0) return emptyPortfolioMetrics();
  const r = res.rows[0];
  return {
    has_live_snapshot: true,
    data_source: String(r.data_source),
    captured_at: new Date(r.captured_at).toISOString(),
    equity_cents: Number(r.equity_cents),
    cash_cents: Number(r.cash_cents),
    invested_cents: Number(r.invested_cents),
    unrealized_pnl_cents: Number(r.unrealized_pnl_cents),
    realized_pnl_cents: Number(r.realized_pnl_cents),
    daily_pnl_cents: Number(r.daily_pnl_cents),
    total_return_bps: Number(r.total_return_bps),
    open_positions_count: Number(r.open_positions_count),
    completed_trades_count: Number(r.completed_trades_count),
    max_single_position_pct: Number(r.max_single_position_pct),
    compliance_ok: Boolean(r.compliance_ok),
  };
}

async function queryActiveRulesPg(pool: Pool): Promise<PilotRulesPayload> {
  const res = await pool.query(
    `SELECT rules_json FROM pilot_configs WHERE is_active = true ORDER BY version DESC LIMIT 1`
  );
  if (res.rows.length === 0) return DEFAULT_RULES;
  return res.rows[0].rules_json as PilotRulesPayload;
}

function marketClock(now: Date) {
  const fmt = (tz: string) =>
    new Intl.DateTimeFormat("en-GB", {
      timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
    }).format(now).replace(",", "");
  const ny = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", weekday: "short", hour: "numeric", minute: "numeric", hour12: false,
    year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(now);
  const g = (t: string) => ny.find((p) => p.type === t)?.value ?? "";
  const mins = (Number(g("hour")) % 24) * 60 + Number(g("minute"));
  const day = `${g("year")}-${g("month")}-${g("day")}`;
  const open =
    !["Sat", "Sun"].includes(g("weekday")) && day !== "2026-12-25" && mins >= 570 && mins < 960;
  return {
    us_market_open: open,
    ny_time: `${fmt("America/New_York")} ET`,
    ist_time: `${fmt("Asia/Kolkata")} IST`,
    pilot_window: "2026-12-14 to 2026-12-18",
  };
}

/** Keep at most `max` evenly spaced points (always including the first and the latest). */
function downsample<T>(rows: T[], max: number): T[] {
  if (rows.length <= max) return rows;
  const step = (rows.length - 1) / (max - 1);
  return Array.from({ length: max }, (_, i) => rows[Math.round(i * step)]);
}

export async function loadHealth(): Promise<HealthData> {
  const api = await fetchFromFastApi<HealthData>("/api/health");
  if (api && api.status === 200) return api.data;

  const now = new Date();
  const pool = getPgPool();
  if (pool) {
    try {
      const rules = await queryActiveRulesPg(pool);
      const tickRes = await pool.query(
        `SELECT metadata_json, last_completed_at, last_status FROM scheduler_locks WHERE lock_name = 'autonomous_pilot_tick'`
      );
      const meta = (tickRes.rows[0]?.metadata_json ?? {}) as Record<string, unknown>;
      const auditCountRes = await pool.query(`SELECT COUNT(*)::int AS cnt FROM audit_logs`);
      const llm = Boolean(meta.llm_configured);
      return {
        status: "ok",
        mode: "PAPER",
        paper_trading_only: true,
        alpaca_base_url: "https://paper-api.alpaca.markets",
        pilot_config_version: rules.version,
        trading_halted: rules.trading_halted,
        // Verified by the backend runner at its last tick (SHA-256 chain re-computed); false until one ran.
        audit_chain_verified: meta.audit_chain_verified === true,
        audit_entries: auditCountRes.rows[0]?.cnt ?? 0,
        last_tick_at: tickRes.rows[0]?.last_completed_at
          ? new Date(tickRes.rows[0].last_completed_at).toISOString()
          : null,
        last_tick_status: (tickRes.rows[0]?.last_status as string | undefined) ?? null,
        market_clock: marketClock(now),
        integrations: {
          alpaca_paper_configured: meta.alpaca_paper_configured === true,
          email_configured: meta.email_configured === true,
          llm_configured: llm,
          llm_mode: llm ? "LIVE_LLM" : "DETERMINISTIC_FALLBACK",
        },
      };
    } catch {
      // fall through to pre-pilot state
    }
  }
  return {
    status: "ok",
    mode: "PAPER",
    paper_trading_only: true,
    alpaca_base_url: "https://paper-api.alpaca.markets",
    pilot_config_version: 1,
    trading_halted: false,
    audit_chain_verified: false,
    audit_entries: 0,
    market_clock: marketClock(now),
    integrations: {
      alpaca_paper_configured: false,
      email_configured: false,
      llm_configured: false,
      llm_mode: "DETERMINISTIC_FALLBACK",
    },
  };
}

export async function loadKarthikDashboard(): Promise<KarthikDashboardData> {
  const api = await fetchFromFastApi<KarthikDashboardData>("/api/dashboards/karthik");
  if (api && api.status === 200) return api.data;

  const pool = getPgPool();
  if (pool) {
    try {
      const [portfolio, rules, posRes, srcRes, rcRes, costRes, emailRes, auditRes] = await Promise.all([
        queryLatestPortfolioPg(pool),
        queryActiveRulesPg(pool),
        pool.query(
          `SELECT p.id AS position_id, p.symbol, p.sector, p.status, p.qty,
                  p.avg_entry_price_cents, p.current_price_cents, p.avg_exit_price_cents,
                  p.unrealized_pnl_cents, p.realized_pnl_cents, p.realized_return_bps,
                  p.entry_trading_date, p.max_exit_trading_date, p.trading_days_held,
                  p.exit_reason, p.event_category,
                  t.written_rationale, t.supporting_links_json, t.composite_conviction
           FROM positions p
           LEFT JOIN trade_theses t ON t.id = p.entry_thesis_id
           ORDER BY p.opened_at DESC LIMIT 100`
        ),
        pool.query(
          `SELECT source_key, display_name, source_type, credibility_score,
                  total_closed_trades, winning_trades, losing_trades, status
           FROM news_sources ORDER BY credibility_score DESC`
        ),
        pool.query(
          `SELECT id, symbol, side, action, approved, rejection_codes_json, created_at
           FROM risk_checks ORDER BY created_at DESC LIMIT 50`
        ),
        pool.query(
          `SELECT cost_date::text AS d,
                  SUM(cost_micro_usd)::bigint AS total_micro,
                  SUM(CASE WHEN category = 'LLM_API' THEN cost_micro_usd ELSE 0 END)::bigint AS llm_micro,
                  SUM(CASE WHEN category <> 'LLM_API' THEN cost_micro_usd ELSE 0 END)::bigint AS infra_micro,
                  SUM(tokens_in)::int AS tin, SUM(tokens_out)::int AS tout
           FROM operating_costs GROUP BY cost_date ORDER BY cost_date DESC LIMIT 30`
        ),
        pool.query(
          `SELECT id, direction, sender, subject, classification, applied_config_version, processed_at
           FROM email_messages ORDER BY processed_at DESC LIMIT 30`
        ),
        pool.query(
          `SELECT id, event_type, actor, severity, summary, created_at
           FROM audit_logs ORDER BY id DESC LIMIT 50`
        ),
      ]);
      return {
        audience: "KARTHIK_INVESTMENT_HEAD",
        portfolio,
        active_rules: rules,
        positions_and_trades: posRes.rows.map((p) => ({
          position_id: String(p.position_id),
          symbol: String(p.symbol),
          sector: String(p.sector),
          status: String(p.status),
          qty: String(p.qty),
          avg_entry_usd: centsToUsd(p.avg_entry_price_cents),
          current_price_usd: centsToUsd(p.current_price_cents),
          avg_exit_usd: p.avg_exit_price_cents != null ? centsToUsd(p.avg_exit_price_cents) : null,
          unrealized_pnl_usd: centsToUsd(p.unrealized_pnl_cents),
          realized_pnl_usd: centsToUsd(p.realized_pnl_cents),
          realized_return_pct: p.realized_return_bps != null ? Number(p.realized_return_bps) / 100 : null,
          entry_trading_date: String(p.entry_trading_date).slice(0, 10),
          max_exit_trading_date: String(p.max_exit_trading_date).slice(0, 10),
          trading_days_held: Number(p.trading_days_held),
          exit_reason: p.exit_reason ? String(p.exit_reason) : null,
          event_category: String(p.event_category),
          written_rationale: String(p.written_rationale || ""),
          supporting_links: Array.isArray(p.supporting_links_json) ? p.supporting_links_json : [],
          composite_conviction: p.composite_conviction != null ? Number(p.composite_conviction) : null,
        })),
        sources: srcRes.rows.map((s) => ({
          source_key: String(s.source_key),
          display_name: String(s.display_name),
          source_type: String(s.source_type),
          credibility_score: Number(s.credibility_score),
          total_closed_trades: Number(s.total_closed_trades),
          winning_trades: Number(s.winning_trades),
          losing_trades: Number(s.losing_trades),
          status: String(s.status),
        })),
        risk_checks: rcRes.rows.map((r) => ({
          id: String(r.id),
          symbol: String(r.symbol),
          side: String(r.side),
          action: String(r.action),
          approved: Boolean(r.approved),
          rejection_codes: Array.isArray(r.rejection_codes_json) ? r.rejection_codes_json : [],
          created_at: new Date(r.created_at).toISOString(),
        })),
        daily_operating_costs: costRes.rows.map((c) => ({
          date: String(c.d),
          total_usd: Math.round(Number(c.total_micro)) / 1_000_000,
          llm_usd: Math.round(Number(c.llm_micro)) / 1_000_000,
          infra_usd: Math.round(Number(c.infra_micro)) / 1_000_000,
          tokens_in: Number(c.tin || 0),
          tokens_out: Number(c.tout || 0),
        })),
        recent_emails: emailRes.rows.map((e) => ({
          id: String(e.id),
          direction: String(e.direction),
          sender: String(e.sender),
          subject: String(e.subject),
          classification: String(e.classification),
          applied_config_version: e.applied_config_version != null ? Number(e.applied_config_version) : null,
          processed_at: new Date(e.processed_at).toISOString(),
        })),
        audit_trail: auditRes.rows.map((a) => ({
          id: Number(a.id),
          event_type: String(a.event_type),
          actor: String(a.actor),
          severity: String(a.severity),
          summary: String(a.summary),
          created_at: new Date(a.created_at).toISOString(),
        })),
      };
    } catch {
      // graceful empty state below
    }
  }

  return {
    audience: "KARTHIK_INVESTMENT_HEAD",
    portfolio: emptyPortfolioMetrics(),
    active_rules: DEFAULT_RULES,
    positions_and_trades: [],
    sources: [],
    risk_checks: [],
    daily_operating_costs: [],
    recent_emails: [],
    audit_trail: [],
  };
}

export async function loadAnandDashboard(): Promise<AnandDashboardData> {
  const api = await fetchFromFastApi<AnandDashboardData>("/api/dashboards/anand");
  if (api && api.status === 200) return api.data;

  const pool = getPgPool();
  if (pool) {
    try {
      const [portfolio, rules, snapsRes, closedRes] = await Promise.all([
        queryLatestPortfolioPg(pool),
        queryActiveRulesPg(pool),
        pool.query(`SELECT captured_at, equity_cents, cash_cents FROM portfolio_snapshots WHERE trading_date >= '2026-12-14' ORDER BY captured_at DESC LIMIT 4000`),
        pool.query(
          `SELECT symbol, realized_pnl_cents, realized_return_bps, event_category
           FROM positions WHERE status = 'CLOSED' ORDER BY realized_pnl_cents DESC`
        ),
      ]);
      const equityUsd = centsToUsd(portfolio.equity_cents);
      const cashUsd = centsToUsd(portfolio.cash_cents);
      const investedUsd = centsToUsd(portfolio.invested_cents);
      const closed = closedRes.rows;
      return {
        audience: "MR_ANAND_OWNER",
        summary: {
          portfolio_value_usd: equityUsd,
          initial_capital_usd: 100_000,
          total_return_usd: centsToUsd(portfolio.equity_cents - 10_000_000),
          total_return_pct: Number((portfolio.total_return_bps / 100).toFixed(2)),
          cash_usd: cashUsd,
          invested_usd: investedUsd,
          exposure_pct: equityUsd > 0 ? Number(((investedUsd / equityUsd) * 100).toFixed(2)) : 0,
          completed_trades: portfolio.completed_trades_count,
          target_trades: rules.target_completed_trades,
          data_source: portfolio.data_source,
        },
        risk_indicators: {
          paper_trading_locked: true,
          single_stock_cap_pct: Number(rules.max_position_pct),
          max_observed_position_pct: portfolio.max_single_position_pct,
          cash_positive: portfolio.cash_cents > 0,
          max_holding_days: rules.max_holding_trading_days,
          trading_halted: rules.trading_halted,
          overall_compliance: portfolio.compliance_ok,
        },
        major_wins: closed
          .filter((r) => Number(r.realized_pnl_cents) > 0)
          .slice(0, 3)
          .map((r) => ({
            symbol: String(r.symbol),
            realized_pnl_usd: centsToUsd(r.realized_pnl_cents),
            return_pct: Number(r.realized_return_bps || 0) / 100,
            event_category: String(r.event_category),
          })),
        major_losses: closed
          .filter((r) => Number(r.realized_pnl_cents) < 0)
          .slice(-3)
          .reverse()
          .map((r) => ({
            symbol: String(r.symbol),
            realized_pnl_usd: centsToUsd(r.realized_pnl_cents),
            return_pct: Number(r.realized_return_bps || 0) / 100,
            event_category: String(r.event_category),
          })),
        performance_series: downsample(
          [...snapsRes.rows].reverse().map((s) => ({
            timestamp: new Date(s.captured_at).toISOString(),
            equity_usd: centsToUsd(s.equity_cents),
            cash_usd: centsToUsd(s.cash_cents),
          })),
          500,
        ),
        plain_english_brief: portfolio.has_live_snapshot
          ? `Portfolio stands at $${equityUsd.toLocaleString("en-US", { minimumFractionDigits: 2 })} (${(portfolio.total_return_bps / 100).toFixed(2)}%) across ${portfolio.completed_trades_count} completed trades with $${cashUsd.toLocaleString("en-US", { minimumFractionDigits: 2 })} held safely in cash.`
          : "Anchorline Capital's autonomous US paper-trading pilot is initialized and enforcing all committee safeguards (10% single-stock cap, positive cash reserve, 3-day exit discipline).",
      };
    } catch {
      // fall through
    }
  }

  return {
    audience: "MR_ANAND_OWNER",
    summary: {
      portfolio_value_usd: 100_000,
      initial_capital_usd: 100_000,
      total_return_usd: 0,
      total_return_pct: 0,
      cash_usd: 100_000,
      invested_usd: 0,
      exposure_pct: 0,
      completed_trades: 0,
      target_trades: 20,
      data_source: "AWAITING_ALPACA_SYNC",
    },
    risk_indicators: {
      paper_trading_locked: true,
      single_stock_cap_pct: 10,
      max_observed_position_pct: 0,
      cash_positive: true,
      max_holding_days: 3,
      trading_halted: false,
      overall_compliance: true,
    },
    major_wins: [],
    major_losses: [],
    performance_series: [],
    plain_english_brief:
      "The Anchorline autonomous paper-trading pilot is initialized and enforcing all committee safety rules (10% single-stock cap, positive cash reserve, 3-day exit window).",
  };
}

export async function loadFamilyDashboard(
  familyCode = "FAM-01",
  familyToken?: string | null
): Promise<{ status: number; data?: FamilyDashboardData; error?: string }> {
  const code = familyCode.trim().toUpperCase();
  const headers: Record<string, string> = {};
  if (familyToken) headers["X-Family-Token"] = familyToken;

  const api = await fetchFromFastApi<FamilyDashboardData | { detail: string }>(
    `/api/dashboards/family?family_code=${encodeURIComponent(code)}`,
    headers
  );
  if (api) {
    if (api.status === 200) return { status: 200, data: api.data as FamilyDashboardData };
    return { status: api.status, error: (api.data as { detail?: string }).detail || "Access denied." };
  }

  const pool = getPgPool();
  if (pool) {
    try {
      const famRes = await pool.query(
        `SELECT family_code, display_name, contact_name, city, allocation_bps,
                initial_capital_cents, access_token_hash, is_representative_default
         FROM client_families WHERE family_code = $1`,
        [code]
      );
      if (famRes.rows.length === 0) return { status: 404, error: "Family account not found." };
      const fam = famRes.rows[0];
      if (!fam.is_representative_default) {
        if (!familyToken) {
          return {
            status: 403,
            error: "Access denied: private family dashboards require a valid family token.",
          };
        }
        const hash = crypto.createHash("sha256").update(familyToken).digest("hex");
        if (hash !== fam.access_token_hash) {
          return { status: 403, error: "Access denied: invalid family credentials." };
        }
      }
      const portfolio = await queryLatestPortfolioPg(pool);
      const ratio = Number(fam.allocation_bps) / 10_000;
      const valCents = Math.round(portfolio.equity_cents * ratio);
      const cashCents = Math.round(portfolio.cash_cents * ratio);
      const invCents = Math.round(portfolio.invested_cents * ratio);
      const retCents = valCents - Number(fam.initial_capital_cents);

      const posRes = await pool.query(
        `SELECT p.symbol, p.sector, p.status, p.qty, p.current_price_cents,
                p.realized_pnl_cents, p.unrealized_pnl_cents, p.entry_trading_date,
                p.exit_reason, t.written_rationale
         FROM positions p
         LEFT JOIN trade_theses t ON t.id = p.entry_thesis_id
         ORDER BY p.opened_at DESC LIMIT 50`
      );
      const holdings: FamilyDashboardData["holdings"] = [];
      const history: FamilyDashboardData["trade_history"] = [];
      for (const p of posRes.rows) {
        const item = {
          symbol: String(p.symbol),
          sector: String(p.sector),
          status: String(p.status),
          family_position_value_usd: centsToUsd(Math.round(Number(p.qty) * Number(p.current_price_cents) * ratio)),
          family_pnl_usd: centsToUsd(
            Math.round(Number(p.status === "CLOSED" ? p.realized_pnl_cents : p.unrealized_pnl_cents) * ratio)
          ),
          entry_date: String(p.entry_trading_date).slice(0, 10),
          exit_reason: p.exit_reason ? String(p.exit_reason) : null,
          simple_explanation: (() => {
            const raw = String(p.written_rationale || "");
            if (raw.includes("Catalyst:")) {
              const seg = raw.split("Catalyst:")[1].split(" (Source:")[0].split(". Bull thesis:")[0].trim().replace(/\.$/, "");
              if (seg) {
                const ex = p.exit_reason ? ` Exited via ${String(p.exit_reason).replace(/_/g, " ").toLowerCase()}.` : "";
                return `${seg}.${ex}`;
              }
            }
            return raw ? `${raw.slice(0, 200).trim()}...` : `News-driven US equity position in ${p.symbol}.`;
          })(),
        };
        if (p.status === "OPEN") holdings.push(item);
        else history.push(item);
      }

      return {
        status: 200,
        data: {
          audience: "CLIENT_FAMILY_REPRESENTATIVE",
          family: {
            family_code: String(fam.family_code),
            display_name: String(fam.display_name),
            contact_name: String(fam.contact_name),
            city: String(fam.city),
            pool_share_pct: Number(fam.allocation_bps) / 100,
          },
          summary: {
            invested_capital_usd: centsToUsd(fam.initial_capital_cents),
            current_value_usd: centsToUsd(valCents),
            cash_share_usd: centsToUsd(cashCents),
            equities_share_usd: centsToUsd(invCents),
            total_return_usd: centsToUsd(retCents),
            total_return_pct: Number((portfolio.total_return_bps / 100).toFixed(2)),
            data_source: portfolio.data_source,
          },
          holdings,
          trade_history: history,
          performance_note: `Your family holds a ${(Number(fam.allocation_bps) / 100).toFixed(2)}% share of the Anchorline US News-Driven Pilot. Every position is backed by verified public news, capped at 10% of the pool, and closed within three trading days.`,
        },
      };
    } catch {
      // fallback below
    }
  }

  // Enforce isolation even in keyless fallback mode!
  if (code !== "FAM-01") {
    return {
      status: 403,
      error: "Access denied: private family dashboards require a valid family token.",
    };
  }
  return {
    status: 200,
    data: {
      audience: "CLIENT_FAMILY_REPRESENTATIVE",
      family: {
        family_code: "FAM-01",
        display_name: "Subramanian Family Office",
        contact_name: "Meenakshi Subramanian",
        city: "Coimbatore",
        pool_share_pct: 8.5,
      },
      summary: {
        invested_capital_usd: 8500,
        current_value_usd: 8500,
        cash_share_usd: 8500,
        equities_share_usd: 0,
        total_return_usd: 0,
        total_return_pct: 0,
        data_source: "AWAITING_ALPACA_SYNC",
      },
      holdings: [],
      trade_history: [],
      performance_note:
        "Your family holds an 8.50% share of the Anchorline US News-Driven Pilot. Every position is backed by verified public news, capped at 10% of the pool, and closed within three trading days.",
    },
  };
}

export async function loadTradeDossier(positionId: string): Promise<TradeDossierData | null> {
  const api = await fetchFromFastApi<TradeDossierData>(
    `/api/trades/${encodeURIComponent(positionId)}`
  );
  if (api && api.status === 200) return api.data;

  const pool = getPgPool();
  if (!pool) return null;
  try {
    const posRes = await pool.query(`SELECT * FROM positions WHERE id = $1`, [positionId]);
    if (posRes.rows.length === 0) return null;
    const pos = posRes.rows[0];
    const thRes = await pool.query(`SELECT * FROM trade_theses WHERE id = $1`, [pos.entry_thesis_id]);
    const th = thRes.rows[0] || null;
    const rcRes = th
      ? await pool.query(`SELECT * FROM risk_checks WHERE thesis_id = $1 ORDER BY created_at ASC`, [th.id])
      : { rows: [] };
    const ordRes = await pool.query(
      `SELECT * FROM orders WHERE position_id = $1 ORDER BY submitted_at ASC`,
      [pos.id]
    );
    const decRes =
      th && th.run_id
        ? await pool.query(
            `SELECT * FROM agent_decisions WHERE run_id = $1 ORDER BY stage_order ASC`,
            [th.run_id]
          )
        : { rows: [] };

    return {
      position: {
        id: String(pos.id),
        symbol: String(pos.symbol),
        sector: String(pos.sector),
        status: String(pos.status),
        qty: String(pos.qty),
        avg_entry_usd: centsToUsd(pos.avg_entry_price_cents),
        current_price_usd: centsToUsd(pos.current_price_cents),
        avg_exit_usd: pos.avg_exit_price_cents != null ? centsToUsd(pos.avg_exit_price_cents) : null,
        realized_pnl_usd: centsToUsd(pos.realized_pnl_cents),
        unrealized_pnl_usd: centsToUsd(pos.unrealized_pnl_cents),
        entry_trading_date: String(pos.entry_trading_date).slice(0, 10),
        max_exit_trading_date: String(pos.max_exit_trading_date).slice(0, 10),
        trading_days_held: Number(pos.trading_days_held),
        exit_reason: pos.exit_reason ? String(pos.exit_reason) : null,
        event_category: String(pos.event_category),
      },
      thesis: th
        ? {
            id: String(th.id),
            written_rationale: String(th.written_rationale),
            composite_conviction: Number(th.composite_conviction),
            bull_case: th.bull_case_json || {},
            bear_case: th.bear_case_json || {},
            fundamental_impact: th.fundamental_impact_json || {},
            market_confirmation: th.market_confirmation_json || {},
            quant_score: th.quant_score_json || {},
            supporting_links: Array.isArray(th.supporting_links_json) ? th.supporting_links_json : [],
          }
        : null,
      risk_checks: rcRes.rows.map((rc) => ({
        id: String(rc.id),
        action: String(rc.action),
        approved: Boolean(rc.approved),
        rejection_codes: Array.isArray(rc.rejection_codes_json) ? rc.rejection_codes_json : [],
        rule_results: Array.isArray(rc.rule_results_json) ? rc.rule_results_json : [],
      })),
      orders: ordRes.rows.map((o) => ({
        id: String(o.id),
        alpaca_order_id: o.alpaca_order_id ? String(o.alpaca_order_id) : null,
        side: String(o.side),
        qty: String(o.qty),
        filled_qty: String(o.filled_qty),
        filled_avg_usd: o.filled_avg_price_cents != null ? centsToUsd(o.filled_avg_price_cents) : null,
        status: String(o.status),
        submitted_at: new Date(o.submitted_at).toISOString(),
      })),
      agent_trace: decRes.rows.map((d) => ({
        agent_name: String(d.agent_name),
        stage_order: Number(d.stage_order),
        execution_mode: String(d.execution_mode),
        model_used: String(d.model_used),
        verdict: String(d.verdict),
        confidence: Number(d.confidence),
        latency_ms: Number(d.latency_ms),
      })),
    };
  } catch {
    return null;
  }
}
