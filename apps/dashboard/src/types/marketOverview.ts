// Market Pulse overview — mirrors market-data-svc GET /api/v1/overview
// (api-gateway /api/v1/market/overview).

export interface FearGreed {
  readonly value: number; // 0..100
  readonly classification: string | null;
  readonly updated_at: string;
  readonly history: readonly number[]; // oldest → newest
}

export type FundingSentiment = 'very_greedy' | 'greedy' | 'neutral' | 'cautious' | 'fearful';

export interface FundingSymbol {
  readonly symbol: string;
  readonly rate_bps: number;
  readonly annualized_pct: number;
}

export interface FundingGauge {
  readonly mean_annualized_pct: number;
  readonly mean_bps: number;
  readonly sentiment: FundingSentiment;
  readonly symbols: readonly FundingSymbol[];
}

export interface Breadth {
  readonly above: number;
  readonly total: number;
  readonly pct: number;
}

export interface Mover {
  readonly symbol: string;
  readonly pct: number;
}

export interface Movers {
  readonly gainers: readonly Mover[];
  readonly losers: readonly Mover[];
}

export interface BtcGauges {
  readonly last: number | null;
  readonly ret_24h: number;
  readonly ret_7d: number;
  readonly realized_vol_30d_pct: number;
}

export interface MarketOverview {
  readonly as_of: string;
  readonly universe_size: number;
  readonly fear_greed: FearGreed | null;
  readonly funding: FundingGauge;
  readonly breadth: Breadth;
  readonly movers: Movers;
  readonly btc: BtcGauges;
}
