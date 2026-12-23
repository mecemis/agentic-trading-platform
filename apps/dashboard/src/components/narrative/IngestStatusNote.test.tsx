import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { IngestStatusNote } from './IngestStatusNote';
import type { IngestStatus } from '@/types/narrative';

vi.mock('@/api/narrative', () => ({ narrativeApi: { getIngestStatus: vi.fn() } }));

import { narrativeApi } from '@/api/narrative';

function status(over: Partial<IngestStatus> = {}): IngestStatus {
  return {
    enabled: true,
    interval_hours: 24,
    running: false,
    last_collected_at: null,
    last_error: null,
    ...over,
  };
}

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(narrativeApi.getIngestStatus).mockReset();
});

describe('IngestStatusNote', () => {
  test('with nothing collected, says the collector runs at start and then every interval', async () => {
    vi.mocked(narrativeApi.getIngestStatus).mockResolvedValue(status());
    render(<IngestStatusNote />, { wrapper: wrapper() });

    expect(await screen.findByRole('status')).toHaveTextContent(
      'No data collected yet. The collector runs when the service starts, then every 24 hours.',
    );
  });

  test('while the first collection runs, says so', async () => {
    vi.mocked(narrativeApi.getIngestStatus).mockResolvedValue(status({ running: true }));
    render(<IngestStatusNote />, { wrapper: wrapper() });

    expect(await screen.findByRole('status')).toHaveTextContent('Collecting for the first time');
  });

  test('a failed first collection shows why', async () => {
    vi.mocked(narrativeApi.getIngestStatus).mockResolvedValue(status({ last_error: 'coingecko unreachable' }));
    render(<IngestStatusNote />, { wrapper: wrapper() });

    expect(await screen.findByRole('status')).toHaveTextContent('coingecko unreachable');
  });

  test('a switched-off collector says how to switch it on', async () => {
    vi.mocked(narrativeApi.getIngestStatus).mockResolvedValue(status({ enabled: false }));
    render(<IngestStatusNote />, { wrapper: wrapper() });

    expect(await screen.findByRole('status')).toHaveTextContent('NARRATIVE_INGEST_ENABLED=true');
  });

  test('after a collection, shows when it was', async () => {
    vi.mocked(narrativeApi.getIngestStatus).mockResolvedValue(
      status({ last_collected_at: '2026-12-23T12:00:00+00:00' }),
    );
    render(<IngestStatusNote />, { wrapper: wrapper() });

    await waitFor(() => expect(screen.getByText(/Last collected/)).toHaveTextContent('every 24 hours'));
    expect(screen.queryByRole('status')).toBeNull();
  });

  test('an unreachable service shows nothing here (the page already says so)', async () => {
    vi.mocked(narrativeApi.getIngestStatus).mockRejectedValue(new Error('down'));
    const { container } = render(<IngestStatusNote />, { wrapper: wrapper() });

    await waitFor(() => expect(narrativeApi.getIngestStatus).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
