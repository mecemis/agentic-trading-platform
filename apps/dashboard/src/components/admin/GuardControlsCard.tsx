import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog, StatusBadge } from '@/components/ui';
import { useActivateKillSwitch, useDeactivateKillSwitch, useSetMaintenanceMode } from '@/hooks/useSettings';
import type { RiskStateDto } from '@/types/risk';

type PendingAction = 'kill-on' | 'kill-off' | 'maintenance';

interface GuardControlsCardProps {
  readonly environment: string;
  readonly state: RiskStateDto | null;
  /** Why the state could not be read; the controls are withheld meanwhile. */
  readonly error: string | null;
}

/**
 * Kill switch and maintenance mode for one environment, both audited admin
 * actions behind a confirm dialog. Activating the kill switch takes a reason
 * and the typed confirmation.
 */
export function GuardControlsCard({ environment, state, error }: GuardControlsCardProps) {
  const { t } = useTranslation('ops');
  const reasonId = useId();
  const [pending, setPending] = useState<PendingAction | null>(null);
  const [reason, setReason] = useState('');

  const activate = useActivateKillSwitch();
  const deactivate = useDeactivateKillSwitch();
  const maintenance = useSetMaintenanceMode();
  const busy = activate.isPending || deactivate.isPending || maintenance.isPending;
  const mutationError = [activate, deactivate, maintenance]
    .map((m) => (m.isError && m.error instanceof Error ? m.error.message : null))
    .find((msg) => msg !== null);

  const open = (action: PendingAction) => {
    setReason('');
    setPending(action);
  };
  const close = () => setPending(null);
  const done = { onSettled: close };

  return (
    <div className="card">
      <span className="admin-card__title text-sm font-semibold text-secondary">{t('admin.systemControls')}</span>

      {error !== null && (
        <p className="admin-error text-sm" role="alert">
          {t('admin.stateUnavailable', { error })}
        </p>
      )}

      {state !== null && (
        <>
          <div className="flex gap-3">
            <button
              type="button"
              className="admin-action admin-action--danger"
              disabled={busy}
              onClick={() => open(state.kill_switch_active ? 'kill-off' : 'kill-on')}
            >
              {state.kill_switch_active ? t('admin.deactivateKillSwitch') : t('admin.activateKillSwitch')}
            </button>
            <button
              type="button"
              className="admin-action admin-action--warning"
              disabled={busy}
              onClick={() => open('maintenance')}
            >
              {state.maintenance_mode ? t('admin.exitMaintenance') : t('admin.enterMaintenance')}
            </button>
          </div>

          <div className="admin-status flex gap-4">
            <div className="flex items-center gap-2">
              <span className="text-xs text-muted">{t('admin.killSwitchLabel')}</span>
              <StatusBadge
                status={state.kill_switch_active ? 'critical' : 'healthy'}
                label={state.kill_switch_active ? t('admin.engaged') : t('admin.off')}
              />
              {state.kill_switch_active && state.kill_switch_reason && (
                <span className="text-xs text-secondary">
                  {t('admin.killSwitchReason', { reason: state.kill_switch_reason })}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <span className="text-xs text-muted">{t('admin.maintenanceLabel')}</span>
              <StatusBadge
                status={state.maintenance_mode ? 'degraded' : 'healthy'}
                label={state.maintenance_mode ? t('admin.on') : t('admin.off')}
              />
            </div>
          </div>

          <ConfirmDialog
            open={pending === 'kill-on'}
            title={t('admin.activateKillSwitch')}
            message={t('admin.confirmKillActivateMsg', { environment })}
            confirmLabel={t('admin.activateKillSwitch')}
            variant="danger"
            requireTypedConfirmation="KILL"
            confirmDisabled={reason.trim() === ''}
            loading={busy}
            onConfirm={() => activate.mutate([reason.trim(), environment], done)}
            onCancel={close}
          >
            <div className="admin-reason">
              <label className="confirm-dialog__typed-label" htmlFor={reasonId}>
                {t('admin.killReason')}
              </label>
              <input
                id={reasonId}
                className="confirm-dialog__input"
                type="text"
                value={reason}
                placeholder={t('admin.killReasonPlaceholder')}
                onChange={(e) => setReason(e.target.value)}
                disabled={busy}
                autoComplete="off"
              />
            </div>
          </ConfirmDialog>

          <ConfirmDialog
            open={pending === 'kill-off'}
            title={t('admin.deactivateKillSwitch')}
            message={t('admin.confirmKillDeactivateMsg', { environment })}
            confirmLabel={t('admin.confirmDeactivate')}
            variant="danger"
            loading={busy}
            onConfirm={() => deactivate.mutate([environment], done)}
            onCancel={close}
          />

          <ConfirmDialog
            open={pending === 'maintenance'}
            title={
              state.maintenance_mode ? t('admin.confirmExitMaintenanceTitle') : t('admin.confirmEnterMaintenanceTitle')
            }
            message={
              state.maintenance_mode
                ? t('admin.confirmExitMaintenanceMsg', { environment })
                : t('admin.confirmEnterMaintenanceMsg', { environment })
            }
            confirmLabel={state.maintenance_mode ? t('admin.exitMaintenance') : t('admin.enterMaintenance')}
            variant="warning"
            loading={busy}
            onConfirm={() => maintenance.mutate([!state.maintenance_mode, environment], done)}
            onCancel={close}
          />
        </>
      )}

      {mutationError !== undefined && mutationError !== null && (
        <p className="admin-error admin-error--action text-xs" role="alert">
          {mutationError}
        </p>
      )}
    </div>
  );
}
