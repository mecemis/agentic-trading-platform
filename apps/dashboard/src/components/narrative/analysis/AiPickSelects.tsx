import { useTranslation } from 'react-i18next';
import type { AnalysisBackends } from '@/types/narrative';
import { formatAiBackend } from '@/lib/aiBackend';

/** A window's one-off AI choice. Both undefined = the job's own pick decides. */
export interface AiPick {
  readonly backend: string | undefined;
  readonly model: string | undefined;
}

/**
 * What a window sends for a pick. A model picked without touching the source
 * belongs to the source shown as the default, and goes with it: the service
 * only honours a model named together with its source.
 */
export function resolvePick(
  backends: AnalysisBackends | undefined,
  backend: string | undefined,
  model: string | undefined,
): AiPick {
  return { backend: backend ?? (model !== undefined ? backends?.default : undefined), model };
}

interface Props {
  readonly backends: AnalysisBackends | undefined;
  /** The source picked in this window; undefined shows the job's own. */
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  /** The model picked in this window; undefined is the source's default. */
  readonly model: string | undefined;
  readonly onModelChange: (model: string | undefined) => void;
  readonly disabled?: boolean;
  readonly className?: string;
}

/**
 * The source and model dropdowns every AI window shares. They start from the
 * job's own pick in Settings, so what they show is what runs.
 */
export function AiPickSelects({
  backends,
  backend,
  onBackendChange,
  model,
  onModelChange,
  disabled = false,
  className = 'nrv-an__source text-xs font-mono',
}: Props) {
  const { t } = useTranslation();
  if (backends === undefined || backends.backends.length === 0) return null;
  const active = backend ?? backends.default;
  const models = backends.models?.[active] ?? [];
  const defaultModel = active === backends.default ? backends.default_model : null;
  return (
    <>
      <select
        className={className}
        value={active}
        onChange={(e) => onBackendChange(e.target.value)}
        disabled={disabled}
        data-testid="ai-source-select"
        aria-label={t('aiShell.ariaBackend')}
      >
        {backends.backends.map((b) => (
          <option key={b} value={b}>
            {b === backends.default ? t('aiShell.defaultSuffix', { backend: formatAiBackend(b) }) : formatAiBackend(b)}
          </option>
        ))}
      </select>
      {models.length > 1 && (
        <select
          className={className}
          value={model ?? ''}
          onChange={(e) => onModelChange(e.target.value || undefined)}
          disabled={disabled}
          data-testid="ai-model-select"
          aria-label={t('aiShell.ariaModel')}
        >
          <option value="">
            {defaultModel ? t('aiShell.modelDefaultNamed', { model: defaultModel }) : t('aiShell.modelDefault')}
          </option>
          {models.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
      )}
    </>
  );
}
