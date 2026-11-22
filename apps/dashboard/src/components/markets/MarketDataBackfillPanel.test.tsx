import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { MarketDataBackfillPanel } from './MarketDataBackfillPanel';
import type { CoveragePlan } from '@/types/ops';

vi.mock('@/api/ops', () => ({
  opsApi: {
    coverage: vi.fn(),
    createBackfill: vi.fn(),
    listBackfills: vi.fn(),
    cancelBackfill: vi.fn(),
  },
}));

import { opsApi } from '@/api/ops';

const mockCoverage = opsApi.coverage as ReturnType<typeof vi.fn>;
const mockCreate = opsApi.createBackfill as ReturnType<typeof vi.fn>;
const mockList = opsApi.listBackfills as ReturnType<typeof vi.fn>;

function plan(overrides: Partial<CoveragePlan> = {}): CoveragePlan {
  return {
    exchange: 'binance',
    symbol: 'BTC-USDT',
    market_type: 'perp',
    requested_interval: '1h',
    stored_interval: '1h',
    note: null,
    mode: 'missing_only',
    start: '2025-01-01T00:00:00+00:00',
    end: '2026-01-01T00:00:00+00:00',
    expected_candles: 8760,
    gaps: [['2025-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00']],
    estimate: { binance_calls: 9, est_seconds: 2.3, is_large: false },
    symbol_valid: true,
    symbol_reason: null,
    onboard_time: null,
    cap_violations: [],
    actionable: true,
    idempotency_key: 'key123',
    ...overrides,
  };
}

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function renderPanel() {
  return render(<MarketDataBackfillPanel symbol="BTC-USDT" exchange="binance" interval="1h" />, {
    wrapper,
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  mockList.mockResolvedValue({ jobs: [] });
});

describe('MarketDataBackfillPanel', () => {
  test('starts collapsed with a backfill button', () => {
    renderPanel();
    expect(screen.getByRole('button', { name: /backfill/i })).toBeInTheDocument();
    expect(screen.queryByTestId('backfill-modal')).not.toBeInTheDocument();
  });

  test('opens the dry-run plan and enables confirm when actionable', async () => {
    mockCoverage.mockResolvedValue(plan());
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /backfill/i }));
    await waitFor(() => expect(screen.getByTestId('backfill-preview')).toBeInTheDocument());
    expect(screen.getByTestId('backfill-preview')).toHaveTextContent('8,760');
    expect(screen.getByRole('button', { name: /confirm & run/i })).toBeEnabled();
  });

  test('confirm submits a real (confirm:true) backfill job', async () => {
    mockCoverage.mockResolvedValue(plan());
    mockCreate.mockResolvedValue({ dry_run: false, created: true, job: { job_id: 'abcd1234' } });
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /backfill/i }));
    await waitFor(() => expect(screen.getByTestId('backfill-preview')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /confirm & run/i }));
    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    expect(mockCreate.mock.calls[0][0]).toMatchObject({ confirm: true, symbol: 'BTC-USDT', interval: '1h' });
  });

  test('confirm is disabled when the plan has cap violations', async () => {
    mockCoverage.mockResolvedValue(plan({ actionable: false, cap_violations: ['too big'] }));
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /backfill/i }));
    await waitFor(() => expect(screen.getByTestId('backfill-cap-violation')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /confirm & run/i })).toBeDisabled();
  });

  test('shows the large-request warning', async () => {
    mockCoverage.mockResolvedValue(plan({ estimate: { binance_calls: 900, est_seconds: 225, is_large: true } }));
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /backfill/i }));
    await waitFor(() => expect(screen.getByTestId('backfill-large-warning')).toBeInTheDocument());
  });
});
