import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { fmtPct } from '@/lib/format';
import type { DayCategory, DayMover, FundDay } from '@/types/funds';

/**
 * What the whole universe did on its last session.
 *
 * Deliberately not a leaderboard. A single session is the shortest and noisiest
 * version of past return, and past return was measured on this data and does
 * not persist — so the movers are presented as what happened, never as what to
 * buy. The figure that gives them meaning is the deposit line beside them: cash
 * pays every calendar day, so over a weekend a fund has to clear three days of
 * interest just to draw level.
 */
export function FundDaySummary({ day }: { readonly day: FundDay }) {
  const { t } = useTranslation('funds');
  // Defaulted rather than assumed: a payload that arrives without them
  // should cost this strip, not the table underneath it.
  const categories = day.kategoriler ?? [];
  const gainers = day.yukselenler ?? [];
  const losers = day.dusenler ?? [];
  const breadth = day.fon_sayisi > 0 ? Math.round((day.yukselen / day.fon_sayisi) * 100) : 0;

  return (
    <section className="funds-day" aria-labelledby="funds-day-heading">
      <div className="funds-day__head">
        <h2 id="funds-day-heading" className="funds-section-title">
          {t('day.title')}
        </h2>
        <span className="text-muted funds-day__session">
          {day.seans}
          {day.gecen_gun > 1 && ` · ${t('day.spanDays', { days: day.gecen_gun })}`}
        </span>
      </div>

      <div className="funds-detail__facts">
        <Fact label={t('day.median')} value={fmtPct(day.medyan_pct, 2, { signed: true })} />
        {/* Beside the median, not below it: a +0.05% day is a loss on the week
            when the deposit account paid +0.09% over the same span. */}
        <Fact label={t('day.cash')} value={fmtPct(day.nakit_gun_pct, 2, { signed: true })} />
        <Fact label={t('day.breadth')} value={`${breadth}%`} />
        <Fact label={t('day.counted')} value={String(day.fon_sayisi)} />
      </div>
      <p className="text-muted funds-chart__note">{t('day.note')}</p>

      <div className="funds-day__grid">
        <div>
          <h3 className="funds-day__subtitle">{t('day.byCategory')}</h3>
          <ul className="funds-day__list">
            {categories.map((row) => (
              <CategoryRow key={row.kategori} row={row} />
            ))}
          </ul>
        </div>
        <div>
          <h3 className="funds-day__subtitle">{t('day.gainers')}</h3>
          <ul className="funds-day__list">
            {gainers.map((m) => (
              <MoverRow key={m.fon_kodu} mover={m} />
            ))}
          </ul>
        </div>
        <div>
          <h3 className="funds-day__subtitle">{t('day.losers')}</h3>
          <ul className="funds-day__list">
            {losers.map((m) => (
              <MoverRow key={m.fon_kodu} mover={m} />
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

function CategoryRow({ row }: { readonly row: DayCategory }) {
  return (
    <li className="funds-day__row">
      <span className="funds-day__name">{row.kategori}</span>
      <span className={tone(row.medyan_pct)}>{fmtPct(row.medyan_pct, 2, { signed: true })}</span>
      {/* The count says how broad the move was: a category median of +0.1% with
          three of eighty rising is a different day than one with sixty. */}
      <span className="text-muted funds-day__count">
        {row.yukselen}/{row.fon_sayisi}
      </span>
    </li>
  );
}

function MoverRow({ mover }: { readonly mover: DayMover }) {
  return (
    <li className="funds-day__row funds-day__row--mover">
      <Link to={`/funds/${mover.fon_kodu}`} className="funds-code funds-code--link">
        {mover.fon_kodu}
      </Link>
      <span className="funds-day__name text-muted">{mover.kategori}</span>
      <span className={tone(mover.gunluk_getiri_pct)}>
        {fmtPct(mover.gunluk_getiri_pct, 2, { signed: true })}
      </span>
    </li>
  );
}

function tone(value: number): string {
  return value > 0 ? 'funds-num funds-num--pos' : value < 0 ? 'funds-num funds-num--neg' : 'funds-num';
}

function Fact({ label, value }: { readonly label: string; readonly value: string }) {
  return (
    <div className="funds-fact">
      <span className="funds-fact__label">{label}</span>
      <span className="funds-fact__value">{value}</span>
    </div>
  );
}
