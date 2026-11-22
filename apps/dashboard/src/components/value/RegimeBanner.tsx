// The market band above the ranking.
//
// It exists to answer a question the ranking cannot: how much of this list is
// worth acting on today. The risk budget is rendered with its reasoning, never
// as a bare multiplier — a number a reader cannot interrogate is one they will
// either follow blindly or ignore entirely.
//
// The valuation figures are shown as LEVELS with no percentile band, and the
// page says why: ranking today's valuation against history needs a decade of
// it and this store holds four to five years. A percentile computed over that
// would be the most confident number here and the least supported.

import { useTranslation } from 'react-i18next';
import type { MarketRegimeRow } from '@/types/valueScreen';

interface Props {
  readonly regime: MarketRegimeRow | undefined;
}

function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '–';
  return `${(value * 100).toFixed(digits)}%`;
}

function signedPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '–';
  const text = `${(value * 100).toFixed(digits)}%`;
  return value >= 0 ? `+${text}` : text;
}

export function RegimeBanner({ regime }: Props) {
  const { t } = useTranslation('value');
  if (!regime) return null;

  const trendKey = regime.trend === 'bull' ? 'regime.bull' : regime.trend === 'bear' ? 'regime.bear' : 'regime.unknown';

  return (
    <section className="value-regime" aria-label={t('regime.title')}>
      <div className="value-regime__row">
        <div className="value-regime__item">
          <span className="value-regime__label">{t('regime.trend')}</span>
          <span className={`value-regime__value value-regime__value--${regime.trend ?? 'unknown'}`}>
            {regime.index_symbol} {t(trendKey)} ({signedPct(regime.index_above_ma_pct)})
          </span>
        </div>
        <div className="value-regime__item">
          <span className="value-regime__label">{t('regime.breadth')}</span>
          <span className="value-regime__value">
            {t('regime.breadthValue', {
              pct: pct(regime.breadth_above_200d, 0),
              count: regime.breadth_measured ?? 0,
            })}
          </span>
        </div>
        <div className="value-regime__item">
          <span className="value-regime__label">{t('regime.earningsYield')}</span>
          <span className="value-regime__value">{pct(regime.earnings_yield_weighted)}</span>
        </div>
        <div className="value-regime__item">
          <span className="value-regime__label">{t('regime.riskFree')}</span>
          <span className="value-regime__value" title={regime.risk_free_source ?? undefined}>
            {pct(regime.risk_free_rate)}
          </span>
        </div>
        {regime.inflation_rate !== null ? (
          <div className="value-regime__item">
            <span className="value-regime__label">{t('regime.realRiskFree')}</span>
            <span className="value-regime__value">
              {signedPct(regime.real_risk_free_rate)}{' '}
              <span className="value-regime__sub">({t('regime.inflation')} {pct(regime.inflation_rate)})</span>
            </span>
          </div>
        ) : null}
        <div className="value-regime__item">
          <span className="value-regime__label">{t('regime.premium')}</span>
          <span
            className={`value-regime__value ${
              (regime.equity_risk_premium ?? 0) >= 0 ? 'value-regime__value--bull' : 'value-regime__value--bear'
            }`}
          >
            {signedPct(regime.equity_risk_premium)}
          </span>
        </div>
      </div>

      <div className="value-regime__budget">
        <span className="value-regime__label">{t('regime.riskBudget')}</span>
        <strong className="value-regime__budget-value">{pct(regime.risk_budget, 0)}</strong>
        <span className="value-regime__reason">{regime.risk_budget_reason}</span>
      </div>
      <p className="value-regime__hint">{t('regime.budgetHint')}</p>
      <p className="value-regime__hint">{t('regime.noPercentile')}</p>
    </section>
  );
}
