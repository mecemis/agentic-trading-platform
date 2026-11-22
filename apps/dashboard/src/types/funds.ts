// TEFAS fund lane — wire shapes served by market-data-svc through the gateway.
//
// Every measure is nullable and means it. A fund with no `getiri_1y` did not
// return zero, it did not exist a year ago (149 of 1058 are in that position,
// and 697 have no five-year figure). Rendering a null as 0 would rank a
// six-week-old fund above one that has compounded for four years.
//
// NUMERIC columns arrive as JSON numbers — FastAPI encodes Decimal as float —
// so no string coercion is needed on this surface.

/** What price sits against its own 50 and 200 session averages. */
export type FundTrend = 'yukari' | 'asagi' | 'karisik';

export interface FundRow {
  readonly fon_kodu: string;
  readonly fon_unvan: string | null;
  readonly kategori: string | null;
  readonly kurucu_unvan: string | null;
  /** Declared risk, 1–7. Absent for 119 of the tradeable funds. */
  readonly risk_degeri: number | null;

  readonly son_seans: string | null;
  readonly fiyat: number | null;
  /** The last session's move, derived from the two most recent stored prices.
   *  Reproduces TEFAS's own `gunlukGetiri` exactly. */
  readonly gunluk_getiri_pct: number | null;
  readonly onceki_seans: string | null;
  readonly portfoy_buyukluk: number | null;
  readonly yatirimci_sayisi: number | null;

  readonly getiri_1a: number | null;
  readonly getiri_3a: number | null;
  readonly getiri_6a: number | null;
  readonly getiri_1y: number | null;
  readonly getiri_ytd: number | null;
  readonly getiri_3y: number | null;
  readonly getiri_5y: number | null;

  /** Return less inflation, the deposit rate and the index, over the same window. */
  readonly reel_getiri_1y: number | null;
  readonly mevduat_farki_1y: number | null;
  readonly bist100_farki_1y: number | null;
  readonly reel_getiri_1a: number | null;

  /** Nominal trend. Nearly uninformative on its own — see `trend_nakit`. */
  readonly trend: FundTrend | null;
  /** The same test on a series restated in units of a deposit account. */
  readonly trend_nakit: FundTrend | null;
  readonly ma50_uzaklik_pct: number | null;
  readonly ma200_uzaklik_pct: number | null;

  readonly vol_1y_pct: number | null;
  readonly max_dd_1y_pct: number | null;
  readonly max_dd_3y_pct: number | null;
  /** Null without a stored deposit rate — never computed against zero. */
  readonly sharpe_1y: number | null;
  readonly sortino_1y: number | null;
  readonly calmar_1y: number | null;

  /** Units issued or redeemed valued at each session's price, in lira. */
  readonly net_akis_1h: number | null;
  readonly net_akis_1a: number | null;
  readonly net_akis_3a: number | null;
  readonly net_akis_1a_pct: number | null;
  readonly yatirimci_degisim_1a: number | null;
  /** True when a unit split falls in the window, which is why flow is null. */
  readonly akis_bolunme_var: boolean;

  readonly kategori_sira_1y: number | null;
  readonly kategori_fon_sayisi: number | null;
  /** Months beating the category median, and out of how many. */
  readonly kategori_yenilen_ay: number | null;
  readonly kategori_ay_sayisi: number | null;

  readonly seans_sayisi: number | null;
  readonly ilk_seans: string | null;
}

export interface FundRadar {
  readonly count: number;
  /** Rows carrying derived measures. The rest are too young to measure. */
  readonly measured: number;
  readonly funds: readonly FundRow[];
}

export interface FundBenchmark {
  readonly benchmark_kod: string;
  readonly periyod: number;
  readonly getiri: number;
  readonly as_of: string;
}

export interface FundBenchmarks {
  readonly count: number;
  readonly benchmarks: readonly FundBenchmark[];
  /** Announcements naming this fund, or only the company that runs it. */
  readonly disclosures: readonly FundDisclosure[];
}

export interface FundCoverage {
  readonly funds: number;
  readonly daily_rows: number;
  readonly sessions: number;
  readonly oldest: string | null;
  readonly newest: string | null;
  readonly returns_as_of: string | null;
  readonly benchmarks_as_of: string | null;
}

// --- F3: one fund in detail ------------------------------------------------

/** One session on the detail chart. All three lines share this grid. */
export interface FundSeriesPoint {
  readonly tarih: string;
  readonly fiyat: number | null;
  /** The fund rebased to 100 at the window's first close. */
  readonly endeks: number | null;
  /** The median member of its own category, rebased the same way. Null on a
   *  session the peer set did not trade. */
  readonly akran_endeks: number | null;
  /** 100 lira compounded at the stored deposit rate. Null where none is stored
   *  — a flat 100 would claim cash earned nothing. */
  readonly nakit_endeks: number | null;
  readonly pay_adedi: number | null;
  readonly portfoy_buyukluk: number | null;
  readonly yatirimci_sayisi: number | null;
}

export interface FundMonthlyFlow {
  readonly ay: string;
  /** Null, not zero, when a split falls in the month. */
  readonly net_akis: number | null;
  readonly yatirimci_degisim: number | null;
  readonly bolunme_var: boolean;
}

export interface FundSplit {
  readonly tarih: string;
  readonly carpan: number;
  readonly fiyat_orani: number;
  readonly aum_orani: number;
}

export type FundWindow = '1y' | '3y' | '5y';

/** How an announcement relates to the fund it is shown under. */
export type DisclosureMatch = 'fon' | 'kurucu' | 'sektor';

export interface FundDisclosure {
  /** 'spk' = a weekly bulletin decision; 'news' = a Turkish newswire item. */
  readonly kaynak: string;
  readonly dis_id: string;
  readonly baslik: string;
  readonly ozet: string | null;
  readonly yayin_tarihi: string;
  readonly url: string | null;
  /** The bulletin's own numbering, or the feed name for news. */
  readonly referans: string | null;
  readonly eslesme: DisclosureMatch;
}

export interface FundDetail {
  readonly fund: FundRow & {
    readonly kurucu_kodu: string | null;
    readonly tefas_durum: boolean | null;
    readonly first_seen_on: string | null;
    readonly last_seen_on: string | null;
    readonly getiri_as_of: string | null;
    readonly ma50: number | null;
    readonly ma200: number | null;
    readonly pay_adedi: number | null;
  };
  readonly window: FundWindow;
  readonly since: string;
  readonly series: readonly FundSeriesPoint[];
  /** How many category members the peer median is built from. */
  readonly peer_members: number;
  /** The annual deposit rate the cash line compounds at, so the page can label
   *  it as the flat-rate approximation it is. */
  readonly cash_rate_pct: number | null;
  readonly monthly_flows: readonly FundMonthlyFlow[];
  readonly splits: readonly FundSplit[];
  readonly benchmarks: readonly FundBenchmark[];
  /** Announcements naming this fund, or only the company that runs it. */
  readonly disclosures: readonly FundDisclosure[];
}

// --- F5: the AI reads ------------------------------------------------------

/** Where a fund or category sits against what the money could otherwise have
 *  done. Deliberately not buy/hold/sell — the comparison IS the finding. */
export type FundStanding = 'beats_cash' | 'matches_cash' | 'trails_cash' | 'mixed' | 'insufficient';

export type Conviction = 'strong' | 'moderate' | 'weak' | 'insufficient';

/** What a judgement rests on. Past return is absent by design: it was measured
 *  over five years and does not persist, so the schema cannot cite it. */
export type EvidenceBasis =
  | 'real_return'
  | 'cost_structure'
  | 'risk_profile'
  | 'flows'
  | 'peer_consistency'
  | 'regulatory'
  | 'macro'
  | 'none';

/** What a fund is actually exposed to. Every horizon view reasons about this
 *  rather than about the fund's record. */
export type Exposure =
  | 'short_rates'
  | 'duration'
  | 'equity'
  | 'gold'
  | 'fx'
  | 'participation'
  | 'mixed';

export interface HorizonView {
  readonly stance: FundStanding;
  readonly conviction: Conviction;
  readonly drivers: readonly string[];
  readonly reasoning: string;
}

export interface CategoryAllocation {
  readonly kategori: string;
  readonly agirlik_pct: number;
  readonly exposure: Exposure;
  readonly rationale: string;
}

export interface AllocationProposalResponse {
  readonly analysis: {
    readonly goal: string;
    readonly horizon: string;
    readonly allocation: readonly CategoryAllocation[];
    readonly market_read: string;
    readonly what_would_change_it: readonly string[];
    readonly risks: readonly string[];
    readonly caveats: readonly string[];
    readonly disclaimer: string;
  };
  readonly backend: string;
  readonly model: string;
  readonly snapshot_generated_at: string;
}

export interface FundOutlookAnalysis {
  readonly fon_kodu: string;
  readonly exposure: Exposure;
  readonly kisa_vade: HorizonView;
  readonly orta_vade: HorizonView;
  readonly uzun_vade: HorizonView;
  readonly standing: FundStanding;
  readonly conviction: Conviction;
  readonly evidence_basis: readonly EvidenceBasis[];
  readonly what_happened: string;
  readonly cost_of_holding: string;
  readonly flow_read: string;
  readonly risks: readonly string[];
  readonly what_would_change_it: readonly string[];
  readonly where_the_numbers_mislead: string;
  readonly caveats: readonly string[];
  readonly disclaimer: string;
}

export interface FundOutlookResponse {
  readonly fon_kodu: string;
  readonly analysis: FundOutlookAnalysis;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
  /** What the read's horizon views contributed to the scored log. Absent on a
   *  cached response from before this was wired. */
  readonly forecast_log?: {
    readonly logged: number;
    readonly calls: number;
    readonly skipped_horizons: number;
  };
}

export interface CategoryCall {
  readonly kategori: string;
  readonly tactical_stance: FundStanding;
  readonly thematic_stance: FundStanding;
  readonly conviction: Conviction;
  readonly evidence_basis: readonly EvidenceBasis[];
  readonly rationale: string;
  readonly risks: readonly string[];
}

export interface CategoryRotationAnalysis {
  readonly market_read: string;
  readonly calls: readonly CategoryCall[];
  readonly gaining: readonly string[];
  readonly losing: readonly string[];
  readonly versus_cash: string;
  readonly news_read: string;
  readonly caveats: readonly string[];
  readonly disclaimer: string;
}

export interface CategoryRotationResponse {
  readonly analysis: CategoryRotationAnalysis;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
}

// --- F6: hand-entered holdings ---------------------------------------------

export interface FundHolding {
  readonly holding_id: number;
  readonly fon_kodu: string;
  readonly fon_unvan: string | null;
  readonly kategori: string | null;
  readonly adet: number;
  readonly birim_maliyet: number;
  readonly alim_tarihi: string;
  readonly not_metni: string | null;

  readonly son_fiyat: number | null;
  readonly son_seans: string | null;
  readonly maliyet: number;
  /** Null when the fund has no stored price, or when a split makes the recorded
   *  unit count stale. `bolunme_var` says which. */
  readonly deger: number | null;
  readonly kar_zarar: number | null;
  readonly getiri_pct: number | null;
  /** What the same money would be worth in a deposit account over the same
   *  days — the comparison that decides whether holding it was worth anything. */
  readonly nakit_deger: number | null;
  readonly nakit_farki: number | null;
  readonly gun_sayisi: number | null;
  readonly bolunme_var: boolean;
  /** Share of the VALUED book. Absent for a holding that could not be valued:
   *  zero would claim it is negligible, when its size is unknown. */
  readonly agirlik_pct: number | null;
}

export interface FundPortfolioSummary {
  readonly toplam_maliyet: number;
  /** Cost of the positions that could be valued — the one the profit figure
   *  reconciles against. */
  readonly degerlenen_maliyet: number;
  readonly toplam_deger: number | null;
  readonly toplam_kar_zarar: number | null;
  readonly toplam_getiri_pct: number | null;
  readonly nakit_deger: number | null;
  readonly nakit_farki: number | null;
  readonly pozisyon: number;
  readonly degerlenemeyen: number;
}

export interface FundPortfolio {
  readonly count: number;
  readonly summary: FundPortfolioSummary;
  readonly deposit_rate_pct: number | null;
  readonly holdings: readonly FundHolding[];
}

export interface HoldingInput {
  readonly fon_kodu: string;
  readonly adet: number;
  readonly birim_maliyet: number;
  readonly alim_tarihi: string;
  readonly not_metni?: string | null;
}

// --- F7: ready-made mixes --------------------------------------------------

export type GoalKey = 'enflasyondan_koru' | 'mevduati_yen' | 'uzun_vadeli_buyume';

/** Which rule put a fund in the mix. Past return is not one of them. */
export type PickReason = 'consistency_and_size' | 'size_only';

export interface ModelPick {
  readonly fon_kodu: string;
  readonly fon_unvan: string | null;
  readonly kategori: string;
  readonly kurucu_unvan: string | null;
  readonly agirlik_pct: number;
  readonly risk_degeri: number | null;
  readonly vol_1y_pct: number | null;
  readonly max_dd_1y_pct: number | null;
  readonly reel_getiri_1y: number | null;
  readonly mevduat_farki_1y: number | null;
  readonly tutarlilik: string | null;
  readonly secim_gerekcesi: PickReason;
}

export interface ModelProfile {
  /** Weighted mean of the parts' volatility — an upper bound on the mix's own,
   *  because the parts do not move together. */
  readonly volatilite_ust_sinir: number | null;
  readonly en_derin_dusus_ust_sinir: number | null;
  readonly reel_getiri_1y: number | null;
  readonly mevduat_farki_1y: number | null;
  /** The same figures for the category median at the same weights. The gap
   *  between this and the line above is the selection effect. */
  readonly medyan_reel_getiri_1y: number | null;
  readonly medyan_mevduat_farki_1y: number | null;
  readonly kapsanan_agirlik: number;
}

export interface ModelPortfolio {
  readonly goal: GoalKey;
  readonly hedeflenen_agirlik: Record<string, number>;
  /** A category that could not be filled shows 0 here rather than having its
   *  weight silently spread across the others. */
  readonly gerceklesen_agirlik: Record<string, number>;
  readonly picks: readonly ModelPick[];
  readonly profil: ModelProfile;
}

export interface ModelGoalList {
  readonly goals: readonly { readonly key: GoalKey; readonly weights: Record<string, number> }[];
  readonly roles: Record<string, string>;
}

// --- F9: fund-level forward calls, and the record that scores them ---------

/** What a forward call can say. Never a price and never a percentage: "rises"
 *  alone is close to meaningless in a currency losing a third of its value a
 *  year, so every call is relative to what the money could otherwise do. */
export type ForecastDirection =
  | 'nakdi_yener'
  | 'enflasyonu_yener'
  | 'geride_kalir'
  /** The single-fund read predicting a draw. Graded like `belirsiz` but stored
   *  apart: "no call" and "I expect it to match cash" are different claims. */
  | 'nakde_esit'
  | 'belirsiz';

/** Which prompt made the call. Kept apart in the scoreboard because they are
 *  different methods, and one hiding the other's hit rate would be the point of
 *  the scoreboard defeated. */
export type ForecastSource = 'radar' | 'fon';

export type ForecastHorizon = 'kisa' | 'orta' | 'uzun';

export interface FundCandidate {
  readonly fon_kodu: string;
  readonly rank: number;
  readonly exposure: Exposure;
  readonly kisa_vade: ForecastDirection;
  readonly orta_vade: ForecastDirection;
  readonly uzun_vade: ForecastDirection;
  readonly conviction: Conviction;
  readonly evidence_basis: readonly EvidenceBasis[];
  readonly case: string;
  readonly what_would_break_it: readonly string[];
}

export interface FundForecastAnalysis {
  readonly market_read: string;
  readonly candidates: readonly FundCandidate[];
  readonly avoid: readonly string[];
  readonly where_this_could_be_wrong: string;
  readonly caveats: readonly string[];
  readonly disclaimer: string;
}

export interface FundForecastResponse {
  readonly analysis: FundForecastAnalysis;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  readonly snapshot_generated_at: string;
  /** Rows written to the scoring log. Zero means the call was made but will
   *  never be graded, which the page says out loud rather than hiding. */
  readonly logged: number;
  readonly candidates_offered: number;
}

/** One logged call. `isabet` is tri-state: null while the horizon has not
 *  elapsed, because "not yet knowable" is not "wrong". */
export interface LoggedForecast {
  readonly id: number;
  readonly fon_kodu: string;
  readonly yapildi: string;
  readonly ufuk: ForecastHorizon;
  readonly kaynak: ForecastSource;
  readonly yon: ForecastDirection;
  readonly guven: string;
  readonly dayanak: string | null;
  readonly gerekce: string | null;
  readonly baz_fiyat: number | null;
  readonly baz_tarih: string | null;
  readonly backend: string | null;
  readonly model: string | null;
  readonly puanlandi: string | null;
  readonly gerceklesen_getiri_pct: number | null;
  readonly nakit_getiri_pct: number | null;
  readonly isabet: boolean | null;
}

export interface ForecastScoreRow {
  readonly ufuk: ForecastHorizon;
  readonly kaynak: ForecastSource;
  readonly toplam: number;
  readonly puanlanan: number;
  readonly isabet: number;
  readonly ort_getiri: number | null;
  readonly ort_nakit: number | null;
}

export interface ForecastLogResponse {
  readonly count: number;
  readonly forecasts: readonly LoggedForecast[];
  readonly scoreboard: readonly ForecastScoreRow[];
  readonly horizon_days: Record<ForecastHorizon, number>;
}


// --- F10: the trading day ---------------------------------------------------

export interface DayMover {
  readonly fon_kodu: string;
  readonly fon_unvan: string | null;
  readonly kategori: string | null;
  readonly gunluk_getiri_pct: number;
  readonly fiyat: number | null;
  readonly portfoy_buyukluk: number | null;
}

export interface DayCategory {
  readonly kategori: string;
  readonly fon_sayisi: number;
  readonly medyan_pct: number;
  readonly yukselen: number;
  readonly dusen: number;
}

export interface FundDay {
  readonly seans: string | null;
  readonly onceki_seans: string | null;
  /** Calendar days between the two sessions — three over a weekend, which is
   *  why the cash line below is prorated rather than a flat daily rate. */
  readonly gecen_gun: number;
  readonly fon_sayisi: number;
  readonly yukselen: number;
  readonly dusen: number;
  readonly yatay: number;
  readonly medyan_pct: number;
  readonly nakit_gun_pct: number | null;
  readonly kategoriler: readonly DayCategory[];
  readonly yukselenler: readonly DayMover[];
  readonly dusenler: readonly DayMover[];
}
