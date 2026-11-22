// Types for the news feature (llm-research-svc `news` schema via api-gateway).

export type NewsRelevance = 'direct' | 'indirect' | 'broad_market';

export type NewsContentStatus =
  | 'pending'
  | 'extracted'
  | 'skipped_robots'
  | 'skipped_paywall'
  | 'failed'
  | 'too_large'
  | 'unsupported';

export type NewsAnalysisStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';

export interface NewsAssetRef {
  readonly asset: string;
  readonly symbol: string | null;
  readonly relevance: NewsRelevance;
  readonly match_source: string;
  readonly confidence: number;
}

export interface NewsArticleListItem {
  readonly article_id: string;
  readonly title: string;
  readonly publisher: string;
  readonly canonical_url: string;
  readonly source: string;
  readonly source_url: string;
  readonly published_at: string;
  readonly published_at_precision: 'minute' | 'day' | 'unknown';
  readonly content_status: NewsContentStatus;
  readonly ingested_at: string;
  /** Relevance of this article for the queried asset (null when unfiltered). */
  readonly relevance: NewsRelevance | null;
  readonly matched_alias: string | null;
  readonly confidence: number | null;
  readonly assets: readonly NewsAssetRef[];
  readonly latest_analysis_id: string | null;
  readonly analysis_status: NewsAnalysisStatus | null;
  readonly cluster_id?: string;
  readonly cluster_size?: number;
}

export interface NewsArticlesResponse {
  readonly articles: readonly NewsArticleListItem[];
  readonly count: number;
  readonly symbol: string | null;
  readonly include_broad: boolean;
}

export type NewsFeedbackVerdict = 'correct' | 'incorrect';

export interface NewsFeedback {
  readonly feedback_id: string;
  readonly target: 'mapping' | 'analysis';
  readonly asset: string | null;
  readonly analysis_id: string | null;
  readonly verdict: NewsFeedbackVerdict;
  readonly note: string;
  readonly submitted_by: string;
  readonly submitted_at: string;
}

export interface NewsArticleDetail {
  readonly article_id: string;
  readonly dedup_key: string;
  readonly canonical_url: string;
  readonly title: string;
  readonly publisher: string;
  readonly source: string;
  readonly source_url: string;
  readonly raw_tags: readonly string[];
  readonly published_at: string;
  readonly published_at_precision: 'minute' | 'day' | 'unknown';
  readonly body: string;
  readonly content_status: NewsContentStatus;
  readonly content_error: string;
  readonly content_fetched_at: string | null;
  readonly ingested_at: string;
  readonly assets: readonly NewsAssetRef[];
  readonly analyses: readonly NewsAnalysisSummary[];
  readonly feedback: readonly NewsFeedback[];
}

export interface NewsAnalysisSummary {
  readonly analysis_id: string;
  readonly status: NewsAnalysisStatus;
  readonly requested_by: string;
  readonly requested_at: string;
  readonly started_at: string | null;
  readonly completed_at: string | null;
  readonly model_id: string;
  readonly prompt_version: string;
  readonly result: NewsAiAnalysisResult | null;
  readonly error: string;
  readonly attempts: number;
  /** AI source that produced (or will produce) this analysis; null = control default. */
  readonly backend?: string | null;
}

export type AnalysisDirection =
  | 'strongly_bullish'
  | 'bullish'
  | 'neutral'
  | 'bearish'
  | 'strongly_bearish'
  | 'uncertain';

export interface NewsAssetImpact {
  readonly symbol: string;
  readonly relationship: NewsRelevance;
  readonly direction: AnalysisDirection;
  readonly confidence: number;
  readonly impact_horizon: 'immediate' | 'intraday' | 'days_1_3' | 'weeks_1_2' | 'longer_term';
  readonly expected_volatility: 'low' | 'medium' | 'high' | 'extreme';
  readonly reasoning: string;
  readonly supporting_evidence: readonly string[];
  readonly counterarguments: readonly string[];
  readonly invalidation_conditions: readonly string[];
}

export interface NewsAiAnalysisResult {
  readonly summary: string;
  readonly article_facts: readonly string[];
  readonly primary_assets: readonly NewsAssetImpact[];
  readonly risk_flags: readonly string[];
  readonly disclaimer: string;
}
