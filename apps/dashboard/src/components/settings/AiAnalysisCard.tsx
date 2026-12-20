import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { StatusBadge } from '@/components/ui';
import { useResearchControl, useUpdateResearchControl } from '@/hooks/useSettings';
import { formatAiBackend } from '@/lib/aiBackend';

/**
 * Runtime AI-analysis source: on/off, backend (local ollama / anthropic /
 * openai-compatible / claude cli — whichever are configured) and
 * per-backend model. Applies server-side via research.control (audited),
 * takes effect within seconds — no restarts.
 */
export function AiAnalysisCard() {
  const { t } = useTranslation(['settings', 'common']);
  const controlQuery = useResearchControl();
  const update = useUpdateResearchControl();
  const control = controlQuery.data;

  // Pending picks (null = follow the server value). Applied on Save so a
  // backend+model change lands as ONE control update.
  const [pendingBackend, setPendingBackend] = useState<string | null>(null);
  const [pendingModel, setPendingModel] = useState<string | null>(null);

  const backend = pendingBackend ?? control?.backend ?? '';
  const backendInfo = control?.backends[backend];
  const models = backendInfo?.models ?? control?.allowed_models ?? [];
  const model =
    pendingModel ??
    (pendingBackend !== null && pendingBackend !== control?.backend
      ? (backendInfo?.default_model ?? '')
      : (control?.model ?? ''));
  const isDirty = control !== undefined && (backend !== control.backend || model !== control.model);

  const handleBackendChange = (next: string) => {
    setPendingBackend(next);
    setPendingModel(null); // model follows the new backend's default until picked
  };

  const handleSave = () => {
    update.mutate(
      { backend, model },
      {
        onSuccess: () => {
          setPendingBackend(null);
          setPendingModel(null);
        },
      },
    );
  };

  return (
    <div className="card settings-card" data-testid="ai-analysis-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('ai.title')}</span>
        {control !== undefined && (
          <StatusBadge
            status={control.enabled ? 'healthy' : 'suspended'}
            label={control.enabled ? t('ai.on') : t('ai.off')}
          />
        )}
      </div>

      {controlQuery.isLoading && <span className="text-sm text-muted">{t('common:states.loading')}</span>}
      {controlQuery.isError && (
        <span className="text-sm" style={{ color: 'var(--color-red)' }}>
          {controlQuery.error instanceof Error ? controlQuery.error.message : t('ai.failedToLoad')}
        </span>
      )}

      {control !== undefined && (
        <>
          <div className="settings-card__row">
            <label className="settings-card__label" htmlFor="ai-backend">
              {t('ai.source')}
            </label>
            <select
              id="ai-backend"
              className="settings-card__select font-mono"
              value={backend}
              disabled={update.isPending}
              onChange={(e) => handleBackendChange(e.target.value)}
            >
              {control.allowed_backends.map((b) => (
                <option key={b} value={b}>
                  {formatAiBackend(b)}
                </option>
              ))}
            </select>
            <span className="text-xs text-muted">{describeBackend(backend, t)}</span>
          </div>

          <div className="settings-card__row">
            <label className="settings-card__label" htmlFor="ai-model">
              {t('ai.model')}
            </label>
            <select
              id="ai-model"
              className="settings-card__select font-mono"
              value={model}
              disabled={update.isPending}
              onChange={(e) => setPendingModel(e.target.value)}
            >
              {models.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>

          <div className="settings-card__actions">
            <button
              type="button"
              className="settings-card__btn settings-card__btn--primary"
              disabled={!isDirty || update.isPending}
              onClick={handleSave}
            >
              {update.isPending ? t('ai.saving') : t('ai.apply')}
            </button>
            <button
              type="button"
              className="settings-card__btn"
              disabled={update.isPending}
              onClick={() => update.mutate({ enabled: !control.enabled })}
            >
              {control.enabled ? t('ai.turnOff') : t('ai.turnOn')}
            </button>
          </div>

          {update.isError && (
            <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
              {update.error instanceof Error ? update.error.message : t('ai.updateFailed')}
            </p>
          )}

          <p className="text-xs text-muted">{t('ai.note')}</p>
        </>
      )}
    </div>
  );
}

function describeBackend(backend: string, t: TFunction<'settings'>): string {
  switch (backend) {
    case 'ollama':
      return t('ai.backendOllama');
    case 'cli':
      return t('ai.backendCli');
    case 'codex':
      return t('ai.backendCodex');
    case 'anthropic':
      return t('ai.backendAnthropic');
    case 'openai':
      return t('ai.backendOpenai');
    default:
      // Any other name is a source the operator added in the AI sources card.
      return backend === '' ? '' : t('sources.backendCustom');
  }
}
