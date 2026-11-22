// Column definitions for the value screen.
//
// The two money columns lead, because a z-score is a position in a distribution
// and nobody can act on one. "vs peers" says how far below its sector's median
// valuation a company trades; "if it re-rated" says what closing that gap would
// be worth. Both are arithmetic on today's multiples and NOT forecasts, which
// the page states above the table rather than in a tooltip nobody opens.
//
// The four block z-scores used to be four numeric columns and made the table
// unreadable — the operator reported it as too cramped to read. They are now
// ONE cell:
// a four-segment bar where each segment's height is that block's standing. The
// shape of a case is what a scanning reader needs (all four agreeing looks
// different from one carrying the rest); the numbers themselves belong on the
// detail page, where there is room to say what they mean. A high composite built entirely on the value block is a
// different proposition from one where all four agree, and the table should
// make that visible without opening anything.
//
// Every score renders a dash when it is null. That is the whole point: a block
// with too few factors has no score, and printing 0.00 would say the company is
// exactly average on something nobody measured.

import type { ReactNode } from 'react';
import type { ParseKeys, TFunction } from 'i18next';
import type { SortableColumn } from '@/components/table/sorting';
import type { ValueScoreRow } from '@/types/valueScreen';

const DASH = '–';

export type ValueTranslate = TFunction<'value'>;
export type ValueKey = ParseKeys<'value'>;

export interface ValueColumn extends SortableColumn<ValueScoreRow> {
  readonly labelKey: ValueKey;
  readonly render: (row: ValueScoreRow, t: ValueTranslate) => ReactNode;
  readonly numeric?: boolean;
  readonly className?: string;
}

/** A z-score, signed, or a dash. Never zero for a missing block. */
export function z(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return DASH;
  return value >= 0 ? `+${value.toFixed(2)}` : value.toFixed(2);
}

export function pct(value: number | null, digits = 1): string {
  if (value === null || !Number.isFinite(value)) return DASH;
  return `${(value * 100).toFixed(digits)}%`;
}

export function ratio(value: number | null, digits = 2): string {
  if (value === null || !Number.isFinite(value)) return DASH;
  return value.toFixed(digits);
}

/** Magnitudes span millions to trillions, so one unit across the board is
 *  unreadable. The currency is the company's own, shown beside it. */
export function compactMoney(value: number | null, currency: string | null): string {
  if (value === null || !Number.isFinite(value)) return DASH;
  const abs = Math.abs(value);
  const suffix = currency ? ` ${currency}` : '';
  if (abs >= 1e12) return `${(value / 1e12).toFixed(2)}T${suffix}`;
  if (abs >= 1e9) return `${(value / 1e9).toFixed(1)}B${suffix}`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(0)}M${suffix}`;
  return `${value.toFixed(0)}${suffix}`;
}

/** Tone follows the score's sign, not a recommendation. */
function zClass(value: number | null): string {
  if (value === null) return 'value-cell--null';
  if (value >= 1) return 'value-cell--strong';
  if (value <= -1) return 'value-cell--weak';
  return '';
}

function zCell(value: number | null): ReactNode {
  return <span className={zClass(value)}>{z(value)}</span>;
}

/** A gap in the company's favour is green: it is cheaper than its peers. This
 *  is a description of price, not a recommendation. */
function discountCell(value: number | null): ReactNode {
  if (value === null || !Number.isFinite(value)) return DASH;
  return <span className={value < 0 ? 'value-cell--strong' : ''}>{pct(value, 0)}</span>;
}

/** The four blocks as one cell. Height encodes standing, clipped to +/-2 sigma
 *  because beyond that the bar stops carrying information and starts carrying
 *  outliers. A block with no score renders as an empty slot, never a flat one:
 *  "not measured" must not look like "average". */
function strengthBar(row: ValueScoreRow, t: ValueTranslate): ReactNode {
  const blocks: ReadonlyArray<[string, number | null]> = [
    [t('table.value'), row.value_z],
    [t('table.quality'), row.quality_z],
    [t('table.safety'), row.safety_z],
    [t('table.momentum'), row.momentum_z],
  ];
  return (
    <span className="value-bars" title={blocks.map(([l, v]) => `${l} ${z(v)}`).join('  ')}>
      {blocks.map(([label, value]) => {
        if (value === null || !Number.isFinite(value)) {
          return <span key={label} className="value-bar value-bar--none" />;
        }
        const clipped = Math.max(-2, Math.min(2, value));
        const height = Math.round(((clipped + 2) / 4) * 100);
        const tone = clipped >= 0.5 ? 'good' : clipped <= -0.5 ? 'bad' : 'mid';
        return (
          <span key={label} className={`value-bar value-bar--${tone}`}>
            <span className="value-bar__fill" style={{ height: `${Math.max(6, height)}%` }} />
          </span>
        );
      })}
    </span>
  );
}

export const VALUE_COLUMNS: readonly ValueColumn[] = [
  {
    key: 'peer_discount_pct',
    labelKey: 'table.discount',
    numeric: true,
    sortValue: (row) => row.peer_discount_pct,
    render: (row) => discountCell(row.peer_discount_pct),
  },
  {
    key: 'implied_upside_pct',
    labelKey: 'table.impliedUpside',
    numeric: true,
    sortValue: (row) => row.implied_upside_pct,
    render: (row) =>
      row.implied_upside_pct === null ? (
        DASH
      ) : (
        <span className={row.implied_upside_pct > 0 ? 'value-cell--strong' : ''}>
          {pct(row.implied_upside_pct, 0)}
        </span>
      ),
  },
  {
    key: 'blocks',
    labelKey: 'table.blocks',
    sortValue: null,
    className: 'value-col-bars',
    render: (row, t) => strengthBar(row, t),
  },
  {
    key: 'composite',
    labelKey: 'table.composite',
    numeric: true,
    sortValue: (row) => row.composite,
    render: (row) => zCell(row.composite),
  },
  {
    key: 'f_score',
    labelKey: 'table.fScore',
    numeric: true,
    sortValue: (row) => row.f_score,
    render: (row) => (row.f_score === null ? DASH : `${row.f_score}/9`),
  },
  {
    key: 'decile',
    labelKey: 'table.decile',
    numeric: true,
    sortValue: (row) => (row.decile === null ? null : -row.decile),
    render: (row) => (row.decile === null ? DASH : `D${row.decile}`),
  },
  {
    key: 'verdict',
    labelKey: 'table.verdict',
    sortValue: null,
    render: (row, t) => {
      if (row.verdict === 'excluded') {
        // The reason, not just the fact: "why isn't X on the list" is the
        // question this page gets asked most.
        const reasons = (row.gate_failures ?? '')
          .split(',')
          .filter(Boolean)
          .map((key) => t(`gates.${key}` as ValueKey, { defaultValue: key }))
          .join(', ');
        return <span className="value-verdict value-verdict--excluded">{reasons || t('verdicts.excluded')}</span>;
      }
      return (
        <span className={`value-verdict value-verdict--${row.verdict}`}>
          {t(`verdicts.${row.verdict}` as ValueKey)}
        </span>
      );
    },
  },
];
