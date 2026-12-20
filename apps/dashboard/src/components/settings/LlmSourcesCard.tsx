import { useState } from 'react';
import type { FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import type { LlmSource, LlmSourceOutputMode } from '@/api/client';
import { useDeleteLlmSource, useLlmSources, useSaveLlmSource } from '@/hooks/useSettings';

const DEFAULT_KEY_PREFIX = 'LLM_KEY_';

interface Draft {
  readonly name: string;
  readonly baseUrl: string;
  readonly models: string;
  readonly output: LlmSourceOutputMode;
}

const EMPTY_DRAFT: Draft = { name: '', baseUrl: '', models: '', output: 'json_schema' };

function keyEnvFor(prefix: string, name: string): string {
  return `${prefix}${name.toUpperCase().replace(/-/g, '_')}`;
}

function parseModels(text: string): string[] {
  return text
    .split(',')
    .map((m) => m.trim())
    .filter((m) => m.length > 0);
}

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

/**
 * Operator-added AI sources: any OpenAI-compatible API (OpenRouter, Groq,
 * vLLM, LM Studio…). Only HTTP APIs: a command-line tool cannot be added from
 * here. The key is never typed in the dashboard; the research service reads it
 * from LLM_KEY_<NAME> in its own environment.
 */
export function LlmSourcesCard() {
  const { t } = useTranslation(['settings', 'common']);
  const sourcesQuery = useLlmSources();
  const save = useSaveLlmSource();
  const remove = useDeleteLlmSource();
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [editing, setEditing] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const prefix = sourcesQuery.data?.key_env_prefix ?? DEFAULT_KEY_PREFIX;
  const sources = sourcesQuery.data?.sources ?? [];
  const busy = save.isPending || remove.isPending;
  const canSave = draft.name.trim() !== '' && draft.baseUrl.trim() !== '' && parseModels(draft.models).length > 0;

  const update = (patch: Partial<Draft>) => setDraft((current) => ({ ...current, ...patch }));

  const startEdit = (source: LlmSource) => {
    setEditing(source.name);
    setConfirming(null);
    setDraft({
      name: source.name,
      baseUrl: source.base_url,
      models: source.models.join(', '),
      output: source.structured_output,
    });
  };

  const reset = () => {
    setEditing(null);
    setDraft(EMPTY_DRAFT);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const name = draft.name.trim();
    save.mutate([name, { base_url: draft.baseUrl.trim(), models: parseModels(draft.models), structured_output: draft.output }], {
      onSuccess: reset,
    });
  };

  return (
    <div className="card settings-card" data-testid="llm-sources-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('sources.title')}</span>
      </div>
      <p className="text-xs text-muted">{t('sources.intro', { prefix })}</p>

      {sourcesQuery.isLoading && <span className="text-sm text-muted">{t('common:states.loading')}</span>}
      {sourcesQuery.isError && (
        <span className="text-sm" style={{ color: 'var(--color-red)' }}>
          {errorText(sourcesQuery.error, t('sources.failedToLoad'))}
        </span>
      )}
      {sourcesQuery.isSuccess && sources.length === 0 && (
        <span className="text-sm text-muted">{t('sources.empty')}</span>
      )}

      {sources.length > 0 && (
        <ul className="llm-sources__list">
          {sources.map((source) => (
            <li key={source.name} className="llm-sources__item" data-testid={`llm-source-${source.name}`}>
              <div className="llm-sources__main">
                <span className="font-mono text-sm">{source.name}</span>
                <span className="font-mono text-xs text-muted">{source.base_url}</span>
                <span className="text-xs text-secondary">{source.models.join(', ')}</span>
                <span className={`text-xs ${source.key_set ? 'llm-sources__key--set' : 'text-muted'}`}>
                  {source.key_set
                    ? t('sources.keySet', { env: source.key_env })
                    : t('sources.keyMissing', { env: source.key_env })}
                </span>
              </div>
              <div className="llm-sources__actions">
                <button type="button" className="settings-card__btn" disabled={busy} onClick={() => startEdit(source)}>
                  {t('sources.edit')}
                </button>
                {confirming === source.name ? (
                  <button
                    type="button"
                    className="settings-card__btn llm-sources__btn--danger"
                    disabled={busy}
                    onClick={() => remove.mutate([source.name], { onSettled: () => setConfirming(null) })}
                  >
                    {t('sources.confirmDelete')}
                  </button>
                ) : (
                  <button
                    type="button"
                    className="settings-card__btn"
                    disabled={busy}
                    onClick={() => setConfirming(source.name)}
                  >
                    {t('sources.delete')}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      <form className="llm-sources__form" onSubmit={handleSubmit}>
        <div className="settings-card__row">
          <label className="settings-card__label" htmlFor="llm-source-name">
            {t('sources.name')}
          </label>
          <input
            id="llm-source-name"
            className="settings-card__input font-mono"
            value={draft.name}
            disabled={editing !== null || busy}
            placeholder="groq"
            onChange={(e) => update({ name: e.target.value.trim().toLowerCase() })}
          />
          {draft.name !== '' && (
            <span className="text-xs text-muted" data-testid="llm-source-key-hint">
              {t('sources.keyHint', { env: keyEnvFor(prefix, draft.name) })}
            </span>
          )}
        </div>
        <div className="settings-card__row">
          <label className="settings-card__label" htmlFor="llm-source-url">
            {t('sources.baseUrl')}
          </label>
          <input
            id="llm-source-url"
            className="settings-card__input llm-sources__input--wide font-mono"
            value={draft.baseUrl}
            disabled={busy}
            placeholder="https://api.groq.com/openai/v1"
            onChange={(e) => update({ baseUrl: e.target.value })}
          />
        </div>
        <div className="settings-card__row">
          <label className="settings-card__label" htmlFor="llm-source-models">
            {t('sources.models')}
          </label>
          <input
            id="llm-source-models"
            className="settings-card__input llm-sources__input--wide font-mono"
            value={draft.models}
            disabled={busy}
            placeholder="llama-3.3-70b-versatile, qwen-qwq-32b"
            onChange={(e) => update({ models: e.target.value })}
          />
        </div>
        <div className="settings-card__row">
          <label className="settings-card__label" htmlFor="llm-source-output">
            {t('sources.output')}
          </label>
          <select
            id="llm-source-output"
            className="settings-card__select font-mono"
            value={draft.output}
            disabled={busy}
            onChange={(e) => update({ output: e.target.value === 'prompt' ? 'prompt' : 'json_schema' })}
          >
            <option value="json_schema">json_schema</option>
            <option value="prompt">prompt</option>
          </select>
          <span className="text-xs text-muted">{t('sources.outputHint')}</span>
        </div>
        <div className="settings-card__actions">
          <button type="submit" className="settings-card__btn settings-card__btn--primary" disabled={!canSave || busy}>
            {save.isPending ? t('sources.saving') : t('sources.save')}
          </button>
          {editing !== null && (
            <button type="button" className="settings-card__btn" disabled={busy} onClick={reset}>
              {t('sources.cancel')}
            </button>
          )}
        </div>
      </form>

      {(save.isError || remove.isError) && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {errorText(save.error ?? remove.error, t('sources.updateFailed'))}
        </p>
      )}
    </div>
  );
}
