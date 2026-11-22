import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { fmtPct } from '@/lib/format';
import type { BistShare } from '@/types/bist';

/**
 * What the market did on its last settled session.
 *
 * Computed from the board rather than from a second endpoint: unlike the fund
 * lane, the board here IS the whole traded universe in one query, so a separate
 * server-side summary would be the same numbers derived twice.
 *
 * Not a leaderboard. A single session is the shortest and noisiest version of
 * past return, so the movers say what happened and never what to buy.
 */
const MOVERS = 8;

export function BistDaySummary({ shares }: { readonly shares: readonly BistShare[] }) {
  const { t } = useTranslation('bist');

  const day = useMemo(() => {
    const moved = shares.filter((s) => s.gunluk_getiri_pct !== null);
    const values = moved
      .map((s) => s.gunluk_getiri_pct as number)
      .slice()
      .sort((a, b) => a - b);
    const median = values.length
      ? values.length % 2
        ? values[(values.length - 1) / 2]
        : (values[values.length / 2 - 1] + values[values.length / 2]) / 2
      : null;
    const ordered = [...moved].sort(
      (a, b) => (b.gunluk_getiri_pct as number) - (a.gunluk_getiri_pct as number),
    );
    return {
      session: moved[0]?.son_seans ?? null,
      counted: moved.length,
      up: moved.filter((s) => (s.gunluk_getiri_pct as number) > 0).length,
      down: moved.filter((s) => (s.gunluk_getiri_pct as number) < 0).length,
      median,
      gainers: ordered.slice(0, MOVERS),
      losers: ordered.slice(-MOVERS).reverse(),
    };
  }, [shares]);

  if (day.counted === 0) return null;
  const breadth = Math.round((day.up / day.counted) * 100);

  return (
    <section className="funds-day" aria-labelledby="bist-day-heading">
      <div className="funds-day__head">
        <h2 id="bist-day-heading" className="funds-section-title">
          {t('day.title')}
        </h2>
        <span className="text-muted funds-day__session">{day.session}</span>
      </div>

      <div className="funds-detail__facts">
        <Fact label={t('day.median')} value={fmtPct(day.median, 2, { signed: true })} />
        <Fact label={t('day.breadth')} value={`${breadth}%`} />
        <Fact label={t('day.up')} value={String(day.up)} />
        <Fact label={t('day.down')} value={String(day.down)} />
      </div>
      <p className="text-muted funds-chart__note">{t('day.note')}</p>

      <div className="funds-day__grid">
        <div>
          <h3 className="funds-day__subtitle">{t('day.gainers')}</h3>
          <ul className="funds-day__list">
            {day.gainers.map((s) => (
              <MoverRow key={s.ticker} share={s} />
            ))}
          </ul>
        </div>
        <div>
          <h3 className="funds-day__subtitle">{t('day.losers')}</h3>
          <ul className="funds-day__list">
            {day.losers.map((s) => (
              <MoverRow key={s.ticker} share={s} />
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

function MoverRow({ share }: { readonly share: BistShare }) {
  const move = share.gunluk_getiri_pct as number;
  const tone = move > 0 ? 'funds-num funds-num--pos' : move < 0 ? 'funds-num funds-num--neg' : 'funds-num';
  return (
    <li className="funds-day__row funds-day__row--mover">
      <Link to={`/bist/${share.ticker}`} className="funds-code funds-code--link">
        {share.ticker}
      </Link>
      <span className="funds-day__name text-muted">{share.unvan}</span>
      <span className={tone}>{fmtPct(move, 2, { signed: true })}</span>
    </li>
  );
}

function Fact({ label, value }: { readonly label: string; readonly value: string }) {
  return (
    <div className="funds-fact">
      <span className="funds-fact__label">{label}</span>
      <span className="funds-fact__value">{value}</span>
    </div>
  );
}
