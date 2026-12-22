import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { ClosePosition } from './ClosePosition';

vi.mock('@/api/client', () => ({ api: { closePosition: vi.fn() } }));

import { api } from '@/api/client';

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

async function openDialog() {
  render(<ClosePosition strategyId="trend-v1" symbol="BTC-USDT" />, { wrapper: wrapper() });
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  return screen.findByRole('dialog');
}

function confirmButton(dialog: HTMLElement): HTMLButtonElement {
  return Array.from(dialog.querySelectorAll('button')).find(
    (b) => b.textContent === 'Close position',
  ) as HTMLButtonElement;
}

describe('ClosePosition', () => {
  beforeEach(() => vi.resetAllMocks());

  test('closes and pauses by default, warning that an active strategy would re-enter', async () => {
    vi.mocked(api.closePosition).mockResolvedValue({
      verdict: 'approved',
      detail: null,
      intent_id: 'i-1',
      paused: true,
    });
    const dialog = await openDialog();

    expect(dialog).toHaveTextContent('open again on its next signal');
    expect(screen.getByRole('checkbox', { name: /pause/i })).toBeChecked();
    fireEvent.click(confirmButton(dialog));

    await waitFor(() => expect(api.closePosition).toHaveBeenCalledWith('trend-v1', 'BTC-USDT', true));
    expect(await screen.findByRole('status')).toHaveTextContent('Closed');
  });

  test('can close without pausing', async () => {
    vi.mocked(api.closePosition).mockResolvedValue({
      verdict: 'approved',
      detail: null,
      intent_id: 'i-1',
      paused: false,
    });
    const dialog = await openDialog();

    fireEvent.click(screen.getByRole('checkbox', { name: /pause/i }));
    fireEvent.click(confirmButton(dialog));

    await waitFor(() => expect(api.closePosition).toHaveBeenCalledWith('trend-v1', 'BTC-USDT', false));
  });

  test('shows the risk gate refusing the close', async () => {
    vi.mocked(api.closePosition).mockResolvedValue({
      verdict: 'rejected',
      detail: 'kill switch on',
      intent_id: 'i-1',
      paused: false,
    });
    const dialog = await openDialog();

    fireEvent.click(confirmButton(dialog));

    expect(await screen.findByRole('alert')).toHaveTextContent('kill switch on');
  });
});
