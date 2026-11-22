// Contract types for the per-pair market AI analysis
// (api-gateway /api/v1/market-analysis/*, backed by llm-research-svc).
// `direction` reuses the news feature's 6-level AnalysisDirection.

import type { AnalysisDirection } from '@/types/news';

export type AnalysisHorizon = 'intraday' | 'days' | 'weeks';

export type LevelImportance = 'major' | 'moderate' | 'minor';

export interface AiPriceLevel {
  readonly price: number;
  readonly importance: LevelImportance;
  readonly rationale: string;
}

export interface AiZone {
  readonly kind: 'accumulation' | 'distribution';
  readonly low: number;
  readonly high: number;
  readonly rationale: string;
}

export interface MarketPairAnalysis {
  readonly summary: string;
  readonly direction: AnalysisDirection;
  readonly confidence: number;
  readonly horizon: AnalysisHorizon;
  readonly technical_read: string;
  readonly news_read: string;
  readonly key_supports: readonly AiPriceLevel[];
  readonly key_resistances: readonly AiPriceLevel[];
  readonly zones: readonly AiZone[];
  readonly catalysts: readonly string[];
  readonly risks: readonly string[];
  readonly invalidation: string;
  readonly disclaimer: string;
}

export interface PairAnalysisResponse {
  readonly kind: 'pair';
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly last_close: number;
  readonly levels_included: boolean;
  readonly news_count: number;
  readonly analysis: MarketPairAnalysis;
  readonly snapshot_generated_at: string;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
}

// LLM fusion mode: the server combines the cached component reads into one
// final directional outlook (deterministic fusion happens client-side).

export interface FusedOutlookAnalysis {
  readonly direction: AnalysisDirection;
  readonly confidence: number;
  readonly horizon: AnalysisHorizon;
  readonly rationale: string;
  readonly agreements: readonly string[];
  readonly conflicts: readonly string[];
  readonly disclaimer: string;
}

export interface FuseOutlookResponse {
  readonly kind: 'outlook_fuse';
  readonly symbol: string;
  readonly components: readonly string[];
  readonly analysis: FusedOutlookAnalysis;
  readonly snapshot_generated_at: string;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
}
