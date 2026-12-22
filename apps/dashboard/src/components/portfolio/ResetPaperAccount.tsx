import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { AdminActionResponse } from '@/types/settings';
import { ConfirmDialog } from '@/components/ui';
import { useResetPaper } from '@/hooks/useResetPaper';

const CONFIRM_WORD = 'reset';
/** Steps of ``POST /admin/reset-paper``, in the order the gateway runs them. */
const STEPS = ['strategies', 'paper_execution', 'portfolio_state', 'risk_engine', 'strategy_runner'] as const;

function failedSteps(details: Record<string, unknown>): string[] {
  return STEPS.filter((step) => {
    const result = details[step];
    return typeof result === 'object' && result !== null && 'error' in result;
  });
}

/** Start the paper account over at 100,000, after "reset" is typed; the gateway audits it. */
export function ResetPaperAccount() {
  const { t } = useTranslation('trading');
  const reset = useResetPaper();
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<AdminActionResponse | null>(null);

  const confirm = () =>
    reset.mutate(undefined, {
      onSuccess: (response) => setResult(response),
      onSettled: () => setOpen(false),
    });

  const paused = (result?.details.paused_strategies as string[] | undefined) ?? [];
  const failed = result ? failedSteps(result.details) : [];

  return (
    <div className="promotion__retire">
      <button type="button" className="tabs__tab" onClick={() => setOpen(true)} disabled={reset.isPending}>
        {t('resetPaper.button')}
      </button>
      <ConfirmDialog
        open={open}
        title={t('resetPaper.title')}
        message={t('resetPaper.message')}
        confirmLabel={t('resetPaper.confirm')}
        variant="danger"
        requireTypedConfirmation={CONFIRM_WORD}
        loading={reset.isPending}
        onConfirm={confirm}
        onCancel={() => setOpen(false)}
      />
      {reset.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {reset.error.message}
        </p>
      )}
      {failed.length > 0 && (
        <p className="text-xs new-strategy__problems" role="alert">
          {t('resetPaper.failed', { steps: failed.join(', ') })}
        </p>
      )}
      {result && failed.length === 0 && (
        <p className="text-xs" role="status">
          {t('resetPaper.done')}{' '}
          {paused.length > 0 ? t('resetPaper.paused', { ids: paused.join(', ') }) : t('resetPaper.pausedNone')}
        </p>
      )}
    </div>
  );
}
