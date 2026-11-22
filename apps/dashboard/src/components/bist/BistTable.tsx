// The BIST scan: one row per traded share.
//
// Presentational — sort state lives in the page, so a search or filter change
// can reset it deliberately rather than through a remount that happens to
// clear internal state.

import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import type { SortState } from '@/components/table/sorting';
import type { BistShare } from '@/types/bist';
import type { BistColumn } from './columns';

interface Props {
  readonly rows: readonly BistShare[];
  readonly columns: readonly BistColumn[];
  readonly sort: SortState;
  readonly onSort: (key: string) => void;
}

function cellClass(column: BistColumn): string {
  return [column.className, column.numeric ? 'funds-cell--num' : null].filter(Boolean).join(' ') || '';
}

export function BistTable({ rows, columns, sort, onSort }: Props) {
  const { t } = useTranslation('bist');

  return (
    <table className="data-table funds-table">
      <thead>
        <tr>
          <th className="funds-col-code">{t('table.ticker')}</th>
          <th className="funds-col-name">{t('table.company')}</th>
          {columns.map((column) => {
            const active = sort.key === column.key;
            const label = t(column.labelKey);
            const title = column.hintKey ? t(column.hintKey) : undefined;
            if (column.sortValue === null) {
              return (
                <th key={column.key} className={cellClass(column)} title={title}>
                  {label}
                </th>
              );
            }
            return (
              <th
                key={column.key}
                className={cellClass(column)}
                aria-sort={active ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <button type="button" className="funds-sort" onClick={() => onSort(column.key)} title={title}>
                  {label}
                  <span aria-hidden="true" className="funds-sort__mark">
                    {active ? (sort.direction === 'asc' ? '▲' : '▼') : ''}
                  </span>
                </button>
              </th>
            );
          })}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.ticker}>
            <td className="funds-col-code">
              <Link to={`/bist/${row.ticker}`} className="funds-code funds-code--link">
                {row.ticker}
              </Link>
            </td>
            <td className="funds-col-name">{row.unvan ?? '–'}</td>
            {columns.map((column) => (
              <td key={column.key} className={cellClass(column)}>
                {column.render(row)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
