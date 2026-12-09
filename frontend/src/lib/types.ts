export interface SupportingLink {
  url: string;
  source?: string;
  http_status?: number | null;
  verified?: boolean;
  published_at?: string;
}

export interface PortfolioMetrics {
  has_live_snapshot: boolean;
  data_source: string;
  captured_at: string | null;
  equity_cents: number;
  cash_cents: number;
  invested_cents: number;
  unrealized_pnl_cents: number;
  realized_pnl_cents: number;
  daily_pnl_cents: number;
  total_return_bps: number;
  open_positions_count: number;
  completed_trades_count: number;
  max_single_position_pct: number;
  compliance_ok: boolean;
}

export interface KarthikTradeRow {
  position_id: string;
  symbol: string;
  sector: string;
  status: string;
  qty: string;
  avg_entry_usd: number;
  current_price_usd: number;
  avg_exit_usd: number | null;
  unrealized_pnl_usd: number;
  realized_pnl_usd: number;
  realized_return_pct: number | null;
  entry_trading_date: string;
  max_exit_trading_date: string;
  trading_days_held: number;
  exit_reason: string | null;
  event_category: string;
  written_rationale: string;
  supporting_links: SupportingLink[];
  composite_conviction: number | null;
}

export interface NewsSourceSummary {
  source_key: string;
  display_name: string;
  source_type: string;
  credibility_score: number;
  total_closed_trades: number;
  winning_trades: number;
  losing_trades: number;
  status: string;
}

export interface RiskCheckItem {
  id: string;
  symbol: string;
  side: string;
  action: string;
  approved: boolean;
  rejection_codes: string[];
  created_at: string;
}

export interface DailyCostItem {
  date: string;
  total_usd: number;
  llm_usd: number;
  infra_usd: number;
  tokens_in: number;
  tokens_out: number;
}

export interface EmailLogItem {
  id: string;
  direction: string;
  sender: string;
  subject: string;
  classification: string;
  applied_config_version: number | null;
  processed_at: string;
}

export interface AuditItem {
  id: number;
  event_type: string;
  actor: string;
  severity: string;
  summary: string;
  created_at: string;
}

export interface PilotRulesPayload {
  version: number;
  source: string;
  effective_from: string;
  max_position_pct: string | number;
  min_cash_reserve_pct: string | number;
  max_holding_trading_days: number;
  target_completed_trades: number;
  trading_halted: boolean;
  halt_reason: string;
  stop_loss_pct: string | number;
  take_profit_pct: string | number;
  min_conviction_score: string | number;
  blocked_tickers: string[];
  blocked_sectors: string[];
  allowed_sectors: string[];
  blocked_sources: string[];
  paper_trading_only: boolean;
  allow_margin_leverage: boolean;
}

export interface KarthikDashboardData {
  audience: "KARTHIK_INVESTMENT_HEAD";
  portfolio: PortfolioMetrics;
  active_rules: PilotRulesPayload;
  positions_and_trades: KarthikTradeRow[];
  sources: NewsSourceSummary[];
  risk_checks: RiskCheckItem[];
  daily_operating_costs: DailyCostItem[];
  recent_emails: EmailLogItem[];
  audit_trail: AuditItem[];
}

export interface AnandDashboardData {
  audience: "MR_ANAND_OWNER";
  summary: {
    portfolio_value_usd: number;
    initial_capital_usd: number;
    total_return_usd: number;
    total_return_pct: number;
    cash_usd: number;
    invested_usd: number;
    exposure_pct: number;
    completed_trades: number;
    target_trades: number;
    data_source: string;
  };
  risk_indicators: {
    paper_trading_locked: boolean;
    single_stock_cap_pct: number;
    max_observed_position_pct: number;
    cash_positive: boolean;
    max_holding_days: number;
    trading_halted: boolean;
    overall_compliance: boolean;
  };
  major_wins: Array<{
    symbol: string;
    realized_pnl_usd: number;
    return_pct: number;
    event_category: string;
  }>;
  major_losses: Array<{
    symbol: string;
    realized_pnl_usd: number;
    return_pct: number;
    event_category: string;
  }>;
  performance_series: Array<{
    timestamp: string;
    equity_usd: number;
    cash_usd: number;
  }>;
  plain_english_brief: string;
}

export interface FamilyHoldingItem {
  symbol: string;
  sector: string;
  status: string;
  family_position_value_usd: number;
  family_pnl_usd: number;
  entry_date: string;
  exit_reason: string | null;
  simple_explanation: string;
}

export interface FamilyDashboardData {
  audience: "CLIENT_FAMILY_REPRESENTATIVE";
  family: {
    family_code: string;
    display_name: string;
    contact_name: string;
    city: string;
    pool_share_pct: number;
  };
  summary: {
    invested_capital_usd: number;
    current_value_usd: number;
    cash_share_usd: number;
    equities_share_usd: number;
    total_return_usd: number;
    total_return_pct: number;
    data_source: string;
  };
  holdings: FamilyHoldingItem[];
  trade_history: FamilyHoldingItem[];
  performance_note: string;
}

export interface TradeDossierData {
  position: {
    id: string;
    symbol: string;
    sector: string;
    status: string;
    qty: string;
    avg_entry_usd: number;
    current_price_usd: number;
    avg_exit_usd: number | null;
    realized_pnl_usd: number;
    unrealized_pnl_usd: number;
    entry_trading_date: string;
    max_exit_trading_date: string;
    trading_days_held: number;
    exit_reason: string | null;
    event_category: string;
  };
  thesis: {
    id: string;
    written_rationale: string;
    composite_conviction: number;
    bull_case: {
      headline_claim?: string;
      key_points?: string[];
      key_risks?: string[];
      price_target_upside_pct?: string | number;
      invalidation_trigger?: string;
    };
    bear_case: {
      headline_claim?: string;
      key_points?: string[];
      key_risks?: string[];
      invalidation_trigger?: string;
    };
    fundamental_impact: {
      revenue_impact_direction?: string;
      margin_impact_direction?: string;
      competitive_position_effect?: string;
      durability_horizon?: string;
      expected_business_impact_score?: string | number;
    };
    market_confirmation: {
      intraday_change_pct?: string | number;
      relative_volume?: string | number;
      market_confirmation_score?: string | number;
    };
    quant_score: Record<string, string | number>;
    supporting_links: SupportingLink[];
  } | null;
  risk_checks: Array<{
    id: string;
    action: string;
    approved: boolean;
    rejection_codes: string[];
    rule_results: Array<{ rule: string; passed: boolean; detail: string }>;
  }>;
  orders: Array<{
    id: string;
    alpaca_order_id: string | null;
    side: string;
    qty: string;
    filled_qty: string;
    filled_avg_usd: number | null;
    status: string;
    submitted_at: string;
  }>;
  agent_trace: Array<{
    agent_name: string;
    stage_order: number;
    execution_mode: string;
    model_used: string;
    verdict: string;
    confidence: number;
    latency_ms: number;
  }>;
}

export interface HealthData {
  status: string;
  mode: string;
  paper_trading_only: boolean;
  alpaca_base_url: string;
  pilot_config_version: number;
  trading_halted: boolean;
  audit_chain_verified: boolean;
  audit_entries: number;
  last_tick_at?: string | null;
  last_tick_status?: string | null;
  market_clock: {
    us_market_open: boolean;
    ny_time: string;
    ist_time: string;
    pilot_window: string;
  };
  integrations: {
    alpaca_paper_configured: boolean;
    email_configured: boolean;
    llm_configured: boolean;
    llm_mode: string;
  };
}
