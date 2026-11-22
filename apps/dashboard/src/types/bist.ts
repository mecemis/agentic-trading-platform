// Borsa Istanbul lane types. Mirrors the shapes market-data-svc serves.

export interface BistShare {
  readonly ticker: string;
  readonly unvan: string | null;
  readonly sehir: string | null;
  /** Size lives on the company, not the session: it is price times shares as
   *  of the read, and attaching it to a session left it null all day. */
  readonly piyasa_degeri: number | null;
  readonly fiili_dolasim: number | null;
  readonly olculdu: string | null;
  readonly son_seans: string | null;
  readonly onceki_seans: string | null;
  readonly kapanis: number | null;
  readonly acilis: number | null;
  readonly yuksek: number | null;
  readonly dusuk: number | null;
  readonly hacim: number | null;
  readonly islem_adedi: number | null;
  /** Derived from the two most recent settled sessions. */
  readonly gunluk_getiri_pct: number | null;
}

export interface BistBoard {
  readonly count: number;
  readonly shares: readonly BistShare[];
}

export interface BistCoverage {
  readonly sirketler: number;
  readonly islem_goren: number;
  readonly satirlar: number;
  readonly seanslar: number;
  readonly ilk: string | null;
  readonly son: string | null;
}

export interface BistSeriesPoint {
  readonly tarih: string;
  readonly kapanis: number | null;
  readonly acilis: number | null;
  readonly yuksek: number | null;
  readonly dusuk: number | null;
  readonly hacim: number | null;
  readonly piyasa_degeri: number | null;
}

export interface BistInstrument {
  readonly ticker: string;
  readonly unvan: string | null;
  readonly sehir: string | null;
  readonly uye_tipi: string | null;
  readonly islem_goruyor: boolean;
  readonly first_seen_on: string | null;
  readonly last_seen_on: string | null;
}

export type BistWindow = '1m' | '3m' | '1y' | '3y' | '5y';

export interface BistDetail {
  readonly share: BistInstrument;
  readonly window: BistWindow;
  readonly since: string;
  readonly series: readonly BistSeriesPoint[];
}
