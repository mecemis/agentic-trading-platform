// Earnings and ex-dividend agenda — mirrors market-data-svc /api/v1/equity-calendar.
//
// Nullability here is the contract, not laziness. Nasdaq leaves the consensus
// out for roughly half the names and the session hint for about 40%, so both
// arrive as null and must render as "not stated". A blank cell where a number
// belongs reads as zero, which for an EPS estimate is a different claim
// entirely.

/** When in the session the company reports. `unknown` is what the feed says. */
export type EarningsSession = 'pre' | 'post' | 'unknown';

export interface EarningsEvent {
  readonly symbol: string;
  readonly report_date: string;
  readonly session: EarningsSession;
  readonly name: string | null;
  readonly fiscal_quarter_ending: string | null;
  /** Consensus EPS. Null means nobody covers it, not zero. */
  readonly eps_forecast: number | string | null;
  /** How many analysts stand behind the estimate — one is not a consensus. */
  readonly estimate_count: number | null;
  readonly last_year_eps: number | string | null;
  readonly last_year_report_date: string | null;
  readonly market_cap: number | string | null;
  readonly sector: string | null;
  readonly industry: string | null;
  /** Days-to-cover at the latest FINRA settlement — what is positioned into it. */
  readonly days_to_cover: number | string | null;
  readonly watched: boolean;
}

export type EarningsRow = EarningsEvent & Partial<EarningsReaction>;

/**
 * What this company's last few reports were worth.
 *
 * Counts and moves keep separate denominators on purpose: a quarter can carry a
 * surprise with no usable bars, or bars with no consensus. `quarters` counts
 * reports, `measured_moves` counts the ones a price move could be measured for.
 */
export interface EarningsReaction {
  readonly quarters: number | null;
  readonly beats: number | null;
  readonly misses: number | null;
  readonly in_line: number | null;
  readonly avg_surprise_pct: number | string | null;
  /** Median absolute move around the report — the size to plan around. */
  readonly median_abs_move_pct: number | string | null;
  /** Beat the estimate and fell anyway: expectation was already in the price. */
  readonly beat_and_fell: number | null;
  readonly direction_hits: number | null;
  readonly measured_moves: number | null;
}

export interface EarningsQuarter {
  readonly symbol: string;
  readonly report_date: string;
  readonly fiscal_quarter_end: string | null;
  readonly actual_eps: number | string | null;
  readonly consensus_eps: number | string | null;
  readonly surprise_pct: number | string | null;
  /** Report-day move alone. Only describes a company that reported pre-open. */
  readonly move_session_pct: number | string | null;
  /** Close before to close after — contains the reaction either way. */
  readonly move_span_pct: number | string | null;
}

export interface EarningsHistory {
  readonly symbol: string;
  readonly count: number;
  readonly quarters: readonly EarningsQuarter[];
}

export interface DividendEvent {
  readonly symbol: string;
  readonly ex_date: string;
  readonly name: string | null;
  readonly record_date: string | null;
  readonly payment_date: string | null;
  readonly announcement_date: string | null;
  readonly dividend_rate: number | string | null;
  readonly indicated_annual_dividend: number | string | null;
  readonly sector: string | null;
  readonly industry: string | null;
  readonly last_sale: number | string | null;
  readonly watched: boolean;
}

/** How far the STORED agenda reaches — the feed keeps no past and ~3 weeks of future. */
export interface CalendarCoverage {
  readonly earliest: string | null;
  readonly latest: string | null;
  readonly events: number;
  readonly refreshed_at: string | null;
}

export interface EarningsCalendar {
  readonly from: string;
  readonly to: string;
  readonly count: number;
  readonly events: readonly EarningsEvent[];
  readonly coverage: CalendarCoverage;
}

export interface DividendCalendar {
  readonly from: string;
  readonly to: string;
  readonly count: number;
  readonly events: readonly DividendEvent[];
}

/** Where the bar sits — about the ESTIMATE, never about the price. */
export type ExpectationStatus = 'already_priced' | 'room_to_beat' | 'low_bar' | 'unclear';

/** How much this stock has historically moved on its own report. */
export type SurpriseSensitivity = 'high' | 'moderate' | 'low' | 'unknown';

export interface EarningsPreview {
  readonly symbol: string;
  readonly expectation_status: ExpectationStatus;
  readonly surprise_sensitivity: SurpriseSensitivity;
  readonly conviction: 'strong' | 'moderate' | 'weak' | 'insufficient';
  readonly expectation_read: string;
  readonly bar_to_clear: string;
  readonly reaction_read: string;
  readonly positioning_read: string;
  readonly news_read: string;
  readonly watch_for: readonly string[];
  readonly caveats: readonly string[];
  readonly disclaimer: string;
}

export interface EarningsPreviewResponse {
  readonly analysis: EarningsPreview;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
}
