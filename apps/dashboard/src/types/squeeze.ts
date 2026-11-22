// Squeeze Radar types — mirrors market-data-svc GET /api/v1/squeeze[/{symbol}].
//
// The shape deliberately makes it impossible to render a probability without
// its base rate: probabilities live inside `SqueezeHorizon`, which always
// carries `base_rate` and `lift` alongside. A bare percentage invites the
// reader to supply their own prior, which is the failure mode the whole
// surface is built to avoid.

export type SqueezeDirection = 'short' | 'long';
export type SqueezeBand = 'extreme' | 'elevated' | 'building' | 'quiet';

/** Which scan is on screen. Maps to the exchange the scores were computed for. */
export type SqueezeMarket = 'crypto' | 'equity';

export const MARKET_EXCHANGE: Record<SqueezeMarket, string> = {
  crypto: 'binance',
  equity: 'alpaca',
};

/**
 * Where the move already is — measured, never forecast.
 *
 * The same five words the AI layer uses, so the operator can see the model
 * agree or disagree with the measurement rather than read two vocabularies.
 */
export type SqueezeMoveStatus = 'not_started' | 'starting' | 'underway' | 'fired' | 'faded';

export interface SqueezeTape {
  status: SqueezeMoveStatus;
  /** Directional travel from the anchor close to the window's extreme, %. */
  excursion_pct: number | null;
  /** Travel still held at the last close — a spike that retraced shows small. */
  retained_pct: number | null;
  threshold_pct: number | null;
  /** Share of the qualifying move already spent. 1.0 = it already happened. */
  progress: number | null;
  /** Latest bar's volume over its trailing median. */
  volume_ratio: number | null;
  volume_z: number | null;
  anchor_bars: number;
  /** The close the excursion is measured from. Absent on older snapshots. */
  anchor_price?: number | null;
  /** The window's extreme AGAINST the direction — the plan's structural stop. */
  invalidation_price?: number | null;
}

/**
 * What a level is a restatement of. A stable key, not prose: the wording lives
 * in the i18n catalogs so both languages describe the same arithmetic and a
 * rewording never needs a service deploy.
 */
export type SqueezePlanBasis =
  | 'signal_close'
  | 'trigger_break'
  | 'window_extreme'
  | 'quiet_floor'
  | 'event_threshold'
  | 'conditional_typical'
  | 'conditional_high';

export interface SqueezePlanLevel {
  price: number;
  /** Signed distance from the entry, oriented so "toward the target" is positive. */
  pct_from_entry: number;
  basis: SqueezePlanBasis;
}

/**
 * Entry, stop and targets as PRICES — the measured side of the levels column.
 *
 * Every level is a restatement of a number already on the row (the last close,
 * the trigger level, the tape window's opposite extreme, the qualifying
 * threshold, the conditional median and p75). None of it is a validated
 * strategy: two studies asked whether these rows are tradable and both said no,
 * which is why `notTradable` is rendered wherever the plan is.
 */
export interface SqueezePlan {
  horizon_hours: number;
  direction: SqueezeDirection;
  entry: SqueezePlanLevel;
  stop: SqueezePlanLevel;
  targets: SqueezePlanLevel[];
  /** The level a break would cascade through. A landmark, not the entry. */
  trigger: SqueezePlanLevel | null;
  /** Stop distance in ATR. The study's losing stop was exactly 1 ATR. */
  stop_atr_multiple: number | null;
  /** True when the structural stop sat inside the quiet-bar distance. */
  stop_floor_applied: boolean;
  risk_reward: number | null;
}

export interface SqueezeComponent {
  key: string;
  /** Signed contribution in [-1, 1], before the block weight. */
  value: number;
  /** Human-readable reason. Never empty — the decomposition is the contract. */
  note: string;
}

export interface SqueezeFuel {
  /** Always true: the leverage mix is unobservable, so this is a model. */
  assumption_based: boolean;
  /**
   * What the bands measure. Crypto ladders by distance from spot; equities
   * ladder by days of average volume needed to buy the short interest back —
   * the same question ("how much forced buying is within reach") asked of a
   * market with no liquidation price. Absent on pre-equity snapshots.
   */
  unit?: 'price_pct' | 'adv_days';
  bands_pct: number[];
  notional_usd: number[];
  disclaimer?: string;
}

export interface SqueezeHorizon {
  probability: number;
  base_rate: number | null;
  lift: number | null;
  /** True when an input fell outside the model's fitted range and was clamped. */
  extrapolated?: boolean;
  clamped_features?: string[];
}

export interface SqueezeProbability {
  calibrated: boolean;
  model_version: string | null;
  horizons: Record<string, SqueezeHorizon>;
  /** Present only when uncalibrated; explains what the score is instead. */
  disclaimer?: string;
  /** True when any head clamped an out-of-range input for this symbol. */
  extrapolated?: boolean;
  extrapolation_note?: string;
}

/**
 * How far price travels WHEN an event fires — every field conditional on that.
 *
 * Kept structurally separate from `SqueezeHorizon` so the two can never be
 * multiplied by accident: probability x magnitude is an expected return, and
 * this family was measured for one twice and did not have it.
 */
export interface SqueezeExpectedMove {
  /** The move that defines an event here: max(2 x ATR%, 5%). Deterministic. */
  threshold_pct: number;
  /** Median excursion given the event fired. */
  typical_pct: number;
  /** p25 / p75 of the same conditional distribution. */
  low_pct: number;
  high_pct: number;
  /** Median excursion on bars where NO event fired — the "so what" anchor. */
  quiet_pct: number;
  /** True when the 5% floor set the threshold rather than this symbol's ATR. */
  floor_binds: boolean;
  /** This symbol is far outside the volatility range the multiple was measured
   *  on. `threshold_pct` stays exact; typical/range are an extrapolation. */
  extrapolated?: boolean;
  extrapolation_note?: string;
  sample_size: number;
  version: string;
  disclaimer?: string;
}

export interface SqueezeEvidence {
  components?: SqueezeComponent[];
  features?: Record<string, number>;
  fuel?: SqueezeFuel;
  /** Absent on snapshots written before the tape shipped. */
  tape?: SqueezeTape;
  notes?: string[];
  last_close?: number;
}

export interface SqueezeRow {
  symbol: string;
  score: number;
  band: SqueezeBand;
  calibrated: boolean;
  model_version: string | null;
  p_squeeze_24h: number | null;
  p_squeeze_72h: number | null;
  /** The probability required clamping an out-of-range input. */
  extrapolated?: boolean;
  snapshot_at: string;
  evidence: SqueezeEvidence;
  /** Keyed by horizon in hours. Empty when ATR was unavailable. */
  expected_move: Record<string, SqueezeExpectedMove>;
  /** Null when ATR or the conditional move was unavailable for this symbol. */
  plan: SqueezePlan | null;
}

export interface SqueezeList {
  direction: SqueezeDirection;
  exchange: string;
  generated_at: string;
  snapshot_max_age_hours: number;
  count: number;
  /** What each horizon's forecast actually claims, straight from the service. */
  horizons: Record<string, string>;
  /** Base rate per horizon, or null where that head is uncalibrated. Always
   *  present so a probability can never be rendered without its prior. */
  base_rates: Record<string, number | null>;
  results: SqueezeRow[];
}

export interface SqueezeDetail {
  symbol: string;
  exchange: string;
  direction: SqueezeDirection;
  computed_at: string;
  last_close: number;
  score: number;
  band: SqueezeBand;
  probability: SqueezeProbability;
  /** Keyed by horizon in hours. Empty when ATR was unavailable. */
  expected_move: Record<string, SqueezeExpectedMove>;
  /** Null when ATR or the conditional move was unavailable for this symbol. */
  plan: SqueezePlan | null;
  tape?: SqueezeTape;
  components: SqueezeComponent[];
  features: Record<string, number | null>;
  fuel: SqueezeFuel;
  /** Blocks whose FEED was unavailable — not blocks that were merely quiet. */
  gaps: string[];
}
