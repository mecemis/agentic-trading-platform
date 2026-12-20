import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { LlmSourcesCard } from './LlmSourcesCard';
import type { LlmSourcesResponse } from '@/api/client';

vi.mock('@/api/client', () => ({
  api: {
    getLlmSources: vi.fn(),
    putLlmSource: vi.fn(),
    deleteLlmSource: vi.fn(),
  },
}));

import { api } from '@/api/client';

const listed: LlmSourcesResponse = {
  key_env_prefix: 'LLM_KEY_',
  sources: [
    {
      name: 'groq',
      base_url: 'https://api.groq.com/openai/v1',
      models: ['llama-3.3-70b-versatile'],
      structured_output: 'json_schema',
      key_env: 'LLM_KEY_GROQ',
      key_set: true,
    },
    {
      name: 'lmstudio',
      base_url: 'http://localhost:1234/v1',
      models: ['qwen2.5-7b-instruct'],
      structured_output: 'prompt',
      key_env: 'LLM_KEY_LMSTUDIO',
      key_set: false,
    },
  ],
};

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.mocked(api.getLlmSources).mockResolvedValue(listed);
  vi.mocked(api.putLlmSource).mockReset().mockResolvedValue(listed);
  vi.mocked(api.deleteLlmSource).mockReset().mockResolvedValue({ ...listed, sources: [listed.sources[1]] });
});

describe('LlmSourcesCard', () => {
  test('lists each source with where its key is read from, never a key field', async () => {
    render(<LlmSourcesCard />, { wrapper: wrapper() });

    const groq = await screen.findByTestId('llm-source-groq');
    expect(within(groq).getByText('https://api.groq.com/openai/v1')).toBeInTheDocument();
    expect(within(groq).getByText(/key set · LLM_KEY_GROQ/)).toBeInTheDocument();
    expect(within(screen.getByTestId('llm-source-lmstudio')).getByText(/no key · LLM_KEY_LMSTUDIO/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/api key/i)).not.toBeInTheDocument();
  });

  test('adds a source from the form with comma-separated models', async () => {
    render(<LlmSourcesCard />, { wrapper: wrapper() });
    await screen.findByTestId('llm-source-groq');

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'openrouter' } });
    fireEvent.change(screen.getByLabelText('Base URL'), { target: { value: 'https://openrouter.ai/api/v1' } });
    fireEvent.change(screen.getByLabelText('Models'), { target: { value: 'a/b, c/d ,' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save source' }));

    await waitFor(() =>
      expect(api.putLlmSource).toHaveBeenCalledWith('openrouter', {
        base_url: 'https://openrouter.ai/api/v1',
        models: ['a/b', 'c/d'],
        structured_output: 'json_schema',
      }),
    );
  });

  test('shows the key variable a new name will read before it is saved', async () => {
    render(<LlmSourcesCard />, { wrapper: wrapper() });
    await screen.findByTestId('llm-source-groq');

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'my-vllm' } });

    expect(screen.getByTestId('llm-source-key-hint')).toHaveTextContent('LLM_KEY_MY_VLLM');
  });

  test('edit fills the form and keeps the name fixed', async () => {
    render(<LlmSourcesCard />, { wrapper: wrapper() });
    const groq = await screen.findByTestId('llm-source-groq');

    fireEvent.click(within(groq).getByRole('button', { name: 'Edit' }));

    expect(screen.getByLabelText('Name')).toHaveValue('groq');
    expect(screen.getByLabelText('Name')).toBeDisabled();
    expect(screen.getByLabelText('Models')).toHaveValue('llama-3.3-70b-versatile');
  });

  test('delete asks once more inline before it calls the API', async () => {
    render(<LlmSourcesCard />, { wrapper: wrapper() });
    const groq = await screen.findByTestId('llm-source-groq');

    fireEvent.click(within(groq).getByRole('button', { name: 'Delete' }));
    expect(api.deleteLlmSource).not.toHaveBeenCalled();
    fireEvent.click(within(groq).getByRole('button', { name: 'Confirm delete' }));

    await waitFor(() => expect(api.deleteLlmSource).toHaveBeenCalledWith('groq'));
  });

  test('a refused save shows the reason', async () => {
    vi.mocked(api.putLlmSource).mockRejectedValue(new Error('API error: base_url must be an http(s) URL'));
    render(<LlmSourcesCard />, { wrapper: wrapper() });
    await screen.findByTestId('llm-source-groq');

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'bad' } });
    fireEvent.change(screen.getByLabelText('Base URL'), { target: { value: 'ftp://x' } });
    fireEvent.change(screen.getByLabelText('Models'), { target: { value: 'm' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save source' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('base_url must be an http(s) URL');
  });
});
