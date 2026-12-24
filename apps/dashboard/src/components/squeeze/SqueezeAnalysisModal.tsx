import { useQuery } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { squeezeAnalysisApi } from '@/api/squeezeAnalysis';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import { levelPrice } from './cells';
import type { SqueezeAnalysisResponse, SqueezeAssessment } from '@/types/squeezeAnalysis';

interface Props {
  readonly symbol: string;
  readonly direction: string;
  readonly exchange: string;
  readonly onClose: () => void;
  /** Lifts the judged numbers into the table's AI column. */
  readonly onVerdicts?: (verdicts: Record<string, SqueezeAssessment>) => void;
}

function EvidenceList({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <section className="squeeze-analysis__section">
      <h4>{title}</h4>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </section>
  );
}

/**
 * AI narration of one symbol's forced-closure evidence.
 *
 * Reuses the shared analysis shell (manual trigger, permanent cache, backend
 * dropdown) so this behaves exactly like every other on-demand analysis.
 *
 * `probability_reading` is rendered FIRST and prominently on purpose: it is the
 * field where the model has to state how it used the probability, its base rate
 * and whether the number was extrapolated. Burying it under the summary would
 * let the prose read as a forecast, which is the one thing this surface must
 * not do.
 */
export function SqueezeAnalysisModal({ symbol, direction, exchange, onClose, onVerdicts }: Props) {
  const { t } = useTranslation('squeeze');
  const [backend, setBackend] = useState<string | undefined>(undefined);

  const { data: backends } = useQuery({
    queryKey: ['squeeze-analysis-backends'],
    queryFn: squeezeAnalysisApi.backends,
    staleTime: 300_000,
  });

  const handleData = useCallback(
    (data: SqueezeAnalysisResponse) => {
      const a = data.analysis;
      onVerdicts?.({
        [data.symbol]: {
          move_status: a.move_status,
          assessed_probability_pct: a.assessed_probability_pct,
          assessed_move_low_pct: a.assessed_move_low_pct,
          assessed_move_high_pct: a.assessed_move_high_pct,
          suggested_entry_price: a.suggested_entry_price,
          suggested_stop_price: a.suggested_stop_price,
          suggested_target_prices: a.suggested_target_prices,
        },
      });
    },
    [onVerdicts],
  );

  return (
    <AnalysisModalShell<SqueezeAnalysisResponse>
      title={t('analysis.title', { symbol })}
      queryKey={['squeeze-analysis', exchange, symbol, direction, backend ?? 'default']}
      queryFn={(pick) => squeezeAnalysisApi.analyze(symbol, direction, pick.backend, exchange, pick.model)}
      backends={backends}
      backend={backend}
      onBackendChange={setBackend}
      onClose={onClose}
      onData={handleData}
      renderBody={(data) => {
        const a = data.analysis;
        return (
          <div className="squeeze-analysis">
            <p className="squeeze-analysis__headline">
              <strong>{t(`analysis.pressure.${a.pressure}`)}</strong>
              {' · '}
              <span className="text-muted">{t(`analysis.conviction.${a.conviction}`)}</span>
            </p>

            {/* The judged numbers lead, and are labelled as the model's own in
                the heading itself. They are the answer to "has this started and
                how likely is it from here" — the question the operator asked
                for — and they must never be mistaken for the measured pair
                shown underneath. */}
            <section className="squeeze-analysis__section squeeze-analysis__assessment">
              <h4>{t('analysis.assessed')}</h4>
              <p className="squeeze-analysis__assessed-numbers">
                <span className="squeeze-analysis__assessed-label">{t('analysis.assessedProbability')}</span>{' '}
                <strong>{a.assessed_probability_pct.toFixed(0)}%</strong>
                {' · '}
                <span className="squeeze-analysis__assessed-label">{t('analysis.assessedMove')}</span>{' '}
                <strong>
                  {a.assessed_move_low_pct.toFixed(1)}–{a.assessed_move_high_pct.toFixed(1)}%
                </strong>
                {' · '}
                <span>{t(`move.${a.move_status}`)}</span>
              </p>
              <p>{a.move_status_reading}</p>
              <p className="text-muted">{a.assessed_probability_basis}</p>
            </section>

            <section className="squeeze-analysis__section squeeze-analysis__probability">
              <h4>{t('analysis.probabilityReading')}</h4>
              <p>{a.probability_reading}</p>
            </section>

            {/* Sits directly beneath the probability because the two are only
                safe as a pair: "how likely" and "how far if" answer different
                questions, and separating them across the page is what invites a
                reader to silently multiply them. */}
            <section className="squeeze-analysis__section squeeze-analysis__probability">
              <h4>{t('analysis.moveSizeReading')}</h4>
              <p>{a.move_size_reading}</p>
            </section>

            {/* The model's levels sit under its own numbers and above the
                narrative, in the same place the measured plan sits in the
                drawer, so the two are read as the same kind of statement from
                two sources rather than as a finding and a footnote. */}
            {a.suggested_entry_price > 0 && a.suggested_stop_price > 0 && a.suggested_target_prices.length > 0 && (
              <section className="squeeze-analysis__section squeeze-analysis__levels">
                <h4>{t('plan.aiTitle')}</h4>
                <p className="squeeze-analysis__assessed-numbers">
                  <span className="squeeze-analysis__assessed-label">{t('plan.entry')}</span>{' '}
                  <strong>{levelPrice(a.suggested_entry_price)}</strong>
                  {' · '}
                  <span className="squeeze-analysis__assessed-label text-red">{t('plan.stop')}</span>{' '}
                  <strong>{levelPrice(a.suggested_stop_price)}</strong>
                  {' · '}
                  <span className="squeeze-analysis__assessed-label text-green">{t('plan.target')}</span>{' '}
                  <strong>{a.suggested_target_prices.map((price) => levelPrice(price)).join(' / ')}</strong>
                </p>
                {a.levels_reading && <p>{a.levels_reading}</p>}
                <p className="text-muted">{t('plan.notTradable')}</p>
              </section>
            )}

            <p>{a.summary}</p>

            <EvidenceList title={t('analysis.supporting')} items={a.supporting_evidence} />
            <EvidenceList title={t('analysis.contradicting')} items={a.contradicting_evidence} />
            <EvidenceList title={t('analysis.confirm')} items={a.what_would_confirm} />
            <EvidenceList title={t('analysis.invalidate')} items={a.what_would_invalidate} />
            <EvidenceList title={t('analysis.gaps')} items={a.data_gaps} />
          </div>
        );
      }}
    />
  );
}
