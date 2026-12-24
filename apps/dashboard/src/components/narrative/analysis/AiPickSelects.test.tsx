import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { AiPickSelects, resolvePick } from './AiPickSelects';
import type { AnalysisBackends } from '@/types/narrative';
import i18n from '@/i18n';

// The job behind the window runs on codex · c2 (its own pick in Settings).
const backends: AnalysisBackends = {
  backends: ['ollama', 'codex'],
  default: 'codex',
  default_model: 'c2',
  models: { ollama: ['q'], codex: ['c1', 'c2'] },
  available: true,
};

function renderSelects(props: Partial<Parameters<typeof AiPickSelects>[0]> = {}) {
  const onBackendChange = vi.fn();
  const onModelChange = vi.fn();
  render(
    <AiPickSelects
      backends={backends}
      backend={undefined}
      onBackendChange={onBackendChange}
      model={undefined}
      onModelChange={onModelChange}
      {...props}
    />,
  );
  return { onBackendChange, onModelChange };
}

describe('AiPickSelects', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  test("an untouched window shows the job's own source and model as the default", () => {
    renderSelects();

    const source = screen.getByTestId('ai-source-select') as HTMLSelectElement;
    expect(source.value).toBe('codex');
    expect(source.selectedOptions[0].textContent).toBe('codex (default)');
    const model = screen.getByTestId('ai-model-select') as HTMLSelectElement;
    expect(model.value).toBe('');
    expect(model.selectedOptions[0].textContent).toBe('c2 (default)');
  });

  test('picking a model reports it', () => {
    const { onModelChange } = renderSelects();

    fireEvent.change(screen.getByTestId('ai-model-select'), { target: { value: 'c1' } });

    expect(onModelChange).toHaveBeenCalledWith('c1');
  });

  test("another source's default model is not named after the job's", () => {
    renderSelects({
      backends: { ...backends, models: { ...backends.models, ollama: ['q', 'q2'] } },
      backend: 'ollama',
    });

    const model = screen.getByTestId('ai-model-select') as HTMLSelectElement;
    expect(model.selectedOptions[0].textContent).toBe('default model');
    expect([...model.options].map((o) => o.value)).toEqual(['', 'q', 'q2']);
  });

  test('a source with a single model offers no model choice', () => {
    renderSelects({ backend: 'ollama' });

    expect(screen.queryByTestId('ai-model-select')).toBeNull();
  });

  test('the choices are disabled while a run is busy', () => {
    renderSelects({ disabled: true });

    expect(screen.getByTestId('ai-source-select')).toBeDisabled();
    expect(screen.getByTestId('ai-model-select')).toBeDisabled();
  });
});

describe('resolvePick', () => {
  test('an untouched window sends nothing, so the job decides', () => {
    expect(resolvePick(backends, undefined, undefined)).toEqual({ backend: undefined, model: undefined });
  });

  test('a model picked without touching the source is sent with the source it belongs to', () => {
    expect(resolvePick(backends, undefined, 'c1')).toEqual({ backend: 'codex', model: 'c1' });
  });

  test('a picked source is sent as it is', () => {
    expect(resolvePick(backends, 'ollama', undefined)).toEqual({ backend: 'ollama', model: undefined });
  });
});
