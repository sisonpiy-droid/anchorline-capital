# AGENTS.md — 12-Agent Architecture & Responsibility Matrix

Every agent in Anchorline Capital has a strict Pydantic input/output contract (`backend/anchorline/domain/schemas.py`), a defined code-vs-LLM boundary, and auditable telemetry in `agent_decisions`.

| # | Agent | Group | Mode | Input | Output | Measurable Contribution |
|---|---|---|---|---|---|---|
| 1 | **News Discovery Agent** | Intelligence | Deterministic Code | Public RSS/Atom/API feeds (`SEC EDGAR 8-K/4`, `Alpaca News`, `PRNewswire`, `GlobeNewswire`, `Reuters`, `CNBC`, `Yahoo`, `Fed`, `FDA`) | `list[DiscoveredNewsItem]` | Real-time structured event capture with canonical URLs & UTC timestamps. |
| 2 | **News Verification Agent** | Intelligence | Deterministic Code (+ optional LLM disambiguation) | `DiscoveredNewsItem`, `NewsSourceRow`, historical `dedup_hash` | `VerifiedNewsEvent` | Eliminates duplicates, stale headlines, rumors, and dead/paywalled links via live HTTP-200 verification. |
| 3 | **Fundamental Impact Agent** | Research | LLM (with deterministic rule fallback) | `VerifiedNewsEvent`, company sector/profile | `FundamentalImpactAssessment` | Scores revenue, margin, moat impact & catalyst durability (`INTRADAY`/`MULTI_DAY`/`STRUCTURAL`). |
| 4 | **Market Intelligence Agent** | Research | Deterministic Code | Alpaca quotes/bars/SPY benchmark | `MarketSnapshot` | Measures intraday price confirmation, RVOL, ATR volatility, liquidity (ADV), spread, and avoids chasing overextended moves. |
| 5 | **Bull Case Agent** | Decision | LLM (with deterministic template fallback) | `VerifiedNewsEvent`, `FundamentalImpactAssessment`, `MarketSnapshot` | `DebateArgument(stance="BULL")` | Builds strongest evidence-backed upside thesis & catalyst path. |
| 6 | **Bear Case Agent** | Decision | LLM (with deterministic template fallback) | `VerifiedNewsEvent`, `FundamentalImpactAssessment`, `MarketSnapshot`, Bull Case | `DebateArgument(stance="BEAR")` | Adversarially stress-tests downside risks, priced-in risk, and explicit invalidation triggers. |
| 7 | **Quantitative Scoring Agent** | Decision | Deterministic Code | Agents 2–6 outputs + dynamic source credibility & category weights | `QuantScoreBreakdown` | Produces reproducible 0–100 composite conviction score, R:R ratio, and 1–3 day target horizon. |
| 8 | **Portfolio Manager Agent** | Decision | Deterministic Code | Ranked `QuantScoreBreakdown`s, `PortfolioState`, `PilotRules` | `OrderProposal` + full written `TradeThesis` | Allocates capital by conviction & volatility, manages sector diversification, writes auditable dossier. |
| 9 | **Risk Manager Agent** | Execution & Risk | **100% Deterministic Code (Final Veto)** | `OrderProposal`, `PortfolioState`, `PilotRules`, `MarketSnapshot` | `RiskVerdict` & `list[MandatoryExitDecision]` | Hard-enforces paper-only, <=10% cap, cash floor, <=3-day hold, stop/take-profit, duplicate guards, and Karthik email rules. **Cannot be overridden by any LLM.** |
| 10 | **Execution Agent** | Execution & Risk | Deterministic Code | Approved `RiskVerdict`, `OrderProposal` | Alpaca Paper order + reconciled `OrderRow`/`PositionRow` | Places idempotent `client_order_id` orders on `paper-api.alpaca.markets`, handles retries, partial fills, and broker sync. |
| 11 | **Performance & Learning Agent** | Learning | Deterministic Code (Bayesian Beta + EWMA) | Closed `PositionRow`, `NewsSourceRow`, historical outcomes | Updated `credibility_score`, `SourceLearningEventRow` | Down-weights sources & event categories that underperform using shrinkage priors and min-sample damping. |
| 12 | **Audit & Compliance Agent** | Governance | Deterministic Code | Every state transition across Agents 1–11 + Email Engine | Hash-chained `AuditLogRow` + `OperatingCostRow` | Guarantees tamper-evident compliance trail and exact daily LLM + infra cost accounting. |

## Bayesian Source Credibility Formula (Agent 11)

Each source maintains Beta parameters $(\alpha_s, \beta_s)$ initialized from a conservative prior (effective prior strength $N_0 = 10$, preventing single-trade overreaction):

$$\text{credibility}_s = \text{clip}\!\left(\frac{\alpha_s}{\alpha_s + \beta_s},\; 0.15,\; 0.95\right)$$

When a trade originated by source $s$ closes with realized return $r$ (in %):
- Compute magnitude weight $w = \text{clip}(0.5 + |r| / 3.0,\; 0.5,\; 2.0)$.
- Apply gentle forgetting factor $\lambda = 0.97$ to prior counts once `total_closed_trades >= 3` so recent poor performance steadily erodes trust.
- If $r > +0.10\%$ (win): $\alpha_s \leftarrow \lambda \alpha_s + w$, $\beta_s \leftarrow \lambda \beta_s$.
- If $r < -0.10\%$ (loss): $\alpha_s \leftarrow \lambda \alpha_s$, $\beta_s \leftarrow \lambda \beta_s + 1.25 \cdot w$ (asymmetric downside penalty — protecting against bad sources!).
- If `total_closed_trades >= 4` and `credibility_score < 0.45`, source automatically moves to `PROBATION` (and `BLOCKED` below `0.30`).
