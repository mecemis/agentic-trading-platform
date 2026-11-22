import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { ConfirmDialog, StatusBadge } from '@/components/ui';
import {
  useDisableSymbol,
  useEnableSymbol,
  useRiskGuards,
  useSetMaintenanceMode,
  useSetRiskMultiplier,
} from '@/hooks/useSettings';
import { isLiveRiskState, type TradingEnvironment } from '@/types/settings';

type PendingAction =
  | { readonly kind: 'maintenance'; readonly active: boolean }
  | { readonly kind: 'multiplier'; readonly value: number }
  | { readonly kind: 'disable-symbol'; readonly symbol: string }
  | { readonly kind: 'enable-symbol'; readonly symbol: string };

/**
 * Live risk-engine guards (all audited admin actions): maintenance mode,
 * global risk multiplier, per-symbol trading disable. Every change goes
 * through a confirm dialog — these gate real intents.
 */
export function TradingGuardsCard() {
  const { t } = useTranslation(['settings', 'common']);
  const [environment, setEnvironment] = useState<TradingEnvironment>('paper');
  const [multiplierInput, setMultiplierInput] = useState('');
  const [symbolInput, setSymbolInput] = useState('');
  const [pending, setPending] = useState<PendingAction | null>(null);

  const guards = useRiskGuards(environment);
  const setMaintenance = useSetMaintenanceMode();
  const setMultiplier = useSetRiskMultiplier();
  const disableSymbol = useDisableSymbol();
  const enableSymbol = useEnableSymbol();

  const risk = guards.data !== undefined && isLiveRiskState(guards.data.risk_state) ? guards.data.risk_state : null;
  const busy = setMaintenance.isPending || setMultiplier.isPending || disableSymbol.isPending || enableSymbol.isPending;
  const mutationError = [setMaintenance, setMultiplier, disableSymbol, enableSymbol]
    .map((m) => (m.isError && m.error instanceof Error ? m.error.message : null))
    .find((msg) => msg !== null);

  const confirmPending = () => {
    if (pending === null) return;
    const done = { onSettled: () => setPending(null) };
    if (pending.kind === 'maintenance') setMaintenance.mutate([pending.active, environment], done);
    if (pending.kind === 'multiplier') setMultiplier.mutate([pending.value, environment], done);
    if (pending.kind === 'disable-symbol') disableSymbol.mutate([pending.symbol, environment], done);
    if (pending.kind === 'enable-symbol') enableSymbol.mutate([pending.symbol, environment], done);
  };

  const parsedMultiplier = Number.parseFloat(multiplierInput);
  const multiplierValid = Number.isFinite(parsedMultiplier) && parsedMultiplier >= 0 && parsedMultiplier <= 2;

  return (
    <div className="card settings-card" data-testid="trading-guards-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('guards.title')}</span>
        <select
          className="settings-card__select"
          value={environment}
          onChange={(e) => setEnvironment(e.target.value as TradingEnvironment)}
          aria-label={t('guards.ariaEnvironment')}
        >
          <option value="paper">paper</option>
          <option value="live">live</option>
        </select>
        {risk !== null && risk.kill_switch_active && (
          <StatusBadge status="critical" label={t('guards.killSwitchActive')} />
        )}
      </div>

      {guards.isLoading && <span className="text-sm text-muted">{t('common:states.loading')}</span>}
      {(guards.isError || (guards.data !== undefined && risk === null)) && (
        <span className="text-sm" style={{ color: 'var(--color-red)' }}>
          {t('guards.stateUnavailable')}
        </span>
      )}

      {risk !== null && (
        <>
          <div className="settings-card__row">
            <span className="settings-card__label">{t('guards.maintenance')}</span>
            <StatusBadge
              status={risk.maintenance_mode ? 'degraded' : 'healthy'}
              label={risk.maintenance_mode ? t('guards.maintenanceActive') : t('guards.maintenanceOff')}
            />
            <button
              type="button"
              className="settings-card__btn"
              disabled={busy}
              onClick={() => setPending({ kind: 'maintenance', active: !risk.maintenance_mode })}
            >
              {risk.maintenance_mode ? t('guards.exitMaintenance') : t('guards.enterMaintenance')}
            </button>
          </div>

          <div className="settings-card__row">
            <span className="settings-card__label">{t('guards.riskMultiplier')}</span>
            <span className="font-mono">{risk.global_risk_multiplier.toFixed(2)}×</span>
            <input
              type="number"
              className="settings-card__input font-mono"
              min={0}
              max={2}
              step={0.05}
              placeholder="0.00–2.00"
              value={multiplierInput}
              onChange={(e) => setMultiplierInput(e.target.value)}
              aria-label={t('guards.ariaNewMultiplier')}
            />
            <button
              type="button"
              className="settings-card__btn"
              disabled={busy || !multiplierValid}
              onClick={() => setPending({ kind: 'multiplier', value: parsedMultiplier })}
            >
              {t('guards.set')}
            </button>
          </div>

          <div className="settings-card__row settings-card__row--top">
            <span className="settings-card__label">{t('guards.disabledSymbols')}</span>
            <div className="settings-card__symbols">
              {risk.disabled_symbols.length === 0 && <span className="text-xs text-muted">{t('guards.none')}</span>}
              {risk.disabled_symbols.map((symbol) => (
                <span key={symbol} className="settings-card__symbol font-mono">
                  {symbol}
                  <button
                    type="button"
                    className="settings-card__symbol-btn"
                    disabled={busy}
                    title={t('guards.reenableSymbol', { symbol })}
                    onClick={() => setPending({ kind: 'enable-symbol', symbol })}
                  >
                    ✕
                  </button>
                </span>
              ))}
              <input
                type="text"
                className="settings-card__input font-mono"
                placeholder="BTC-USDT"
                value={symbolInput}
                onChange={(e) => setSymbolInput(e.target.value.toUpperCase())}
                aria-label={t('guards.ariaSymbolToDisable')}
              />
              <button
                type="button"
                className="settings-card__btn"
                disabled={busy || symbolInput.trim() === ''}
                onClick={() => setPending({ kind: 'disable-symbol', symbol: symbolInput.trim() })}
              >
                {t('guards.disable')}
              </button>
            </div>
          </div>
        </>
      )}

      {mutationError !== undefined && mutationError !== null && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {mutationError}
        </p>
      )}

      <p className="text-xs text-muted">{t('guards.note')}</p>

      <ConfirmDialog
        open={pending !== null}
        title={pendingTitle(pending, t)}
        message={pendingMessage(pending, environment, t)}
        variant={environment === 'live' ? 'danger' : 'warning'}
        confirmLabel={t('common:actions.confirm')}
        loading={busy}
        onConfirm={confirmPending}
        onCancel={() => setPending(null)}
      />
    </div>
  );
}

function pendingTitle(pending: PendingAction | null, t: TFunction<'settings'>): string {
  if (pending === null) return '';
  switch (pending.kind) {
    case 'maintenance':
      return pending.active ? t('guards.confirmEnterMaintenanceTitle') : t('guards.confirmExitMaintenanceTitle');
    case 'multiplier':
      return t('guards.confirmMultiplierTitle');
    case 'disable-symbol':
      return t('guards.confirmDisableTitle', { symbol: pending.symbol });
    case 'enable-symbol':
      return t('guards.confirmEnableTitle', { symbol: pending.symbol });
  }
}

function pendingMessage(pending: PendingAction | null, environment: TradingEnvironment, t: TFunction<'settings'>): string {
  if (pending === null) return '';
  switch (pending.kind) {
    case 'maintenance':
      return pending.active
        ? t('guards.confirmEnterMaintenanceMsg', { environment })
        : t('guards.confirmExitMaintenanceMsg', { environment });
    case 'multiplier':
      return t('guards.confirmMultiplierMsg', { environment, value: pending.value.toFixed(2) });
    case 'disable-symbol':
      return t('guards.confirmDisableMsg', { environment, symbol: pending.symbol });
    case 'enable-symbol':
      return t('guards.confirmEnableMsg', { environment, symbol: pending.symbol });
  }
}
