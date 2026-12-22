import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/components/ui';
import { useRetireStrategy } from '@/hooks/useStrategies';

interface RetireStrategyProps {
  readonly strategyId: string;
}

/** Retire a strategy for good, after its id is typed; the gateway audits it. */
export function RetireStrategy({ strategyId }: RetireStrategyProps) {
  const { t } = useTranslation('strategy');
  const retire = useRetireStrategy(strategyId);
  const [open, setOpen] = useState(false);
  const [done, setDone] = useState(false);

  const confirm = () =>
    retire.mutate(undefined, {
      onSuccess: () => setDone(true),
      onSettled: () => setOpen(false),
    });

  return (
    <div className="promotion__retire">
      <button type="button" className="tabs__tab" onClick={() => setOpen(true)} disabled={retire.isPending}>
        {t('retire.button')}
      </button>
      <ConfirmDialog
        open={open}
        title={t('retire.title', { id: strategyId })}
        message={t('retire.message')}
        confirmLabel={t('retire.confirm')}
        variant="danger"
        requireTypedConfirmation={strategyId}
        loading={retire.isPending}
        onConfirm={confirm}
        onCancel={() => setOpen(false)}
      />
      {retire.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {retire.error.message}
        </p>
      )}
      {done && (
        <p className="text-xs" role="status">
          {t('retire.done')}
        </p>
      )}
    </div>
  );
}
