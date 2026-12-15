"use client";

import React, { useMemo, useState } from "react";

interface Point {
  timestamp: string;
  equity_usd: number;
  cash_usd: number;
}

// Pilot sessions (US market hours, 09:30-16:00 ET). The x-axis is "market time": nights and
// weekends are removed, so the line stays continuous instead of showing days of flat history.
const PILOT_DAYS = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"];
const SESSION_MIN = 390;
const NY = "America/New_York";

function nyParts(ts: string) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: NY,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(new Date(ts));
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "0";
  const hour = Number(get("hour")) % 24;
  return {
    day: `${get("year")}-${get("month")}-${get("day")}`,
    minutes: hour * 60 + Number(get("minute")),
  };
}

/** 0..1 position of a timestamp along the 5 pilot sessions, or null if outside the pilot. */
function sessionPos(ts: string): number | null {
  const { day, minutes } = nyParts(ts);
  const idx = PILOT_DAYS.indexOf(day);
  if (idx < 0) return null;
  const into = Math.min(SESSION_MIN, Math.max(0, minutes - (9 * 60 + 30)));
  return (idx * SESSION_MIN + into) / (PILOT_DAYS.length * SESSION_MIN);
}

const usd = (v: number) =>
  `$${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export function EquityCurveChart({
  series,
  initialCapital = 100_000,
}: {
  series: Point[];
  initialCapital?: number;
}) {
  const [hover, setHover] = useState<number | null>(null);

  const pts = useMemo(() => {
    const out: { x: number; p: Point }[] = [];
    for (const p of series ?? []) {
      const x = sessionPos(p.timestamp);
      if (x !== null) out.push({ x, p });
    }
    out.sort((a, b) => a.x - b.x);
    return out;
  }, [series]);

  if (pts.length === 0) {
    return (
      <div className="flex h-56 flex-col items-center justify-center rounded-xl border border-dashed border-[#cfc9bc] bg-[#faf9f6] px-6 text-center">
        <div className="text-sm font-medium text-[#111315]">Pilot starts Monday, Dec 14</div>
        <p className="mt-1 max-w-md text-xs text-[#737b89]">
          The equity curve fills in automatically as the system syncs the Alpaca paper account during
          US market hours (Dec 14-18, 2026).
        </p>
      </div>
    );
  }

  const W = 760;
  const H = 260;
  const padL = 62;
  const padR = 16;
  const padT = 16;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const values = pts.map((d) => d.p.equity_usd);
  const lo = Math.min(initialCapital, ...values);
  const hi = Math.max(initialCapital, ...values);
  const span = Math.max(hi - lo, 400);
  const yMin = lo - span * 0.18;
  const yMax = hi + span * 0.18;
  const toX = (x: number) => padL + x * plotW;
  const toY = (v: number) => padT + ((yMax - v) / (yMax - yMin)) * plotH;

  const line = pts
    .map((d, i) => `${i ? "L" : "M"} ${toX(d.x).toFixed(1)} ${toY(d.p.equity_usd).toFixed(1)}`)
    .join(" ");
  const last = pts[pts.length - 1];
  const first = pts[0];
  const base = toY(initialCapital);
  const up = last.p.equity_usd >= initialCapital;
  const stroke = up ? "#0b6b53" : "#b42318";
  const gradId = up ? "eq-up" : "eq-down";
  const area = `${line} L ${toX(last.x).toFixed(1)} ${base.toFixed(1)} L ${toX(first.x).toFixed(1)} ${base.toFixed(1)} Z`;

  const active = hover !== null ? pts[hover] : last;
  const delta = active.p.equity_usd - initialCapital;
  const ticks = [yMin + (yMax - yMin) * 0.1, initialCapital, yMax - (yMax - yMin) * 0.1];

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const t = (((e.clientX - r.left) / r.width) * W - padL) / plotW;
    let best = 0;
    for (let i = 1; i < pts.length; i++) {
      if (Math.abs(pts[i].x - t) < Math.abs(pts[best].x - t)) best = i;
    }
    setHover(best);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="font-mono-num text-[11px] uppercase tracking-wider text-[#737b89]">
            {hover === null ? "Latest" : "At"}{" "}
            {new Date(active.p.timestamp).toLocaleString("en-US", {
              timeZone: NY,
              weekday: "short",
              month: "short",
              day: "numeric",
              hour: "numeric",
              minute: "2-digit",
            })}{" "}
            ET
          </div>
          <div className="mt-0.5 flex items-baseline gap-3">
            <span className="text-2xl font-semibold text-[#111315]">{usd(active.p.equity_usd)}</span>
            <span
              className={`font-mono-num text-sm font-semibold ${delta >= 0 ? "text-[#0b6b53]" : "text-[#b42318]"}`}
            >
              {delta >= 0 ? "+" : "-"}
              {usd(Math.abs(delta))} ({((delta / initialCapital) * 100).toFixed(2)}%)
            </span>
          </div>
        </div>
        <div className="flex items-center gap-4 text-[11px] text-[#737b89]">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-0.5 w-4" style={{ background: stroke }} /> Portfolio equity
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-4 border-t border-dashed border-[#9aa3b2]" /> $100,000 start
          </span>
        </div>
      </div>

      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="h-auto w-full select-none"
        role="img"
        aria-label="Portfolio equity across the five pilot trading sessions"
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
      >
        <defs>
          <linearGradient id="eq-up" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#0b6b53" stopOpacity="0.22" />
            <stop offset="100%" stopColor="#0b6b53" stopOpacity="0.02" />
          </linearGradient>
          <linearGradient id="eq-down" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#b42318" stopOpacity="0.02" />
            <stop offset="100%" stopColor="#b42318" stopOpacity="0.20" />
          </linearGradient>
        </defs>

        <rect
          x={toX(last.x)}
          y={padT}
          width={Math.max(0, plotW * (1 - last.x))}
          height={plotH}
          fill="#f4f2ea"
          opacity="0.7"
        />

        {PILOT_DAYS.map((d, i) => {
          const x0 = padL + (i / PILOT_DAYS.length) * plotW;
          const label = new Date(`${d}T12:00:00Z`).toLocaleDateString("en-US", {
            timeZone: "UTC",
            weekday: "short",
            day: "numeric",
          });
          return (
            <g key={d}>
              {i > 0 && (
                <line x1={x0} y1={padT} x2={x0} y2={padT + plotH} stroke="#e4e1d8" strokeWidth="1" />
              )}
              <text
                x={x0 + plotW / PILOT_DAYS.length / 2}
                y={H - 10}
                textAnchor="middle"
                fontSize="10"
                fill="#737b89"
                fontFamily="JetBrains Mono, monospace"
              >
                {label}
              </text>
            </g>
          );
        })}

        {ticks.map((t, i) => (
          <g key={i}>
            <line x1={padL} y1={toY(t)} x2={W - padR} y2={toY(t)} stroke="#ebe8e0" strokeWidth="1" />
            <text
              x={padL - 8}
              y={toY(t) + 3.5}
              textAnchor="end"
              fontSize="10"
              fill="#737b89"
              fontFamily="JetBrains Mono, monospace"
            >
              ${Math.round(t).toLocaleString("en-US")}
            </text>
          </g>
        ))}

        <line x1={padL} y1={base} x2={W - padR} y2={base} stroke="#9aa3b2" strokeWidth="1" strokeDasharray="4 4" />

        <path d={area} fill={`url(#${gradId})`} />
        <path d={line} fill="none" stroke={stroke} strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" />

        {hover !== null && (
          <line
            x1={toX(active.x)}
            y1={padT}
            x2={toX(active.x)}
            y2={padT + plotH}
            stroke="#16243b"
            strokeWidth="1"
            strokeDasharray="2 3"
            opacity="0.5"
          />
        )}
        <circle cx={toX(active.x)} cy={toY(active.p.equity_usd)} r="4.5" fill="#fff" stroke={stroke} strokeWidth="2.2" />
        {hover === null && (
          <circle cx={toX(last.x)} cy={toY(last.p.equity_usd)} r="4.5" fill="none" stroke={stroke} strokeWidth="1.5">
            <animate attributeName="r" values="4.5;11" dur="2s" repeatCount="indefinite" />
            <animate attributeName="opacity" values="0.7;0" dur="2s" repeatCount="indefinite" />
          </circle>
        )}
      </svg>
    </div>
  );
}
