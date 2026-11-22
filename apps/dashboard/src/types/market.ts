// Contract types for the market chart API (api-gateway /api/v1/market/*,
// backed by market-data-svc /api/v1/candles). All timestamps are UTC;
// candle `t` is the open time in epoch seconds.

export type ChartInterval = '1m' | '5m' | '15m' | '30m' | '1h' | '4h' | '1d' | '1w';

export type CandleSource = 'native' | 'aggregate';

export interface CandleDto {
  readonly t: number; // open time, epoch seconds UTC
  readonly o: number;
  readonly h: number;
  readonly l: number;
  readonly c: number;
  readonly v: number; // base volume
  readonly qv: number; // quote volume
  readonly n: number; // trade count
}

export interface CandlesResponse {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly from: string | null;
  readonly to: string | null;
  readonly source: CandleSource;
  readonly source_interval: string | null;
  readonly count: number;
  readonly has_more: boolean;
  readonly next_before: string | null;
  readonly candles: readonly CandleDto[];
}

export interface SeriesCoverage {
  readonly exchange: string;
  readonly symbol: string;
  readonly interval: string;
  readonly first_open_time: string;
  readonly last_open_time: string;
  readonly candle_count: number;
}

export interface IntervalInfo {
  readonly interval: string;
  readonly source: CandleSource;
  readonly source_interval: string | null;
}

export interface MarketMeta {
  readonly generated_at: string;
  readonly cached: boolean;
  readonly supported_intervals: readonly IntervalInfo[];
  readonly series: readonly SeriesCoverage[];
}

// Venue trading-session state (gateway /api/v1/market/session, backed by
// market-data-svc). Drives the session chip + the "delayed ~16 min (SIP)"
// badge on equity charts; 24/7 venues answer with is_24_7 and zero delay.

export interface SessionWindow {
  readonly trading_date: string;
  readonly open_at: string;
  readonly close_at: string;
  readonly is_early_close: boolean;
}

export interface MarketSessionState {
  readonly exchange: string;
  readonly as_of: string;
  readonly is_24_7: boolean;
  readonly state: 'open' | 'closed';
  readonly session: SessionWindow | null;
  readonly previous_session_close: string;
  readonly next_session_open: string;
  readonly data_delay_minutes: number;
}

// Strategy signal overlays — executed orders normalized by the gateway
// (/api/v1/market/signals) from the live/paper execution services.

export type SignalEnvironment = 'live' | 'paper';

export interface ChartSignal {
  readonly t: number; // order time, epoch seconds UTC
  readonly side: 'buy' | 'sell';
  readonly status: string; // filled | partial | rejected | cancelled | submitted
  readonly price: number | null;
  readonly quantity: number;
  readonly strategy_id: string;
  readonly order_id: string;
}

export interface SignalsResponse {
  readonly environment: SignalEnvironment;
  readonly symbol: string;
  readonly from: string | null;
  readonly to: string | null;
  readonly count: number;
  readonly signals: readonly ChartSignal[];
}

export type SignalMarkerKind = 'buy' | 'sell' | 'rejected' | 'intent_rejected' | 'news';

export interface SignalMarkerSpec {
  readonly t: number; // bucketed to the chart interval
  readonly kind: SignalMarkerKind;
  readonly order_id: string;
}

// Intent overlays — risk verdicts normalized by the gateway
// (/api/v1/market/intents) from the audit log.

export interface ChartIntent {
  readonly t: number; // verdict time, epoch seconds UTC
  readonly verdict: 'approved' | 'rejected';
  readonly direction: string | null;
  readonly strategy_id: string;
  readonly quantity: number | null;
  readonly reason: string | null;
  readonly intent_id: string | null;
}

export interface IntentsResponse {
  readonly environment: SignalEnvironment;
  readonly symbol: string;
  readonly count: number;
  readonly intents: readonly ChartIntent[];
}

// Position overlays — open positions normalized by the gateway
// (/api/v1/market/positions) from portfolio-state.

export interface ChartPosition {
  readonly strategy_id: string;
  readonly side: 'long' | 'short';
  readonly quantity: number;
  readonly avg_entry_price: number;
  readonly current_price: number;
  readonly unrealized_pnl: number;
  readonly opened_at: number | null; // epoch seconds UTC
}

export interface PositionsResponse {
  readonly environment: SignalEnvironment;
  readonly symbol: string;
  readonly count: number;
  readonly positions: readonly ChartPosition[];
}

export interface PositionLineSpec {
  readonly price: number;
  readonly side: 'long' | 'short';
  readonly label: string;
}

// Levels overlays — support/resistance, zones, pivots and bias computed by
// market-data-svc (/api/v1/levels), proxied via /api/v1/market/levels.

export interface LevelDto {
  readonly price: number;
  readonly kind: 'support' | 'resistance';
  readonly strength: number;
  readonly touches: number;
  readonly first_touch_t: number; // epoch seconds UTC
  readonly last_touch_t: number;
}

export interface ZoneDto {
  readonly kind: 'accumulation' | 'distribution';
  readonly low: number;
  readonly high: number;
  readonly level_price: number;
}

export interface PivotsDto {
  readonly period: 'day' | 'week';
  readonly period_start_t: number; // epoch seconds UTC
  readonly pp: number;
  readonly r1: number;
  readonly r2: number;
  readonly r3: number;
  readonly s1: number;
  readonly s2: number;
  readonly s3: number;
}

export type BiasDirection = 'up' | 'down' | 'neutral';

export interface BiasDto {
  readonly direction: BiasDirection;
  readonly score: number;
  readonly notes: readonly string[];
}

export interface LevelsResponse {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly lookback: number;
  readonly candle_count: number;
  readonly computed_at: string;
  readonly last_close: number;
  readonly atr: number;
  readonly levels: readonly LevelDto[];
  readonly zones: readonly ZoneDto[];
  readonly pivots: PivotsDto | null;
  readonly bias: BiasDto;
}

// Chart-side rendering specs for level lines and zone bands. `source: 'ai'`
// marks levels proposed by the manual AI analysis (violet, dotted) as opposed
// to deterministically computed ones.

export type LevelLineKind = 'support' | 'resistance' | 'pivot';

export interface LevelLineSpec {
  readonly price: number;
  readonly kind: LevelLineKind;
  readonly source: 'computed' | 'ai' | 'bot';
  readonly label: string;
}

export interface ZoneSpec {
  readonly low: number;
  readonly high: number;
  readonly kind: 'accumulation' | 'distribution';
  readonly source: 'computed' | 'ai' | 'bot';
}
