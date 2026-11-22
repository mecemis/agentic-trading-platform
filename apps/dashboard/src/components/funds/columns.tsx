// Column descriptors for the fund radar.
//
// A descriptor owns both how a column renders AND how it sorts, together, so
// the sort cannot quietly order by something other than what the reader sees —
// the classic failure of sortable tables where a formatted cell and its sort
// key drift apart.
//
// Two rules run through all of them:
//
// **A null sinks, in either direction.** A fund with no one-year figure did not
// return zero; letting it sort as zero would park missing data at one end of
// the table as though it were a finding.
//
// **Every return says what it is measured against.** A nominal Turkish return
// is close to meaningless on its own — 40% sounds excellent until inflation
// took 31.8% and a deposit account paid 40.0%.

import type { ParseKeys, TFunction } from 'i18next';
import type { ReactNode } from 'react';
import type { FundRow, FundTrend } from '@/types/funds';
import { fmtPct } from '@/lib/format';

export type FundTranslate = TFunction<'funds'>;
export type FundKey = ParseKeys<'funds'>;

export interface FundColumnContext {
  readonly t: FundTranslate;
}

export interface FundColumn {
  readonly key: string;
  readonly labelKey: FundKey;
  readonly hintKey?: FundKey;
  /** null = not orderable. Null VALUES always sink. */
  readonly sortValue: ((row: FundRow) => number | null) | null;
  readonly render: (row: FundRow, ctx: FundColumnContext) => ReactNode;
  readonly className?: string;
  /** Right-align the column. Numbers are read by comparing digit positions
   *  down a column, which only works when their right edges line up. */
  readonly numeric?: boolean;
}

const DASH = '–';

/** Lira in the magnitude the reader actually thinks in. Turkish fund sizes run
 *  from single-digit millions to 273 billion, so a single unit is unreadable. */
export function compactTry(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return DASH;
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(1)} mlr`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(0)} mn`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(0)} bin`;
  return value.toFixed(0);
}

/** Signed percentage with a tone class. Absence renders as absence. */
function signed(value: number | null, digits = 1): ReactNode {
  if (value === null || !Number.isFinite(value)) return <span className="text-muted">{DASH}</span>;
  const tone = value > 0 ? 'pos' : value < 0 ? 'neg' : '';
  return <span className={tone ? `funds-num funds-num--${tone}` : 'funds-num'}>{fmtPct(value, digits, { signed: true })}</span>;
}

function plain(value: number | null, digits = 2): ReactNode {
  if (value === null || !Number.isFinite(value)) return <span className="text-muted">{DASH}</span>;
  return <span className="funds-num">{value.toFixed(digits)}</span>;
}

const TREND_TONE: Record<FundTrend, string> = {
  yukari: 'pos',
  asagi: 'neg',
  karisik: 'flat',
};

function trendCell(value: FundTrend | null, t: FundTranslate): ReactNode {
  if (value === null) return <span className="text-muted">{DASH}</span>;
  return <span className={`funds-trend funds-trend--${TREND_TONE[value]}`}>{t(`trend.${value}` as FundKey)}</span>;
}

export const FUND_COLUMNS: readonly FundColumn[] = [
  {
    key: 'kategori',
    labelKey: 'table.category',
    sortValue: null,
    render: (row) => <span className="funds-category">{row.kategori ?? DASH}</span>,
    className: 'funds-col-category',
  },
  {
    key: 'aum',
    numeric: true,
    labelKey: 'table.aum',
    hintKey: 'hint.aum',
    sortValue: (row) => row.portfoy_buyukluk,
    render: (row) => <span className="funds-num">{compactTry(row.portfoy_buyukluk)}</span>,
  },
  {
    // First of the return columns, because it is the only one that answers
    // "what just happened" — every other measure here trails a month or more.
    key: 'gunluk_getiri_pct',
    numeric: true,
    labelKey: 'table.daily',
    hintKey: 'hint.daily',
    sortValue: (row) => row.gunluk_getiri_pct,
    // Two decimals, unlike the trailing columns: a typical fund day is a
    // few hundredths, and at one decimal half the universe reads as 0.0%.
    render: (row) => signed(row.gunluk_getiri_pct, 2),
  },
  {
    key: 'getiri_1a',
    numeric: true,
    labelKey: 'table.return1m',
    sortValue: (row) => row.getiri_1a,
    render: (row) => signed(row.getiri_1a),
  },
  {
    key: 'getiri_1y',
    numeric: true,
    labelKey: 'table.return1y',
    sortValue: (row) => row.getiri_1y,
    render: (row) => signed(row.getiri_1y),
  },
  {
    key: 'reel_getiri_1y',
    numeric: true,
    labelKey: 'table.realReturn1y',
    hintKey: 'hint.realReturn',
    sortValue: (row) => row.reel_getiri_1y,
    render: (row) => signed(row.reel_getiri_1y),
  },
  {
    key: 'mevduat_farki_1y',
    numeric: true,
    labelKey: 'table.vsDeposit1y',
    hintKey: 'hint.vsDeposit',
    sortValue: (row) => row.mevduat_farki_1y,
    render: (row) => signed(row.mevduat_farki_1y),
  },
  {
    key: 'trend',
    labelKey: 'table.trend',
    hintKey: 'hint.trend',
    sortValue: null,
    render: (row, ctx) => trendCell(row.trend, ctx.t),
  },
  {
    key: 'trend_nakit',
    labelKey: 'table.trendVsCash',
    hintKey: 'hint.trendVsCash',
    sortValue: null,
    render: (row, ctx) => trendCell(row.trend_nakit, ctx.t),
  },
  {
    key: 'vol_1y_pct',
    numeric: true,
    labelKey: 'table.volatility',
    sortValue: (row) => row.vol_1y_pct,
    render: (row) => plain(row.vol_1y_pct, 1),
  },
  {
    key: 'max_dd_1y_pct',
    numeric: true,
    labelKey: 'table.maxDrawdown',
    hintKey: 'hint.maxDrawdown',
    sortValue: (row) => row.max_dd_1y_pct,
    render: (row) => signed(row.max_dd_1y_pct),
  },
  {
    key: 'sharpe_1y',
    numeric: true,
    labelKey: 'table.sharpe',
    hintKey: 'hint.sharpe',
    sortValue: (row) => row.sharpe_1y,
    render: (row) => plain(row.sharpe_1y, 2),
  },
  {
    key: 'net_akis_1a',
    numeric: true,
    labelKey: 'table.netFlow1m',
    hintKey: 'hint.netFlow',
    sortValue: (row) => row.net_akis_1a,
    render: (row, ctx) => {
      // A split restates units, so the flow across it is unreadable rather than
      // zero. Saying which it is costs one word and prevents the wrong read.
      if (row.akis_bolunme_var && row.net_akis_1a === null) {
        return <span className="text-muted" title={ctx.t('hint.splitBlocked')}>{ctx.t('table.split')}</span>;
      }
      if (row.net_akis_1a === null) return <span className="text-muted">{DASH}</span>;
      const tone = row.net_akis_1a > 0 ? 'pos' : row.net_akis_1a < 0 ? 'neg' : '';
      return <span className={tone ? `funds-num funds-num--${tone}` : 'funds-num'}>{compactTry(row.net_akis_1a)}</span>;
    },
  },
  {
    key: 'yatirimci_degisim_1a',
    numeric: true,
    labelKey: 'table.investorChange',
    hintKey: 'hint.investorChange',
    sortValue: (row) => row.yatirimci_degisim_1a,
    render: (row) => {
      if (row.yatirimci_degisim_1a === null) return <span className="text-muted">{DASH}</span>;
      const tone = row.yatirimci_degisim_1a > 0 ? 'pos' : row.yatirimci_degisim_1a < 0 ? 'neg' : '';
      const sign = row.yatirimci_degisim_1a > 0 ? '+' : '';
      return (
        <span className={tone ? `funds-num funds-num--${tone}` : 'funds-num'}>
          {sign}
          {row.yatirimci_degisim_1a.toLocaleString('en-US')}
        </span>
      );
    },
  },
  {
    key: 'kategori_sira_1y',
    numeric: true,
    labelKey: 'table.categoryRank',
    hintKey: 'hint.categoryRank',
    // Ranks sort ascending-as-better, but the sort machinery is uniform, so the
    // value is negated to keep "1st" at the top of a descending sort.
    sortValue: (row) => (row.kategori_sira_1y === null ? null : -row.kategori_sira_1y),
    render: (row) =>
      row.kategori_sira_1y === null || row.kategori_fon_sayisi === null ? (
        <span className="text-muted">{DASH}</span>
      ) : (
        <span className="funds-num">
          {row.kategori_sira_1y}/{row.kategori_fon_sayisi}
        </span>
      ),
  },
  {
    key: 'tutarlilik',
    numeric: true,
    labelKey: 'table.consistency',
    hintKey: 'hint.consistency',
    // Ranked on the share, not the count: 9 of 24 and 9 of 11 are different
    // claims, and ordering on the raw count would confuse them.
    sortValue: (row) =>
      row.kategori_yenilen_ay === null || !row.kategori_ay_sayisi
        ? null
        : row.kategori_yenilen_ay / row.kategori_ay_sayisi,
    render: (row) =>
      row.kategori_yenilen_ay === null || !row.kategori_ay_sayisi ? (
        <span className="text-muted">{DASH}</span>
      ) : (
        <span className="funds-num">
          {row.kategori_yenilen_ay}/{row.kategori_ay_sayisi}
        </span>
      ),
  },
  {
    key: 'risk_degeri',
    numeric: true,
    labelKey: 'table.risk',
    hintKey: 'hint.risk',
    sortValue: (row) => row.risk_degeri,
    render: (row) =>
      row.risk_degeri === null ? (
        <span className="text-muted">{DASH}</span>
      ) : (
        <span className="funds-risk">{row.risk_degeri}/7</span>
      ),
  },
];
