// Contract types for the multi-article news synthesis
// (api-gateway /api/v1/news/synthesis/{symbol}, backed by llm-research-svc).

import type { AnalysisDirection } from '@/types/news';

export interface NewsSynthesis {
  readonly summary: string;
  readonly direction: AnalysisDirection;
  readonly confidence: number;
  readonly key_drivers: readonly string[];
  readonly risk_events: readonly string[];
  readonly discounted: readonly string[];
  readonly disclaimer: string;
}

export interface NewsSynthesisResponse {
  readonly kind: 'news_synthesis';
  readonly symbol: string;
  readonly asset: string;
  readonly window_hours: number;
  readonly article_count: number;
  readonly analyzed_count: number;
  readonly analysis: NewsSynthesis;
  readonly snapshot_generated_at: string;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
}
