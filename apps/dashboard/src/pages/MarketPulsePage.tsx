import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtDateTime, fmtQty } from '@/lib/format';
import { useSearchParams } from 'react-router-dom';
import { useEquityOverview, useMarketOverview } from '@/hooks/useMarketOverview';
import type {
  EquityOverview,
  EquitySessionState,
  FearGreed,
  FundingGauge,
  Movers,
  TrendSlice,
  VixGauge,
} from '@/types/marketOverview';

// Fear & Greed → a warm-to-cool colour ramp (red fear → green greed).
function fngColor(value: number): string {
  if (value < 25) return '#ef4444'; // extreme fear
  if (value < 45) return '#f97316'; // fear
  if (value < 56) return '#eab308'; // neutral
  if (value < 75) return '#84cc16'; // greed
  return '#22c55e'; // extreme greed
}

const FUNDING_TONE: Record<string, string> = {
  very_greedy: '#22c55e',
  greedy: '#84cc16',
  neutral: '#eab308',
  cautious: '#f97316',
  fearful: '#ef4444',
};

function signed(value: number, digits = 2): string {
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`;
}

function toneClass(value: number): string {
  return value > 0 ? 'text-green' : value < 0 ? 'text-red' : '';
}

type PulseMarket = 'crypto' | 'equity';

export function MarketPulsePage() {
  const { t } = useTranslation('markets');
  const [searchParams, setSearchParams] = useSearchParams();
  const market: PulseMarket = searchParams.get('market') === 'equity' ? 'equity' : 'crypto';
  const crypto = useMarketOverview();
  const equity = useEquityOverview(market === 'equity');

  const setMarket = (next: PulseMarket) => {
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        if (next === 'equity') copy.set('market', 'equity');
        else copy.delete('market');
        return copy;
      },
      { replace: true },
    );
  };

  const active = market === 'equity' ? equity : crypto;
  const asOf = active.data?.as_of;
  const universe = active.data?.universe_size;

  return (
    <section className="pulse">
      <header className="pulse__head">
        <div>
          <h1 className="pulse__title">{t('pulse.title')}</h1>
          <p className="pulse__sub">
            {market === 'equity' ? t('pulse.subEquity') : t('pulse.subCrypto')}
            {universe !== undefined
              ? ` ${market === 'equity' ? t('pulse.acrossTickers', { n: universe }) : t('pulse.acrossPairs', { n: universe })}`
              : ''}
            {asOf !== undefined ? ` · ${fmtDateTime(asOf)}` : ''}
          </p>
        </div>
        <div className="pulse__tabs" role="tablist" aria-label={t('pulse.ariaSegment')}>
          <button
            type="button"
            role="tab"
            aria-selected={market === 'crypto'}
            className={`pulse__tab ${market === 'crypto' ? 'pulse__tab--active' : ''}`}
            onClick={() => setMarket('crypto')}
          >
            {t('pulse.tabCrypto')}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={market === 'equity'}
            className={`pulse__tab ${market === 'equity' ? 'pulse__tab--active' : ''}`}
            onClick={() => setMarket('equity')}
          >
            {t('pulse.tabEquity')}
          </button>
        </div>
      </header>

      {market === 'equity' ? <EquityPulse query={equity} /> : <CryptoPulse query={crypto} />}
    </section>
  );
}

function CryptoPulse({ query }: { query: ReturnType<typeof useMarketOverview> }) {
  const { t } = useTranslation('markets');
  const { data, isLoading, isError, error } = query;
  if (isLoading) return <div className="pulse-empty">{t('pulse.loadingCrypto')}</div>;
  if (isError || data === undefined) {
    return (
      <div className="pulse-empty">
        {t('pulse.failedCrypto', { error: (error as Error)?.message ?? t('pulse.unknownError') })}
      </div>
    );
  }
  const { fear_greed, funding, breadth, movers, btc } = data;
  return (
    <>
      <div className="pulse__grid">
        <FearGreedCard fng={fear_greed} />
        <FundingCard funding={funding} />
        <BreadthCard breadth={breadth} label={t('pulse.breadth24')} unit={t('pulse.unitPairs')} />
        <BtcCard btc={btc} />
        <MoversCard movers={movers} />
      </div>
      <p className="pulse__foot">{t('pulse.footCrypto')}</p>
    </>
  );
}

function EquityPulse({ query }: { query: ReturnType<typeof useEquityOverview> }) {
  const { t } = useTranslation('markets');
  const { data, isLoading, isError, error } = query;
  if (isLoading) return <div className="pulse-empty">{t('pulse.loadingEquity')}</div>;
  if (isError || data === undefined) {
    return (
      <div className="pulse-empty">
        {t('pulse.failedEquity', { error: (error as Error)?.message ?? t('pulse.unknownError') })}
      </div>
    );
  }
  return (
    <>
      <div className="pulse__grid">
        <VixCard vix={data.vix} />
        <SessionCard session={data.session} />
        <BreadthCard breadth={data.breadth} label={t('pulse.breadth24Equity')} unit={t('pulse.unitTickers')} />
        <TrendCard trend={data.trend} />
        <MoversCard movers={data.movers} />
      </div>
      <p className="pulse__foot">{t('pulse.footEquity')}</p>
    </>
  );
}

const VIX_TONE: Record<VixGauge['classification'], string> = {
  calm: '#22c55e',
  normal: '#84cc16',
  elevated: '#f97316',
  stressed: '#ef4444',
};

function VixCard({ vix }: { vix: VixGauge | null }) {
  const { t } = useTranslation('markets');
  if (vix === null) {
    return (
      <article className="pulse-card pulse-card--hero">
        <h2 className="pulse-card__label">{t('pulse.vix')}</h2>
        <p className="pulse-card__muted">{t('pulse.indexUnavailable')}</p>
      </article>
    );
  }
  const color = VIX_TONE[vix.classification];
  return (
    <article className="pulse-card pulse-card--hero" style={{ ['--accent' as string]: color }}>
      <h2 className="pulse-card__label">{t('pulse.vixDaily')}</h2>
      <div className="pulse-fng">
        <span className="pulse-fng__value" style={{ color }}>
          {vix.last.toFixed(1)}
        </span>
        <span className="pulse-fng__class" style={{ color }}>
          {vix.classification}
        </span>
      </div>
      <Sparkline points={vix.history} color={color} />
      <p className="pulse-card__muted">
        {t('pulse.vsPrior', { chg: signed(vix.change_1d_pct), time: vix.updated_at })}
      </p>
    </article>
  );
}

function SessionCard({ session }: { session: EquitySessionState }) {
  const { t } = useTranslation('markets');
  const open = session.state === 'open';
  const tone = open ? '#22c55e' : '#94a3b8';
  const timeOf = (iso: string) =>
    new Date(iso).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'UTC' });
  return (
    <article className="pulse-card">
      <h2 className="pulse-card__label">{t('pulse.nyseSession')}</h2>
      <div className="pulse-card__big" style={{ color: tone }}>
        {open ? t('pulse.sessionOpen') : t('pulse.sessionClosed')}
      </div>
      <p className="pulse-card__muted">
        {open && session.session !== null
          ? `${t('pulse.closesUtc', { time: timeOf(session.session.close_at) })}${session.session.is_early_close ? t('pulse.earlyClose') : ''}`
          : t('pulse.opensUtc', { time: timeOf(session.next_session_open) })}
      </p>
      <span className="pulse-chip" style={{ color: '#fbbf24', borderColor: '#fbbf24' }}>
        {t('session.delayed', { n: Math.round(session.data_delay_minutes) })}
      </span>
    </article>
  );
}

function TrendCard({ trend }: { trend: EquityOverview['trend'] }) {
  const { t } = useTranslation('markets');
  return (
    <article className="pulse-card">
      <h2 className="pulse-card__label">{t('pulse.trendBreadth')}</h2>
      <TrendRow slice={trend.sma20} />
      <TrendRow slice={trend.sma50} />
    </article>
  );
}

function TrendRow({ slice }: { slice: TrendSlice }) {
  const tone = slice.pct >= 55 ? '#22c55e' : slice.pct <= 45 ? '#ef4444' : '#eab308';
  return (
    <div className="pulse-trend">
      <span className="pulse-trend__label">&gt; SMA{slice.period}</span>
      <span className="pulse-breadth" aria-hidden>
        <span className="pulse-breadth__fill" style={{ width: `${slice.pct}%`, background: tone }} />
      </span>
      <span className="pulse-trend__val" style={{ color: tone }}>
        {slice.pct.toFixed(0)}%
      </span>
    </div>
  );
}

function FearGreedCard({ fng }: { fng: FearGreed | null }) {
  const { t } = useTranslation('markets');
  if (fng === null) {
    return (
      <article className="pulse-card pulse-card--hero">
        <h2 className="pulse-card__label">{t('pulse.fearGreed')}</h2>
        <p className="pulse-card__muted">{t('pulse.indexUnavailable')}</p>
      </article>
    );
  }
  const color = fngColor(fng.value);
  return (
    <article className="pulse-card pulse-card--hero" style={{ ['--accent' as string]: color }}>
      <h2 className="pulse-card__label">{t('pulse.fearGreed')}</h2>
      <div className="pulse-fng">
        <span className="pulse-fng__value" style={{ color }}>
          {fng.value}
        </span>
        <span className="pulse-fng__class" style={{ color }}>
          {fng.classification}
        </span>
      </div>
      <Sparkline points={fng.history} color={color} />
      <div className="pulse-fng__scale" aria-hidden>
        <span>{t('pulse.fear')}</span>
        <span>{t('pulse.greed')}</span>
      </div>
    </article>
  );
}

function FundingCard({ funding }: { funding: FundingGauge }) {
  const { t } = useTranslation('markets');
  const tone = FUNDING_TONE[funding.sentiment] ?? '#eab308';
  const maxAbs = Math.max(1e-6, ...funding.symbols.map((s) => Math.abs(s.annualized_pct)));
  return (
    <article className="pulse-card">
      <h2 className="pulse-card__label">{t('pulse.perpFunding')}</h2>
      <div className="pulse-card__big" style={{ color: tone }}>
        {signed(funding.mean_annualized_pct)}%<span className="pulse-card__unit"> {t('pulse.meanPerYear')}</span>
      </div>
      <span className="pulse-chip" style={{ color: tone, borderColor: tone }}>
        {funding.sentiment.replace('_', ' ')}
      </span>
      <ul className="pulse-bars">
        {funding.symbols.slice(0, 8).map((s) => (
          <li key={s.symbol} className="pulse-bars__row">
            <span className="pulse-bars__sym">{s.symbol.replace('-USDT', '')}</span>
            <span className="pulse-bars__track">
              <span
                className="pulse-bars__fill"
                style={{
                  width: `${(Math.abs(s.annualized_pct) / maxAbs) * 100}%`,
                  background: s.annualized_pct >= 0 ? '#22c55e' : '#ef4444',
                }}
              />
            </span>
            <span className={`pulse-bars__val ${toneClass(s.annualized_pct)}`}>{signed(s.annualized_pct, 1)}%</span>
          </li>
        ))}
      </ul>
    </article>
  );
}

function BreadthCard({
  breadth,
  label,
  unit,
}: {
  breadth: { above: number; total: number; pct: number };
  label: string;
  unit: string;
}) {
  const { t } = useTranslation('markets');
  const tone = breadth.pct >= 55 ? '#22c55e' : breadth.pct <= 45 ? '#ef4444' : '#eab308';
  return (
    <article className="pulse-card">
      <h2 className="pulse-card__label">{label}</h2>
      <div className="pulse-card__big" style={{ color: tone }}>
        {breadth.pct.toFixed(0)}%
      </div>
      <p className="pulse-card__muted">
        {t('pulse.upOver24h', { above: breadth.above, total: breadth.total, unit })}
      </p>
      <span className="pulse-breadth" aria-hidden>
        <span className="pulse-breadth__fill" style={{ width: `${breadth.pct}%`, background: tone }} />
      </span>
    </article>
  );
}

function BtcCard({ btc }: { btc: { last: number | null; ret_24h: number; ret_7d: number; realized_vol_30d_pct: number } }) {
  const { t } = useTranslation('markets');
  return (
    <article className="pulse-card">
      <h2 className="pulse-card__label">{t('pulse.bitcoin')}</h2>
      <div className="pulse-card__big">
        {btc.last !== null ? `$${fmtQty(btc.last, 0)}` : '—'}
      </div>
      <div className="pulse-stats">
        <Stat label={t('pulse.stat24h')} value={`${signed(btc.ret_24h)}%`} tone={toneClass(btc.ret_24h)} />
        <Stat label={t('pulse.stat7d')} value={`${signed(btc.ret_7d)}%`} tone={toneClass(btc.ret_7d)} />
        <Stat label={t('pulse.stat30dVol')} value={`${btc.realized_vol_30d_pct.toFixed(0)}%`} />
      </div>
    </article>
  );
}

function MoversCard({ movers }: { movers: Movers }) {
  const { t } = useTranslation('markets');
  return (
    <article className="pulse-card pulse-card--wide">
      <h2 className="pulse-card__label">{t('pulse.movers24')}</h2>
      <div className="pulse-movers">
        <MoverColumn title={t('pulse.gainers')} rows={movers.gainers} up />
        <MoverColumn title={t('pulse.losers')} rows={movers.losers} up={false} />
      </div>
    </article>
  );
}

function MoverColumn({ title, rows, up }: { title: string; rows: readonly { symbol: string; pct: number }[]; up: boolean }) {
  const { t } = useTranslation('markets');
  return (
    <div className="pulse-movers__col">
      <span className="pulse-movers__title">{title}</span>
      {rows.length === 0 ? (
        <span className="pulse-card__muted">{t('pulse.none')}</span>
      ) : (
        rows.map((m) => (
          <div key={m.symbol} className="pulse-movers__row">
            <span className="pulse-movers__sym">{m.symbol.replace('-USDT', '')}</span>
            <span className={up ? 'text-green' : 'text-red'}>{signed(m.pct)}%</span>
          </div>
        ))
      )}
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="pulse-stats__item">
      <span className="pulse-stats__label">{label}</span>
      <span className={`pulse-stats__value ${tone ?? ''}`}>{value}</span>
    </div>
  );
}

function Sparkline({ points, color }: { points: readonly number[]; color: string }) {
  const path = useMemo(() => {
    if (points.length < 2) return '';
    const w = 100;
    const h = 28;
    const min = Math.min(...points);
    const max = Math.max(...points);
    const span = Math.max(1, max - min);
    return points
      .map((p, i) => {
        const x = (i / (points.length - 1)) * w;
        const y = h - ((p - min) / span) * h;
        return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(' ');
  }, [points]);
  if (path === '') return null;
  return (
    <svg className="pulse-spark" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden>
      <path d={path} fill="none" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
