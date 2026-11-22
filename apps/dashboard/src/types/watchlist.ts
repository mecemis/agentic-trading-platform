// Types for the watchlist feature (market-data-svc via api-gateway).

export interface WatchlistEntry {
  readonly entry_id: string;
  readonly owner: string;
  readonly symbol: string;
  readonly exchange: string;
  readonly added_at: string;
  readonly entry_price: number;
  readonly entry_price_source: string;
  readonly last_price: number;
  readonly last_price_at: string;
  readonly current_change_pct: number;
  readonly highest_price_since_added: number;
  readonly lowest_price_since_added: number;
  readonly max_gain_pct: number;
  readonly max_drawdown_pct: number;
  readonly updated_at: string;
  readonly note: string | null;
}

export interface WatchlistResponse {
  readonly generated_at: string;
  readonly owner: string;
  readonly count: number;
  readonly entries: readonly WatchlistEntry[];
}

export interface AddWatchlistResponse {
  readonly created: boolean;
  readonly entry: WatchlistEntry;
}

export type WatchlistSort = 'top_gainers' | 'top_losers' | 'newest' | 'symbol';

export type PctTone = 'positive' | 'negative' | 'neutral';
