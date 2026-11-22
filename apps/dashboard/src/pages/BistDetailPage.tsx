import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router-dom';
import { bistApi } from '@/api/bist';
import { BistChart } from '@/components/bist/BistChart';
import { compactTry } from '@/components/bist/columns';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { fmtDate, fmtPct } from '@/lib/format';
import type { BistWindow } from '@/types/bist';

const WINDOWS: readonly BistWindow[] = ['1m', '3m', '1y', '3y', '5y'];
const DASH = '–';

/** One share: its stored closes, and what they add up to over the window. */
export function BistDetailPage() {
  const { t } = useTranslation('bist');
  const { ticker = '' } = useParams();
  const [window, setWindow] = useState<BistWindow>('1y');

  const detail = useQuery({
    queryKey: ['bist-share', ticker, window],
    queryFn: () => bistApi.share(ticker, window),
    staleTime: 5 * 60_000,
    retry: false,
  });

  const series = detail.data?.series ?? [];
  const first = series[0]?.kapanis ?? null;
  const last = series[series.length - 1]?.kapanis ?? null;
  const windowReturn = first && last ? (last / first - 1) * 100 : null;
  const closes = series.map((p) => p.kapanis).filter((v): v is number => v !== null);
  const high = closes.length ? Math.max(...closes) : null;
  const low = closes.length ? Math.min(...closes) : null;

  return (
    <section className="page" aria-labelledby="bist-detail-heading">
      <header className="page__head">
        <Link to="/bist" className="funds-back">
          {t('detail.back')}
        </Link>
        <h1 id="bist-detail-heading">
          <span className="funds-code">{ticker}</span>{' '}
          <span className="text-muted">{detail.data?.share.unvan ?? ''}</span>
        </h1>
        {detail.data?.share.sehir && <p className="text-muted">{detail.data.share.sehir}</p>}
      </header>

      {detail.isLoading && <LoadingSpinner />}
      {detail.isError && <EmptyState title={t('detail.error')} message={(detail.error as Error).message} />}

      {detail.data && (
        <>
          <div className="funds-lenses" role="group" aria-label={t('detail.windowLabel')}>
            {WINDOWS.map((option) => (
              <button
                key={option}
                type="button"
                className={`funds-lens${window === option ? ' funds-lens--active' : ''}`}
                onClick={() => setWindow(option)}
              >
                {t(`detail.window.${option}`)}
              </button>
            ))}
          </div>

          <div className="funds-detail__facts">
            <Fact label={t('detail.lastClose')} value={last !== null ? last.toFixed(2) : DASH} />
            <Fact
              label={t('detail.windowReturn')}
              value={fmtPct(windowReturn, 1, { signed: true })}
            />
            <Fact label={t('detail.high')} value={high !== null ? high.toFixed(2) : DASH} />
            <Fact label={t('detail.low')} value={low !== null ? low.toFixed(2) : DASH} />
            <Fact label={t('detail.sessions')} value={String(series.length)} />
          </div>

          {series.length === 0 ? (
            <EmptyState title={t('detail.noSeries')} message={t('detail.noSeriesHint')} />
          ) : (
            <>
              <BistChart series={series} />
              {/* Said under the chart, where the return above it is read: an
                  unadjusted series understates any share that has paid a
                  dividend, and the gap grows with the window. */}
              <p className="text-muted funds-chart__note">{t('detail.rawNote')}</p>

              <h2 className="funds-section-title">{t('detail.lastSessions')}</h2>
              <div className="funds-table-wrap">
                <table className="data-table funds-table">
                  <thead>
                    <tr>
                      <th>{t('detail.date')}</th>
                      <th className="funds-cell--num">{t('table.close')}</th>
                      <th className="funds-cell--num">{t('detail.open')}</th>
                      <th className="funds-cell--num">{t('detail.high')}</th>
                      <th className="funds-cell--num">{t('detail.low')}</th>
                      <th className="funds-cell--num">{t('table.volume')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...series].reverse().slice(0, 20).map((p) => (
                      <tr key={p.tarih}>
                        <td>{fmtDate(p.tarih)}</td>
                        <td className="funds-cell--num funds-num">{p.kapanis?.toFixed(2) ?? DASH}</td>
                        <td className="funds-cell--num funds-num">{p.acilis?.toFixed(2) ?? DASH}</td>
                        <td className="funds-cell--num funds-num">{p.yuksek?.toFixed(2) ?? DASH}</td>
                        <td className="funds-cell--num funds-num">{p.dusuk?.toFixed(2) ?? DASH}</td>
                        <td className="funds-cell--num funds-num">{compactTry(p.hacim)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {/* Only the newest session carries these: they come from a live
                  quote, and a back-filled 2024 session genuinely has no open. */}
              <p className="text-muted funds-chart__note">{t('detail.ohlcNote')}</p>
            </>
          )}
        </>
      )}
    </section>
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
