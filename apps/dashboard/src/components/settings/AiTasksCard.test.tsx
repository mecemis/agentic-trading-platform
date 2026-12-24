import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { AiTasksCard } from './AiTasksCard';
import type { AiTasksResponse, ResearchControl } from '@/api/client';
import i18n from '@/i18n';

vi.mock('@/api/client', () => ({
  api: {
    getAiTasks: vi.fn(),
    setAiTask: vi.fn(),
    getResearchControl: vi.fn(),
  },
}));

import { api } from '@/api/client';

const control: ResearchControl = {
  enabled: true,
  backend: 'codex',
  model: 'gpt-5.5',
  allowed_models: ['gpt-5.5', 'gpt-5.4-mini'],
  allowed_backends: ['ollama', 'codex'],
  backends: {
    ollama: { models: ['qwen2.5:14b', 'qwen2.5:7b'], default_model: 'qwen2.5:14b' },
    codex: { models: ['gpt-5.5', 'gpt-5.4-mini'], default_model: 'gpt-5.5' },
  },
};

const TASKS = [
  'classify',
  'news_analysis',
  'news_synthesis',
  'market_analysis',
  'narrative_analysis',
  'squeeze_analysis',
  'strategy_draft',
  'advisor',
] as const;

function listed(overrides: Partial<Record<(typeof TASKS)[number], [string, string]>> = {}): AiTasksResponse {
  return {
    tasks: TASKS.map((task) => {
      const pick = overrides[task];
      return {
        task,
        backend: pick ? pick[0] : null,
        model: pick ? pick[1] : null,
        effective_backend: pick ? pick[0] : 'codex',
        effective_model: pick ? pick[1] : 'gpt-5.5',
      };
    }),
  };
}

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(api.getResearchControl).mockResolvedValue(control);
  vi.mocked(api.getAiTasks).mockResolvedValue(listed({ advisor: ['ollama', 'qwen2.5:14b'] }));
  vi.mocked(api.setAiTask).mockReset().mockResolvedValue(listed());
});

afterEach(async () => {
  await i18n.changeLanguage('en');
});

describe('AiTasksCard', () => {
  test('lists every AI job, the advisor included, with what it runs on', async () => {
    render(<AiTasksCard />, { wrapper: wrapper() });

    const advisor = await screen.findByTestId('ai-task-advisor');
    expect(within(advisor).getByText('Advisor')).toBeInTheDocument();
    expect(within(advisor).getByLabelText('Source')).toHaveValue('ollama');
    expect(within(advisor).getByLabelText('Model')).toHaveValue('qwen2.5:14b');

    for (const task of TASKS) {
      expect(screen.getByTestId(`ai-task-${task}`)).toBeInTheDocument();
    }
  });

  test('a job on the general choice says so and shows the general model, locked', async () => {
    render(<AiTasksCard />, { wrapper: wrapper() });

    const classify = await screen.findByTestId('ai-task-classify');
    const source = within(classify).getByLabelText('Source');
    expect(source).toHaveValue('');
    expect(within(source).getByRole('option', { name: 'General (codex · gpt-5.5)' })).toBeInTheDocument();
    expect(within(classify).getByLabelText('Model')).toBeDisabled();
  });

  test('picking a source offers only its models, starting from its default, and saves both', async () => {
    render(<AiTasksCard />, { wrapper: wrapper() });
    const market = await screen.findByTestId('ai-task-market_analysis');

    fireEvent.change(within(market).getByLabelText('Source'), { target: { value: 'ollama' } });
    const model = within(market).getByLabelText('Model');
    expect(model).toHaveValue('qwen2.5:14b');
    expect(
      within(model)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['qwen2.5:14b', 'qwen2.5:7b']);
    fireEvent.change(model, { target: { value: 'qwen2.5:7b' } });
    fireEvent.click(within(market).getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(api.setAiTask).toHaveBeenCalledWith('market_analysis', { backend: 'ollama', model: 'qwen2.5:7b' }),
    );
  });

  test('returning a job to the general choice clears its pick', async () => {
    render(<AiTasksCard />, { wrapper: wrapper() });
    const advisor = await screen.findByTestId('ai-task-advisor');

    fireEvent.change(within(advisor).getByLabelText('Source'), { target: { value: '' } });
    fireEvent.click(within(advisor).getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(api.setAiTask).toHaveBeenCalledWith('advisor', { backend: null, model: null }));
  });

  test('save stays off until the row changes', async () => {
    render(<AiTasksCard />, { wrapper: wrapper() });
    const advisor = await screen.findByTestId('ai-task-advisor');

    expect(within(advisor).getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  test('a refused save is shown on its row', async () => {
    vi.mocked(api.setAiTask).mockRejectedValue(new Error("model 'x' not in 'ollama' allow-list"));
    render(<AiTasksCard />, { wrapper: wrapper() });
    const market = await screen.findByTestId('ai-task-market_analysis');

    fireEvent.change(within(market).getByLabelText('Source'), { target: { value: 'ollama' } });
    fireEvent.click(within(market).getByRole('button', { name: 'Save' }));

    expect(await within(market).findByRole('alert')).toHaveTextContent('allow-list');
  });

  test('the jobs read in Turkish', async () => {
    await i18n.changeLanguage('tr');
    render(<AiTasksCard />, { wrapper: wrapper() });

    const advisor = await screen.findByTestId('ai-task-advisor');
    expect(within(advisor).getByText('Danışman')).toBeInTheDocument();
    expect(within(screen.getByTestId('ai-task-classify')).getByText('Haber etiketleme')).toBeInTheDocument();
    expect(
      within(within(screen.getByTestId('ai-task-classify')).getByLabelText('Kaynak')).getByRole('option', {
        name: 'Genel ayar (codex · gpt-5.5)',
      }),
    ).toBeInTheDocument();
  });
});
