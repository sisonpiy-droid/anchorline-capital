"use client";

import React, { useState } from "react";

interface Point {
  timestamp: string;
  equity_usd: number;
  cash_usd: number;
}

export function EquityCurveChart({
  series,
  initialCapital = 100_000,
}: {
  series: Point[];
  initialCapital?: number;
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  if (!series || series.length === 0) {
    return (
      <div className="h-56 flex flex-col items-center justify-center rounded-lg border border-dashed border-[#cfc9bc] bg-[#faf9f6] text-center px-6">
        <div className="text-sm font-medium text-[#111315]">
          Awaiting First Market Snapshot
        </div>
        <p className="text-xs text-[#737b89] mt-1 max-w-md">
          The portfolio equity curve populates automatically as the autonomous runner syncs live Alpaca Paper balances during US market hours (Dec 14–18, 2026).
        </p>
      </div>
    );
  }

  const width = 760;
  const height = 240;
  const padL = 66;
  const padR = 18;
  const padT = 18;
  const padB = 30;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const values = series.map((p) => p.equity_usd);
  const minVal = Math.min(initialCapital, ...values);
  const maxVal = Math.max(initialCapital, ...values);
  const span = Math.max(maxVal - minVal, 500);
  const yMin = minVal - span * 0.12;
  const yMax = maxVal + span * 0.12;

  const toX = (i: number) =>
    series.length === 1 ? padL + plotW / 2 : padL + (i / (series.length - 1)) * plotW;
  const toY = (v: number) => padT + ((yMax - v) / (yMax - yMin)) * plotH;

  const linePath = series
    .map((pt, i) => `${i === 0 ? "M" : "L"} ${toX(i).toFixed(1)} ${toY(pt.equity_usd).toFixed(1)}`)
    .join(" ");

  const areaPath = `${linePath} L ${toX(series.length - 1).toFixed(1)} ${(padT + plotH).toFixed(1)} L ${toX(0).toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

  const lastVal = series[series.length - 1].equity_usd;
  const positive = lastVal >= initialCapital;
  const strokeColor = positive ? "#0b6b53" : "#b42318";
  const fillColor = positive ? "rgba(11, 107, 83, 0.10)" : "rgba(180, 35, 24, 0.08)";
  const baselineY = toY(initialCapital);

  const yTicks = [yMin, (yMin + yMax) / 2, yMax];
  const activePt = hoverIdx !== null ? series[hoverIdx] : series[series.length - 1];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-4 font-mono-num">
          <span className="text-[#737b89]">
            {new Date(activePt.timestamp).toLocaleString("en-US", { timeZone: "America/New_York",
              month: "short",
              day: "numeric",
              hour: "2-digit",
              minute: "2-digit",
            })}
          </span>
          <span className="font-semibold text-[#111315]">
            Equity ${activePt.equity_usd.toLocaleString("en-US", { minimumFractionDigits: 2 })}
          </span>
          <span className="text-[#4b5563]">
            Cash ${activePt.cash_usd.toLocaleString("en-US", { minimumFractionDigits: 2 })}
          </span>
        </div>
        <span className="text-[11px] text-[#737b89]">
          Dashed line: $100,000 starting paper capital
        </span>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full h-auto select-none"
        role="img"
        aria-label="Portfolio Equity Performance Chart"
        onMouseLeave={() => setHoverIdx(null)}
      >
        {yTicks.map((tick, idx) => {
          const y = toY(tick);
          return (
            <g key={idx}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke="#ebe8e0"
                strokeWidth="1"
              />
              <text
                x={padL - 8}
                y={y + 4}
                textAnchor="end"
                fontSize="10"
                fill="#737b89"
                fontFamily="JetBrains Mono, monospace"
              >
                ${Math.round(tick).toLocaleString("en-US")}
              </text>
            </g>
          );
        })}

        <line
          x1={padL}
          y1={baselineY}
          x2={width - padR}
          y2={baselineY}
          stroke="#9aa3b2"
          strokeWidth="1"
          strokeDasharray="4 4"
        />

        <path d={areaPath} fill={fillColor} />
        <path d={linePath} fill="none" stroke={strokeColor} strokeWidth="2.2" />

        {series.map((pt, i) => {
          const cx = toX(i);
          const cy = toY(pt.equity_usd);
          const isHovered = hoverIdx === i;
          return (
            <g key={i}>
              <circle
                cx={cx}
                cy={cy}
                r={isHovered ? 5 : 2.5}
                fill={isHovered ? strokeColor : "#ffffff"}
                stroke={strokeColor}
                strokeWidth="2"
              />
              <rect
                x={cx - Math.max(8, plotW / (series.length * 2))}
                y={padT}
                width={Math.max(16, plotW / series.length)}
                height={plotH}
                fill="transparent"
                onMouseEnter={() => setHoverIdx(i)}
              />
            </g>
          );
        })}

        <text
          x={padL}
          y={height - 8}
          fontSize="10"
          fill="#737b89"
          fontFamily="JetBrains Mono, monospace"
        >
          {new Date(series[0].timestamp).toLocaleDateString("en-US", { timeZone: "America/New_York",
            month: "short",
            day: "numeric",
          })}
        </text>
        <text
          x={width - padR}
          y={height - 8}
          textAnchor="end"
          fontSize="10"
          fill="#737b89"
          fontFamily="JetBrains Mono, monospace"
        >
          {new Date(series[series.length - 1].timestamp).toLocaleDateString("en-US", { timeZone: "America/New_York",
            month: "short",
            day: "numeric",
          })}
        </text>
      </svg>
    </div>
  );
}
