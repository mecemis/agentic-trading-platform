import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { SkipGates } from './SkipGates';

vi.mock('@/api/client', () => ({ api: { skipGates: vi.fn() } }));

import { api } from '@/api/client';

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(api.skipGates).mockReset();
});

describe('SkipGates', () => {
  test('asks before starting the strategy without the gates, and sends the note', async () => {
    vi.mocked(api.skipGates).mockResolvedValue({ stage: 'approved', gates_skipped: true } as never);
    render(<SkipGates strategyId="my-v1" />, { wrapper: wrapper() });

    fireEvent.click(screen.getByRole('button', { name: 'Trade on paper without the gates' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('without passing any gate');
    expect(api.skipGates).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Note (optional)'), { target: { value: 'just try it' } });
    fireEvent.click(screen.getByRole('button', { name: 'Start on paper' }));

    await waitFor(() => expect(api.skipGates).toHaveBeenCalledWith('my-v1', 'just try it'));
    expect(await screen.findByRole('status')).toHaveTextContent('Trading on paper without the gates.');
  });

  test('an empty note is sent as none', async () => {
    vi.mocked(api.skipGates).mockResolvedValue({ stage: 'approved' } as never);
    render(<SkipGates strategyId="my-v1" />, { wrapper: wrapper() });

    fireEvent.click(screen.getByRole('button', { name: 'Trade on paper without the gates' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Start on paper' }));

    await waitFor(() => expect(api.skipGates).toHaveBeenCalledWith('my-v1', undefined));
  });

  test('cancel sends nothing', async () => {
    render(<SkipGates strategyId="my-v1" />, { wrapper: wrapper() });
    fireEvent.click(screen.getByRole('button', { name: 'Trade on paper without the gates' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(api.skipGates).not.toHaveBeenCalled();
  });
});
