// Squeeze-analysis types — mirrors llm-research-svc /squeeze-analysis/*.

import type { SqueezeMoveStatus } from '@/types/squeeze';

export type SqueezePressure = 'building' | 'elevated' | 'extreme' | 'fading' | 'absent';
export type SqueezeConviction = 'strong' | 'moderate' | 'weak' | 'insufficient';

/**
 * The model's OWN numbers, kept in their own shape so they can never be passed
 * where a measured one is expected. Rendered under an explicit "AI" label —
 * on the equity scan they are the only numbers, because no calibrated model
 * exists there at all.
 */
export interface SqueezeAssessment {
  readonly move_status: SqueezeMoveStatus;
  readonly assessed_probability_pct: number;
  readonly assessed_move_low_pct: number;
  readonly assessed_move_high_pct: number;
  /**
   * The model's own entry / stop / targets, in the symbol's quote units.
   *
   * 0 and an empty list mean "no view" — the model is told to say so rather
   * than fabricate a level, and the service blanks any set whose stop lands on
   * the wrong side of its entry. So an empty plan here is a real answer, not a
   * missing field, and the column renders it as such.
   */
  readonly suggested_entry_price?: number;
  readonly suggested_stop_price?: number;
  readonly suggested_target_prices?: number[];
}

export interface SqueezeAnalysisBody extends SqueezeAssessment {
  // Re-declared as required: a fresh response always carries all three (the
  // service emits 0 / [] for "no view"), whereas a `SqueezeAssessment` read
  // back out of localStorage may predate the field entirely.
  readonly suggested_entry_price: number;
  readonly suggested_stop_price: number;
  readonly suggested_target_prices: number[];
  readonly pressure: SqueezePressure;
  readonly conviction: SqueezeConviction;
  readonly summary: string;
  /** Why that move status — cites the excursion so far and the volume ratio. */
  readonly move_status_reading: string;
  /** What the assessed probability leans on; says so when it is judgement. */
  readonly assessed_probability_basis: string;
  /** How the probability, its base rate and its lift were used. */
  readonly probability_reading: string;
  /** What the conditional move size means here — never an expected return. */
  readonly move_size_reading: string;
  /** Which supplied number each price came from, and where it departed. */
  readonly levels_reading?: string;
  readonly supporting_evidence: string[];
  readonly contradicting_evidence: string[];
  readonly what_would_confirm: string[];
  readonly what_would_invalidate: string[];
  readonly data_gaps: string[];
  readonly disclaimer: string;
}

export interface SqueezeAnalysisResponse {
  readonly symbol: string;
  readonly exchange: string;
  readonly direction: string;
  readonly analysis: SqueezeAnalysisBody;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
}

export interface SqueezeRankedCandidate extends SqueezeAssessment {
  readonly symbol: string;
  readonly rank: number;
  readonly pressure: SqueezePressure;
  readonly suggested_entry_price: number;
  readonly suggested_stop_price: number;
  readonly suggested_target_prices: number[];
  readonly rationale: string;
}

export interface SqueezeBatchBody {
  readonly ranking: SqueezeRankedCandidate[];
  readonly strongest_symbol: string;
  readonly why_strongest: string;
  readonly common_theme: string;
  readonly cautions: string[];
  readonly disclaimer: string;
}

export interface SqueezeBatchResponse {
  readonly direction: string;
  readonly symbols: string[];
  /** Symbols that had no scoreable read and were left out of the comparison. */
  readonly skipped: string[];
  readonly analysis: SqueezeBatchBody;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
}
