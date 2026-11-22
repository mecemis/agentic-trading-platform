import { useMemo, useState } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { fundsApi } from '@/api/funds';
import { FundOutlookModal } from '@/components/funds/analysis';
import { compactTry } from '@/components/funds/columns';
import { FundChart } from '@/components/funds/FundChart';
import { FundDisclosures } from '@/components/funds/FundDisclosures';
import { FundPicker } from '@/components/funds/FundPicker';
import { FundFlowChart } from '@/components/funds/FundFlowChart';
import { FundCompareTable } from '@/components/funds/FundCompareTable';
import { FundReturnTable } from '@/components/funds/FundReturnTable';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { fmtDate, fmtPct } from '@/lib/format';
import { MAX_COMPARISONS, commonStart, rebase } from '@/lib/fundCompare';
import type { FundWindow } from '@/types/funds';

const WINDOWS: readonly FundWindow[] = ['1y', '3y', '5y'];

const DASH = '–';

/**
 * One fund, in detail.
 *
 * The page answers three questions in order, and the order is the argument:
 * what did this fund do, what did the alternatives do over the same days, and
 * where did the money go. Only the second makes the first mean anything —
 * almost every Turkish fund's chart points up, so a lone price line is close to
 * decoration.
 *
 * As on the radar, nothing here forecasts. Return persistence was measured over
 * five years before this lane shipped a surface and there is none, so past
 * columns are labelled as history and the peer and cash lines are the columns
 * that carry information.
 */
export function FundDetailPage() {
  const { t } = useTranslation('funds');
  const { fonKodu = '' } = useParams<{ fonKodu: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const [outlookOpen, setOutlookOpen] = useState(false);
  const controls = useAnalysisControls();
  const requested = searchParams.get('window');
  const window: FundWindow = WINDOWS.includes(requested as FundWindow) ? (requested as FundWindow) : '1y';

  const detail = useQuery({
    queryKey: ['fund-detail', fonKodu, window],
    queryFn: () => fundsApi.detail(fonKodu, window),
    staleTime: 30 * 60_000,
    retry: false,
  });

  // Comparison funds live in the URL, so a comparison is shareable and
  // survives a reload — the same rule the chart page's overlays follow.
  const compared = useMemo(() => {
    const raw = searchParams.get('vs') ?? '';
    return raw
      .split(',')
      .map((code) => code.trim().toUpperCase())
      .filter((code) => code && code !== fonKodu.toUpperCase())
      .slice(0, MAX_COMPARISONS);
  }, [searchParams, fonKodu]);

  const comparisonQueries = useQueries({
    queries: compared.map((code) => ({
      queryKey: ['fund-detail', code, window],
      queryFn: () => fundsApi.detail(code, window),
      staleTime: 30 * 60_000,
      retry: false,
    })),
  });

  // Every fund the picker can offer. The radar is the measured universe and is
  // already cached by the list page.
  const universe = useQuery({
    queryKey: ['fund-radar'],
    queryFn: () => fundsApi.radar(),
    staleTime: 30 * 60_000,
    retry: false,
  });

  const setCompared = (codes: readonly string[]) => {
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        if (codes.length) copy.set('vs', codes.join(','));
        else copy.delete('vs');
        return copy;
      },
      { replace: true },
    );
  };

  const setWindow = (next: FundWindow) => {
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        copy.set('window', next);
        return copy;
      },
      { replace: true },
    );
  };

  const fund = detail.data?.fund;

  // Rebased onto the one date every selected fund has a price for. Doing it
  // here rather than trusting each payload's own index is the difference
  // between comparing the same period and comparing whichever period each fund
  // happened to exist for.
  const comparison = useMemo(() => {
    const loaded = comparisonQueries
      .map((q) => q.data)
      .filter((d): d is NonNullable<typeof d> => d !== undefined);
    if (detail.data === undefined || loaded.length === 0) return null;
    const allSeries = [detail.data.series, ...loaded.map((d) => d.series)];
    const start = commonStart(allSeries);
    if (start === null) return null;
    return {
      start,
      trimmed: start !== detail.data.series[0]?.tarih,
      series: loaded.map((d) => ({ fonKodu: d.fund.fon_kodu, points: rebase(d.series, start) })),
      funds: [detail.data.fund, ...loaded.map((d) => d.fund)],
    };
  }, [comparisonQueries, detail.data]);

  return (
    <section className="page" aria-labelledby="fund-detail-heading">
      <header className="page__head">
        <Link to="/funds" className="funds-back">
          {t('detail.back')}
        </Link>
        <h1 id="fund-detail-heading">
          <span className="funds-code">{fonKodu}</span>{' '}
          <span className="funds-detail__name">{fund?.fon_unvan ?? ''}</span>
        </h1>
        {fund && (
          <p className="text-muted">
            {[fund.kategori, fund.kurucu_unvan].filter(Boolean).join(' · ')}
            {fund.risk_degeri !== null ? ` · ${t('table.risk')} ${fund.risk_degeri}/7` : ''}
          </p>
        )}
      </header>

      {detail.isLoading && <LoadingSpinner />}
      {detail.isError && <EmptyState title={t('detail.error')} message={(detail.error as Error).message} />}

      {detail.data && fund && (
        <>
          {/* A fund the returns feed does not cover has no category, no peer
              set and no measured columns — it appears only in the daily price
              feed. Saying that once is the difference between a page that is
              missing data and a page that looks broken. */}
          {fund.tefas_durum !== true && (
            <p className="callout callout--warn">{t('detail.notTradeable')}</p>
          )}

          <div className="funds-detail__facts">
            <Fact label={t('detail.lastPrice')} value={fund.fiyat === null ? DASH : fund.fiyat.toFixed(6)} />
            {/* Two decimals: a typical fund day is a few hundredths, and one
                decimal rounds most of the universe to 0.0%. */}
            <Fact
              label={t('detail.daily')}
              value={fmtPct(fund.gunluk_getiri_pct, 2, { signed: true })}
            />
            <Fact label={t('detail.size')} value={compactTry(fund.portfoy_buyukluk)} />
            <Fact
              label={t('detail.investors')}
              value={fund.yatirimci_sayisi === null ? DASH : fund.yatirimci_sayisi.toLocaleString('en-US')}
            />
            <Fact label={t('detail.lastSession')} value={fund.son_seans ? fmtDate(fund.son_seans) : DASH} />
            <Fact
              label={t('detail.rank')}
              value={
                fund.kategori_sira_1y === null || fund.kategori_fon_sayisi === null
                  ? DASH
                  : `${fund.kategori_sira_1y}/${fund.kategori_fon_sayisi}`
              }
            />
            <Fact
              label={t('detail.consistency')}
              value={
                fund.kategori_yenilen_ay === null || !fund.kategori_ay_sayisi
                  ? DASH
                  : `${fund.kategori_yenilen_ay}/${fund.kategori_ay_sayisi}`
              }
            />
          </div>

          <div className="funds-window" role="group" aria-label={t('detail.window')}>
            <button type="button" className="funds-lens funds-ai" onClick={() => setOutlookOpen(true)}>
              {t('ai.openFund')}
            </button>
            {WINDOWS.map((option) => (
              <button
                key={option}
                type="button"
                className={`funds-lens${window === option ? ' funds-lens--active' : ''}`}
                onClick={() => setWindow(option)}
              >
                {t(`detail.window_${option}`)}
              </button>
            ))}
          </div>

          <h2 className="funds-section-title">{t('detail.pathTitle')}</h2>

          <div className="funds-compare">
            <FundPicker
              funds={universe.data?.funds ?? []}
              exclude={[fonKodu, ...compared]}
              disabled={compared.length >= MAX_COMPARISONS}
              onPick={(code) => setCompared([...compared, code])}
            />
            {compared.map((code) => (
              <button
                key={code}
                type="button"
                className="funds-lens funds-compare__chip"
                onClick={() => setCompared(compared.filter((c) => c !== code))}
                aria-label={t('compare.remove', { code })}
              >
                {code} ✕
              </button>
            ))}
          </div>
          {compared.length > 0 && (
            <p className="text-muted funds-chart__note">{t('compare.hint')}</p>
          )}
          {/* Said only when it actually happened: the window was cut back to
              the first day every selected fund has a price for. */}
          {comparison?.trimmed && (
            <p className="callout callout--warn">
              {t('compare.trimmed', { date: fmtDate(comparison.start) })}
            </p>
          )}

          <FundChart
            series={detail.data.series}
            peerMembers={detail.data.peer_members}
            cashRatePct={detail.data.cash_rate_pct}
            comparisons={comparison?.series ?? []}
          />

          <h2 className="funds-section-title">{t('detail.returnsTitle')}</h2>
          <div className="funds-table-wrap">
            <FundReturnTable fund={fund} benchmarks={detail.data.benchmarks} />
          </div>

          {comparison && (
            <>
              <h2 className="funds-section-title">{t('compare.tableTitle')}</h2>
              <div className="funds-table-wrap">
                <FundCompareTable funds={comparison.funds} benchmarks={detail.data.benchmarks} />
              </div>
            </>
          )}

          <h2 className="funds-section-title">{t('detail.flowsTitle')}</h2>
          <p className="text-muted funds-chart__note">{t('detail.flowsNote')}</p>
          <FundFlowChart flows={detail.data.monthly_flows} />

          <h2 className="funds-section-title">{t('news.title')}</h2>
          <p className="text-muted funds-chart__note">{t('news.note')}</p>
          <FundDisclosures disclosures={detail.data.disclosures} />

          <h2 className="funds-section-title">{t('detail.measuresTitle')}</h2>
          <div className="funds-detail__facts">
            <Fact label={t('table.trend')} value={fund.trend ? t(`trend.${fund.trend}`) : DASH} />
            <Fact
              label={t('table.trendVsCash')}
              value={fund.trend_nakit ? t(`trend.${fund.trend_nakit}`) : DASH}
            />
            <Fact label={t('table.volatility')} value={fmtPct(fund.vol_1y_pct, 1)} />
            <Fact label={t('table.maxDrawdown')} value={fmtPct(fund.max_dd_1y_pct, 1)} />
            <Fact
              label={t('table.sharpe')}
              value={fund.sharpe_1y === null ? DASH : fund.sharpe_1y.toFixed(2)}
            />
            <Fact
              label={t('detail.sortino')}
              value={fund.sortino_1y === null ? DASH : fund.sortino_1y.toFixed(2)}
            />
          </div>

          {outlookOpen && (
            <FundOutlookModal
              fonKodu={fonKodu}
              window={window}
              backends={controls.backends}
              model={controls.model}
              onModelChange={controls.setModel}
              backend={controls.backend}
              onBackendChange={controls.setBackend}
              onClose={() => setOutlookOpen(false)}
            />
          )}

          {detail.data.splits.length > 0 && (
            <>
              <h2 className="funds-section-title">{t('detail.splitsTitle')}</h2>
              <p className="text-muted funds-chart__note">{t('detail.splitsNote')}</p>
              <ul className="funds-splits">
                {detail.data.splits.map((split) => (
                  <li key={split.tarih}>
                    {fmtDate(split.tarih)} — {t('detail.splitFactor', { factor: split.carpan.toFixed(1) })}
                  </li>
                ))}
              </ul>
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
