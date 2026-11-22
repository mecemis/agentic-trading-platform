// The value screen table: one row per scored company.
//
// Presentational — sort state lives in the page, so a filter change can reset
// it deliberately rather than through a remount that happens to clear it.

import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import type { SortState } from '@/components/table/sorting';
import type { ValueMarket, ValueScoreRow } from '@/types/valueScreen';
import { WatchlistStar } from './WatchlistStar';
import type { ValueColumn } from './columns';

interface Props {
  readonly market: ValueMarket;
  readonly rows: readonly ValueScoreRow[];
  readonly columns: readonly ValueColumn[];
  readonly sort: SortState;
  readonly onSort: (key: string) => void;
  readonly onAnalyze: (row: ValueScoreRow) => void;
}

export function ValueTable({ market, rows, columns, sort, onSort, onAnalyze }: Props) {
  const { t } = useTranslation('value');

  return (
    <table className="data-table value-table">
      <thead>
        <tr>
          <th className="value-col-rank">{t('table.rank')}</th>
          <th className="value-col-code">{t('table.symbol')}</th>
          <th className="value-col-name">{t('table.name')}</th>
          <th className="value-col-sector">{t('table.sector')}</th>
          {columns.map((column) => {
            const active = sort.key === column.key;
            return (
              <th
                key={column.key}
                className={[column.numeric ? 'value-cell--num' : null, column.sortValue ? 'is-sortable' : null]
                  .filter(Boolean)
                  .join(' ')}
                onClick={column.sortValue ? () => onSort(column.key) : undefined}
                aria-sort={active ? (sort.direction === 'asc' ? 'ascending' : 'descending') : undefined}
              >
                {t(column.labelKey)}
                {active ? (sort.direction === 'asc' ? ' ▲' : ' ▼') : null}
              </th>
            );
          })}
          <th className="value-col-action" />
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.symbol} className={row.passed_gates ? undefined : 'value-row--excluded'}>
            {/* An excluded company keeps its scores but takes no rank. */}
            <td className="value-col-rank">{row.rank_in_market ?? '–'}</td>
            <td className="value-col-code">
              {/* The row is a summary; the case is on the company page. */}
              <Link to={`/value/${market}/${row.symbol}`}>{row.symbol}</Link>
            </td>
            <td className="value-col-name">{row.name ?? '–'}</td>
            <td className="value-col-sector">{row.sector ?? '–'}</td>
            {columns.map((column) => (
              <td
                key={column.key}
                className={[column.className, column.numeric ? 'value-cell--num' : null]
                  .filter(Boolean)
                  .join(' ')}
              >
                {column.render(row, t)}
              </td>
            ))}
            <td className="value-col-action">
              <WatchlistStar symbol={row.symbol} market={market} />
              <button type="button" className="value-analyze" onClick={() => onAnalyze(row)}>
                {t('analysis.open')}
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
