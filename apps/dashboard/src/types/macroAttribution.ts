// What a share moves WITH, and how much of a given move that accounts for.
//
// Every beta arrives with `measured` beside it. That flag is not decoration:
// sixty sessions of a market whose R² sits near 0.15 produces a large-looking
// oil beta for companies with no oil exposure at all, and the flag is the only
// thing separating a measurement from a coincidence. The UI must never render a
// beta whose `measured` is false as a finding.

export type MacroFactor = 'market' | 'oil' | 'fx';

export interface FactorLoading {
  readonly beta: number | null;
  readonly std_error: number | null;
  readonly t_statistic: number | null;
  /** True when the loading is distinguishable from zero at two standard errors. */
  readonly measured: boolean;
}

export interface FactorBetas {
  readonly window_sessions: number;
  readonly observations: number;
  /** Share of the company's day-to-day movement the three factors explain at all. */
  readonly r_squared: number | null;
  /** Standard deviation of the unexplained part, per session. */
  readonly residual_vol: number | null;
  readonly factors: Readonly<Record<MacroFactor, FactorLoading>>;
}

export interface AttributedSession {
  readonly trade_date: string;
  readonly actual: number;
  readonly market: number;
  readonly oil: number;
  readonly fx: number;
  readonly expected: number;
  readonly residual: number;
  readonly residual_z: number | null;
  /** The factors could not account for this session's move. */
  readonly company_specific: boolean;
  /** Factors with no observation that session — a US holiday, most often. */
  readonly missing: readonly MacroFactor[];
}

export interface AttributionTotals {
  readonly sessions: number;
  readonly actual: number;
  readonly market: number;
  readonly oil: number;
  readonly fx: number;
  readonly expected: number;
  readonly residual: number;
  readonly company_specific_sessions: number;
  /** null when the move is too small for the ratio to mean anything. */
  readonly explained_fraction: number | null;
}

export interface MacroAttributionResponse {
  readonly symbol: string;
  readonly as_of: string;
  readonly available: boolean;
  /** Present only when `available` is false — names why nothing was measured. */
  readonly reason?: string;
  readonly betas?: FactorBetas;
  readonly long_betas?: FactorBetas | null;
  readonly sessions: readonly AttributedSession[];
  readonly totals?: AttributionTotals | null;
}
