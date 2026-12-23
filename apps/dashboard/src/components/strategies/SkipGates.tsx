import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/components/ui';
import { useSkipGates } from '@/hooks/useStrategies';

const NOTE_MAX = 500;

/** Start a strategy on paper without the promotion gates, after a confirmation; it is marked as such. */
export function SkipGates({ strategyId }: { readonly strategyId: string }) {
  const { t } = useTranslation('strategy');
  const skip = useSkipGates(strategyId);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const [done, setDone] = useState(false);

  const confirm = () =>
    skip.mutate(note.trim() === '' ? undefined : note.trim(), {
      onSuccess: () => setDone(true),
      onSettled: () => setOpen(false),
    });

  return (
    <div className="promotion__skip">
      <button type="button" className="tabs__tab" onClick={() => setOpen(true)} disabled={skip.isPending}>
        {t('skip.button')}
      </button>
      <ConfirmDialog
        open={open}
        title={t('skip.title', { id: strategyId })}
        message={t('skip.message')}
        confirmLabel={t('skip.confirm')}
        variant="warning"
        loading={skip.isPending}
        onConfirm={confirm}
        onCancel={() => setOpen(false)}
      >
        <label className="backtest-field">
          <span>{t('skip.note')}</span>
          <input
            aria-label={t('skip.note')}
            value={note}
            maxLength={NOTE_MAX}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
      </ConfirmDialog>
      {skip.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {skip.error.message}
        </p>
      )}
      {done && (
        <p className="text-xs" role="status">
          {t('skip.done')}
        </p>
      )}
    </div>
  );
}
