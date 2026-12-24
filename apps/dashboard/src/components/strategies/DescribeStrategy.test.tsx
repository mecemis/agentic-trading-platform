import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { DescribeStrategy } from './DescribeStrategy';

vi.mock('@/api/client', () => ({
  api: { draftStrategy: vi.fn(), createStrategy: vi.fn(), getDraftBackends: vi.fn() },
}));

import { api } from '@/api/client';

function wrapper() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

const TEXT = 'buy BTC when RSI(14) drops under 25, stop 3%';

// The strategy-draft job runs on cli · opus (its own pick in Settings).
const draftBackends = {
  backends: ['ollama', 'cli'],
  default: 'cli',
  default_model: 'opus',
  models: { ollama: ['q'], cli: ['sonnet', 'opus'] },
  available: true,
};

describe('DescribeStrategy', () => {
  beforeEach(() => {
    vi.mocked(api.getDraftBackends).mockResolvedValue(draftBackends);
    vi
      .mocked(api.draftStrategy)
      .mockReset()
      .mockResolvedValue({
        ok: true,
        draft: { name: 'RSI dip', symbol: 'BTC-USDT', interval: '1h', parameters: {} },
        lines: ['Long when RSI(14) < 25'],
        assumptions: [],
        unsupported: [],
        problems: [],
        backend: 'claude-cli',
        model: 'sonnet',
        cost_usd: 0,
      });
  });

  test('describing asks for a draft and shows it for review, creating nothing', async () => {
    render(<DescribeStrategy onCreated={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.change(screen.getByLabelText('Describe your strategy'), { target: { value: TEXT } });
    fireEvent.change(screen.getByLabelText('Interval'), { target: { value: '1h' } });
    fireEvent.click(screen.getByRole('button', { name: 'Draft rules' }));

    await waitFor(() =>
      expect(api.draftStrategy).toHaveBeenCalledWith({
        text: TEXT,
        language: 'en',
        symbol: 'BTC-USDT',
        interval: '1h',
      }),
    );
    expect(await screen.findByText('Long when RSI(14) < 25')).toBeInTheDocument();
    expect(api.createStrategy).not.toHaveBeenCalled();
  });

  test('a description too short to draft from is not sent', () => {
    render(<DescribeStrategy onCreated={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.change(screen.getByLabelText('Describe your strategy'), { target: { value: 'buy' } });

    expect(screen.getByRole('button', { name: 'Draft rules' })).toBeDisabled();
  });

  test("the form starts from the strategy-draft job's own source and model", async () => {
    render(<DescribeStrategy onCreated={vi.fn()} />, { wrapper: wrapper() });

    const source = (await screen.findByTestId('ai-source-select')) as HTMLSelectElement;
    expect(source.value).toBe('cli');
    expect((screen.getByTestId('ai-model-select') as HTMLSelectElement).selectedOptions[0].textContent).toBe(
      'opus (default)',
    );
  });

  test('a model picked for this draft is sent with its source', async () => {
    render(<DescribeStrategy onCreated={vi.fn()} />, { wrapper: wrapper() });

    fireEvent.change(screen.getByLabelText('Describe your strategy'), { target: { value: TEXT } });
    fireEvent.change(await screen.findByTestId('ai-model-select'), { target: { value: 'sonnet' } });
    fireEvent.click(screen.getByRole('button', { name: 'Draft rules' }));

    await waitFor(() =>
      expect(api.draftStrategy).toHaveBeenCalledWith(expect.objectContaining({ backend: 'cli', model: 'sonnet' })),
    );
  });
});
