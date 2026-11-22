// The dock's contract is a safety property, so that is what these test: it
// stages levels, it recomputes them, and it cannot send anything.

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { SqueezeTradeDock } from './SqueezeTradeDock';
import type { SqueezeDetail } from '@/types/squeeze';

vi.mock('@/api/squeeze', () => ({ squeezeApi: { list: vi.fn(), detail: vi.fn() } }));
vi.mock('@/api/trading', () => ({ tradingApi: { manualOrder: vi.fn() } }));
vi.mock('@/api/accounts', () => ({
  accountsApi: {
    balance: vi.fn().mockResolvedValue({ available_balance: '1000' }),
    positions: vi.fn().mockResolvedValue([]),
    equityAccount: vi.fn(),
    venue: vi.fn().mockResolvedValue(null),
    venues: vi.fn().mockResolvedValue({ venues: [], default: null }),
  },
}));

import { squeezeApi } from '@/api/squeeze';
import { tradingApi } from '@/api/trading';

function detail(overrides: Partial<SqueezeDetail> = {}): SqueezeDetail {
  return {
    symbol: 'ZEC-USDT',
    exchange: 'binance',
    direction: 'short',
    computed_at: '2026-08-24T19:00:00+00:00',
    // Deliberately far from the snapshot price the ranked row would carry.
    last_close: 806.94,
    score: 0.5,
    band: 'elevated',
    probability: { calibrated: false, model_version: null, horizons: {} },
    expected_move: {},
    plan: {
      horizon_hours: 24,
      direction: 'short',
      entry: { price: 806.94, pct_from_entry: 0, basis: 'signal_close' },
      stop: { price: 766.37, pct_from_entry: -5, basis: 'window_extreme' },
      targets: [
        { price: 854.4, pct_from_entry: 5.9, basis: 'event_threshold' },
        { price: 874.1, pct_from_entry: 8.3, basis: 'conditional_typical' },
        { price: 895.7, pct_from_entry: 11, basis: 'conditional_high' },
      ],
      trigger: null,
      stop_atr_multiple: 1.8,
      stop_floor_applied: false,
      risk_reward: 1.6,
    },
    components: [],
    features: {},
    fuel: { assumption_based: true, bands_pct: [], notional_usd: [] },
    gaps: [],
    ...overrides,
  };
}

function renderDock(direction: 'short' | 'long' = 'short') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SqueezeTradeDock symbol="ZEC-USDT" direction={direction} exchange="binance" onClose={() => {}} />
    </QueryClientProvider>,
  );
}

describe('SqueezeTradeDock', () => {
  beforeEach(() => {
    vi.mocked(squeezeApi.detail).mockReset();
    vi.mocked(tradingApi.manualOrder).mockReset();
  });

  test('stages levels at the precision the note quotes, not raw float digits', async () => {
    // "0.03495876" in the field beside "0.034959" in the note is two spellings
    // of one level, and the operator cannot tell which the order carries.
    vi.mocked(squeezeApi.detail).mockResolvedValue(
      detail({
        plan: {
          ...detail().plan!,
          stop: { price: 0.02817, pct_from_entry: -5, basis: 'window_extreme' },
          targets: [{ price: 0.03495876, pct_from_entry: 8.3, basis: 'conditional_typical' }],
        },
      }),
    );
    renderDock();

    await waitFor(() => expect(screen.getByLabelText(/take-profit/i)).toHaveValue(0.034959));
    expect(screen.getByLabelText(/stop-loss/i)).toHaveValue(0.02817);
  });

  test('stages the stop and the conditional-median target into the order form', async () => {
    vi.mocked(squeezeApi.detail).mockResolvedValue(detail());
    renderDock();

    await waitFor(() => expect(screen.getByLabelText(/stop-loss/i)).toHaveValue(766.37));
    // The MEDIAN target, not the threshold and not the p75: the take-profit
    // field takes one number and the median is where the measurement centres.
    expect(screen.getByLabelText(/take-profit/i)).toHaveValue(874.1);
  });

  test('recomputes rather than reusing the hourly snapshot', async () => {
    // The whole reason the dock refetches: a snapshot's close drifts from the
    // market all hour, and the stop is derived from that close.
    vi.mocked(squeezeApi.detail).mockResolvedValue(detail());
    renderDock();

    // The recomputed price appears twice on purpose — in the staging note and
    // as the order form's reference price — and they must be the same number.
    await waitFor(() => expect(screen.getAllByText(/806\.94/).length).toBeGreaterThan(1));
    expect(squeezeApi.detail).toHaveBeenCalledWith('ZEC-USDT', 'short', 'binance');
  });

  test('leaves size empty so the staged order cannot be sent', async () => {
    vi.mocked(squeezeApi.detail).mockResolvedValue(detail());
    renderDock();

    await waitFor(() => expect(screen.getByLabelText(/stop-loss/i)).toHaveValue(766.37));
    const buy = screen.getByRole('button', { name: /buy zec/i });
    expect(buy).toBeDisabled();
    expect(tradingApi.manualOrder).not.toHaveBeenCalled();
  });

  test('a long flush is refused rather than staged upside down', async () => {
    // Protection only attaches to a BUY. A long-flush plan staged into one puts
    // the stop above the entry and the target below it.
    vi.mocked(squeezeApi.detail).mockResolvedValue(detail({ direction: 'long' }));
    renderDock('long');

    await waitFor(() => expect(screen.getByText(/long flush has no order/i)).toBeInTheDocument());
    // Not merely blank — the protective section is never opened, so there is no
    // field standing ready to be filled with the wrong-way levels.
    expect(screen.queryByLabelText(/stop-loss/i)).toBeNull();
  });

  test('a symbol with no plan says so instead of staging a half order', async () => {
    vi.mocked(squeezeApi.detail).mockResolvedValue(detail({ plan: null }));
    renderDock();

    await waitFor(() => expect(screen.getByText(/no level plan/i)).toBeInTheDocument());
    expect(screen.queryByLabelText(/stop-loss/i)).toBeNull();
  });
});
