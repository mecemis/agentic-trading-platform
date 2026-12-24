// Types for the narrative-svc read API (see apps/narrative-svc/src/narrative_svc/api.py).

export interface NarrativeRow {
  readonly id: string;
  readonly name: string | null;
  readonly market_cap: number | null;
  readonly volume_24h: number | null;
  readonly tvl: number | null;
  readonly strength: number;
  readonly momentum: number;
  readonly acceleration: number;
  readonly drawdown_from_peak: number;
  readonly lifecycle: string;
  readonly as_of: string;
}

export interface NarrativeRadar {
  readonly generated_at: string;
  readonly narratives: ReadonlyArray<NarrativeRow>;
  readonly by_stage: Record<string, ReadonlyArray<string>>;
}

export interface TokenRow {
  readonly id: string;
  readonly symbol: string | null;
  readonly name: string | null;
  readonly market_cap: number | null;
  readonly price: number | null;
  readonly score: number;
  readonly risk_tier: string;
  // Display-only feature bag (see scoring/scorer.py). Notable keys: momentum_7d/30d,
  // fdv_mcap_ratio, liquidity_ratio, unlock_risk, insider_allocation_pct,
  // vc_*, and the Dune smart-money pair `smart_money_net_inflow` (signed 7d net DEX
  // USD from large non-exchange wallets) + `smart_money_wallets` (count accumulating).
  readonly features: Record<string, number | null>;
  readonly vc_backers?: ReadonlyArray<string>; // named lead investors (SoSoValue)
  readonly vc_latest_round?: string | null;
}

export interface Opportunities {
  readonly generated_at: string;
  /** Every scored token; the lists below stop at the top N. Absent in older snapshots. */
  readonly n_scored?: number;
  readonly tier_counts?: Readonly<Record<string, number>>;
  readonly tokens: ReadonlyArray<TokenRow>;
  readonly by_risk_tier: Record<string, ReadonlyArray<TokenRow>>;
}

export interface PortfolioPosition {
  readonly token_id: string;
  readonly symbol: string | null;
  readonly weight: number;
  readonly kind: 'core' | 'satellite';
  readonly risk_tier: string | null;
  readonly score: number | null;
}

export interface PortfolioView {
  readonly template: string;
  readonly as_of: string;
  readonly invested: number;
  readonly positions: ReadonlyArray<PortfolioPosition>;
}

export interface Portfolios {
  readonly generated_at: string;
  readonly portfolios: Record<string, PortfolioView>;
}

export interface StablecoinRegime {
  readonly supply: number | null;
  readonly momentum: Record<string, number | null>;
  readonly direction: string; // "expanding" | "contracting" | "flat"
}

export interface MacroRegime {
  readonly risk_state: string; // "risk_on" | "neutral" | "risk_off"
  readonly total_market_cap: number | null;
  readonly total_mcap_momentum: Record<string, number | null>;
  readonly btc_dominance: number | null; // percent
  readonly btc_dominance_change: Record<string, number | null>; // pct-point change
  readonly stablecoin: StablecoinRegime;
}

export interface FlowRow {
  readonly id: string;
  readonly name: string;
  readonly market_cap: number;
  readonly mcap_share: number;
  readonly mcap_share_change: number;
  readonly tvl_share_change: number;
  readonly volume_share_change: number;
  readonly mcap_flow_usd: number;
  readonly rotation_score: number; // [-1, 1]
  readonly direction: string; // "inflow" | "outflow" | "neutral"
}

export interface EtfFlow {
  readonly id: string; // "us-btc-spot" | "us-eth-spot"
  readonly latest_net_inflow: number | null; // settled daily net inflow USD (negative = outflow)
  readonly latest_date: string | null;
  readonly window_net_inflow: number | null; // trailing-window sum USD
  readonly window_days: number;
  readonly net_assets: number | null;
  readonly direction: string; // "inflow" | "outflow" | "neutral"
}

export interface CapitalFlows {
  readonly generated_at: string;
  readonly regime: MacroRegime;
  readonly etf_flows: ReadonlyArray<EtfFlow>;
  readonly narratives: ReadonlyArray<FlowRow>;
  readonly by_direction: Record<string, ReadonlyArray<string>>;
}

// --- On-demand AI analysis (narrative-analysis on llm-research-svc) ---------
// Advisory only: a verdict is a quality lean, never a trade instruction.

export type TokenVerdict = 'constructive' | 'neutral' | 'cautious' | 'avoid';

export interface AnalysisBackends {
  readonly backends: ReadonlyArray<string>;
  readonly default: string;
  readonly available: boolean;
  /** Models each backend accepts. Absent on an older service, in which case
   *  the model picker simply does not appear. */
  readonly models?: Readonly<Record<string, ReadonlyArray<string>>>;
  /** The model the window's job runs on when nothing is picked (its own pick
   *  in Settings, or the general one). Null when no backend is wired. */
  readonly default_model?: string | null;
}

export interface TokenAnalysisResult {
  readonly summary: string;
  readonly verdict: TokenVerdict;
  readonly confidence: number;
  readonly metrics_read: string;
  readonly bull_case: ReadonlyArray<string>;
  readonly bear_case: ReadonlyArray<string>;
  readonly risk_flags: ReadonlyArray<string>;
  readonly disclaimer: string;
}

export interface RankedToken {
  readonly symbol: string;
  readonly verdict: TokenVerdict;
  readonly rationale: string;
}

export interface MarketAnalysisResult {
  readonly market_read: string;
  readonly ranking: ReadonlyArray<RankedToken>;
  readonly top_pick: string;
  readonly avoid: ReadonlyArray<string>;
  readonly caveats: ReadonlyArray<string>;
  readonly disclaimer: string;
}

interface AnalysisMeta {
  readonly snapshot_generated_at: string;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
}

export interface TokenAnalysisResponse extends AnalysisMeta {
  readonly kind: 'token';
  readonly token_id: string;
  readonly symbol: string | null;
  readonly analysis: TokenAnalysisResult;
}

export interface MarketAnalysisResponse extends AnalysisMeta {
  readonly kind: 'market';
  readonly token_count: number;
  readonly analysis: MarketAnalysisResult;
}

// --- Capital Flows / Narrative Radar / Suggested Portfolios analyses --------
// Same advisory contract as token/market: a lean is a quality read, never an order.

export type NarrativeStage = 'emerging' | 'accelerating' | 'mature' | 'fading';
export type FlowPosture = 'risk_on' | 'balanced' | 'risk_off' | 'mixed';
export type PortfolioVerdict = 'sound' | 'balanced' | 'concentrated' | 'aggressive';

export interface FlowAnalysisResult {
  readonly regime_read: string;
  readonly posture: FlowPosture;
  readonly rotating_into: ReadonlyArray<string>;
  readonly rotating_out_of: ReadonlyArray<string>;
  readonly watch_items: ReadonlyArray<string>;
  readonly caveats: ReadonlyArray<string>;
  readonly disclaimer: string;
}

export interface RankedNarrative {
  readonly name: string;
  readonly stage: NarrativeStage;
  readonly rationale: string;
}

export interface RadarAnalysisResult {
  readonly radar_read: string;
  readonly ranking: ReadonlyArray<RankedNarrative>;
  readonly emerging: ReadonlyArray<string>;
  readonly fading: ReadonlyArray<string>;
  readonly caveats: ReadonlyArray<string>;
  readonly disclaimer: string;
}

export interface NarrativeAnalysisResult {
  readonly summary: string;
  readonly stage: NarrativeStage;
  readonly confidence: number;
  readonly metrics_read: string;
  readonly tailwinds: ReadonlyArray<string>;
  readonly headwinds: ReadonlyArray<string>;
  readonly caveats: ReadonlyArray<string>;
  readonly disclaimer: string;
}

export interface RankedPortfolio {
  readonly template: string;
  readonly verdict: PortfolioVerdict;
  readonly rationale: string;
}

export interface PortfoliosAnalysisResult {
  readonly portfolios_read: string;
  readonly ranking: ReadonlyArray<RankedPortfolio>;
  readonly best_fit: string;
  readonly caveats: ReadonlyArray<string>;
  readonly disclaimer: string;
}

export interface PortfolioAnalysisResult {
  readonly summary: string;
  readonly verdict: PortfolioVerdict;
  readonly confidence: number;
  readonly construction_read: string;
  readonly strengths: ReadonlyArray<string>;
  readonly concerns: ReadonlyArray<string>;
  readonly caveats: ReadonlyArray<string>;
  readonly disclaimer: string;
}

export interface FlowAnalysisResponse extends AnalysisMeta {
  readonly kind: 'flows';
  readonly analysis: FlowAnalysisResult;
}

export interface RadarAnalysisResponse extends AnalysisMeta {
  readonly kind: 'radar';
  readonly narrative_count: number;
  readonly analysis: RadarAnalysisResult;
}

export interface NarrativeAnalysisResponse extends AnalysisMeta {
  readonly kind: 'narrative';
  readonly narrative_id: string;
  readonly name: string | null;
  readonly analysis: NarrativeAnalysisResult;
}

export interface PortfoliosAnalysisResponse extends AnalysisMeta {
  readonly kind: 'portfolios';
  readonly portfolio_count: number;
  readonly analysis: PortfoliosAnalysisResult;
}

export interface PortfolioAnalysisResponse extends AnalysisMeta {
  readonly kind: 'portfolio';
  readonly template: string;
  readonly analysis: PortfolioAnalysisResult;
}

/** narrative-svc's collection cycle: whether it runs, how often, and when it last did. */
export interface IngestStatus {
  readonly enabled: boolean;
  readonly interval_hours: number | null;
  readonly running: boolean;
  readonly last_collected_at: string | null;
  readonly last_error: string | null;
}
