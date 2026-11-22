import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { LoadingSpinner } from '@/components/ui';
import { equityCalendarApi } from '@/api/equityCalendar';
import { money, num } from '@/components/equity/calendarCells';

/**
 * The last few reported quarters for one company.
 *
 * The move shown is the SPANNING one — close before the report to close after —
 * because the history does not say whether the company reported before the open
 * or after the close, and the two put the reaction on different days. The
 * report-day move is shown beside it, greyed, for the cases where it differs
 * enough to be worth seeing.
 */
export function EarningsHistoryPanel({ symbol }: { readonly symbol: string }) {
  const { t } = useTranslation('equity');
  const history = useQuery({
    queryKey: ['equity-earnings-history', symbol],
    queryFn: () => equityCalendarApi.history(symbol),
    staleTime: 30 * 60_000,
    retry: false,
  });

  if (history.isLoading) return <LoadingSpinner />;
  if (history.isError || !history.data?.count) {
    return <p className="text-muted eq-cal__history-empty">{t('calendar.history.none')}</p>;
  }

  return (
    <table className="data-table eq-cal__history">
      <thead>
        <tr>
          <th>{t('calendar.history.quarter')}</th>
          <th>{t('calendar.history.reported')}</th>
          <th className="num">{t('calendar.history.consensus')}</th>
          <th className="num">{t('calendar.history.actual')}</th>
          <th className="num">{t('calendar.history.surprise')}</th>
          <th className="num">{t('calendar.history.move')}</th>
        </tr>
      </thead>
      <tbody>
        {history.data.quarters.map((q) => {
          const surprise = num(q.surprise_pct);
          const span = num(q.move_span_pct);
          const session = num(q.move_session_pct);
          return (
            <tr key={q.report_date}>
              <td>{q.fiscal_quarter_end ?? ''}</td>
              <td className="text-muted">{q.report_date}</td>
              <td className="num">{money(q.consensus_eps) ?? '—'}</td>
              <td className="num">{money(q.actual_eps) ?? '—'}</td>
              <td className={`num ${surprise !== null && surprise < 0 ? 'text-red' : 'text-green'}`}>
                {surprise === null ? '—' : `${surprise > 0 ? '+' : ''}${surprise.toFixed(1)}%`}
              </td>
              <td className={`num ${span !== null && span < 0 ? 'text-red' : 'text-green'}`}>
                {span === null ? '—' : `${span > 0 ? '+' : ''}${span.toFixed(1)}%`}
                {session !== null && span !== null && Math.abs(session - span) > 1 && (
                  <span className="text-muted" title={t('calendar.history.sessionHint')}>
                    {' '}
                    ({session > 0 ? '+' : ''}
                    {session.toFixed(1)}%)
                  </span>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
