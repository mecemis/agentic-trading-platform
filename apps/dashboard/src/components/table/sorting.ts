// Shared ordering for the scan tables (funds, BIST shares).
//
// The markup stays per-lane — each has its own identity column, link target and
// i18n namespace — but the ordering rule is subtle enough that two copies of it
// would drift, so it lives here once.

export type SortDirection = 'asc' | 'desc';

export interface SortState {
  /** null = the service's own order, which is descending by size in both lanes. */
  readonly key: string | null;
  readonly direction: SortDirection;
}

/** The part of a column definition ordering needs. */
export interface SortableColumn<T> {
  readonly key: string;
  /** null = not orderable. Null VALUES always sink. */
  readonly sortValue: ((row: T) => number | null) | null;
}

/**
 * Order rows by one column.
 *
 * Nulls sink in BOTH directions rather than being treated as the smallest
 * value. A fund with no one-year return has not underperformed; it has not
 * reported, and sorting it to the bottom of an ascending list would read as the
 * worst performer in the table. The same holds for a share that has not traded
 * long enough to have a figure.
 */
export function sortRows<T>(
  rows: readonly T[],
  sort: SortState,
  columns: readonly SortableColumn<T>[],
): readonly T[] {
  if (sort.key === null) return rows;
  const column = columns.find((c) => c.key === sort.key);
  if (!column?.sortValue) return rows;
  const read = column.sortValue;
  const factor = sort.direction === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const left = read(a);
    const right = read(b);
    if (left === null && right === null) return 0;
    if (left === null) return 1;
    if (right === null) return -1;
    return (left - right) * factor;
  });
}
