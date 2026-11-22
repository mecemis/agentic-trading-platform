// The ranked scan itself: sortable, selectable, one row per symbol.
//
// Presentational on purpose — sort state and selection live in the page, so
// switching tabs or directions can reset them deliberately rather than through
// a remount that happens to clear internal state.

import { useTranslation } from 'react-i18next';
import type { SqueezeRow } from '@/types/squeeze';
import type { SqueezeColumn, SqueezeColumnContext } from './columns';
import { StageTradeButton, WatchButton } from './cells';

export type SortDirection = 'asc' | 'desc';

export interface SortState {
  /** null = the service's own ranking order, which is the default. */
  readonly key: string | null;
  readonly direction: SortDirection;
}

interface Props {
  readonly rows: readonly SqueezeRow[];
  readonly columns: readonly SqueezeColumn[];
  readonly context: SqueezeColumnContext;
  readonly sort: SortState;
  readonly onSort: (key: string) => void;
  readonly selected: ReadonlySet<string>;
  readonly onToggleSelect: (symbol: string) => void;
  readonly onToggleSelectVisible: () => void;
  /** True when adding another symbol would exceed the batch cap. */
  readonly selectionFull: boolean;
  readonly openSymbol: string | null;
  readonly onOpenSymbol: (symbol: string) => void;
  /** Venue the rows belong to — carried into the watchlist add. */
  readonly exchange: string;
  /** Stages a row's suggested levels into the order form. */
  readonly onStageTrade: (symbol: string) => void;
  /** True where staging cannot be offered (the long-flush tab). */
  readonly stagingDisabled: boolean;
}

export function SqueezeTable({
  rows,
  columns,
  context,
  sort,
  onSort,
  selected,
  onToggleSelect,
  onToggleSelectVisible,
  selectionFull,
  openSymbol,
  onOpenSymbol,
  exchange,
  onStageTrade,
  stagingDisabled,
}: Props) {
  const { t } = useTranslation('squeeze');
  const allVisibleSelected = rows.length > 0 && rows.every((r) => selected.has(r.symbol));

  return (
    <table className="data-table">
      <thead>
        <tr>
          <th className="squeeze-col-select">
            <input
              type="checkbox"
              checked={allVisibleSelected}
              onChange={onToggleSelectVisible}
              aria-label={t('select.all')}
              title={t('select.allHint')}
            />
          </th>
          <th className="squeeze-col-rank">#</th>
          <th>{t('table.symbol')}</th>
          <th className="squeeze-col-watch" aria-label={t('watchlist.add')} />
          {columns.map((column) => {
            const active = sort.key === column.key;
            const label = t(column.labelKey);
            if (column.sortValue === null) {
              return (
                <th key={column.key} title={column.hintKey ? t(column.hintKey) : undefined}>
                  {label}
                </th>
              );
            }
            return (
              <th
                key={column.key}
                aria-sort={active ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <button
                  type="button"
                  className={`squeeze-sort-btn${active ? ' is-active' : ''}`}
                  onClick={() => onSort(column.key)}
                  title={column.hintKey ? t(column.hintKey) : t('sort.columnHint')}
                >
                  {label}
                  <span aria-hidden="true" className="squeeze-sort-arrow">
                    {active ? (sort.direction === 'asc' ? '▲' : '▼') : '⇅'}
                  </span>
                </button>
              </th>
            );
          })}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => {
          const isSelected = selected.has(row.symbol);
          return (
            <tr
              key={row.symbol}
              onClick={() => onOpenSymbol(row.symbol)}
              className={openSymbol === row.symbol ? 'is-selected' : ''}
            >
              <td className="squeeze-col-select">
                <input
                  type="checkbox"
                  checked={isSelected}
                  // A full selection must not silently drop the click — the
                  // checkbox is disabled so the cap is visible where it bites.
                  disabled={!isSelected && selectionFull}
                  onChange={() => onToggleSelect(row.symbol)}
                  onClick={(event) => event.stopPropagation()}
                  aria-label={t('select.row', { symbol: row.symbol })}
                />
              </td>
              <td className="squeeze-col-rank">{index + 1}</td>
              <td className="squeeze-col-symbol">{row.symbol}</td>
              <td className="squeeze-col-watch">
                <WatchButton symbol={row.symbol} exchange={exchange} />
                <StageTradeButton symbol={row.symbol} disabled={stagingDisabled} onStage={onStageTrade} />
              </td>
              {columns.map((column) => (
                <td key={column.key} className={column.className}>
                  {column.render(row, context)}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/**
 * Order rows by one column, keeping missing values at the bottom either way.
 *
 * `key: null` returns the service's own order untouched — that ordering is the
 * scan's ranking, and re-deriving it client-side from the score would quietly
 * disagree with the server the moment the two definitions drift.
 */
export function sortRows(
  rows: readonly SqueezeRow[],
  sort: SortState,
  columns: readonly SqueezeColumn[],
  context: SqueezeColumnContext,
): readonly SqueezeRow[] {
  if (sort.key === null) return rows;
  const column = columns.find((c) => c.key === sort.key);
  if (!column?.sortValue) return rows;
  const sign = sort.direction === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const va = column.sortValue?.(a, context) ?? null;
    const vb = column.sortValue?.(b, context) ?? null;
    if (va === null && vb === null) return 0;
    if (va === null) return 1; // missing sinks, in both directions
    if (vb === null) return -1;
    return (va - vb) * sign;
  });
}
