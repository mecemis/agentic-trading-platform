import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { OverviewPage } from './OverviewPage';
import type { DashboardOverview } from '@/types/settings';
import type { SystemHealth } from '@/types/overview';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardOverview: vi.fn(),
    getSystemHealth: vi.fn(),
  },
}));

import { api } from '@/api/client';

const overview: DashboardOverview = {
  timestamp: '2026-12-06T12:00:00+00:00',
  environment: 'paper',
  risk_state: { error: '401 Unauthorized' },
  portfolio: {
    environment: 'paper',
    total_equity: 123_456.78,
    available_balance: 100_000,
    margin_used: 0,
    unrealized_pnl: -42.5,
    realized_pnl_today: 10,
    peak_equity: 130_000,
    updated_at: '2026-12-06T12:00:00+00:00',
  },
  positions: [
    {
      id: 'p1',
      environment: 'paper',
      symbol: 'SOL-USDT',
      strategy_id: 'sma-cross',
      side: 'short',
      quantity: 3,
      avg_entry_price: 200,
      current_price: 190,
      unrealized_pnl: 30,
      realized_pnl: 0,
      position_type: 'directional',
      opened_at: null,
      updated_at: '2026-12-06T12:00:00+00:00',
    },
  ],
  active_strategies: [{}, {}],
  snapshots: [
    { total_equity: 123_000, snapshot_at: '2026-12-06T11:59:30+00:00' },
    { total_equity: 122_000, snapshot_at: '2026-12-06T11:59:00+00:00' },
  ],
};

const health: SystemHealth = {
  status: 'degraded',
  timestamp: '2026-12-06T12:00:00+00:00',
  healthy_count: 1,
  total_count: 2,
  services: {
    risk_engine: { service: 'risk_engine', status: 'ok' },
    market_data: { service: 'market_data', status: 'unhealthy' },
  },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <OverviewPage />
    </QueryClientProvider>,
  );
}

describe('OverviewPage', () => {
  beforeEach(() => {
    vi.mocked(api.getDashboardOverview).mockReset();
    vi.mocked(api.getSystemHealth).mockReset();
  });

  test('renders KPIs, positions and service health from the gateway', async () => {
    vi.mocked(api.getDashboardOverview).mockResolvedValue(overview);
    vi.mocked(api.getSystemHealth).mockResolvedValue(health);

    renderPage();

    expect(await screen.findByText('123,456.78')).toBeInTheDocument();
    expect(screen.getByText('SOL-USDT')).toBeInTheDocument();
    expect(screen.getByText('SHORT')).toBeInTheDocument();
    expect(screen.getByText('5.03')).toBeInTheDocument(); // drawdown from peak
    expect(await screen.findByText('market_data')).toBeInTheDocument();
    expect(api.getDashboardOverview).toHaveBeenCalledWith('paper');
  });

  test('a closed position (flat, no size) is neither listed nor counted as open', async () => {
    const open = (overview.positions as Exclude<DashboardOverview['positions'], { error: string }>)[0];
    vi.mocked(api.getDashboardOverview).mockResolvedValue({
      ...overview,
      positions: [open, { ...open, id: 'p2', symbol: 'BTC-USDT', side: 'flat', quantity: 0, unrealized_pnl: 0 }],
    });
    vi.mocked(api.getSystemHealth).mockResolvedValue(health);

    renderPage();

    expect(await screen.findByText('SOL-USDT')).toBeInTheDocument();
    expect(screen.queryByText('BTC-USDT')).not.toBeInTheDocument();
    const card = screen.getByText('Active Positions').closest('.metric-card');
    expect(card).toHaveTextContent('1');
  });

  test('a failed portfolio slot shows a dash instead of zeroes', async () => {
    vi.mocked(api.getDashboardOverview).mockResolvedValue({
      ...overview,
      portfolio: { error: 'connection refused' },
      positions: { error: 'connection refused' },
    });
    vi.mocked(api.getSystemHealth).mockResolvedValue(health);

    renderPage();

    expect(await screen.findAllByText('—')).not.toHaveLength(0);
    expect(screen.queryByText('0.00')).not.toBeInTheDocument();
  });

  test('a failed request shows the error state', async () => {
    vi.mocked(api.getDashboardOverview).mockRejectedValue(new Error('API error: 502'));
    vi.mocked(api.getSystemHealth).mockRejectedValue(new Error('API error: 502'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('API error: 502');
  });
});
