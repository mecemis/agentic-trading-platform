// The AI read on one screened company.
//
// Uses the shared analysis shell (manual trigger, permanent client cache,
// backend dropdown) so it behaves exactly like every other analysis here.
//
// Three things are kept visible that a generic "AI opinion" panel would hide.
//
// **The cheapness driver leads.** The screen already said the company is cheap;
// the only thing worth reading is WHY, and earnings that will not repeat, a
// stale book value and a price that simply lags are different situations with
// the same composite score.
//
// **The trap risks are rendered with their observations.** The schema requires
// each risk to name the figure behind it, and printing that is what lets the
// operator check the model reasoned from the data rather than around it.
//
// **The falsifier is not optional and not buried.** A thesis without one is a
// tip, so it gets its own block rather than a line at the bottom.

import { useTranslation } from 'react-i18next';
import { valueScreenApi } from '@/api/valueScreen';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import type { AnalysisBackends } from '@/types/narrative';
import type { HorizonRead, ValueMarket, ValueReadResponse } from '@/types/valueScreen';

interface Props {
  readonly market: ValueMarket;
  readonly symbol: string;
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
}

/** Tone follows the verdict, not a recommendation: a trap is red because the
 *  discount is probably justified, not because the model says "sell". */
const VERDICT_TONE: Record<string, string> = {
  mispriced: 'var(--color-green)',
  value_trap: 'var(--color-red)',
  fairly_priced: 'var(--text-secondary)',
  insufficient: 'var(--color-yellow)',
};

function Horizon({ label, read }: { readonly label: string; readonly read: HorizonRead }) {
  const { t } = useTranslation('value');
  return (
    <div className="value-read__horizon">
      <span className="value-read__horizon-label">{label}</span>
      <span className="value-read__verdict" style={{ color: VERDICT_TONE[read.verdict] }}>
        {t(`analysis.readVerdicts.${read.verdict}` as 'analysis.readVerdicts.mispriced')}
      </span>
      <span className="value-read__conviction">
        {t(`analysis.conviction.${read.conviction}` as 'analysis.conviction.strong')}
      </span>
      <p className="value-read__reasoning">{read.reasoning}</p>
    </div>
  );
}

export function ValueAnalysisModal({ market, symbol, backends, backend, onBackendChange, onClose }: Props) {
  const { t } = useTranslation('value');

  return (
    <AnalysisModalShell<ValueReadResponse>
      title={t('analysis.title', { symbol })}
      queryKey={['value-analysis', market, symbol, backend]}
      queryFn={() => valueScreenApi.analyze(market, symbol, backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => {
        const a = data.analysis;
        return (
          <div className="value-read">
            <section className="value-read__block">
              <h4>{t('analysis.driver')}</h4>
              <p className="value-read__driver">
                {t(`analysis.drivers.${a.cheapness_driver}` as 'analysis.drivers.price_lag')}
              </p>
              <p>{a.driver_explanation}</p>
            </section>

            <section className="value-read__block value-read__horizons">
              <Horizon label={t('analysis.mediumTerm')} read={a.medium_term} />
              <Horizon label={t('analysis.longTerm')} read={a.long_term} />
            </section>

            <section className="value-read__block">
              <h4>{t('analysis.trapRisks')}</h4>
              {a.trap_risks.length === 0 ? (
                <p className="value-read__muted">{t('analysis.noRisks')}</p>
              ) : (
                <ul className="value-read__risks">
                  {a.trap_risks.map((risk) => (
                    <li key={risk.risk}>
                      <strong>{risk.risk}</strong>
                      {/* The observation is what separates analysis from
                          speculation, so it is printed, not summarised. */}
                      <span className="value-read__observation">{risk.observation}</span>
                      <span className="value-read__evidence">
                        {t(`analysis.evidenceKinds.${risk.evidence}` as 'analysis.evidenceKinds.cash_flow', {
                          defaultValue: risk.evidence,
                        })}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {a.mispricing_case ? (
              <section className="value-read__block">
                <h4>{t('analysis.mispricingCase')}</h4>
                <p>{a.mispricing_case}</p>
              </section>
            ) : null}

            <section className="value-read__block value-read__block--breaks">
              <h4>{t('analysis.breaks')}</h4>
              <p>{a.what_would_break_it}</p>
            </section>

            {a.regime_note ? (
              <section className="value-read__block">
                <h4>{t('analysis.regimeNote')}</h4>
                <p>{a.regime_note}</p>
              </section>
            ) : null}

            {a.evidence_basis.length > 0 ? (
              <section className="value-read__block">
                <h4>{t('analysis.evidence')}</h4>
                <p className="value-read__muted">
                  {a.evidence_basis
                    .map((kind) =>
                      t(`analysis.evidenceKinds.${kind}` as 'analysis.evidenceKinds.cash_flow', {
                        defaultValue: kind,
                      }),
                    )
                    .join(' · ')}
                </p>
              </section>
            ) : null}

            {a.caveats.length > 0 ? (
              <section className="value-read__block">
                <h4>{t('analysis.caveats')}</h4>
                <ul className="value-read__muted">
                  {a.caveats.map((caveat) => (
                    <li key={caveat}>{caveat}</li>
                  ))}
                </ul>
              </section>
            ) : null}
          </div>
        );
      }}
    />
  );
}
