import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { PromotionState } from '@/api/client';
import type { BacktestRunSummary } from '@/types/ops';
import { useBacktestRunSummaries } from '@/hooks/useOps';
import { usePromoteStrategy, usePromotionState } from '@/hooks/useStrategies';
import { fmtDate } from '@/lib/format';
import { GateFailures } from './GateFailures';
import { PauseStrategy } from './PauseStrategy';
import { RetireStrategy } from './RetireStrategy';
import { RunnerDecisions } from './RunnerDecisions';
import { SkipGates } from './SkipGates';

const DASH = '—';
/** Stages that have no paper trading yet; from these the gates can be skipped. */
const NOT_YET_TRADING = new Set(['approved', 'live', 'retired']);

interface PromotionPanelProps {
  readonly strategyId: string;
  /** The registry's ``is_active``: an approved strategy offers Pause or Resume from it. */
  readonly active?: boolean;
  readonly onClose: () => void;
}

/**
 * Runs that can be the evidence for the next stage: completed runs of this
 * strategy with its own parameters, not already used for a stage. promotion-svc
 * checks the same again (and that the parameters still match) on the server.
 */
function eligibleRuns(runs: readonly BacktestRunSummary[], state: PromotionState): BacktestRunSummary[] {
  const used = new Set(state.evidence.map((e) => e.job_id));
  return runs.filter((r) => r.strategy_id === state.strategy_id && !r.is_research_override && !used.has(r.job_id));
}

function runLabel(run: BacktestRunSummary): string {
  const sharpe = run.sharpe_ratio === null ? DASH : run.sharpe_ratio.toFixed(2);
  return `${run.symbol} ${run.interval} · ${fmtDate(run.start_ts)} → ${fmtDate(run.end_ts)} · ${run.total_trades} trades · Sharpe ${sharpe}`;
}

function EvidenceList({ state }: { readonly state: PromotionState }) {
  const { t } = useTranslation('strategy');
  if (state.evidence.length === 0) return <p className="text-xs text-secondary">{t('promotion.noEvidence')}</p>;
  return (
    <ul className="promotion__evidence">
      {state.evidence.map((e) => (
        <li key={`${e.stage}-${e.job_id ?? ''}`} className="text-xs">
          <span className="font-mono">{e.stage}</span>
          {' · '}
          {t('promotion.evidenceLine', {
            run: e.job_id ? e.job_id.slice(0, 8) : DASH,
            passed: e.gates.filter((g) => g.passed).length,
            total: e.gates.length,
            date: fmtDate(e.created_at),
          })}
        </li>
      ))}
    </ul>
  );
}

/** Advance or approve a strategy on a backtest run; promotion-svc reads the run and runs the gates. */
export function PromotionPanel({ strategyId, active = true, onClose }: PromotionPanelProps) {
  const { t } = useTranslation('strategy');
  const query = usePromotionState(strategyId);
  const runsQuery = useBacktestRunSummaries();
  const promote = usePromoteStrategy(strategyId);
  const [chosen, setChosen] = useState('');
  const [note, setNote] = useState('');
  const [done, setDone] = useState<string | null>(null);

  const state = query.data;
  const runs = useMemo(() => (state ? eligibleRuns(runsQuery.data?.runs ?? [], state) : []), [state, runsQuery.data]);
  const jobId = runs.some((r) => r.job_id === chosen) ? chosen : (runs[0]?.job_id ?? '');
  const approving = state?.needs_approval ?? false;
  const canSubmit = jobId !== '' && !promote.isPending && (!approving || note.trim() !== '');

  const submit = () => {
    setDone(null);
    promote.mutate(approving ? { jobId, note: note.trim() } : { jobId }, { onSuccess: (next) => setDone(next.stage) });
  };

  return (
    <section className="card promotion" aria-label={t('promotion.title', { id: strategyId })}>
      <div className="promotion__head">
        <span className="text-sm font-semibold">{t('promotion.title', { id: strategyId })}</span>
        <button type="button" className="tabs__tab" onClick={onClose}>
          {t('registry.closeForm')}
        </button>
      </div>

      {query.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {query.error.message}
        </p>
      )}
      {state && (
        <>
          <p className="text-sm font-mono">
            {state.next_stage
              ? t('promotion.stageLine', { stage: state.stage, next: state.next_stage })
              : t('promotion.stageFinal', { stage: state.stage })}
          </p>
          {state.approved_by && (
            <p className="text-xs text-secondary">
              {t('promotion.approvedBy', { by: state.approved_by, date: fmtDate(state.approved_at ?? '') })}
            </p>
          )}
          {state.gates_skipped && <p className="text-xs text-yellow">{t('promotion.gatesSkipped')}</p>}
          {!state.in_sync && (
            <p className="text-xs new-strategy__problems">
              {t('promotion.outOfSync', { registry: state.registry_stage })}
            </p>
          )}
          <EvidenceList state={state} />
          {state.stage === 'approved' && <RunnerDecisions strategyId={strategyId} />}

          {state.next_stage && (
            <div className="backtest-form promotion__form">
              {runs.length === 0 ? (
                <p className="text-xs text-secondary">{t('promotion.noRuns')}</p>
              ) : (
                <label className="backtest-field">
                  <span>{t('promotion.run')}</span>
                  <select aria-label={t('promotion.run')} value={jobId} onChange={(e) => setChosen(e.target.value)}>
                    {runs.map((r) => (
                      <option key={r.job_id} value={r.job_id}>
                        {runLabel(r)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {approving && runs.length > 0 && (
                <label className="backtest-field">
                  <span>{t('promotion.note')}</span>
                  <input
                    aria-label={t('promotion.note')}
                    value={note}
                    maxLength={500}
                    onChange={(e) => setNote(e.target.value)}
                  />
                </label>
              )}
              {runs.length > 0 && (
                <button type="button" className="backtest-run" disabled={!canSubmit} onClick={submit}>
                  {approving ? t('promotion.approve') : t('promotion.advance', { next: state.next_stage })}
                </button>
              )}
            </div>
          )}
          {promote.isError && <GateFailures error={promote.error} />}
          <p className="text-xs new-strategy__hint">{t('promotion.hint')}</p>
          {!NOT_YET_TRADING.has(state.stage) && <SkipGates strategyId={strategyId} />}
          {state.stage === 'approved' && <PauseStrategy strategyId={strategyId} active={active} />}
          {state.stage !== 'retired' && <RetireStrategy strategyId={strategyId} />}
        </>
      )}

      {done && (
        <p className="text-xs" role="status">
          {t('promotion.done', { stage: done })}
        </p>
      )}
    </section>
  );
}
