import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { useMarketSession } from '@/hooks/useCandles';
import { isEquityExchange } from '@/lib/candles';

interface Props {
  readonly exchange: string;
}

function formatUtcTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const sameDay = d.toDateString() === new Date().toDateString();
  const time = d.toLocaleTimeString('en-US', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZone: 'UTC',
  });
  if (sameDay) return `${time} UTC`;
  const day = d.toLocaleDateString('en-US', { weekday: 'short', timeZone: 'UTC' });
  return `${day} ${time} UTC`;
}

/**
 * Session chip + structural-delay badge for session-gapped venues
 * (equities lane E2.2). 24/7 venues render nothing — crypto charts keep
 * their current, badge-free header and issue no session request.
 */
export function MarketSessionBadge({ exchange }: Props) {
  const { t } = useTranslation('markets');
  const enabled = isEquityExchange(exchange);
  const session = useMarketSession(exchange, enabled);

  if (!enabled || session.data === undefined || session.data.is_24_7) return null;

  const s = session.data;
  const open = s.state === 'open';
  return (
    <div className="session-badge" data-testid="session-badge">
      <span
        className={clsx(
          'session-badge__state',
          open ? 'session-badge__state--open' : 'session-badge__state--closed',
        )}
      >
        {open ? t('session.open') : t('session.closed')}
      </span>
      {s.session?.is_early_close ? <span className="session-badge__early">{t('session.earlyClose')}</span> : null}
      <span className="session-badge__times">
        {open && s.session !== null
          ? t('session.closes', { time: formatUtcTime(s.session.close_at) })
          : t('session.opens', { time: formatUtcTime(s.next_session_open) })}
      </span>
      {s.data_delay_minutes > 0 ? (
        <span className="session-badge__delay">{t('session.delayed', { n: Math.round(s.data_delay_minutes) })}</span>
      ) : null}
    </div>
  );
}
