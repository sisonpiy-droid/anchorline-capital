"use client";

import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
  X,
} from "lucide-react";
import type { TradeDossierData } from "@/lib/types";

interface TradeDossierDrawerProps {
  positionId: string | null;
  onClose: () => void;
}

export function TradeDossierDrawer({ positionId, onClose }: TradeDossierDrawerProps) {
  const [dossier, setDossier] = useState<TradeDossierData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!positionId) return;
    let active = true;
    setLoading(true);
    setError(null);
    fetch(`/api/trades/${encodeURIComponent(positionId)}`)
      .then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return (await r.json()) as TradeDossierData;
      })
      .then((data) => {
        if (active) setDossier(data);
      })
      .catch(() => {
        if (active) setError("Could not load complete trade dossier.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [positionId]);

  if (!positionId) return null;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/40 backdrop-blur-[1px] flex justify-end"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl bg-[#f6f5f0] h-full overflow-y-auto border-l border-[#cfc9bc] shadow-2xl p-6 space-y-5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-[#e4e1d8] pb-4">
          <div>
            <div className="text-[11px] font-mono-num uppercase tracking-wider text-[#737b89]">
              Auditable Investment Dossier
            </div>
            <h2 className="font-display text-2xl font-semibold text-[#111315] mt-0.5">
              {dossier ? `${dossier.position.symbol} · ${dossier.position.sector}` : "Loading Trade..."}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close trade dossier"
            className="p-2 rounded-lg border border-[#e4e1d8] bg-white hover:bg-[#faf9f6] text-[#4b5563]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {loading && (
          <div className="p-8 text-center text-sm text-[#737b89]">
            Loading thesis, bull/bear debate, risk checks, and agent trace...
          </div>
        )}
        {error && (
          <div className="p-4 rounded-lg bg-[#fef2f2] border border-[#fecaca] text-sm text-[#b42318]">
            {error}
          </div>
        )}

        {dossier && !loading && (
          <>
            {/* Key Position Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="card-institutional p-3">
                <div className="text-[11px] text-[#737b89]">Status & Hold</div>
                <div className="font-mono-num text-sm font-semibold mt-1">
                  {dossier.position.status} · {dossier.position.trading_days_held}d
                </div>
                <div className="text-[11px] text-[#737b89] mt-0.5">
                  Max exit {dossier.position.max_exit_trading_date}
                </div>
              </div>
              <div className="card-institutional p-3">
                <div className="text-[11px] text-[#737b89]">Entry / Exit</div>
                <div className="font-mono-num text-sm font-semibold mt-1">
                  ${dossier.position.avg_entry_usd.toFixed(2)}
                  {dossier.position.avg_exit_usd !== null
                    ? ` → $${dossier.position.avg_exit_usd.toFixed(2)}`
                    : ` (${dossier.position.qty} sh)`}
                </div>
                <div className="text-[11px] text-[#737b89] mt-0.5">
                  {(dossier.position.exit_reason || "OPEN POSITION").replace(/_/g, " ")}
                </div>
              </div>
              <div className="card-institutional p-3">
                <div className="text-[11px] text-[#737b89]">P&amp;L</div>
                <div
                  className={`font-mono-num text-sm font-semibold mt-1 ${
                    (dossier.position.status === "CLOSED"
                      ? dossier.position.realized_pnl_usd
                      : dossier.position.unrealized_pnl_usd) >= 0
                      ? "text-[#0b6b53]"
                      : "text-[#b42318]"
                  }`}
                >
                  {(dossier.position.status === "CLOSED"
                    ? dossier.position.realized_pnl_usd
                    : dossier.position.unrealized_pnl_usd) >= 0
                    ? "+"
                    : ""}
                  $
                  {(dossier.position.status === "CLOSED"
                    ? dossier.position.realized_pnl_usd
                    : dossier.position.unrealized_pnl_usd
                  ).toLocaleString("en-US", { minimumFractionDigits: 2 })}
                </div>
                <div className="text-[11px] text-[#737b89] mt-0.5">
                  {dossier.position.event_category.replace(/_/g, " ")}
                </div>
              </div>
              <div className="card-institutional p-3">
                <div className="text-[11px] text-[#737b89]">Conviction</div>
                <div className="font-mono-num text-sm font-semibold mt-1 text-[#16243b]">
                  {dossier.thesis ? `${dossier.thesis.composite_conviction.toFixed(1)} / 100` : "—"}
                </div>
                <div className="text-[11px] text-[#737b89] mt-0.5">8-Factor Quant</div>
              </div>
            </div>

            {/* Written Investment Rationale + Verified Links */}
            {dossier.thesis && (
              <div className="card-institutional p-4 space-y-3">
                <div className="text-xs font-semibold uppercase tracking-wider text-[#4b5563]">
                  Written Investment Rationale
                </div>
                <p className="text-sm text-[#111315] leading-relaxed">
                  {dossier.thesis.written_rationale}
                </p>
                {dossier.thesis.supporting_links.length > 0 && (
                  <div className="pt-2 border-t border-[#ebe8e0] space-y-1.5">
                    <div className="text-[11px] font-medium text-[#737b89]">
                      Verified Supporting News &amp; Filings
                    </div>
                    {dossier.thesis.supporting_links.map((lk, idx) => (
                      <a
                        key={idx}
                        href={lk.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="flex items-center justify-between gap-2 p-2 rounded-md bg-[#faf9f6] border border-[#e4e1d8] hover:border-[#0b6b53] text-xs text-[#0b6b53] font-medium"
                      >
                        <span className="truncate">{lk.url}</span>
                        <span className="inline-flex items-center gap-1 shrink-0 font-mono-num text-[11px]">
                          HTTP {lk.http_status || 200}
                          <ExternalLink className="h-3.5 w-3.5" />
                        </span>
                      </a>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Bull vs Bear Adversarial Debate */}
            {dossier.thesis && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="card-institutional p-4 space-y-2 border-l-4 border-l-[#0b6b53]">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-[#0b6b53]">
                    <TrendingUp className="h-4 w-4" />
                    Bull Case Agent
                  </div>
                  <p className="text-xs font-medium text-[#111315]">
                    {dossier.thesis.bull_case.headline_claim || "Positive catalyst thesis."}
                  </p>
                  <ul className="space-y-1 text-xs text-[#4b5563] list-disc pl-4">
                    {(dossier.thesis.bull_case.key_points || []).map((pt, i) => (
                      <li key={i}>{pt}</li>
                    ))}
                  </ul>
                </div>

                <div className="card-institutional p-4 space-y-2 border-l-4 border-l-[#b42318]">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-[#b42318]">
                    <TrendingDown className="h-4 w-4" />
                    Bear Case Adversary
                  </div>
                  <p className="text-xs font-medium text-[#111315]">
                    {dossier.thesis.bear_case.headline_claim || "Downside risk challenge."}
                  </p>
                  <ul className="space-y-1 text-xs text-[#4b5563] list-disc pl-4">
                    {(dossier.thesis.bear_case.key_points || []).map((pt, i) => (
                      <li key={i}>{pt}</li>
                    ))}
                  </ul>
                </div>
              </div>
            )}

            {/* Deterministic Risk Manager Verification */}
            {dossier.risk_checks.length > 0 && (
              <div className="card-institutional p-4 space-y-2.5">
                <div className="text-xs font-semibold uppercase tracking-wider text-[#4b5563]">
                  Deterministic Risk Manager Audit (Zero LLM Override)
                </div>
                {dossier.risk_checks.map((rc) => (
                  <div key={rc.id} className="space-y-1.5">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-mono-num font-semibold text-[#111315]">
                        Verdict: {rc.action}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded font-mono-num text-[11px] ${
                          rc.approved
                            ? "bg-[#ecf7f3] text-[#0b6b53]"
                            : "bg-[#fef2f2] text-[#b42318]"
                        }`}
                      >
                        {rc.approved ? "APPROVED" : "REJECTED"}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 gap-1">
                      {rc.rule_results.map((r, idx) => (
                        <div
                          key={idx}
                          className="flex items-start gap-2 text-xs py-1 border-b border-[#f0ede5] last:border-0"
                        >
                          {r.passed ? (
                            <CheckCircle2 className="h-3.5 w-3.5 text-[#0b6b53] shrink-0 mt-0.5" />
                          ) : (
                            <ShieldAlert className="h-3.5 w-3.5 text-[#b42318] shrink-0 mt-0.5" />
                          )}
                          <div>
                            <span className="font-mono-num text-[11px] font-medium text-[#111315]">
                              {r.rule}
                            </span>
                            <span className="text-[#5a6270] ml-2">{r.detail}</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* Agent Execution Waterfall */}
            {dossier.agent_trace.length > 0 && (
              <div className="card-institutional p-4 space-y-2">
                <div className="text-xs font-semibold uppercase tracking-wider text-[#4b5563]">
                  Multi-Agent Pipeline Trace
                </div>
                <div className="space-y-1.5">
                  {dossier.agent_trace.map((st, idx) => (
                    <div
                      key={idx}
                      className="flex items-center justify-between text-xs py-1.5 border-b border-[#f0ede5] last:border-0"
                    >
                      <div className="flex items-center gap-2">
                        <span className="font-mono-num text-[11px] px-1.5 py-0.5 rounded bg-[#f2efe8] text-[#4b5563]">
                          #{st.stage_order}
                        </span>
                        <span className="font-medium text-[#111315]">{st.agent_name}</span>
                        <span className="text-[10px] font-mono-num text-[#737b89]">
                          {st.model_used}
                        </span>
                      </div>
                      <div className="flex items-center gap-3 font-mono-num text-[11px]">
                        <span className="text-[#16243b] font-medium">{st.verdict}</span>
                        <span className="text-[#737b89]">{st.latency_ms}ms</span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
