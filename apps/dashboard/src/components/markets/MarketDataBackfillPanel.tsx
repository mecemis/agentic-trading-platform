import { useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import { StatusBadge } from '@/components/ui';
import {
  useBackfillJobs,
  useCancelBackfill,
  useCoverage,
  useCreateBackfill,
} from '@/hooks/useOps';
import type { BackfillJob, BackfillMode, CoveragePlan } from '@/types/ops';

interface Props {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly marketType?: 'perp' | 'spot';
}

const MODE_KEYS = {
  missing_only: 'backfill.modeMissingOnly',
  requested_range: 'backfill.modeRequestedRange',
  custom: 'backfill.modeCustom',
  max_history: 'backfill.modeMaxHistory',
} as const;

const ACTIVE = new Set(['queued', 'running', 'paused']);

export function MarketDataBackfillPanel({ symbol, exchange, interval, marketType = 'perp' }: Props) {
  const { t } = useTranslation(['markets', 'common']);
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<BackfillMode>('missing_only');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');

  const needsRange = mode === 'requested_range' || mode === 'custom';
  const coverageParams = {
    symbol,
    interval,
    exchange,
    market_type: marketType,
    mode,
    from: needsRange && start ? new Date(start).toISOString() : undefined,
    to: needsRange && end ? new Date(end).toISOString() : undefined,
  };
  const canPreview = !needsRange || (start.length > 0 && end.length > 0);
  const coverage = useCoverage(coverageParams, open && canPreview);
  const plan = coverage.data;

  const jobs = useBackfillJobs();
  const createBackfill = useCreateBackfill();
  const cancelBackfill = useCancelBackfill();

  const seriesJobs = (jobs.data?.jobs ?? []).filter((j) => j.symbol === symbol.toUpperCase());

  const handleConfirm = () => {
    if (plan == null || !plan.actionable) return;
    createBackfill.mutate({
      exchange,
      symbol,
      interval,
      market_type: marketType,
      mode,
      start: coverageParams.from,
      end: coverageParams.to,
      confirm: true,
    });
  };

  return (
    <div className="backfill-panel" data-testid="backfill-panel">
      <div className="backfill-badge">
        <BadgeSummary plan={plan} loading={coverage.isLoading && open} symbol={symbol} interval={interval} />
        <button type="button" className="backfill-badge__btn" onClick={() => setOpen((v) => !v)}>
          {open ? t('common:actions.close') : t('backfill.open')}
        </button>
      </div>

      {open && (
        <div className="backfill-modal" data-testid="backfill-modal">
          <div className="backfill-modal__row">
            <label>
              {t('backfill.mode')}
              <select value={mode} onChange={(e) => setMode(e.target.value as BackfillMode)}>
                {(Object.keys(MODE_KEYS) as BackfillMode[]).map((k) => (
                  <option key={k} value={k}>
                    {t(MODE_KEYS[k])}
                  </option>
                ))}
              </select>
            </label>
            {needsRange && (
              <>
                <label>
                  {t('backfill.start')}
                  <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
                </label>
                <label>
                  {t('backfill.end')}
                  <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
                </label>
              </>
            )}
          </div>

          <PlanPreview plan={plan} loading={coverage.isLoading} error={coverage.error} />

          <div className="backfill-modal__actions">
            <button
              type="button"
              className="backfill-modal__confirm"
              disabled={plan == null || !plan.actionable || createBackfill.isPending}
              onClick={handleConfirm}
            >
              {createBackfill.isPending ? t('backfill.submitting') : t('backfill.confirm')}
            </button>
            {createBackfill.isError && (
              <span className="text-red" data-testid="backfill-error">
                {createBackfill.error instanceof Error ? createBackfill.error.message : t('backfill.failed')}
              </span>
            )}
            {createBackfill.isSuccess && !createBackfill.data.dry_run && (
              <span className="text-green">{t('backfill.queued', { id: createBackfill.data.job?.job_id?.slice(0, 8) })}</span>
            )}
          </div>

          <BackfillJobsList jobs={seriesJobs} onCancel={(id) => cancelBackfill.mutate(id)} />
        </div>
      )}
    </div>
  );
}

function BadgeSummary({
  plan,
  loading,
  symbol,
  interval,
}: {
  readonly plan: CoveragePlan | undefined;
  readonly loading: boolean;
  readonly symbol: string;
  readonly interval: string;
}) {
  const { t } = useTranslation(['markets', 'common']);
  if (loading) return <span className="backfill-badge__text">{t('backfill.checking')}</span>;
  if (plan == null) {
    return (
      <span className="backfill-badge__text">{t('backfill.openPrompt', { symbol, interval })}</span>
    );
  }
  if (!plan.symbol_valid) {
    return (
      <span className="backfill-badge__text text-red">
        {t('backfill.notTradable', { symbol, marketType: plan.market_type })}
      </span>
    );
  }
  if (plan.expected_candles === 0) {
    return <span className="backfill-badge__text text-green">{t('backfill.complete')}</span>;
  }
  return (
    <span className="backfill-badge__text">
      <Trans
        i18nKey="backfill.missing"
        ns="markets"
        values={{ n: plan.expected_candles.toLocaleString('en-US'), interval: plan.stored_interval }}
        components={{ s: <strong /> }}
      />
      {plan.note != null && <em> ({plan.note})</em>}
    </span>
  );
}

function PlanPreview({
  plan,
  loading,
  error,
}: {
  readonly plan: CoveragePlan | undefined;
  readonly loading: boolean;
  readonly error: unknown;
}) {
  const { t } = useTranslation(['markets', 'common']);
  if (error != null) {
    return (
      <div className="backfill-preview text-red" data-testid="backfill-preview-error">
        {error instanceof Error ? error.message : t('backfill.planFailed')}
      </div>
    );
  }
  if (loading || plan == null) return <div className="backfill-preview">{t('backfill.buildingPlan')}</div>;
  return (
    <div className="backfill-preview" data-testid="backfill-preview">
      <div>
        <Trans
          i18nKey="backfill.rangePreview"
          ns="markets"
          values={{ from: plan.start.slice(0, 16), to: plan.end.slice(0, 16) }}
          components={{ c1: <code />, c2: <code /> }}
        />
      </div>
      <div>
        <Trans
          i18nKey="backfill.expectedPreview"
          ns="markets"
          values={{
            n: plan.expected_candles.toLocaleString('en-US'),
            gaps: plan.gaps.length,
            calls: plan.estimate.binance_calls,
            secs: plan.estimate.est_seconds,
          }}
          components={{ s: <strong /> }}
        />
      </div>
      {plan.estimate.is_large && (
        <div className="text-yellow" data-testid="backfill-large-warning">
          {t('backfill.largeWarning')}
        </div>
      )}
      {plan.cap_violations.length > 0 && (
        <div className="text-red" data-testid="backfill-cap-violation">
          {plan.cap_violations.join('; ')}
        </div>
      )}
      {plan.expected_candles === 0 && <div className="text-green">{t('backfill.nothingToDo')}</div>}
    </div>
  );
}

function BackfillJobsList({
  jobs,
  onCancel,
}: {
  readonly jobs: readonly BackfillJob[];
  readonly onCancel: (jobId: string) => void;
}) {
  const { t } = useTranslation(['markets', 'common']);
  if (jobs.length === 0) return null;
  return (
    <table className="backfill-jobs" data-testid="backfill-jobs">
      <thead>
        <tr>
          <th>{t('backfill.thStatus')}</th>
          <th>{t('backfill.thMode')}</th>
          <th>{t('backfill.thProgress')}</th>
          <th>{t('backfill.thInsertedExpected')}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {jobs.map((j) => (
          <tr key={j.job_id}>
            <td>
              <StatusBadge status={j.status} />
            </td>
            <td>{j.mode}</td>
            <td>{j.progress_pct.toFixed(1)}%</td>
            <td>
              {j.candles_inserted.toLocaleString('en-US')} / {j.expected_candles.toLocaleString('en-US')}
              {j.error != null && <span className="text-red"> · {j.error.slice(0, 60)}</span>}
            </td>
            <td>
              {ACTIVE.has(j.status) && (
                <button type="button" className="backfill-jobs__cancel" onClick={() => onCancel(j.job_id)}>
                  {t('common:actions.cancel')}
                </button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
