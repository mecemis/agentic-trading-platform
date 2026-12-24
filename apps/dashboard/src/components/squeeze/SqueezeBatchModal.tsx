import { useQuery } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { squeezeAnalysisApi } from '@/api/squeezeAnalysis';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import { levelPrice } from './cells';
import type { SqueezeAssessment, SqueezeBatchResponse } from '@/types/squeezeAnalysis';

interface Props {
  readonly symbols: string[];
  readonly direction: string;
  readonly exchange: string;
  readonly onClose: () => void;
  /** Lifts each candidate's judged numbers into the table's AI column. */
  readonly onVerdicts?: (verdicts: Record<string, SqueezeAssessment>) => void;
}

/**
 * Comparative AI read across the top candidates of one scan.
 *
 * Manually triggered like every other analysis — the shell never auto-runs, and
 * a batch call is the most expensive thing on this page, so an accidental one
 * would be the most annoying.
 *
 * The ranking here is deliberately allowed to DISAGREE with the table's order.
 * The table ranks by our evidence score; this ranks by strength of evidence,
 * which weighs an extrapolated probability *down* and confluence *up*. Showing
 * both, and letting them differ, is the point — if the AI just re-sorted the
 * same number there would be no reason to ask it.
 */
export function SqueezeBatchModal({ symbols, direction, exchange, onClose, onVerdicts }: Props) {
  const { t } = useTranslation('squeeze');
  const [backend, setBackend] = useState<string | undefined>(undefined);

  const { data: backends } = useQuery({
    queryKey: ['squeeze-analysis-backends'],
    queryFn: squeezeAnalysisApi.backends,
    staleTime: 300_000,
  });

  const handleData = useCallback(
    (data: SqueezeBatchResponse) => {
      const verdicts: Record<string, SqueezeAssessment> = {};
      for (const c of data.analysis.ranking) {
        verdicts[c.symbol] = {
          move_status: c.move_status,
          assessed_probability_pct: c.assessed_probability_pct,
          assessed_move_low_pct: c.assessed_move_low_pct,
          assessed_move_high_pct: c.assessed_move_high_pct,
          suggested_entry_price: c.suggested_entry_price,
          suggested_stop_price: c.suggested_stop_price,
          suggested_target_prices: c.suggested_target_prices,
        };
      }
      onVerdicts?.(verdicts);
    },
    [onVerdicts],
  );

  return (
    <AnalysisModalShell<SqueezeBatchResponse>
      title={t('batch.title', { count: symbols.length })}
      queryKey={['squeeze-batch', exchange, direction, symbols.join(','), backend ?? 'default']}
      queryFn={(pick) => squeezeAnalysisApi.batch(symbols, direction, pick.backend, exchange, pick.model)}
      backends={backends}
      backend={backend}
      onBackendChange={setBackend}
      onClose={onClose}
      onData={handleData}
      renderBody={(data) => {
        const a = data.analysis;
        return (
          <div className="squeeze-batch">
            {a.strongest_symbol ? (
              <section className="squeeze-batch__winner">
                <h4>{t('batch.strongest')}</h4>
                <p className="squeeze-batch__winner-symbol">{a.strongest_symbol}</p>
                <p>{a.why_strongest}</p>
              </section>
            ) : (
              <section className="squeeze-batch__winner">
                <h4>{t('batch.noStandout')}</h4>
                <p>{a.why_strongest}</p>
              </section>
            )}

            <h4>{t('batch.ranking')}</h4>
            <p className="text-muted squeeze-hint">{t('batch.rankingHint')}</p>
            <ol className="squeeze-batch__ranking">
              {a.ranking.map((c) => (
                <li key={c.symbol}>
                  <span className="squeeze-batch__rank-symbol">{c.symbol}</span>{' '}
                  <span className="text-muted">({t(`analysis.pressure.${c.pressure}`)})</span>
                  {/* The judged pair travels with every candidate, labelled, so
                      a rank cannot be read as a number it never claimed. */}
                  <span className="squeeze-batch__assessed">
                    {' '}
                    {t('analysis.assessedShort')} {c.assessed_probability_pct.toFixed(0)}%
                    {' · '}
                    {c.assessed_move_low_pct.toFixed(1)}–{c.assessed_move_high_pct.toFixed(1)}%
                    {' · '}
                    {t(`move.${c.move_status}`)}
                  </span>
                  {c.suggested_entry_price > 0 && c.suggested_stop_price > 0 && c.suggested_target_prices.length > 0 && (
                    <span className="squeeze-batch__levels">
                      {' '}
                      {t('plan.entryShort')} {levelPrice(c.suggested_entry_price)}
                      {' · '}
                      <span className="text-red">{t('plan.stopShort')}</span> {levelPrice(c.suggested_stop_price)}
                      {' · '}
                      <span className="text-green">{t('plan.targetShort')}</span>{' '}
                      {c.suggested_target_prices.map((price) => levelPrice(price)).join(' / ')}
                    </span>
                  )}
                  <p>{c.rationale}</p>
                </li>
              ))}
            </ol>

            {a.common_theme && (
              <section className="squeeze-analysis__section">
                <h4>{t('batch.commonTheme')}</h4>
                <p>{a.common_theme}</p>
              </section>
            )}

            {a.cautions.length > 0 && (
              <section className="squeeze-analysis__section">
                <h4>{t('batch.cautions')}</h4>
                <ul>
                  {a.cautions.map((c) => (
                    <li key={c}>{c}</li>
                  ))}
                </ul>
              </section>
            )}

            {data.skipped.length > 0 && (
              <p className="text-muted squeeze-hint">
                {t('batch.skipped', { symbols: data.skipped.join(', ') })}
              </p>
            )}
          </div>
        );
      }}
    />
  );
}
