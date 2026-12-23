import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/components/ui';
import { useToggleStrategy } from '@/hooks/useStrategies';

interface PauseStrategyProps {
  readonly strategyId: string;
  /** Active strategies offer Pause; paused ones offer Resume. */
  readonly active: boolean;
  /** In a table row: no block spacing, and a click here never reaches the row. */
  readonly inline?: boolean;
}

/** Pause or resume an approved strategy on paper; the gateway audits it. */
export function PauseStrategy({ strategyId, active, inline = false }: PauseStrategyProps) {
  const { t } = useTranslation('strategy');
  const toggle = useToggleStrategy(strategyId, active);
  const [open, setOpen] = useState(false);
  const [done, setDone] = useState<'pause' | 'resume' | null>(null);
  const key = active ? 'pause' : 'resume';

  const confirm = () =>
    toggle.mutate(undefined, {
      onSuccess: () => setDone(key),
      onSettled: () => setOpen(false),
    });

  return (
    <div className={inline ? 'promotion__inline' : 'promotion__retire'} onClick={(e) => e.stopPropagation()}>
      <button type="button" className="tabs__tab" onClick={() => setOpen(true)} disabled={toggle.isPending}>
        {t(`${key}.button`)}
      </button>
      <ConfirmDialog
        open={open}
        title={t(`${key}.title`, { id: strategyId })}
        message={t(`${key}.message`)}
        confirmLabel={t(`${key}.confirm`)}
        loading={toggle.isPending}
        onConfirm={confirm}
        onCancel={() => setOpen(false)}
      />
      {toggle.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {toggle.error.message}
        </p>
      )}
      {done && (
        <p className="text-xs" role="status">
          {t(`${done}.done`)}
        </p>
      )}
    </div>
  );
}
