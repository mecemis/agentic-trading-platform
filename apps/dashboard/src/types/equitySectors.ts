// US-equity sector intelligence — mirrors market-data-svc /api/v1/equity-sectors
// and llm-research-svc /equity-sector-analysis.
//
// Two vocabularies live here and must not blur. `returns` are absolute; every
// `relative` figure is the spread against the benchmark (for a sector) or
// against that company's OWN sector (for a company). The page only ever ranks on
// the relative ones — a sector up 4% in a market up 6% is a laggard.

export interface SectorComponent {
  readonly key: string;
  /** Signed contribution to the ordering score, before it is squashed. */
  readonly value: number;
  readonly note: string;
}

export type WindowKey = '1m' | '3m' | '6m' | '12m';
export type WindowMap = Partial<Record<WindowKey, number | null>>;

export interface EquitySector {
  readonly key: string;
  readonly etf: string;
  readonly label: string;
  /** Themes overlap sectors and carry no member population — hence no breadth. */
  readonly is_theme: boolean;
  readonly last_close: number;
  readonly returns: WindowMap;
  readonly relative: WindowMap;
  /** Share of the sector's own members above their 50-day. Null for themes. */
  readonly breadth: number | null;
  /** p75 - p25 of member 3-month returns, in percentage points. */
  readonly dispersion: number | null;
  readonly above_fast_ma: boolean | null;
  readonly above_slow_ma: boolean | null;
  /** 1m relative minus 3m relative: is the leadership improving or decaying? */
  readonly acceleration: number | null;
  readonly score: number;
  readonly members: number;
  readonly components: readonly SectorComponent[];
}

export interface EquityCompany {
  readonly symbol: string;
  readonly name: string | null;
  readonly sector: string | null;
  readonly industry: string | null;
  readonly market_cap: number | null;
  readonly last_close: number;
  readonly returns: WindowMap;
  readonly relative_to_sector: WindowMap;
  readonly distance_to_52w_high_pct: number | null;
  readonly above_fast_ma: boolean | null;
  readonly above_slow_ma: boolean | null;
  readonly volume_surge: number | null;
  readonly adv_usd: number | null;
  readonly days_to_cover: number | null;
  readonly short_interest_chg_pct: number | null;
  readonly score: number;
  readonly components: readonly SectorComponent[];
}

export interface SectorBoard {
  readonly generated_at: string;
  readonly snapshot_at: string;
  readonly benchmark: string;
  readonly benchmark_returns: WindowMap;
  readonly coverage: {
    readonly symbols: number;
    readonly bars: number;
    readonly newest_session: string | null;
  };
  readonly count: number;
  readonly sectors: readonly EquitySector[];
}

export interface SectorCompanies {
  readonly sector: EquitySector;
  readonly generated_at: string;
  readonly snapshot_at: string;
  readonly count: number;
  readonly companies: readonly EquityCompany[];
}

// --- AI layer ---------------------------------------------------------------

export type SectorStance = 'gaining' | 'early' | 'crowded' | 'fading' | 'neutral';
export type Conviction = 'strong' | 'moderate' | 'weak' | 'insufficient';

export interface SectorCall {
  readonly key: string;
  readonly label: string;
  /** 1-3 months. Routinely disagrees with the thematic read — both are shown. */
  readonly tactical_stance: SectorStance;
  /** 6-12 months. */
  readonly thematic_stance: SectorStance;
  readonly conviction: Conviction;
  readonly rationale: string;
  readonly drivers: readonly string[];
  readonly risks: readonly string[];
}

export interface SectorOutlookBody {
  readonly market_read: string;
  readonly calls: readonly SectorCall[];
  readonly gaining: readonly string[];
  readonly fading: readonly string[];
  /** Where the model thinks the MEASURED rotation is about to be wrong. */
  readonly contrarian_note: string;
  readonly news_read: string;
  readonly caveats: readonly string[];
  readonly disclaimer: string;
}

export interface CompanyPotential {
  readonly symbol: string;
  readonly rank: number;
  readonly conviction: Conviction;
  /** In words and mechanisms — the schema cannot express a price target. */
  readonly potential: string;
  readonly evidence: readonly string[];
  readonly what_would_break_it: readonly string[];
}

export interface SectorCompaniesBody {
  readonly sector_key: string;
  readonly sector_read: string;
  readonly companies: readonly CompanyPotential[];
  readonly avoid: readonly string[];
  readonly caveats: readonly string[];
  readonly disclaimer: string;
}

export interface SectorOutlookResponse {
  readonly analysis: SectorOutlookBody;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
}

export interface SectorCompaniesResponse {
  readonly sector_key: string;
  readonly analysis: SectorCompaniesBody;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
}
