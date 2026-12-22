import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { PauseStrategy } from './PauseStrategy';

vi.mock('@/api/client', () => ({
  api: { pauseStrategy: vi.fn(), resumeStrategy: vi.fn() },
}));

import { api } from '@/api/client';

const SID = 'trend-v1';
const OK = { action_id: 'a-1', action: 'x', status: 'ok', timestamp: '2026-12-22T12:00:00Z', details: {} };

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

function confirmIn(dialog: HTMLElement, label: string): HTMLButtonElement {
  return Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === label) as HTMLButtonElement;
}

describe('PauseStrategy', () => {
  beforeEach(() => vi.resetAllMocks());

  test('pauses an active strategy after confirming that its exits keep running', async () => {
    vi.mocked(api.pauseStrategy).mockResolvedValue(OK);
    render(<PauseStrategy strategyId={SID} active />, { wrapper: wrapper() });

    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('stop and target still close');
    fireEvent.click(confirmIn(dialog, 'Pause strategy'));

    await waitFor(() => expect(api.pauseStrategy).toHaveBeenCalledWith(SID));
    expect(api.resumeStrategy).not.toHaveBeenCalled();
    expect(await screen.findByRole('status')).toHaveTextContent('Paused');
  });

  test('resumes a paused strategy', async () => {
    vi.mocked(api.resumeStrategy).mockResolvedValue(OK);
    render(<PauseStrategy strategyId={SID} active={false} />, { wrapper: wrapper() });

    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    fireEvent.click(confirmIn(await screen.findByRole('dialog'), 'Resume strategy'));

    await waitFor(() => expect(api.resumeStrategy).toHaveBeenCalledWith(SID));
    expect(await screen.findByRole('status')).toHaveTextContent('Resumed');
  });
});
