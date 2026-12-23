import React, { useState, useMemo, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';

export interface Column<T> {
  readonly key: string;
  //: A node rather than a string so a column can carry a control — the
  //: watchlist puts its select-all checkbox here. Plain text still works
  //: unchanged; every existing column passes one.
  readonly header: React.ReactNode;
  readonly render?: (row: T) => React.ReactNode;
  readonly align?: 'left' | 'right' | 'center';
  readonly width?: string;
  readonly sortable?: boolean;
}

interface DataTableProps<T> {
  readonly columns: ReadonlyArray<Column<T>>;
  readonly data: ReadonlyArray<T>;
  readonly keyExtractor: (row: T) => string;
  readonly onRowClick?: (row: T) => void;
  readonly emptyMessage?: string;
  readonly loading?: boolean;
  readonly compact?: boolean;
  readonly stickyHeader?: boolean;
  readonly className?: string;
  readonly maxHeight?: string;
  /** Show this many rows, then a button for the next as many; sorting still covers every row. */
  readonly pageSize?: number;
}

interface SortState {
  readonly key: string;
  readonly direction: 'asc' | 'desc';
}

function getNestedValue(obj: unknown, path: string): unknown {
  return path.split('.').reduce(
    (acc: unknown, part: string) =>
      acc != null && typeof acc === 'object' ? (acc as Record<string, unknown>)[part] : undefined,
    obj,
  );
}

function SkeletonRows<T>({ columns }: { readonly columns: ReadonlyArray<Column<T>> }) {
  return (
    <>
      {[0, 1, 2].map((i) => (
        <tr key={i} className="data-table__row data-table__row--skeleton">
          {columns.map((col) => (
            <td key={col.key} className="data-table__cell">
              <div className="data-table__shimmer" />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

export function DataTable<T>({
  columns,
  data,
  keyExtractor,
  onRowClick,
  emptyMessage,
  loading = false,
  compact = false,
  stickyHeader = false,
  className,
  maxHeight,
  pageSize,
}: DataTableProps<T>) {
  const { t } = useTranslation();
  const emptyText = emptyMessage ?? t('table.noData');
  const [sort, setSort] = useState<SortState | null>(null);
  const [shown, setShown] = useState(pageSize ?? Infinity);

  const handleSort = useCallback(
    (key: string) => {
      setSort((prev) => {
        if (prev?.key === key) {
          return prev.direction === 'asc'
            ? { key, direction: 'desc' }
            : null;
        }
        return { key, direction: 'asc' };
      });
    },
    [],
  );

  const sortedData = useMemo(() => {
    if (sort == null) return data;
    const sorted = [...data].sort((a, b) => {
      const aVal = getNestedValue(a, sort.key);
      const bVal = getNestedValue(b, sort.key);
      if (aVal == null && bVal == null) return 0;
      if (aVal == null) return 1;
      if (bVal == null) return -1;
      if (typeof aVal === 'number' && typeof bVal === 'number') {
        return sort.direction === 'asc' ? aVal - bVal : bVal - aVal;
      }
      const strA = String(aVal);
      const strB = String(bVal);
      return sort.direction === 'asc'
        ? strA.localeCompare(strB)
        : strB.localeCompare(strA);
    });
    return sorted;
  }, [data, sort]);

  const visibleData = sortedData.slice(0, shown);
  const hidden = sortedData.length - visibleData.length;
  const nextPage = Math.min(hidden, pageSize ?? hidden);

  const wrapperStyle: React.CSSProperties | undefined =
    maxHeight != null ? { maxHeight, overflow: 'auto' } : undefined;

  return (
    <div
      className={clsx(
        'data-table',
        compact && 'data-table--compact',
        stickyHeader && 'data-table--sticky',
        className,
      )}
      style={wrapperStyle}
    >
      <table className="data-table__table">
        <thead className="data-table__head">
          <tr>
            {columns.map((col) => (
              <th
                key={col.key}
                className={clsx(
                  'data-table__header-cell',
                  col.align != null && `data-table__header-cell--${col.align}`,
                  col.sortable && 'data-table__header-cell--sortable',
                  sort?.key === col.key && `data-table__header-cell--sorted-${sort.direction}`,
                )}
                style={col.width != null ? { width: col.width } : undefined}
                onClick={col.sortable ? () => handleSort(col.key) : undefined}
              >
                {col.header}
                {col.sortable && (
                  <span className="data-table__sort-icon">
                    {sort?.key === col.key
                      ? sort.direction === 'asc'
                        ? ' \u25B2'
                        : ' \u25BC'
                      : ' \u25B4'}
                  </span>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="data-table__body">
          {loading ? (
            <SkeletonRows columns={columns} />
          ) : sortedData.length === 0 ? (
            <tr className="data-table__row data-table__row--empty">
              <td
                className="data-table__cell data-table__cell--empty"
                colSpan={columns.length}
              >
                {emptyText}
              </td>
            </tr>
          ) : (
            visibleData.map((row) => (
              <tr
                key={keyExtractor(row)}
                className={clsx(
                  'data-table__row',
                  onRowClick != null && 'data-table__row--clickable',
                )}
                onClick={onRowClick != null ? () => onRowClick(row) : undefined}
              >
                {columns.map((col) => (
                  <td
                    key={col.key}
                    className={clsx(
                      'data-table__cell',
                      col.align != null && `data-table__cell--${col.align}`,
                    )}
                  >
                    {col.render != null
                      ? col.render(row)
                      : String(getNestedValue(row, col.key) ?? '')}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
      {!loading && hidden > 0 && (
        <button type="button" className="data-table__more" onClick={() => setShown((n) => n + nextPage)}>
          {t('table.showMore', { n: nextPage, shown: visibleData.length, total: sortedData.length })}
        </button>
      )}
    </div>
  );
}
