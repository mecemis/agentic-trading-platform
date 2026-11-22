// Value screen types — the cross-sectional ranking, the market regime it sits
// in, and the AI read on one company.
//
// Every score is nullable on purpose. A block with too few factors has NO
// score, and that is not zero: zero is the cohort mean, which would be a claim
// nobody measured. The UI renders these as a dash, never as 0.

export type ValueMarket = 'bist' | 'us';

export type ValueVerdict = 'undervalued' | 'neutral' | 'excluded';

export interface ValueScoreRow {
  readonly market: ValueMarket;
  readonly as_of: string;
  readonly symbol: string;
  readonly name: string | null;
  readonly sector: string | null;
  readonly cohort: string;
  readonly cohort_size: number;
  readonly period_end: string | null;
  readonly available_from: string | null;
  readonly currency: string | null;
  readonly price: number | null;
  readonly market_cap: number | null;
  readonly enterprise_value: number | null;
  readonly earnings_yield: number | null;
  readonly ebitda_to_ev: number | null;
  readonly book_to_price: number | null;
  readonly sales_to_ev: number | null;
  readonly fcf_yield: number | null;
  readonly gross_profit_to_assets: number | null;
  readonly roe: number | null;
  readonly roa: number | null;
  readonly accruals_inverted: number | null;
  readonly net_debt_to_ebitda_inverted: number | null;
  readonly interest_cover: number | null;
  readonly current_ratio: number | null;
  readonly f_score: number | null;
  readonly fx_position_to_equity: number | null;
  readonly momentum_12_1: number | null;
  readonly above_200d: number | null;
  readonly high_52w_proximity: number | null;
  readonly value_z: number | null;
  readonly quality_z: number | null;
  readonly safety_z: number | null;
  readonly momentum_z: number | null;
  readonly composite: number | null;
  readonly rank_in_cohort: number | null;
  readonly rank_in_market: number | null;
  readonly peer_discount_pct: number | null;
  readonly implied_upside_pct: number | null;
  readonly decile: number | null;
  readonly passed_gates: boolean;
  readonly gate_failures: string | null;
  readonly verdict: ValueVerdict;
}

/** What companies in one decile actually went on to do. The counterweight to
 *  the implied upside: that is arithmetic on today's multiples, this is
 *  measured. An empty list means this market has no matured record yet. */
export interface DecileBaseRate {
  readonly decile: number;
  readonly n: number;
  readonly mean_excess: number;
  readonly hit_rate: number;
}

export interface ValueScreenResponse {
  readonly market: ValueMarket;
  readonly as_of: string | null;
  readonly count: number;
  readonly companies: readonly ValueScoreRow[];
  readonly base_rate_horizon_sessions: number;
  readonly base_rates: readonly DecileBaseRate[];
}

export interface MarketRegimeRow {
  readonly market: ValueMarket;
  readonly as_of: string;
  readonly index_symbol: string | null;
  readonly index_close: number | null;
  readonly index_ma_200: number | null;
  readonly index_above_ma_pct: number | null;
  readonly index_return_12m: number | null;
  readonly trend: string | null;
  readonly breadth_above_200d: number | null;
  readonly breadth_measured: number | null;
  readonly earnings_yield_weighted: number | null;
  readonly earnings_yield_median: number | null;
  readonly risk_free_rate: number | null;
  readonly risk_free_source: string | null;
  readonly equity_risk_premium: number | null;
  readonly inflation_rate: number | null;
  readonly real_risk_free_rate: number | null;
  readonly risk_budget: number;
  readonly risk_budget_reason: string | null;
}

export interface MarketRegimeResponse {
  readonly markets: readonly MarketRegimeRow[];
}

export type CheapnessDriver =
  | 'one_off_earnings'
  | 'stale_book_value'
  | 'declining_business'
  | 'leverage'
  | 'sector_derating'
  | 'cyclical_trough'
  | 'country_or_governance'
  | 'price_lag';

export type ReadVerdict = 'mispriced' | 'value_trap' | 'fairly_priced' | 'insufficient';

export type Conviction = 'strong' | 'moderate' | 'weak' | 'insufficient';

export interface HorizonRead {
  readonly verdict: ReadVerdict;
  readonly conviction: Conviction;
  readonly reasoning: string;
}

export interface TrapRisk {
  readonly risk: string;
  readonly evidence: string;
  readonly observation: string;
}

export interface ValueRead {
  readonly symbol: string;
  readonly market: string;
  readonly cheapness_driver: CheapnessDriver;
  readonly driver_explanation: string;
  readonly medium_term: HorizonRead;
  readonly long_term: HorizonRead;
  readonly trap_risks: readonly TrapRisk[];
  readonly mispricing_case: string;
  readonly what_would_break_it: string;
  readonly evidence_basis: readonly string[];
  readonly regime_note: string;
  readonly caveats: readonly string[];
  readonly disclaimer: string;
}

export interface ValueReadResponse {
  readonly market: string;
  readonly symbol: string;
  readonly analysis: ValueRead;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
}

export type FindingDirection = 'good' | 'bad' | 'neutral';

/** One plain statement about the company, and the figures behind it.
 *  The sentence lives in the locale catalog; the server sends only the key,
 *  the direction and the numbers to interpolate. */
export interface Finding {
  readonly key: string;
  readonly direction: FindingDirection;
  readonly values: Record<string, number | string>;
}

export type FindingGroup = 'valuation' | 'quality' | 'safety' | 'momentum' | 'gates';

export interface FundamentalPeriod {
  readonly period_end: string;
  readonly revenue: number | null;
  readonly gross_margin: number | null;
  readonly operating_margin: number | null;
  readonly net_income: number | null;
  readonly operating_cash_flow: number | null;
  readonly equity: number | null;
  readonly net_debt: number | null;
  readonly f_score: number | null;
  readonly currency: string | null;
}

export interface PeerRow {
  readonly symbol: string;
  readonly name: string | null;
  readonly composite: number | null;
  readonly earnings_yield: number | null;
  readonly roe: number | null;
  readonly f_score: number | null;
  readonly peer_discount_pct: number | null;
}

export interface ValueDetailResponse {
  readonly market: ValueMarket;
  readonly symbol: string;
  readonly company: ValueScoreRow;
  readonly findings: Record<FindingGroup, readonly Finding[]>;
  readonly history: readonly FundamentalPeriod[];
  readonly peers: readonly PeerRow[];
  readonly cohort_size: number;
  readonly base_rate: DecileBaseRate | null;
  readonly base_rate_horizon_sessions: number;
}
