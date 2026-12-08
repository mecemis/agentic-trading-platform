import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { PaperMonitorPage } from './PaperMonitorPage';
import type { DashboardPaper, PaperOrderDto } from '@/types/paper';
import type { PositionDto } from '@/types/overview';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardPaper: vi.fn(),
  },
}));

import { api } from '@/api/client';

function position(overrides: Partial<PositionDto>): PositionDto {
  return {
    id: 'p1',
    environment: 'paper',
    symbol: 'BTC-USDT',
    strategy_id: 'tsmom',
    side: 'long',
    quantity: 0.1,
    avg_entry_price: 60_000,
    current_price: 61_000,
    unrealized_pnl: 100,
    realized_pnl: 0,
    position_type: 'spot',
    opened_at: '2026-12-07T10:00:00+00:00',
    updated_at: '2026-12-07T11:00:00+00:00',
    ...overrides,
  };
}

function order(overrides: Partial<PaperOrderDto>): PaperOrderDto {
  return {
    id: 1,
    order_id: 'o1',
    intent_id: 'i1',
    symbol: 'ETH-USDT',
    side: 'buy',
    order_type: 'market',
    quantity: '1.50000000',
    price: null,
    filled_quantity: '1.50000000',
    avg_fill_price: '3000.00000000',
    fee: '4.50000000',
    slippage_bps: '2.5',
    status: 'filled',
    strategy_id: 'breakout',
    latency_ms: 12,
    created_at: '2026-12-07T10:00:00+00:00',
    updated_at: '2026-12-07T10:00:01+00:00',
    ...overrides,
  };
}

function payload(overrides: Partial<DashboardPaper> = {}): DashboardPaper {
  return {
    timestamp: '2026-12-07T12:00:00+00:00',
    environment: 'paper',
    positions: [position({}), position({ id: 'p2', symbol: 'SOL-USDT', side: 'short', unrealized_pnl: -40 }), position({ id: 'p3', symbol: 'XRP-USDT', side: 'flat', quantity: 0 })],
    orders: { orders: [order({}), order({ order_id: 'o2', symbol: 'SOL-USDT', status: 'rejected', filled_quantity: '0', avg_fill_price: null, slippage_bps: null })], total: 7, limit: 100, offset: 0 },
    ...overrides,
  };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <PaperMonitorPage />
    </QueryClientProvider>,
  );
}

function kpi(label: string): HTMLElement {
  return screen.getByText(label).closest('.metric-card') as HTMLElement;
}

describe('PaperMonitorPage (paper book from the gateway)', () => {
  beforeEach(() => {
    vi.mocked(api.getDashboardPaper).mockReset();
  });

  test('lists open positions only, with their P&L', async () => {
    vi.mocked(api.getDashboardPaper).mockResolvedValue(payload());

    renderPage();

    const row = (await screen.findByText('BTC-USDT')).closest('tr') as HTMLElement;
    expect(within(row).getByText('tsmom')).toBeInTheDocument();
    expect(within(row).getByText('LONG')).toBeInTheDocument();
    expect(within(row).getByText('$100.00')).toBeInTheDocument();
    expect(screen.getByText('SOL-USDT')).toBeInTheDocument();
    expect(screen.queryByText('XRP-USDT')).not.toBeInTheDocument();
  });

  test('KPIs count open positions, sum P&L, report order total and slippage', async () => {
    vi.mocked(api.getDashboardPaper).mockResolvedValue(payload());

    renderPage();

    await screen.findByText('BTC-USDT');
    expect(within(kpi('Open Positions')).getByText('2')).toBeInTheDocument();
    expect(within(kpi('Unrealized P&L')).getByText('$60.00')).toBeInTheDocument();
    expect(within(kpi('Paper Orders')).getByText('7')).toBeInTheDocument();
    expect(within(kpi('Avg Sim. Slippage')).getByText('2.50')).toBeInTheDocument();
  });

  test('orders tab lists simulated orders with fill details', async () => {
    vi.mocked(api.getDashboardPaper).mockResolvedValue(payload());

    renderPage();

    await screen.findByText('BTC-USDT');
    fireEvent.click(screen.getByRole('button', { name: 'Orders (2)' }));
    const row = screen.getByText('ETH-USDT').closest('tr') as HTMLElement;
    expect(within(row).getByText('breakout')).toBeInTheDocument();
    expect(within(row).getByText('BUY')).toBeInTheDocument();
    expect(within(row).getByText('3,000.00')).toBeInTheDocument();
    expect(within(row).getByText('2.50 bps')).toBeInTheDocument();
    expect(screen.getByText('Most recent 2 of 7 simulated orders')).toBeInTheDocument();
  });

  test('no orders yet shows the empty message without a count hint', async () => {
    vi.mocked(api.getDashboardPaper).mockResolvedValue(payload({ orders: { orders: [], total: 0, limit: 100, offset: 0 } }));

    renderPage();

    await screen.findByText('BTC-USDT');
    fireEvent.click(screen.getByRole('button', { name: 'Orders (0)' }));
    expect(screen.getByText('No paper orders yet')).toBeInTheDocument();
    expect(screen.queryByText(/Most recent/)).not.toBeInTheDocument();
  });

  test('a failed part shows its error and leaves the other part working', async () => {
    vi.mocked(api.getDashboardPaper).mockResolvedValue(payload({ orders: { error: 'connection refused' } }));

    renderPage();

    await screen.findByText('BTC-USDT');
    expect(screen.getByRole('alert')).toHaveTextContent('Orders unavailable: connection refused');
    expect(within(kpi('Paper Orders')).getByText('—')).toBeInTheDocument();
  });

  test('a failed request shows the error and no counts', async () => {
    vi.mocked(api.getDashboardPaper).mockRejectedValue(new Error('502 Bad Gateway'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('502 Bad Gateway');
    expect(within(kpi('Open Positions')).getByText('—')).toBeInTheDocument();
  });
});
