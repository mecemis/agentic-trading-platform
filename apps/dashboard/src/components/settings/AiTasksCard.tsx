import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { AiTaskRow, ResearchControl } from '@/api/client';
import { useAiTasks, useResearchControl, useSetAiTask } from '@/hooks/useSettings';
import { formatAiBackend } from '@/lib/aiBackend';

/** Value of the source picker that means "follow the general choice". */
const GENERAL = '';

/**
 * The source and model each AI job runs on: news labelling, each analysis,
 * strategy drafts and the advisor. A job left on "General" follows the
 * general AI card above. Saved per row, server-side (research.task_llm),
 * audited; the next call of that job uses it — no restart.
 */
export function AiTasksCard() {
  const { t } = useTranslation(['settings', 'common']);
  const tasksQuery = useAiTasks();
  const controlQuery = useResearchControl();
  const control = controlQuery.data;
  const tasks = tasksQuery.data?.tasks;
  const failed = tasksQuery.error ?? controlQuery.error;

  return (
    <div className="card settings-card settings-card--wide" data-testid="ai-tasks-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('tasks.title')}</span>
      </div>

      {(tasksQuery.isLoading || controlQuery.isLoading) && (
        <span className="text-sm text-muted">{t('common:states.loading')}</span>
      )}
      {failed && (
        <span className="text-sm" style={{ color: 'var(--color-red)' }}>
          {failed instanceof Error ? failed.message : t('tasks.failedToLoad')}
        </span>
      )}

      {tasks !== undefined && control !== undefined && (
        <div className="ai-tasks">
          {tasks.map((row) => (
            <AiTaskEditor key={row.task} row={row} control={control} />
          ))}
        </div>
      )}

      <p className="text-xs text-muted">{t('tasks.note')}</p>
    </div>
  );
}

interface AiTaskEditorProps {
  row: AiTaskRow;
  control: ResearchControl;
}

function AiTaskEditor({ row, control }: AiTaskEditorProps) {
  const { t } = useTranslation('settings');
  const save = useSetAiTask();
  // Pending picks (null = follow the saved value), applied together on Save.
  const [pendingBackend, setPendingBackend] = useState<string | null>(null);
  const [pendingModel, setPendingModel] = useState<string | null>(null);

  const saved = row.backend ?? GENERAL;
  const backend = pendingBackend ?? saved;
  const isGeneral = backend === GENERAL;
  const info = isGeneral ? undefined : control.backends[backend];
  const models = isGeneral ? [control.model] : (info?.models ?? []);
  const model = isGeneral
    ? control.model
    : (pendingModel ?? (backend === row.backend && row.model !== null ? row.model : (info?.default_model ?? '')));
  const isDirty = backend !== saved || (!isGeneral && model !== row.model);
  const id = `ai-task-${row.task}`;

  const handleBackendChange = (next: string) => {
    setPendingBackend(next);
    setPendingModel(null); // the model follows the new source's default until picked
  };

  const handleSave = () => {
    save.mutate(
      { task: row.task, backend: isGeneral ? null : backend, model: isGeneral ? null : model },
      {
        onSuccess: () => {
          setPendingBackend(null);
          setPendingModel(null);
        },
      },
    );
  };

  return (
    <div className="ai-tasks__row" data-testid={id}>
      <div className="ai-tasks__job">
        <span className="text-sm">{t(`tasks.job.${row.task}`)}</span>
        <span className="text-xs text-muted">{t(`tasks.hint.${row.task}`)}</span>
      </div>
      <select
        aria-label={t('tasks.source')}
        className="settings-card__select font-mono"
        value={backend}
        disabled={save.isPending}
        onChange={(e) => handleBackendChange(e.target.value)}
      >
        <option value={GENERAL}>
          {t('tasks.general', { backend: formatAiBackend(control.backend), model: control.model })}
        </option>
        {control.allowed_backends.map((b) => (
          <option key={b} value={b}>
            {formatAiBackend(b)}
          </option>
        ))}
      </select>
      <select
        aria-label={t('tasks.model')}
        className="settings-card__select font-mono"
        value={model}
        disabled={isGeneral || save.isPending}
        onChange={(e) => setPendingModel(e.target.value)}
      >
        {models.map((m) => (
          <option key={m} value={m}>
            {m}
          </option>
        ))}
      </select>
      <button
        type="button"
        className="settings-card__btn settings-card__btn--primary"
        disabled={!isDirty || save.isPending}
        onClick={handleSave}
      >
        {save.isPending ? t('tasks.saving') : t('tasks.save')}
      </button>
      {save.isError && (
        <p className="text-xs ai-tasks__error" role="alert">
          {save.error instanceof Error ? save.error.message : t('tasks.saveFailed')}
        </p>
      )}
    </div>
  );
}
