"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  Building2,
  Clock,
  RefreshCw,
  ShieldCheck,
  UserCheck,
  Users,
} from "lucide-react";
import type { HealthData } from "@/lib/types";

export type AudienceRole = "karthik" | "family" | "anand";

interface AppShellProps {
  activeRole: AudienceRole;
  onRoleChange?: (role: AudienceRole) => void;
  health: HealthData | null;
  dataSource: string;
  onRefresh: () => void;
  refreshing: boolean;
  children: React.ReactNode;
}

function formatDualClocks(now: Date): { et: string; ist: string } {
  const et = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(now);
  const ist = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(now);
  return { et, ist };
}

function pilotPhase(now: Date): string {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(now);
  const days = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"];
  if (day < days[0]) {
    const n = Math.ceil((Date.parse(days[0]) - Date.parse(day)) / 86_400_000);
    return `Pilot starts in ${n} day${n === 1 ? "" : "s"} (Dec 14)`;
  }
  if (day > days[4]) return "Pilot complete (Dec 14–18)";
  const i = days.indexOf(day);
  return i >= 0 ? `Pilot day ${i + 1} of 5` : "Pilot in progress";
}

function ago(iso: string | null | undefined, now: Date): string {
  if (!iso) return "no run yet";
  const m = Math.max(0, Math.round((now.getTime() - Date.parse(iso)) / 60_000));
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} d ago`;
}

function StatusStrip({ health }: { health: HealthData | null }) {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const id = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(id);
  }, []);
  if (!health || !now) return null;
  const i = health.integrations;
  const items: Array<[string, boolean]> = [
    ["Alpaca paper account", i.alpaca_paper_configured],
    ["Email reports & inbox", i.email_configured],
    [i.llm_mode === "LIVE_LLM" ? "Live LLM agents" : "LLM agents (fallback)", i.llm_configured],
    ["Audit chain verified", health.audit_chain_verified],
  ];
  return (
    <div className="mb-6 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-xl border border-[#e4e1d8] bg-white px-4 py-2.5 text-xs text-[#4a5160]">
      <span className="font-semibold text-[#16243b]">{pilotPhase(now)}</span>
      <span>US market {health.market_clock.us_market_open ? "open" : "closed"}</span>
      <span>
        Autonomous check:{" "}
        <span className="font-medium text-[#16243b]">{ago(health.last_tick_at, now)}</span>
      </span>
      <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
        {items.map(([label, ok]) => (
          <span key={label} className="inline-flex items-center gap-1.5">
            <span className={`h-1.5 w-1.5 rounded-full ${ok ? "bg-[#34d399]" : "bg-[#c9a24a]"}`} />
            {label}
          </span>
        ))}
      </span>
    </div>
  );
}

export function AppShell({
  activeRole,
  onRoleChange,
  health,
  dataSource,
  onRefresh,
  refreshing,
  children,
}: AppShellProps) {
  const [clocks, setClocks] = useState<{ et: string; ist: string }>({ et: "--:--", ist: "--:--" });

  useEffect(() => {
    const update = () => setClocks(formatDualClocks(new Date()));
    update();
    const id = setInterval(update, 30_000);
    return () => clearInterval(id);
  }, []);

  const navItems: Array<{
    key: AudienceRole;
    href: string;
    label: string;
    sub: string;
    icon: React.ReactNode;
  }> = [
    {
      key: "karthik",
      href: "/karthik",
      label: "Karthik",
      sub: "Investment Head",
      icon: <ShieldCheck className="h-4 w-4" />,
    },
    {
      key: "family",
      href: "/family",
      label: "Client Family",
      sub: "1 of 14 Families",
      icon: <Users className="h-4 w-4" />,
    },
    {
      key: "anand",
      href: "/anand",
      label: "Mr Anand",
      sub: "Owner Summary",
      icon: <UserCheck className="h-4 w-4" />,
    },
  ];

  const isSim = dataSource === "SIMULATION";
  const isLivePaper = dataSource === "ALPACA_PAPER";

  return (
    <div className="min-h-screen flex flex-col">
      {/* Top compliance & market-clock ribbon */}
      <div className="bg-[#16243b] text-[#e6eaf0] text-xs border-b border-[#253754]">
        <div className="max-w-[1380px] mx-auto px-4 sm:px-6 py-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1.5 font-mono-num font-medium text-[#7ee2c4]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#34d399]" />
              PAPER TRADING ONLY
            </span>
            <span className="text-[#7c8da8] hidden sm:inline">·</span>
            <span className="text-[#c5d0e0] hidden sm:inline">
              paper-api.alpaca.markets
            </span>
            <span className="text-[#7c8da8] hidden md:inline">·</span>
            <span className="text-[#c5d0e0] hidden md:inline">
              Pilot Window: Dec 14–18, 2026
            </span>
            {isSim && (
              <span className="px-2 py-0.5 rounded bg-[#9a6b25]/25 border border-[#d4a459]/40 text-[#f5d59c] font-mono-num text-[11px]">
                SIMULATION SANDBOX DATA
              </span>
            )}
            {isLivePaper && (
              <span className="px-2 py-0.5 rounded bg-[#0b6b53]/30 border border-[#34d399]/40 text-[#9bf0d4] font-mono-num text-[11px]">
                LIVE ALPACA PAPER
              </span>
            )}
            {!isSim && !isLivePaper && (
              <span className="px-2 py-0.5 rounded bg-white/10 border border-white/15 text-[#d7dee8] font-mono-num text-[11px]">
                PRE-PILOT STANDBY
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 font-mono-num text-[11px] text-[#c5d0e0]">
            <span className="inline-flex items-center gap-1.5">
              <Clock className="h-3.5 w-3.5 text-[#8ea0bd]" />
              NY {clocks.et} EST · IST {clocks.ist}
            </span>
            {health && (
              <span className="hidden sm:inline text-[#8ea0bd]">
                Rules v{health.pilot_config_version}
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Institutional masthead & 3-audience switcher */}
      <header className="bg-white border-b border-[#e4e1d8] sticky top-0 z-30">
        <div className="max-w-[1380px] mx-auto px-4 sm:px-6 py-3.5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div className="flex items-center justify-between gap-3">
            <Link href="/" className="flex items-center gap-3 group">
              <div className="h-9 w-9 rounded-lg bg-[#16243b] text-white flex items-center justify-center shrink-0">
                <Building2 className="h-5 w-5" />
              </div>
              <div>
                <div className="font-display text-xl font-semibold tracking-tight text-[#111315] leading-tight">
                  Anchorline Capital
                </div>
                <div className="text-[11px] uppercase tracking-[0.12em] text-[#737b89] font-medium">
                  Coimbatore Multi-Family Office · Autonomous US Equities
                </div>
              </div>
            </Link>

            <button
              type="button"
              onClick={onRefresh}
              disabled={refreshing}
              className="lg:hidden inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md border border-[#e4e1d8] bg-[#faf9f6] text-[#111315] hover:bg-[#f0ede5] disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
              Sync
            </button>
          </div>

          <div className="flex items-center justify-between lg:justify-end gap-3">
            <nav
              aria-label="Audience Dashboards"
              className="inline-flex p-1 rounded-lg bg-[#f2efe8] border border-[#e4e1d8] w-full lg:w-auto"
            >
              {navItems.map((item) => {
                const active = activeRole === item.key;
                const classes = `flex-1 lg:flex-initial flex items-center justify-center gap-2 px-3.5 py-1.5 rounded-md text-left transition-colors ${
                  active
                    ? "bg-white text-[#111315] shadow-xs border border-[#e4e1d8]"
                    : "text-[#5a6270] hover:text-[#111315]"
                }`;
                if (onRoleChange) {
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => onRoleChange(item.key)}
                      className={classes}
                    >
                      <span className={active ? "text-[#16243b]" : "text-[#737b89]"}>
                        {item.icon}
                      </span>
                      <span className="leading-tight">
                        <span className="block text-xs font-semibold">{item.label}</span>
                        <span className="block text-[10px] text-[#737b89] hidden sm:block">
                          {item.sub}
                        </span>
                      </span>
                    </button>
                  );
                }
                return (
                  <Link key={item.key} href={item.href} className={classes}>
                    <span className={active ? "text-[#16243b]" : "text-[#737b89]"}>
                      {item.icon}
                    </span>
                    <span className="leading-tight">
                      <span className="block text-xs font-semibold">{item.label}</span>
                      <span className="block text-[10px] text-[#737b89] hidden sm:block">
                        {item.sub}
                      </span>
                    </span>
                  </Link>
                );
              })}
            </nav>

            <button
              type="button"
              onClick={onRefresh}
              disabled={refreshing}
              className="hidden lg:inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-[#e4e1d8] bg-white text-[#111315] hover:bg-[#faf9f6] disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-[1380px] w-full mx-auto px-4 sm:px-6 py-6 sm:py-8">
        <StatusStrip health={health} />
        {children}
      </main>

      <footer className="border-t border-[#e4e1d8] bg-white/70 mt-10">
        <div className="max-w-[1380px] mx-auto px-4 sm:px-6 py-4 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 text-xs text-[#737b89]">
          <div>
            Anchorline Capital Pilot · Paper Trading Exercise Only · Not Investment Advice
          </div>
          <div className="font-mono-num">
            {health?.audit_chain_verified
              ? `SHA-256 Audit Chain Verified (${health.audit_entries} entries)`
              : "Audit Ledger Initializing"}
          </div>
        </div>
      </footer>
    </div>
  );
}
