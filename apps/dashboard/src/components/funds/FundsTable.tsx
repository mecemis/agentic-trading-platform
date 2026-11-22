// The fund radar itself: sortable, one row per fund.
//
// Presentational on purpose — sort state lives in the page so changing the
// category filter or the lens can reset it deliberately rather than through a
// remount that happens to clear internal state.

import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import type { FundRow } from '@/types/funds';
import type { FundColumn, FundColumnContext } from './columns';
import { sortRows } from '@/components/table/sorting';
import type { SortDirection, SortState } from '@/components/table/sorting';

// Re-exported so the fund pages keep importing their table's sort types from
// the table, while the rule itself lives once in components/table.
export { sortRows };
export type { SortDirection, SortState };

/** Column classes, including the right-alignment numeric columns need to be
 *  comparable down the page. */
function cellClass(column: FundColumn): string {
  return [column.className, column.numeric ? 'funds-cell--num' : null].filter(Boolean).join(' ') || '';
}

interface Props {
  readonly rows: readonly FundRow[];
  readonly columns: readonly FundColumn[];
  readonly context: FundColumnContext;
  readonly sort: SortState;
  readonly onSort: (key: string) => void;
}

export function FundsTable({ rows, columns, context, sort, onSort }: Props) {
  const { t } = useTranslation('funds');

  return (
    <table className="data-table funds-table">
      <thead>
        <tr>
          <th className="funds-col-code">{t('table.code')}</th>
          <th className="funds-col-name">{t('table.name')}</th>
          {columns.map((column) => {
            const active = sort.key === column.key;
            const label = t(column.labelKey);
            const title = column.hintKey ? t(column.hintKey) : undefined;
            if (column.sortValue === null) {
              return (
                <th
                  key={column.key}
                  className={cellClass(column)}
                  title={title}
                >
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
          <tr key={row.fon_kodu}>
            <td className="funds-col-code">
              <Link to={`/funds/${row.fon_kodu}`} className="funds-code funds-code--link">
                {row.fon_kodu}
              </Link>
            </td>
            <td className="funds-col-name" title={row.kurucu_unvan ?? undefined}>
              {row.fon_unvan ?? row.fon_kodu}
            </td>
            {columns.map((column) => (
              <td key={column.key} className={cellClass(column)}>
                {column.render(row, context)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
