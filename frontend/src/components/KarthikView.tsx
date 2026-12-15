"use client";

import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Coins,
  ExternalLink,
  FileSearch,
  Mail,
  Search,
  ShieldCheck,
} from "lucide-react";
import type { KarthikDashboardData } from "@/lib/types";
import { TradeDossierDrawer } from "./TradeDossierDrawer";

type KarthikTab = "trades" | "sources" | "risk_rules" | "costs_audit";

function usd(val: number): string {
  const sign = val < 0 ? "-" : "";
  return `${sign}$${Math.abs(val).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function KarthikView({ data }: { data: KarthikDashboardData }) {
  const [tab, setTab] = useState<KarthikTab>("trades");
  const [statusFilter, setStatusFilter] = useState<"ALL" | "OPEN" | "CLOSED">("ALL");
  const [query, setQuery] = useState("");
  const [selectedPositionId, setSelectedPositionId] = useState<string | null>(null);

  const equityUsd = data.portfolio.equity_cents / 100;
  const cashUsd = data.portfolio.cash_cents / 100;
  const cashPct = equityUsd > 0 ? (cashUsd / equityUsd) * 100 : 100;
  const totalReturnPct = data.portfolio.total_return_bps / 100;
  const totalReturnUsd = (data.portfolio.equity_cents - 10_000_000) / 100;
  const totalRunCostUsd = data.daily_operating_costs.reduce((acc, d) => acc + d.total_usd, 0);
  const latestDayCost = data.daily_operating_costs[0]?.total_usd ?? 0;

  const filteredTrades = useMemo(() => {
    const q = query.trim().toLowerCase();
    return data.positions_and_trades.filter((t) => {
      if (statusFilter !== "ALL" && t.status !== statusFilter) return false;
      if (!q) return true;
      return (
        t.symbol.toLowerCase().includes(q) ||
        t.sector.toLowerCase().includes(q) ||
        t.event_category.toLowerCase().includes(q) ||
        t.written_rationale.toLowerCase().includes(q)
      );
    });
  }, [data.positions_and_trades, statusFilter, query]);

  const rejectedRiskCount = data.risk_checks.filter((r) => !r.approved).length;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <div className="text-[11px] font-mono-num uppercase tracking-[0.14em] text-[#737b89]">
            Investment Head Terminal · Full Oversight
          </div>
          <h1 className="font-display text-3xl font-semibold text-[#111315] mt-1">
            Karthik&apos;s Command Desk
          </h1>
          <p className="text-sm text-[#4b5563] mt-1">
            Every trade rationale, verified public news link, deterministic risk veto, Bayesian source trust score, and daily system operating cost.
          </p>
        </div>
        {data.active_rules.trading_halted && (
          <div className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg bg-[#fef2f2] border border-[#fecaca] text-xs font-medium text-[#b42318]">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            NEW BUYS HALTED: {data.active_rules.halt_reason || "Karthik directive active"}
          </div>
        )}
      </div>

      {/* 6 Institutional KPI Tiles */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        <div className="card-institutional p-4">
          <div className="text-[11px] font-medium text-[#737b89]">Portfolio Equity</div>
          <div className="font-mono-num text-xl font-semibold text-[#111315] mt-1">
            {usd(equityUsd)}
          </div>
          <div
            className={`font-mono-num text-xs mt-1 ${
              totalReturnUsd >= 0 ? "text-[#0b6b53]" : "text-[#b42318]"
            }`}
          >
            {totalReturnUsd >= 0 ? "+" : ""}
            {usd(totalReturnUsd)} ({totalReturnPct >= 0 ? "+" : ""}
            {totalReturnPct.toFixed(2)}%)
          </div>
        </div>

        <div className="card-institutional p-4">
          <div className="text-[11px] font-medium text-[#737b89]">Cash Reserve</div>
          <div className="font-mono-num text-xl font-semibold text-[#111315] mt-1">
            {usd(cashUsd)}
          </div>
          <div className="font-mono-num text-xs text-[#0b6b53] mt-1">
            {cashPct.toFixed(1)}% cash (min {data.active_rules.min_cash_reserve_pct}%)
          </div>
        </div>

        <div className="card-institutional p-4">
          <div className="text-[11px] font-medium text-[#737b89]">Completed Trades</div>
          <div className="font-mono-num text-xl font-semibold text-[#111315] mt-1">
            {data.portfolio.completed_trades_count}{" "}
            <span className="text-sm font-normal text-[#737b89]">
              / {data.active_rules.target_completed_trades}
            </span>
          </div>
          <div className="font-mono-num text-xs text-[#4b5563] mt-1">
            {data.portfolio.open_positions_count} open right now
          </div>
        </div>

        <div className="card-institutional p-4">
          <div className="text-[11px] font-medium text-[#737b89]">Max Single Stock</div>
          <div className="font-mono-num text-xl font-semibold text-[#111315] mt-1">
            {data.portfolio.max_single_position_pct.toFixed(2)}%
          </div>
          <div className="font-mono-num text-xs text-[#0b6b53] mt-1">
            Cap {data.active_rules.max_position_pct}% · Max {data.active_rules.max_holding_trading_days}d hold
          </div>
        </div>

        <div className="card-institutional p-4">
          <div className="text-[11px] font-medium text-[#737b89]">Risk Vetoes Logged</div>
          <div className="font-mono-num text-xl font-semibold text-[#111315] mt-1">
            {rejectedRiskCount}
          </div>
          <div className="font-mono-num text-xs text-[#4b5563] mt-1">
            {data.risk_checks.length} total risk audits
          </div>
        </div>

        <div className="card-institutional p-4">
          <div className="text-[11px] font-medium text-[#737b89]">Daily Run Cost</div>
          <div className="font-mono-num text-xl font-semibold text-[#111315] mt-1">
            ${latestDayCost.toFixed(4)}
          </div>
          <div className="font-mono-num text-xs text-[#4b5563] mt-1">
            Total pilot: ${totalRunCostUsd.toFixed(4)}
          </div>
        </div>
      </div>

      {/* Sub-navigation Tabs */}
      <div className="border-b border-[#e4e1d8] flex flex-wrap gap-1">
        {(
          [
            { id: "trades", label: `Trades & Theses (${data.positions_and_trades.length})` },
            { id: "sources", label: `Source Credibility (${data.sources.length})` },
            { id: "risk_rules", label: `Risk Alerts & Rules v${data.active_rules.version}` },
            { id: "costs_audit", label: "Daily Costs, Email & Audit" },
          ] as Array<{ id: KarthikTab; label: string }>
        ).map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setTab(item.id)}
            className={`px-4 py-2.5 text-xs font-semibold border-b-2 transition-colors ${
              tab === item.id
                ? "border-[#16243b] text-[#111315]"
                : "border-transparent text-[#737b89] hover:text-[#111315]"
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {/* TAB 1: TRADES & THESES */}
      {tab === "trades" && (
        <div className="card-institutional overflow-hidden">
          <div className="p-4 border-b border-[#ebe8e0] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="relative flex-1 max-w-md">
              <Search className="h-4 w-4 text-[#737b89] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter by ticker, sector, catalyst, or rationale..."
                className="w-full pl-9 pr-3 py-2 text-xs rounded-md border border-[#e4e1d8] bg-[#faf9f6] focus:outline-none focus:border-[#16243b]"
              />
            </div>
            <div className="inline-flex rounded-md border border-[#e4e1d8] bg-[#faf9f6] p-0.5 text-xs">
              {(["ALL", "OPEN", "CLOSED"] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setStatusFilter(st)}
                  className={`px-3 py-1 rounded font-medium ${
                    statusFilter === st
                      ? "bg-white text-[#111315] shadow-2xs"
                      : "text-[#737b89] hover:text-[#111315]"
                  }`}
                >
                  {st}
                </button>
              ))}
            </div>
          </div>

          {filteredTrades.length === 0 ? (
            <div className="p-10 text-center">
              <FileSearch className="h-7 w-7 text-[#9aa3b2] mx-auto" />
              <div className="text-sm font-semibold text-[#111315] mt-2">
                No Executed Trades Yet
              </div>
              <p className="text-xs text-[#737b89] mt-1 max-w-md mx-auto">
                Anchorline never displays fabricated trades. Once the pilot window opens (or a clearly badged simulation dry-run is executed), every trade, written thesis, and HTTP-200 news link appears here.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-[#faf9f6] border-b border-[#e4e1d8] text-[#737b89] font-medium">
                    <th className="py-3 px-4">Ticker &amp; Catalyst</th>
                    <th className="py-3 px-3">Status / Hold</th>
                    <th className="py-3 px-3">Entry → Mark/Exit</th>
                    <th className="py-3 px-3">P&amp;L</th>
                    <th className="py-3 px-3">Conviction</th>
                    <th className="py-3 px-4">Rationale &amp; News Evidence</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#ebe8e0]">
                  {filteredTrades.map((t) => {
                    const pnl = t.status === "CLOSED" ? t.realized_pnl_usd : t.unrealized_pnl_usd;
                    const firstLink = t.supporting_links[0];
                    return (
                      <tr
                        key={t.position_id}
                        onClick={() => setSelectedPositionId(t.position_id)}
                        className="hover:bg-[#faf9f6] cursor-pointer transition-colors"
                      >
                        <td className="py-3 px-4 align-top">
                          <div className="font-mono-num font-semibold text-sm text-[#111315]">
                            {t.symbol}
                          </div>
                          <div className="text-[11px] text-[#737b89]">{t.sector}</div>
                          <span className="inline-block mt-1 px-1.5 py-0.5 rounded bg-[#f2efe8] text-[10px] font-mono-num text-[#4b5563]">
                            {t.event_category.replace(/_/g, " ")}
                          </span>
                        </td>
                        <td className="py-3 px-3 align-top font-mono-num">
                          <span
                            className={`inline-block px-2 py-0.5 rounded text-[10px] font-semibold ${
                              t.status === "OPEN"
                                ? "bg-[#ecf7f3] text-[#0b6b53]"
                                : "bg-[#f2efe8] text-[#4b5563]"
                            }`}
                          >
                            {t.status}
                          </span>
                          <div className="text-[11px] text-[#4b5563] mt-1">
                            {t.trading_days_held}d held
                          </div>
                          <div className="text-[10px] text-[#737b89]">
                            {t.exit_reason ? t.exit_reason.replace(/_/g, " ") : `Due ${t.max_exit_trading_date}`}
                          </div>
                        </td>
                        <td className="py-3 px-3 align-top font-mono-num text-[#111315]">
                          <div>${t.avg_entry_usd.toFixed(2)}</div>
                          <div className="text-[#737b89]">
                            → ${(t.avg_exit_usd ?? t.current_price_usd).toFixed(2)}
                          </div>
                          <div className="text-[10px] text-[#737b89]">
                            {Number(t.qty).toLocaleString("en-US", { maximumFractionDigits: 4 })} sh
                          </div>
                        </td>
                        <td className="py-3 px-3 align-top font-mono-num">
                          <div
                            className={`font-semibold ${
                              pnl >= 0 ? "text-[#0b6b53]" : "text-[#b42318]"
                            }`}
                          >
                            {pnl >= 0 ? "+" : ""}
                            {usd(pnl)}
                          </div>
                          {t.realized_return_pct !== null && (
                            <div
                              className={`text-[11px] ${
                                t.realized_return_pct >= 0 ? "text-[#0b6b53]" : "text-[#b42318]"
                              }`}
                            >
                              {t.realized_return_pct >= 0 ? "+" : ""}
                              {t.realized_return_pct.toFixed(2)}%
                            </div>
                          )}
                        </td>
                        <td className="py-3 px-3 align-top font-mono-num">
                          <span className="font-semibold text-[#16243b]">
                            {t.composite_conviction !== null ? t.composite_conviction.toFixed(1) : "—"}
                          </span>
                          <span className="text-[#737b89]">/100</span>
                        </td>
                        <td className="py-3 px-4 align-top max-w-md">
                          {(() => {
                            const r = t.written_rationale || "";
                            const head = r.match(/Catalyst:\s*(.+?)\s*\(Source:\s*([^,)]+)/);
                            const bull = r.match(/Bull thesis:\s*(.+?)(?:\s*Fundamental impact:|$)/);
                            if (!head) {
                              return (
                                <p className="text-xs text-[#374151] line-clamp-2 leading-relaxed">
                                  {r || "Click row to inspect full trade thesis."}
                                </p>
                              );
                            }
                            return (
                              <>
                                <p className="text-[13px] font-semibold text-[#111315] leading-snug line-clamp-2">
                                  {head[1]}
                                </p>
                                <p className="mt-0.5 text-[11px] text-[#737b89]">via {head[2]}</p>
                                {bull && (
                                  <p className="mt-1 text-xs text-[#374151] line-clamp-2 leading-relaxed">
                                    <span className="font-semibold text-[#16243b]">Why: </span>
                                    {bull[1]}
                                  </p>
                                )}
                              </>
                            );
                          })()}
                          <div className="mt-1.5 flex items-center gap-3">
                            <span className="text-[11px] font-medium text-[#16243b] underline decoration-[#cfc9bc]">
                              Inspect full dossier →
                            </span>
                            {firstLink && (
                              <a
                                href={firstLink.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                onClick={(e) => e.stopPropagation()}
                                className="inline-flex items-center gap-1 text-[11px] text-[#0b6b53] hover:underline font-medium"
                              >
                                Verified News Link
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: SOURCE CREDIBILITY & BAYESIAN LEARNING */}
      {tab === "sources" && (
        <div className="card-institutional overflow-hidden">
          <div className="p-4 border-b border-[#ebe8e0]">
            <h2 className="text-sm font-semibold text-[#111315]">
              Dynamic Bayesian Source Credibility Ledger
            </h2>
            <p className="text-xs text-[#737b89] mt-0.5">
              Sources begin with conservative Beta priors and adjust automatically after every closed trade. Repeated losing signals apply a 1.25x asymmetric penalty and auto-demote unreliable sources to PROBATION or BLOCKED.
            </p>
          </div>
          {data.sources.length === 0 ? (
            <div className="p-8 text-center text-xs text-[#737b89]">
              No news sources loaded yet. Connect PostgreSQL or FastAPI to view live credibility scores.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-[#faf9f6] border-b border-[#e4e1d8] text-[#737b89]">
                    <th className="py-3 px-4">Source</th>
                    <th className="py-3 px-3">Type</th>
                    <th className="py-3 px-3">Credibility Score</th>
                    <th className="py-3 px-3">Closed W / L</th>
                    <th className="py-3 px-4">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#ebe8e0]">
                  {data.sources.map((s) => {
                    const pct = Math.round(s.credibility_score * 100);
                    const barColor =
                      pct >= 70 ? "bg-[#0b6b53]" : pct >= 48 ? "bg-[#9a6b25]" : "bg-[#b42318]";
                    return (
                      <tr key={s.source_key}>
                        <td className="py-3 px-4">
                          <div className="font-medium text-[#111315]">{s.display_name}</div>
                          <div className="font-mono-num text-[11px] text-[#737b89]">{s.source_key}</div>
                        </td>
                        <td className="py-3 px-3 font-mono-num text-[11px] text-[#4b5563]">
                          {s.source_type}
                        </td>
                        <td className="py-3 px-3 w-56">
                          <div className="flex items-center gap-2.5">
                            <div className="flex-1 h-2 rounded-full bg-[#ebe8e0] overflow-hidden">
                              <div className={`h-full ${barColor}`} style={{ width: `${pct}%` }} />
                            </div>
                            <span className="font-mono-num font-semibold text-[#111315] w-12 text-right">
                              {(s.credibility_score * 100).toFixed(1)}%
                            </span>
                          </div>
                        </td>
                        <td className="py-3 px-3 font-mono-num text-[#111315]">
                          {s.total_closed_trades === 0
                            ? "Prior only (0)"
                            : `${s.winning_trades}W / ${s.losing_trades}L (${s.total_closed_trades})`}
                        </td>
                        <td className="py-3 px-4">
                          <span
                            className={`px-2 py-0.5 rounded font-mono-num text-[10px] font-semibold ${
                              s.status === "ACTIVE"
                                ? "bg-[#ecf7f3] text-[#0b6b53]"
                                : s.status === "PROBATION"
                                  ? "bg-[#fdf8eb] text-[#9a6b25]"
                                  : "bg-[#fef2f2] text-[#b42318]"
                            }`}
                          >
                            {s.status}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 3: RISK ALERTS & ACTIVE PILOT RULES */}
      {tab === "risk_rules" && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-5 card-institutional p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#111315]">
                Active Pilot Rules (v{data.active_rules.version})
              </h2>
              <span className="font-mono-num text-[11px] px-2 py-0.5 rounded bg-[#f2efe8] text-[#4b5563]">
                {data.active_rules.source}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-3 text-xs">
              <div className="card-subtle p-3">
                <div className="text-[#737b89]">Max Single Stock</div>
                <div className="font-mono-num font-semibold text-base mt-0.5">
                  {data.active_rules.max_position_pct}%
                </div>
              </div>
              <div className="card-subtle p-3">
                <div className="text-[#737b89]">Min Cash Reserve</div>
                <div className="font-mono-num font-semibold text-base mt-0.5">
                  {data.active_rules.min_cash_reserve_pct}%
                </div>
              </div>
              <div className="card-subtle p-3">
                <div className="text-[#737b89]">Max Hold Period</div>
                <div className="font-mono-num font-semibold text-base mt-0.5">
                  {data.active_rules.max_holding_trading_days} Trading Days
                </div>
              </div>
              <div className="card-subtle p-3">
                <div className="text-[#737b89]">Stop / Take Profit</div>
                <div className="font-mono-num font-semibold text-base mt-0.5">
                  -{data.active_rules.stop_loss_pct}% / +{data.active_rules.take_profit_pct}%
                </div>
              </div>
            </div>
            <div className="space-y-2 text-xs pt-2 border-t border-[#ebe8e0]">
              <div className="flex justify-between">
                <span className="text-[#737b89]">Blocked Sectors</span>
                <span className="font-mono-num text-[#111315]">
                  {data.active_rules.blocked_sectors.join(", ") || "None"}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-[#737b89]">Blocked Tickers</span>
                <span className="font-mono-num text-[#111315]">
                  {data.active_rules.blocked_tickers.join(", ") || "None"}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-[#737b89]">Min Conviction Gate</span>
                <span className="font-mono-num text-[#111315]">
                  {data.active_rules.min_conviction_score} / 100
                </span>
              </div>
              <div className="flex items-center gap-2 pt-2 text-[#0b6b53] font-medium">
                <ShieldCheck className="h-4 w-4" />
                Immutable Locks: Paper-Only · Zero Margin · Verified Links Required
              </div>
            </div>
          </div>

          <div className="lg:col-span-7 card-institutional overflow-hidden">
            <div className="p-4 border-b border-[#ebe8e0]">
              <h2 className="text-sm font-semibold text-[#111315]">
                Deterministic Risk Manager Decisions (Recent 50)
              </h2>
            </div>
            {data.risk_checks.length === 0 ? (
              <div className="p-8 text-center text-xs text-[#737b89]">
                No risk evaluations recorded yet. Every proposed buy/sell logs here automatically.
              </div>
            ) : (
              <div className="divide-y divide-[#ebe8e0] max-h-[420px] overflow-y-auto">
                {data.risk_checks.map((rc) => (
                  <div
                    key={rc.id}
                    className="p-3.5 flex items-start justify-between gap-3 text-xs"
                  >
                    <div className="flex items-start gap-2.5">
                      {rc.approved ? (
                        <CheckCircle2 className="h-4 w-4 text-[#0b6b53] mt-0.5 shrink-0" />
                      ) : (
                        <AlertTriangle className="h-4 w-4 text-[#b42318] mt-0.5 shrink-0" />
                      )}
                      <div>
                        <div className="font-mono-num font-semibold text-[#111315]">
                          {rc.side} {rc.symbol} · {rc.action}
                        </div>
                        {rc.rejection_codes.length > 0 && (
                          <div className="font-mono-num text-[11px] text-[#b42318] mt-0.5">
                            {rc.rejection_codes.join(" · ")}
                          </div>
                        )}
                      </div>
                    </div>
                    <span className="font-mono-num text-[11px] text-[#737b89] shrink-0">
                      {new Date(rc.created_at).toLocaleString("en-US", { timeZone: "America/New_York",
                        month: "short",
                        day: "numeric",
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 4: DAILY COSTS, EMAIL LOG & AUDIT TRAIL */}
      {tab === "costs_audit" && (
        <div className="space-y-5">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {/* Daily Operating Costs */}
            <div className="card-institutional overflow-hidden">
              <div className="p-4 border-b border-[#ebe8e0] flex items-center gap-2">
                <Coins className="h-4 w-4 text-[#9a6b25]" />
                <h2 className="text-sm font-semibold text-[#111315]">
                  Daily Infrastructure &amp; AI Operating Costs
                </h2>
              </div>
              {data.daily_operating_costs.length === 0 ? (
                <div className="p-6 text-xs text-[#737b89]">
                  Daily LLM token usage and amortized hosting costs log automatically on every cycle.
                </div>
              ) : (
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="bg-[#faf9f6] border-b border-[#e4e1d8] text-[#737b89]">
                      <th className="py-2.5 px-4">Date</th>
                      <th className="py-2.5 px-3">LLM API</th>
                      <th className="py-2.5 px-3">Infra</th>
                      <th className="py-2.5 px-3">Tokens</th>
                      <th className="py-2.5 px-4 text-right">Total USD</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#ebe8e0] font-mono-num">
                    {data.daily_operating_costs.map((c) => (
                      <tr key={c.date}>
                        <td className="py-2.5 px-4">{c.date}</td>
                        <td className="py-2.5 px-3">${c.llm_usd.toFixed(4)}</td>
                        <td className="py-2.5 px-3">${c.infra_usd.toFixed(4)}</td>
                        <td className="py-2.5 px-3 text-[#737b89]">
                          {(c.tokens_in + c.tokens_out).toLocaleString("en-US")}
                        </td>
                        <td className="py-2.5 px-4 text-right font-semibold">
                          ${c.total_usd.toFixed(4)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            {/* Email Automation Log */}
            <div className="card-institutional overflow-hidden">
              <div className="p-4 border-b border-[#ebe8e0] flex items-center gap-2">
                <Mail className="h-4 w-4 text-[#16243b]" />
                <h2 className="text-sm font-semibold text-[#111315]">
                  Email Log (squad_1@pg27.mesaschool.co)
                </h2>
              </div>
              {data.recent_emails.length === 0 ? (
                <div className="p-6 text-xs text-[#737b89]">
                  Outbound pre-market reports and inbound Karthik condition-change instructions appear here.
                </div>
              ) : (
                <div className="divide-y divide-[#ebe8e0] max-h-72 overflow-y-auto">
                  {data.recent_emails.map((em) => (
                    <div key={em.id} className="p-3 text-xs space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono-num text-[10px] px-1.5 py-0.5 rounded bg-[#f2efe8] text-[#16243b] font-semibold">
                          {em.direction} · {em.classification}
                        </span>
                        <span className="font-mono-num text-[10px] text-[#737b89]">
                          {new Date(em.processed_at).toLocaleString("en-US", { timeZone: "America/New_York",
                            month: "short",
                            day: "numeric",
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
                        </span>
                      </div>
                      <div className="font-medium text-[#111315]">{em.subject}</div>
                      <div className="text-[11px] text-[#737b89]">
                        From: {em.sender}
                        {em.applied_config_version ? ` · Applied Config v${em.applied_config_version}` : ""}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Tamper-Evident Audit Trail */}
          <div className="card-institutional overflow-hidden">
            <div className="p-4 border-b border-[#ebe8e0]">
              <h2 className="text-sm font-semibold text-[#111315]">
                SHA-256 Hash-Chained Compliance Audit Log
              </h2>
            </div>
            {data.audit_trail.length === 0 ? (
              <div className="p-6 text-xs text-[#737b89]">No audit entries logged yet.</div>
            ) : (
              <div className="divide-y divide-[#ebe8e0] max-h-80 overflow-y-auto font-mono-num text-xs">
                {data.audit_trail.map((a) => (
                  <div key={a.id} className="px-4 py-2.5 flex items-start justify-between gap-4">
                    <div>
                      <span className="text-[#737b89] mr-2">#{a.id}</span>
                      <span className="font-semibold text-[#16243b] mr-2">{a.event_type}</span>
                      <span className="font-sans text-[#374151]">{a.summary}</span>
                    </div>
                    <span className="text-[11px] text-[#737b89] shrink-0">
                      {new Date(a.created_at).toLocaleTimeString("en-US", { timeZone: "America/New_York",
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      <TradeDossierDrawer
        positionId={selectedPositionId}
        onClose={() => setSelectedPositionId(null)}
      />
    </div>
  );
}
