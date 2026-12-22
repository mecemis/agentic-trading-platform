import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { ResetPaperAccount } from './ResetPaperAccount';

vi.mock('@/api/client', () => ({ api: { resetPaper: vi.fn() } }));

import { api } from '@/api/client';

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

function response(status: string, details: Record<string, unknown>) {
  return { action_id: 'a-1', action: 'paper_reset', status, timestamp: '2026-12-22T12:00:00Z', details };
}

async function confirmReset() {
  fireEvent.click(screen.getByRole('button', { name: 'Reset paper account' }));
  const dialog = await screen.findByRole('dialog');
  const confirm = Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === 'Reset account');
  expect(confirm).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/Type/), { target: { value: 'reset' } });
  fireEvent.click(confirm as HTMLButtonElement);
}

describe('ResetPaperAccount', () => {
  beforeEach(() => vi.resetAllMocks());

  test('resets only after "reset" is typed and lists the strategies it paused', async () => {
    vi.mocked(api.resetPaper).mockResolvedValue(
      response('reset_complete', { paused_strategies: ['trend-v1', 'rsi-v1'] }),
    );
    render(<ResetPaperAccount />, { wrapper: wrapper() });

    await confirmReset();

    await waitFor(() => expect(api.resetPaper).toHaveBeenCalledTimes(1));
    const status = await screen.findByRole('status');
    expect(status).toHaveTextContent('100,000');
    expect(status).toHaveTextContent('trend-v1, rsi-v1');
  });

  test('names the steps that failed', async () => {
    vi.mocked(api.resetPaper).mockResolvedValue(
      response('partial_failure', { paused_strategies: [], risk_engine: { error: 'boom' }, portfolio_state: {} }),
    );
    render(<ResetPaperAccount />, { wrapper: wrapper() });

    await confirmReset();

    expect(await screen.findByRole('alert')).toHaveTextContent('risk_engine');
  });
});
