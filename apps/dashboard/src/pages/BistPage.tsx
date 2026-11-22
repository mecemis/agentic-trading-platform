import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { bistApi } from '@/api/bist';
import { BIST_COLUMNS } from '@/components/bist/columns';
import { BistDaySummary } from '@/components/bist/BistDaySummary';
import { BistTable } from '@/components/bist/BistTable';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { sortRows, type SortState } from '@/components/table/sorting';
import { fmtDate } from '@/lib/format';

/** Rows drawn before the operator asks for the rest. 629 rows of live DOM is
 *  a slow first paint for a table most people read the top of. */
const PAGE = 60;

/**
 * The Borsa Istanbul scan.
 *
 * Every share here is stored, not fetched on view: prices come from a keyless
 * ingest that walks the market hourly. Two facts about the data are stated on
 * the page rather than left to be discovered — the closes are settled sessions
 * only (never the day in progress), and they are back-ADJUSTED for splits and
 * dividends, so a bar from 2021 is comparable to today but is not the price the
 * share printed that day.
 */
export function BistPage() {
  const { t } = useTranslation('bist');
  const [searchParams, setSearchParams] = useSearchParams();
  const [sort, setSort] = useState<SortState>({ key: null, direction: 'desc' });
  const [showAll, setShowAll] = useState(false);

  const query = searchParams.get('q') ?? '';
  const setQuery = (value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set('q', value);
    else next.delete('q');
    setSearchParams(next, { replace: true });
  };

  const board = useQuery({
    queryKey: ['bist-board'],
    queryFn: () => bistApi.board(),
    staleTime: 5 * 60_000,
    retry: false,
  });
  const coverage = useQuery({
    queryKey: ['bist-coverage'],
    queryFn: bistApi.coverage,
    staleTime: 30 * 60_000,
    retry: false,
  });

  const filtered = useMemo(() => {
    const rows = board.data?.shares ?? [];
    const needle = query.trim().toLocaleUpperCase('tr');
    if (!needle) return rows;
    return rows.filter(
      (s) =>
        s.ticker.includes(needle) ||
        (s.unvan ?? '').toLocaleUpperCase('tr').includes(needle) ||
        (s.sehir ?? '').toLocaleUpperCase('tr').includes(needle),
    );
  }, [board.data, query]);

  const ordered = useMemo(() => sortRows(filtered, sort, BIST_COLUMNS), [filtered, sort]);
  const visible = showAll ? ordered : ordered.slice(0, PAGE);

  const handleSort = (key: string) =>
    setSort((prev) =>
      prev.key === key
        ? { key, direction: prev.direction === 'desc' ? 'asc' : 'desc' }
        : { key, direction: 'desc' },
    );

  return (
    <section className="page" aria-labelledby="bist-heading">
      <header className="page__head">
        <h1 id="bist-heading">{t('title')}</h1>
        <p className="text-muted">{t('subtitle')}</p>
      </header>

      <p className="callout callout--warn">{t('rawPrices')}</p>

      {board.isLoading && <LoadingSpinner />}
      {board.isError && <EmptyState title={t('error')} message={(board.error as Error).message} />}

      {board.data && (
        <>
          <BistDaySummary shares={board.data.shares} />

          <div className="funds-toolbar">
            <label className="funds-toolbar__field">
              <span className="text-muted">{t('filter.search')}</span>
              <input
                type="search"
                value={query}
                placeholder={t('filter.searchPlaceholder')}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            {sort.key !== null && (
              <button
                type="button"
                className="funds-reset-sort"
                onClick={() => setSort({ key: null, direction: 'desc' })}
              >
                {t('sort.reset')}
              </button>
            )}
          </div>

          <p className="text-muted funds-coverage">
            {t('coverage', {
              shown: visible.length,
              matched: ordered.length,
              total: board.data.count,
            })}
            {coverage.data?.son ? ` · ${t('asOf', { date: fmtDate(coverage.data.son) })}` : ''}
            {coverage.data ? ` · ${t('history', { first: fmtDate(coverage.data.ilk), sessions: coverage.data.seanslar })}` : ''}
          </p>

          {ordered.length === 0 ? (
            <EmptyState title={t('empty.title')} message={t('empty.description')} />
          ) : (
            <>
              <div className="funds-table-wrap">
                <BistTable rows={visible} columns={BIST_COLUMNS} sort={sort} onSort={handleSort} />
              </div>
              {!showAll && ordered.length > visible.length && (
                <button type="button" className="funds-show-all" onClick={() => setShowAll(true)}>
                  {t('showAll', { count: ordered.length })}
                </button>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
