import { useTranslation } from 'react-i18next';
import type { DividendEvent, EarningsRow, EarningsSession } from '@/types/equityCalendar';

/** NUMERIC arrives as a string from the API; coerce before formatting. */
export function num(value: number | string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const n = typeof value === 'string' ? Number(value) : value;
  return Number.isFinite(n) ? n : null;
}

export function money(value: number | string | null | undefined, digits = 2): string | null {
  const n = num(value);
  return n === null ? null : n.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function compactCap(value: number | string | null | undefined): string | null {
  const n = num(value);
  if (n === null) return null;
  if (n >= 1e12) return `${(n / 1e12).toFixed(1)}T`;
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(0)}M`;
  return n.toLocaleString('en-US');
}

/**
 * Absent numbers say so. A blank cell where an EPS estimate belongs reads as
 * zero — "nobody covers this company" and "the street expects nothing" are
 * different claims, and only one of them is true.
 */
export function NotStated() {
  const { t } = useTranslation('equity');
  return <span className="text-muted eq-cal__absent">{t('calendar.notStated')}</span>;
}

export function SessionBadge({ session }: { readonly session: EarningsSession }) {
  const { t } = useTranslation('equity');
  return (
    <span className={`eq-cal__session eq-cal__session--${session}`} title={t(`calendar.session.${session}Hint`)}>
      {t(`calendar.session.${session}`)}
    </span>
  );
}

export function EpsCell({ event }: { readonly event: EarningsRow }) {
  const { t } = useTranslation('equity');
  const forecast = money(event.eps_forecast);
  if (forecast === null) return <NotStated />;
  const negative = (num(event.eps_forecast) ?? 0) < 0;
  return (
    <span className={negative ? 'text-red' : undefined}>
      {forecast}
      {event.estimate_count !== null && (
        // One estimate is not a consensus; the count is what makes the number
        // worth reading at all.
        <span className="text-muted"> · {t('calendar.estimates', { count: event.estimate_count })}</span>
      )}
    </span>
  );
}

export function YieldCell({ event }: { readonly event: DividendEvent }) {
  const annual = num(event.indicated_annual_dividend);
  const price = num(event.last_sale);
  if (annual === null || price === null || price <= 0) return <NotStated />;
  return <span>{((annual / price) * 100).toFixed(2)}%</span>;
}


/**
 * How the last few reports went: beats out of quarters, with the count of
 * quarters it beat and fell anyway.
 *
 * That second number is the point. A company can beat four times running and
 * fall on three of them, which says the expectation was already in the price —
 * and a bare "4/4 beat" would say the opposite.
 */
export function RecordCell({ event }: { readonly event: EarningsRow }) {
  const { t } = useTranslation('equity');
  const quarters = event.quarters ?? 0;
  if (!quarters) return <NotStated />;
  const beats = event.beats ?? 0;
  const fell = event.beat_and_fell ?? 0;
  return (
    <span>
      {t('calendar.record', { beats, quarters })}
      {fell > 0 && (
        <span className="eq-cal__caution" title={t('calendar.beatAndFellHint')}>
          {' '}
          {t('calendar.beatAndFell', { count: fell })}
        </span>
      )}
    </span>
  );
}

/**
 * The size of the typical reaction — a median, so one gap-down quarter does not
 * define "typical" for a name that is usually quiet.
 */
export function TypicalMoveCell({ event }: { readonly event: EarningsRow }) {
  const { t } = useTranslation('equity');
  const typical = num(event.median_abs_move_pct);
  if (typical === null) return <NotStated />;
  const measured = event.measured_moves ?? 0;
  return (
    <span title={t('calendar.typicalMoveHint', { count: measured })}>±{typical.toFixed(1)}%</span>
  );
}
