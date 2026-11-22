import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router-dom';
import { valueScreenApi } from '@/api/valueScreen';
import { Findings } from '@/components/value/Findings';
import { MoveAttribution } from '@/components/value/MoveAttribution';
import { ScoreDial } from '@/components/value/ScoreDial';
import { WATCHLIST_VENUE } from '@/components/value/WatchlistStar';
import { AddToWatchlistButton } from '@/components/markets/AddToWatchlistButton';
import { ValueAnalysisModal } from '@/components/value/ValueAnalysisModal';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import type { FindingGroup, FundamentalPeriod, ValueMarket } from '@/types/valueScreen';
import './ValueDetailPage.css';

const SECTIONS: readonly FindingGroup[] = ['valuation', 'quality', 'safety', 'momentum'];

function pct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '–';
  return `${(value * 100).toFixed(digits)}%`;
}

function money(value: number | null, currency: string | null): string {
  if (value === null || !Number.isFinite(value)) return '–';
  const abs = Math.abs(value);
  const suffix = currency ? ` ${currency}` : '';
  if (abs >= 1e12) return `${(value / 1e12).toFixed(2)}T${suffix}`;
  if (abs >= 1e9) return `${(value / 1e9).toFixed(1)}B${suffix}`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(0)}M${suffix}`;
  return `${value.toFixed(0)}${suffix}`;
}

/**
 * One company, explained.
 *
 * The list page ranks; this page argues. The operator's report was that they
 * could see "undervalued" and not the reasoning, so nothing here is a bare
 * number: every figure arrives inside a sentence that says what it means, and
 * the sentences come from the server so the thresholds that produced them sit
 * beside the data rather than in the browser.
 *
 * The order is the order a person actually asks the questions in — what am I
 * paying, what do I get for it, what could go wrong, and what is the market
 * already doing about it. The historical base rate comes last because it is the
 * only forward-looking figure on the page and it belongs after the evidence,
 * not before it.
 */
export function ValueDetailPage() {
  const { t } = useTranslation('value');
  const params = useParams<{ market: string; symbol: string }>();
  const market = (params.market ?? 'bist') as ValueMarket;
  const symbol = (params.symbol ?? '').toUpperCase();
  const [analyzing, setAnalyzing] = useState(false);
  const [backend, setBackend] = useState<string | undefined>(undefined);

  const detail = useQuery({
    queryKey: ['value-detail', market, symbol],
    queryFn: () => valueScreenApi.detail(market, symbol),
  });
  const backends = useQuery({ queryKey: ['value-analysis-backends'], queryFn: valueScreenApi.backends });

  const headline = useMemo(() => {
    const company = detail.data?.company;
    if (!company || company.peer_discount_pct === null) return t('detail.headline.none');
    const key = company.peer_discount_pct < 0 ? 'detail.headline.discount' : 'detail.headline.premium';
    return t(key, { discount: pct(Math.abs(company.peer_discount_pct)) });
  }, [detail.data, t]);

  if (detail.isLoading) return <LoadingSpinner />;
  if (detail.isError || !detail.data) {
    return <EmptyState title={t('error')} message={String(detail.error ?? '')} />;
  }

  const { company, findings, history, peers, base_rate: baseRate } = detail.data;

  return (
    <div className="value-detail">
      <Link className="value-detail__back" to={`/value?market=${market}`}>
        ← {t('detail.back')}
      </Link>

      {/* The hero carries the whole answer: who, how cheap, what shape the case
          has, and what it would be worth. Everything below is the evidence. */}
      <header className={`vd-hero vd-hero--${company.verdict}`}>
        <div className="vd-hero__main">
          <div className="vd-hero__ident">
            <h1 className="vd-hero__symbol">{company.symbol}</h1>
            <p className="vd-hero__name">{company.name}</p>
            <p className="vd-hero__meta">
              <span className="vd-chip">{company.sector}</span>
              <span className="vd-chip">
                {t('table.decile')} {company.decile ?? '–'}
              </span>
              <span className={`vd-chip vd-chip--${company.verdict}`}>
                {t(`verdicts.${company.verdict}` as 'verdicts.undervalued')}
              </span>
            </p>
          </div>

          {/* The number the operator came for, at the size it deserves. */}
          <div className="vd-hero__figure">
            <span className="vd-hero__figure-label">{t('table.discount')}</span>
            <strong className="vd-hero__figure-value">
              {company.peer_discount_pct === null ? '–' : pct(company.peer_discount_pct)}
            </strong>
            {company.implied_upside_pct !== null ? (
              <span className="vd-hero__figure-sub">
                {t('table.impliedUpside')} {pct(company.implied_upside_pct)}
              </span>
            ) : null}
          </div>

          <ScoreDial
            value={company.value_z}
            quality={company.quality_z}
            safety={company.safety_z}
            momentum={company.momentum_z}
          />
        </div>

        <p className="vd-hero__headline">{headline}</p>
        {company.implied_upside_pct !== null ? (
          <p className="vd-hero__caveat">
            {t('detail.notForecast', { upside: pct(company.implied_upside_pct) })}
          </p>
        ) : null}
        <p className="vd-hero__verdict">
          {t(`detail.verdictLine.${company.verdict}` as 'detail.verdictLine.neutral')}
        </p>

        <div className="vd-hero__actions">
          <button type="button" className="vd-btn vd-btn--primary" onClick={() => setAnalyzing(true)}>
            {t('analysis.open')}
          </button>
          <AddToWatchlistButton symbol={company.symbol} exchange={WATCHLIST_VENUE[market]} />
        </div>
      </header>

      {/* Four cards, one question each, in the order a person asks them. A
          single stacked column made the page read as one long undifferentiated
          list, which is what the operator was looking at. */}
      <div className="vd-grid">
        {SECTIONS.map((section) => (
          <section key={section} className={`vd-card vd-card--${section}`}>
            <h2 className="vd-card__title">
              {t(`detail.sections.${section}` as 'detail.sections.valuation')}
            </h2>
            <p className="vd-card__hint">
              {t(`detail.sectionHint.${section}` as 'detail.sectionHint.valuation')}
            </p>
            <Findings findings={findings[section] ?? []} />
          </section>
        ))}
      </div>

      {findings.gates && findings.gates.length > 0 ? (
        <section className="vd-card vd-card--gates">
          <h2 className="vd-card__title">{t('detail.sections.gates')}</h2>
          <Findings findings={findings.gates} />
        </section>
      ) : null}

      {/* The screen's scores move when a financial period lands, four times a
          year; the price moves every day. This panel covers that gap — it is
          the only thing on the page that explains TODAY. BIST only: the betas
          are fitted against XU100 and there is no equivalent fit for US names
          yet, and an absent panel is honest where a mislabelled one would not
          be. */}
      {market === 'bist' ? <MoveAttribution symbol={symbol} /> : null}

      <section className="vd-card">
        <h2 className="vd-card__title">{t('detail.sections.history')}</h2>
        <p className="vd-card__hint">{t('detail.sectionHint.history')}</p>
        <div className="vd-scroll">
          <table className="data-table vd-table">
            <thead>
              <tr>
                <th>{t('detail.history.period')}</th>
                <th className="value-cell--num">{t('detail.history.revenue')}</th>
                <th className="value-cell--num">{t('detail.history.grossMargin')}</th>
                <th className="value-cell--num">{t('detail.history.operatingMargin')}</th>
                <th className="value-cell--num">{t('detail.history.netIncome')}</th>
                <th className="value-cell--num">{t('detail.history.cashFlow')}</th>
                <th className="value-cell--num">{t('detail.history.netDebt')}</th>
                <th className="value-cell--num">{t('detail.history.fScore')}</th>
              </tr>
            </thead>
            <tbody>
              {history.map((period: FundamentalPeriod) => (
                <tr key={period.period_end}>
                  <td>{period.period_end}</td>
                  <td className="value-cell--num">{money(period.revenue, period.currency)}</td>
                  <td className="value-cell--num">{pct(period.gross_margin, 1)}</td>
                  <td className="value-cell--num">{pct(period.operating_margin, 1)}</td>
                  <td className="value-cell--num">{money(period.net_income, period.currency)}</td>
                  <td className="value-cell--num">{money(period.operating_cash_flow, period.currency)}</td>
                  <td className="value-cell--num">{money(period.net_debt, period.currency)}</td>
                  <td className="value-cell--num">{period.f_score ?? '–'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="vd-card">
        <h2 className="vd-card__title">{t('detail.sections.peers')}</h2>
        <p className="vd-card__hint">{t('detail.sectionHint.peers')}</p>
        <div className="vd-scroll">
          <table className="data-table vd-table">
            <thead>
              <tr>
                <th>{t('detail.peers.symbol')}</th>
                <th className="value-cell--num">{t('detail.peers.discount')}</th>
                <th className="value-cell--num">{t('detail.peers.earningsYield')}</th>
                <th className="value-cell--num">{t('detail.peers.roe')}</th>
                <th className="value-cell--num">{t('detail.peers.fScore')}</th>
              </tr>
            </thead>
            <tbody>
              <tr className="vd-table__self">
                <td>
                  {company.symbol} <em>({t('detail.peers.thisOne')})</em>
                </td>
                <td className="value-cell--num">{pct(company.peer_discount_pct)}</td>
                <td className="value-cell--num">{pct(company.earnings_yield, 1)}</td>
                <td className="value-cell--num">{pct(company.roe, 1)}</td>
                <td className="value-cell--num">{company.f_score ?? '–'}</td>
              </tr>
              {peers.map((peer) => (
                <tr key={peer.symbol}>
                  <td>
                    <Link to={`/value/${market}/${peer.symbol}`}>{peer.symbol}</Link>
                  </td>
                  <td className="value-cell--num">{pct(peer.peer_discount_pct)}</td>
                  <td className="value-cell--num">{pct(peer.earnings_yield, 1)}</td>
                  <td className="value-cell--num">{pct(peer.roe, 1)}</td>
                  <td className="value-cell--num">{peer.f_score ?? '–'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Last, and after the evidence: the only forward-looking figure here. */}
      <section className="vd-card vd-card--baserate">
        <h2 className="vd-card__title">{t('detail.sections.baseRate')}</h2>
        <p>
          {baseRate
            ? t('detail.baseRateLine', {
                excess: `${(baseRate.mean_excess * 100).toFixed(1)}%`,
                hit: `${(baseRate.hit_rate * 100).toFixed(0)}%`,
                n: baseRate.n.toLocaleString('en-US'),
              })
            : t('detail.baseRateNone')}
        </p>
      </section>

      {analyzing ? (
        <ValueAnalysisModal
          market={market}
          symbol={symbol}
          backends={backends.data}
          backend={backend}
          onBackendChange={setBackend}
          onClose={() => setAnalyzing(false)}
        />
      ) : null}
    </div>
  );
}
