// Column definitions for the BIST scan.
//
// The daily move leads the numeric columns, as it does on the fund radar: it is
// the only figure here that answers "what just happened", and it is the reason
// this page is opened during a session.

import type { ReactNode } from 'react';
import type { ParseKeys, TFunction } from 'i18next';
import { fmtPct } from '@/lib/format';
import type { SortableColumn } from '@/components/table/sorting';
import type { BistShare } from '@/types/bist';

const DASH = '–';

export type BistTranslate = TFunction<'bist'>;
// Typed against the catalog, so a renamed key fails the build instead of
// rendering its own name in a column header.
export type BistKey = ParseKeys<'bist'>;

export interface BistColumn extends SortableColumn<BistShare> {
  readonly labelKey: BistKey;
  readonly hintKey?: BistKey;
  readonly render: (row: BistShare) => ReactNode;
  readonly numeric?: boolean;
  readonly className?: string;
}

/** Lira in the magnitude a reader thinks in. BIST caps run from tens of
 *  millions to a trillion, so one unit across the whole board is unreadable. */
export function compactTry(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return DASH;
  const abs = Math.abs(value);
  if (abs >= 1e12) return `${(value / 1e12).toFixed(2)} trn`;
  if (abs >= 1e9) return `${(value / 1e9).toFixed(1)} mlr`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(0)} mn`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(0)} bin`;
  return value.toFixed(0);
}

function signed(value: number | null, digits = 2): ReactNode {
  if (value === null || !Number.isFinite(value)) return <span className="text-muted">{DASH}</span>;
  const tone = value > 0 ? 'pos' : value < 0 ? 'neg' : '';
  return (
    <span className={tone ? `funds-num funds-num--${tone}` : 'funds-num'}>
      {fmtPct(value, digits, { signed: true })}
    </span>
  );
}

function plain(value: number | null, digits = 2): ReactNode {
  if (value === null || !Number.isFinite(value)) return <span className="text-muted">{DASH}</span>;
  return <span className="funds-num">{value.toFixed(digits)}</span>;
}

export const BIST_COLUMNS: readonly BistColumn[] = [
  {
    key: 'gunluk_getiri_pct',
    numeric: true,
    labelKey: 'table.daily',
    hintKey: 'hint.daily',
    sortValue: (row) => row.gunluk_getiri_pct,
    render: (row) => signed(row.gunluk_getiri_pct),
  },
  {
    key: 'kapanis',
    numeric: true,
    labelKey: 'table.close',
    sortValue: (row) => row.kapanis,
    render: (row) => plain(row.kapanis),
  },
  {
    key: 'piyasa_degeri',
    numeric: true,
    labelKey: 'table.marketCap',
    hintKey: 'hint.marketCap',
    sortValue: (row) => row.piyasa_degeri,
    render: (row) => <span className="funds-num">{compactTry(row.piyasa_degeri)}</span>,
  },
  {
    key: 'hacim',
    numeric: true,
    labelKey: 'table.volume',
    hintKey: 'hint.volume',
    sortValue: (row) => row.hacim,
    render: (row) => <span className="funds-num">{compactTry(row.hacim)}</span>,
  },
  {
    key: 'fiili_dolasim',
    numeric: true,
    labelKey: 'table.freeFloat',
    hintKey: 'hint.freeFloat',
    sortValue: (row) => row.fiili_dolasim,
    render: (row) => <span className="funds-num">{compactTry(row.fiili_dolasim)}</span>,
  },
  {
    key: 'sehir',
    labelKey: 'table.city',
    sortValue: null,
    render: (row) => <span className="funds-category">{row.sehir ?? DASH}</span>,
  },
];
