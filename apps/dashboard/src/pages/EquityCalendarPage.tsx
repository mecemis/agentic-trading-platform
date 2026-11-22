import { Fragment, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { EmptyState, LoadingSpinner, SectionHeader } from '@/components/ui';
import {
  compactCap,
  EpsCell,
  money,
  NotStated,
  RecordCell,
  SessionBadge,
  TypicalMoveCell,
  YieldCell,
} from '@/components/equity/calendarCells';
import { EarningsHistoryPanel } from '@/components/equity/EarningsHistoryPanel';
import { EarningsPreviewModal } from '@/components/equity/EarningsPreviewModal';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { equityCalendarApi } from '@/api/equityCalendar';
import type { DividendEvent, EarningsRow } from '@/types/equityCalendar';

type Tab = 'earnings' | 'dividends';
type Scope = 'all' | 'watched';

const PRESETS = [7, 14, 30] as const;

function isoDay(offsetDays: number): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return d.toISOString().slice(0, 10);
}

/** Group events by their own date so the page reads as an agenda, not a table. */
function groupByDay<T>(events: readonly T[], dateOf: (e: T) => string): [string, T[]][] {
  const groups = new Map<string, T[]>();
  for (const event of events) {
    const day = dateOf(event);
    const bucket = groups.get(day);
    if (bucket) bucket.push(event);
    else groups.set(day, [event]);
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
}

export function EquityCalendarPage() {
  const { t, i18n } = useTranslation(['equity', 'common']);
  const [searchParams, setSearchParams] = useSearchParams();
  const tab: Tab = searchParams.get('tab') === 'dividends' ? 'dividends' : 'earnings';
  const [days, setDays] = useState<number>(14);
  const [scope, setScope] = useState<Scope>('all');

  const from = isoDay(0);
  const to = isoDay(days);

  const earnings = useQuery({
    queryKey: ['equity-earnings-calendar', from, to],
    queryFn: () => equityCalendarApi.earnings(from, to),
    enabled: tab === 'earnings',
    staleTime: 10 * 60_000,
    retry: false,
  });

  const dividends = useQuery({
    queryKey: ['equity-dividend-calendar', from, to],
    queryFn: () => equityCalendarApi.dividends(from, to),
    enabled: tab === 'dividends',
    staleTime: 10 * 60_000,
    retry: false,
  });

  const selectTab = (next: Tab) => {
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        if (next === 'dividends') copy.set('tab', 'dividends');
        else copy.delete('tab');
        return copy;
      },
      { replace: true },
    );
  };

  const inScope = <T extends { readonly watched: boolean }>(events: readonly T[]): T[] =>
    scope === 'watched' ? events.filter((e) => e.watched) : [...events];

  const earningsDays = useMemo(
    () => groupByDay(inScope(earnings.data?.events ?? []), (e: EarningsRow) => e.report_date),
    [earnings.data, scope],
  );
  const dividendDays = useMemo(
    () => groupByDay(inScope(dividends.data?.events ?? []), (e: DividendEvent) => e.ex_date),
    [dividends.data, scope],
  );

  const dayLabel = (iso: string) =>
    new Date(`${iso}T00:00:00`).toLocaleDateString(i18n.language === 'tr' ? 'tr-TR' : 'en-US', {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
    });

  const coverage = earnings.data?.coverage;
  const query = tab === 'earnings' ? earnings : dividends;
  const groups: [string, (EarningsRow | DividendEvent)[]][] =
    tab === 'earnings' ? earningsDays : dividendDays;

  return (
    <div className="page-grid eq-cal">
      <SectionHeader title={t('calendar.title')} subtitle={t('calendar.subtitle')} />

      <div className="eq-cal__tabs" role="tablist" aria-label={t('calendar.title')}>
        {(['earnings', 'dividends'] as const).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={tab === key ? 'is-active' : ''}
            onClick={() => selectTab(key)}
          >
            {t(`calendar.tab.${key}`)}
          </button>
        ))}
      </div>

      <div className="eq-cal__toolbar">
        <label>
          {t('calendar.window')}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {PRESETS.map((preset) => (
              <option key={preset} value={preset}>
                {t('calendar.nextDays', { count: preset })}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t('calendar.scope')}
          <select value={scope} onChange={(e) => setScope(e.target.value as Scope)}>
            <option value="all">{t('calendar.scopeAll')}</option>
            <option value="watched">{t('calendar.scopeWatched')}</option>
          </select>
        </label>
        {/* The feed reaches about three weeks out. Saying how far the STORED
            agenda goes is what stops an empty tail reading as "nothing is
            scheduled" — which would be a claim, not an absence. */}
        {coverage?.latest && (
          <span className="text-muted eq-cal__coverage">
            {t('calendar.coverage', { date: coverage.latest, count: coverage.events })}
          </span>
        )}
      </div>

      {query.isLoading && <LoadingSpinner />}
      {query.isError && (
        <EmptyState title={t('calendar.errorTitle')} message={String((query.error as Error)?.message ?? '')} />
      )}

      {!query.isLoading && !query.isError && groups.length === 0 && (
        <EmptyState
          title={t('calendar.emptyTitle')}
          message={scope === 'watched' ? t('calendar.emptyWatched') : t('calendar.emptyHint')}
        />
      )}

      {groups.map(([day, events]) => (
        <section key={day} className="eq-cal__day">
          <h3 className="eq-cal__day-head">
            {dayLabel(day)} <span className="text-muted">· {t('calendar.count', { count: events.length })}</span>
          </h3>
          <div className="eq-board-wrap">
            {tab === 'earnings' ? (
              <EarningsTable events={events as EarningsRow[]} />
            ) : (
              <DividendTable events={events as DividendEvent[]} />
            )}
          </div>
        </section>
      ))}
    </div>
  );
}

function EarningsTable({ events }: { readonly events: readonly EarningsRow[] }) {
  const { t } = useTranslation('equity');
  const [openSymbol, setOpenSymbol] = useState<string | null>(null);
  const [previewSymbol, setPreviewSymbol] = useState<string | null>(null);
  const controls = useAnalysisControls();
  return (
    <>
    <table className="data-table eq-cal__table">
      <thead>
        <tr>
          <th>{t('calendar.col.symbol')}</th>
          <th>{t('calendar.col.session')}</th>
          <th className="num">{t('calendar.col.epsForecast')}</th>
          <th className="num">{t('calendar.col.lastYearEps')}</th>
          <th>{t('calendar.col.quarter')}</th>
          <th className="num">{t('calendar.col.marketCap')}</th>
          <th className="num">{t('calendar.col.daysToCover')}</th>
          <th>{t('calendar.col.record')}</th>
          <th className="num">{t('calendar.col.typicalMove')}</th>
          <th aria-label={t('preview.button')} />
        </tr>
      </thead>
      <tbody>
        {events.map((event) => {
          const open = openSymbol === event.symbol;
          return (
            <Fragment key={`${event.symbol}-${event.report_date}`}>
              <tr
                className={open ? 'is-open' : undefined}
                onClick={(e) => {
                  // The row expands the quarters and carries its own buttons.
                  // Guarding on the origin rather than trusting propagation:
                  // a click that did both would fire a model call every time
                  // the operator only wanted to see the history.
                  if ((e.target as HTMLElement).closest('button')) return;
                  setOpenSymbol(open ? null : event.symbol);
                }}
                title={t('calendar.history.openHint')}
              >
                <td>
                  <span className="font-mono">{event.symbol}</span>
                  {event.watched && <span className="eq-cal__watched" title={t('calendar.watchedHint')}>★</span>}
                  <div className="text-muted eq-cal__name">{event.name ?? ''}</div>
                </td>
                <td>
                  <SessionBadge session={event.session} />
                </td>
                <td className="num">
                  <EpsCell event={event} />
                </td>
                <td className="num">{money(event.last_year_eps) ?? <NotStated />}</td>
                <td className="text-muted">{event.fiscal_quarter_ending ?? ''}</td>
                <td className="num">{compactCap(event.market_cap) ?? <NotStated />}</td>
                <td className="num">{money(event.days_to_cover, 1) ?? <NotStated />}</td>
                <td>
                  <RecordCell event={event} />
                </td>
                <td className="num">
                  <TypicalMoveCell event={event} />
                </td>
                <td>
                  <button
                    type="button"
                    className="eq-cal__ai-btn"
                    disabled={!controls.aiAvailable}
                    title={controls.aiAvailable ? t('preview.button') : t('analysis.unavailable')}
                    onClick={(e) => {
                      // The row click opens the history; this must not do both.
                      e.stopPropagation();
                      setPreviewSymbol(event.symbol);
                    }}
                  >
                    {t('preview.button')}
                  </button>
                </td>
              </tr>
              {open && (
                <tr className="eq-cal__history-row">
                  <td colSpan={10}>
                    <EarningsHistoryPanel symbol={event.symbol} />
                  </td>
                </tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
      {previewSymbol && (
        <EarningsPreviewModal
          symbol={previewSymbol}
          backends={controls.backends}
          backend={controls.backend}
          onBackendChange={controls.setBackend}
          onClose={() => setPreviewSymbol(null)}
        />
      )}
    </>
  );
}

function DividendTable({ events }: { readonly events: readonly DividendEvent[] }) {
  const { t } = useTranslation('equity');
  return (
    <table className="data-table eq-cal__table">
      <thead>
        <tr>
          <th>{t('calendar.col.symbol')}</th>
          <th className="num">{t('calendar.col.rate')}</th>
          <th className="num">{t('calendar.col.annual')}</th>
          <th className="num">{t('calendar.col.yield')}</th>
          <th>{t('calendar.col.record')}</th>
          <th>{t('calendar.col.payment')}</th>
        </tr>
      </thead>
      <tbody>
        {events.map((event) => (
          <tr key={`${event.symbol}-${event.ex_date}`}>
            <td>
              <span className="font-mono">{event.symbol}</span>
              {event.watched && <span className="eq-cal__watched" title={t('calendar.watchedHint')}>★</span>}
              <div className="text-muted eq-cal__name">{event.name ?? ''}</div>
            </td>
            <td className="num">{money(event.dividend_rate, 4) ?? <NotStated />}</td>
            <td className="num">{money(event.indicated_annual_dividend, 2) ?? <NotStated />}</td>
            <td className="num">
              <YieldCell event={event} />
            </td>
            <td className="text-muted">{event.record_date ?? ''}</td>
            <td className="text-muted">{event.payment_date ?? ''}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
