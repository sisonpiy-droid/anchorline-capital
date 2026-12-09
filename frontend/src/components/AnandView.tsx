"use client";

import React from "react";
import { CheckCircle2, ShieldAlert, TrendingDown, TrendingUp } from "lucide-react";
import type { AnandDashboardData } from "@/lib/types";
import { EquityCurveChart } from "./EquityCurveChart";

function usd(val: number): string {
  const sign = val < 0 ? "-" : "";
  return `${sign}$${Math.abs(val).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function AnandView({ data }: { data: AnandDashboardData }) {
  const { summary, risk_indicators } = data;
  const positive = summary.total_return_usd >= 0;

  return (
    <div className="space-y-6">
      {/* Executive Header */}
      <div>
        <div className="text-[11px] font-mono-num uppercase tracking-[0.14em] text-[#737b89]">
          Owner Executive Summary · Anchorline Capital
        </div>
        <h1 className="font-display text-3xl font-semibold text-[#111315] mt-1">
          Mr Anand&apos;s Boardroom Brief
        </h1>
        <p className="text-sm text-[#4b5563] mt-1">
          High-level view of portfolio growth, cash discipline, major wins and losses, and automated committee safeguards.
        </p>
      </div>

      {/* Hero Valuation + Plain-English Narrative */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-5 card-institutional p-6 flex flex-col justify-between">
          <div>
            <div className="text-xs font-medium text-[#737b89]">
              Total Practice Portfolio Value
            </div>
            <div className="font-mono-num text-4xl font-semibold text-[#111315] mt-2 tracking-tight">
              {usd(summary.portfolio_value_usd)}
            </div>
            <div
              className={`font-mono-num text-base font-semibold mt-1.5 ${
                positive ? "text-[#0b6b53]" : "text-[#b42318]"
              }`}
            >
              {positive ? "+" : ""}
              {usd(summary.total_return_usd)} ({positive ? "+" : ""}
              {summary.total_return_pct.toFixed(2)}%)
            </div>
          </div>

          {/* Exposure vs Cash bar */}
          <div className="mt-6 pt-4 border-t border-[#ebe8e0] space-y-2">
            <div className="flex justify-between text-xs">
              <span className="text-[#4b5563]">
                Invested: <strong className="font-mono-num">{usd(summary.invested_usd)}</strong> ({summary.exposure_pct.toFixed(1)}%)
              </span>
              <span className="text-[#0b6b53]">
                Cash: <strong className="font-mono-num">{usd(summary.cash_usd)}</strong>
              </span>
            </div>
            <div className="h-2.5 rounded-full bg-[#e6f4ee] overflow-hidden">
              <div
                className="h-full bg-[#16243b] rounded-full transition-all"
                style={{ width: `${Math.min(100, Math.max(0, summary.exposure_pct))}%` }}
              />
            </div>
            <div className="flex justify-between text-[11px] font-mono-num text-[#737b89]">
              <span>Starting Capital: {usd(summary.initial_capital_usd)}</span>
              <span>
                Completed Trades: {summary.completed_trades} / {summary.target_trades}
              </span>
            </div>
          </div>
        </div>

        <div className="lg:col-span-7 card-institutional p-6">
          <div className="text-xs font-semibold uppercase tracking-wider text-[#4b5563] mb-3">
            Performance Over Time
          </div>
          <EquityCurveChart
            series={data.performance_series}
            initialCapital={summary.initial_capital_usd}
          />
        </div>
      </div>

      {/* Plain-English System Performance Brief */}
      <div className="card-institutional p-5 bg-[#faf9f6]">
        <div className="text-xs font-semibold uppercase tracking-wider text-[#16243b]">
          How the Autonomous AI System Is Performing
        </div>
        <p className="text-sm text-[#111315] leading-relaxed mt-1.5">
          {data.plain_english_brief}
        </p>
      </div>

      {/* Committee Risk Safeguards Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          {
            label: "Paper Account Lock",
            value: risk_indicators.paper_trading_locked ? "Enforced" : "Warning",
            sub: "Zero real capital at risk",
            ok: risk_indicators.paper_trading_locked,
          },
          {
            label: "Single-Stock Concentration",
            value: `${risk_indicators.max_observed_position_pct.toFixed(2)}% / ${risk_indicators.single_stock_cap_pct}%`,
            sub: "Hard deterministic ceiling",
            ok: risk_indicators.max_observed_position_pct <= risk_indicators.single_stock_cap_pct + 0.25,
          },
          {
            label: "Cash Discipline",
            value: risk_indicators.cash_positive ? "Positive Cash" : "Alert",
            sub: "Zero margin or leverage",
            ok: risk_indicators.cash_positive,
          },
          {
            label: "Exit Discipline",
            value: `<= ${risk_indicators.max_holding_days} Trading Days`,
            sub: risk_indicators.trading_halted ? "New buys currently halted" : "Automated exit monitor active",
            ok: risk_indicators.overall_compliance,
          },
        ].map((item) => (
          <div key={item.label} className="card-institutional p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs text-[#737b89]">{item.label}</span>
              {item.ok ? (
                <CheckCircle2 className="h-4 w-4 text-[#0b6b53]" />
              ) : (
                <ShieldAlert className="h-4 w-4 text-[#b42318]" />
              )}
            </div>
            <div className="font-mono-num text-base font-semibold text-[#111315] mt-1.5">
              {item.value}
            </div>
            <div className="text-[11px] text-[#737b89] mt-0.5">{item.sub}</div>
          </div>
        ))}
      </div>

      {/* Major Wins & Losses */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        <div className="card-institutional p-5">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#0b6b53]">
            <TrendingUp className="h-4 w-4" />
            Major Wins
          </div>
          {data.major_wins.length === 0 ? (
            <p className="text-xs text-[#737b89] mt-3">
              Top realized winning trades will appear here as positions close.
            </p>
          ) : (
            <div className="mt-3 divide-y divide-[#ebe8e0]">
              {data.major_wins.map((w, i) => (
                <div key={i} className="py-2.5 flex items-center justify-between text-xs">
                  <div>
                    <span className="font-mono-num font-semibold text-sm text-[#111315]">
                      {w.symbol}
                    </span>
                    <span className="text-[#737b89] ml-2">
                      {w.event_category.replace(/_/g, " ")}
                    </span>
                  </div>
                  <div className="font-mono-num font-semibold text-[#0b6b53]">
                    +{usd(w.realized_pnl_usd)} (+{w.return_pct.toFixed(2)}%)
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="card-institutional p-5">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#b42318]">
            <TrendingDown className="h-4 w-4" />
            Major Losses
          </div>
          {data.major_losses.length === 0 ? (
            <p className="text-xs text-[#737b89] mt-3">
              No realized losing trades recorded yet. Hard stop-losses protect against large single-stock drawdowns.
            </p>
          ) : (
            <div className="mt-3 divide-y divide-[#ebe8e0]">
              {data.major_losses.map((l, i) => (
                <div key={i} className="py-2.5 flex items-center justify-between text-xs">
                  <div>
                    <span className="font-mono-num font-semibold text-sm text-[#111315]">
                      {l.symbol}
                    </span>
                    <span className="text-[#737b89] ml-2">
                      {l.event_category.replace(/_/g, " ")}
                    </span>
                  </div>
                  <div className="font-mono-num font-semibold text-[#b42318]">
                    {usd(l.realized_pnl_usd)} ({l.return_pct.toFixed(2)}%)
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
