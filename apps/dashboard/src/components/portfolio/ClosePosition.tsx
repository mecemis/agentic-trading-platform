import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '@/api/client';
import type { ClosePositionResult } from '@/api/client';
import { ConfirmDialog } from '@/components/ui';

interface ClosePositionProps {
  readonly strategyId: string;
  readonly symbol: string;
}

/** Close one paper position by hand, through the risk gate; pausing its strategy is the default. */
export function ClosePosition({ strategyId, symbol }: ClosePositionProps) {
  const { t } = useTranslation('trading');
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [pause, setPause] = useState(true);
  const [result, setResult] = useState<ClosePositionResult | null>(null);
  const close = useMutation({
    mutationFn: () => api.closePosition(strategyId, symbol, pause),
    onSuccess: (response) => {
      setResult(response);
      void queryClient.invalidateQueries();
    },
    onSettled: () => setOpen(false),
  });

  const approved = result?.verdict === 'approved';
  return (
    <span>
      <button type="button" className="tabs__tab" onClick={() => setOpen(true)} disabled={close.isPending}>
        {t('closePosition.button')}
      </button>
      <ConfirmDialog
        open={open}
        title={t('closePosition.title', { id: strategyId, symbol })}
        message={t('closePosition.message')}
        confirmLabel={t('closePosition.confirm')}
        variant="warning"
        loading={close.isPending}
        onConfirm={() => close.mutate()}
        onCancel={() => setOpen(false)}
      >
        <label className="text-xs">
          <input type="checkbox" checked={pause} onChange={(e) => setPause(e.target.checked)} />{' '}
          {t('closePosition.pause')}
        </label>
      </ConfirmDialog>
      {close.isError && (
        <span className="text-xs new-strategy__problems" role="alert">
          {close.error.message}
        </span>
      )}
      {result && !approved && (
        <span className="text-xs new-strategy__problems" role="alert">
          {t('closePosition.refused', { detail: result.detail ?? result.verdict })}
        </span>
      )}
      {approved && (
        <span className="text-xs" role="status">
          {result.paused ? t('closePosition.donePaused') : t('closePosition.done')}
        </span>
      )}
    </span>
  );
}
