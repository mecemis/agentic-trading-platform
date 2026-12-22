import { useTranslation } from 'react-i18next';
import type { RunnerDecision } from '@/api/client';
import { useRunnerDecisions } from '@/hooks/useStrategies';
import { fmtDate } from '@/lib/format';

interface RunnerDecisionsProps {
  readonly strategyId: string;
}

function DecisionLine({ decision }: { readonly decision: RunnerDecision }) {
  const { t } = useTranslation('strategy');
  const what = decision.action === 'hold' ? t('runner.hold') : (decision.direction ?? decision.action);
  return (
    <li className="text-xs">
      <span className="font-mono">{fmtDate(decision.bar_open_time)}</span>
      {' · '}
      <span className="font-mono">{what}</span>
      {decision.verdict && ` · ${t('runner.verdict', { verdict: decision.verdict })}`}
      {` · ${decision.detail ?? decision.reason}`}
    </li>
  );
}

/** What the paper runner decided on the latest closed bars of an approved strategy. */
export function RunnerDecisions({ strategyId }: RunnerDecisionsProps) {
  const { t } = useTranslation('strategy');
  const query = useRunnerDecisions(strategyId);
  const decisions = query.data?.decisions ?? [];

  return (
    <div className="promotion__runner">
      <span className="text-sm font-semibold">{t('runner.title')}</span>
      {query.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {query.error.message}
        </p>
      )}
      {query.isSuccess && decisions.length === 0 && <p className="text-xs text-secondary">{t('runner.none')}</p>}
      {decisions.length > 0 && (
        <ul className="promotion__evidence">
          {decisions.map((d) => (
            <DecisionLine key={d.bar_open_time} decision={d} />
          ))}
        </ul>
      )}
      <p className="text-xs new-strategy__hint">{t('runner.hint')}</p>
    </div>
  );
}
