import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { useBackfillJob, useCoverage, useCreateBackfill } from '@/hooks/useOps';

interface Props {
  readonly symbol: string;
  readonly interval: string;
  /** ISO UTC bounds; undefined while the date inputs are invalid. */
  readonly start: string | undefined;
  readonly end: string | undefined;
}

const ACTIVE = new Set(['queued', 'running', 'paused']);

/**
 * Pre-run data check for the backtest form: shows whether the stored candles
 * (native or the aggregation source, e.g. 15m ← 1m) cover the chosen window,
 * and offers a one-click missing-data backfill via the existing operator
 * backfill pipeline when they don't.
 */
export function BacktestDataCheck({ symbol, interval, start, end }: Props) {
  const { t } = useTranslation('strategy');
  const queryClient = useQueryClient();
  const enabled = start !== undefined && end !== undefined && symbol.trim() !== '';
  const coverage = useCoverage(
    { symbol, interval, mode: 'missing_only', from: start, to: end },
    enabled,
  );
  const createBackfill = useCreateBackfill();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useBackfillJob(jobId).data;

  // When the queued backfill reaches a terminal state, re-check coverage.
  const jobStatus = job?.status;
  useEffect(() => {
    if (jobStatus !== undefined && !ACTIVE.has(jobStatus)) {
      void queryClient.invalidateQueries({ queryKey: ['ops-coverage'] });
    }
  }, [jobStatus, queryClient]);

  if (!enabled) return null;

  const plan = coverage.data;
  const handleBackfill = () => {
    createBackfill.mutate(
      {
        symbol,
        interval,
        mode: 'missing_only',
        start,
        end,
        confirm: true,
        requested_by: 'backtest-ui',
      },
      {
        onSuccess: (result) => {
          if (result.job?.job_id !== undefined) setJobId(result.job.job_id);
        },
      },
    );
  };

  return (
    <div className="backtest-datacheck" data-testid="backtest-datacheck">
      {coverage.isLoading && <span className="text-muted">{t('datacheck.checking')}</span>}
      {coverage.isError && <span className="text-muted">{t('datacheck.unavailable')}</span>}

      {plan !== undefined && (
        <>
          <span className="text-muted">
            {plan.note !== null
              ? t('datacheck.dataWithNote', { note: plan.note })
              : t('datacheck.dataNative', { interval: plan.requested_interval })}
          </span>{' '}
          {plan.gaps.length === 0 ? (
            <span className="text-green" data-testid="coverage-ok">
              {t('datacheck.fullCoverage')}
            </span>
          ) : (
            <span className="text-yellow" data-testid="coverage-gaps">
              {t('datacheck.missing', {
                count: plan.gaps.length,
                candles: plan.expected_candles.toLocaleString('en-US'),
                interval: plan.stored_interval,
                from: plan.gaps[0][0].slice(0, 10),
                to: plan.gaps[plan.gaps.length - 1][1].slice(0, 10),
              })}
            </span>
          )}

          {!plan.symbol_valid && (
            <span className="text-red"> · {plan.symbol_reason ?? t('datacheck.symbolNotTradeable')}</span>
          )}
          {plan.cap_violations.length > 0 && (
            <span className="text-red"> · {plan.cap_violations.join('; ')}</span>
          )}

          {plan.gaps.length > 0 && plan.actionable && jobId === null && (
            <button
              type="button"
              className="backtest-datacheck__backfill"
              disabled={createBackfill.isPending}
              onClick={handleBackfill}
              data-testid="backfill-button"
            >
              {createBackfill.isPending
                ? t('datacheck.queueing')
                : t('datacheck.backfillButton', {
                    interval: plan.stored_interval,
                    calls: plan.estimate.binance_calls,
                  })}
            </button>
          )}
          {createBackfill.isError && (
            <span className="text-red">
              {' '}
              {createBackfill.error instanceof Error ? createBackfill.error.message : t('datacheck.backfillFailed')}
            </span>
          )}
        </>
      )}

      {job !== undefined && (
        <span data-testid="backfill-progress">
          {ACTIVE.has(job.status) && (
            <span className="text-yellow">
              {t('datacheck.backfilling', {
                pct: job.progress_pct.toFixed(0),
                inserted: job.candles_inserted.toLocaleString('en-US'),
              })}
            </span>
          )}
          {job.status === 'completed' && (
            <span className="text-green">{t('datacheck.backfillComplete')}</span>
          )}
          {(job.status === 'failed' || job.status === 'cancelled') && (
            <span className="text-red">{t('datacheck.backfillTerminal', { status: job.status, error: job.error ?? '' })}</span>
          )}
        </span>
      )}
    </div>
  );
}
