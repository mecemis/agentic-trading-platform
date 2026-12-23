import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { PortfolioPage } from './PortfolioPage';
import type { DashboardPortfolio } from '@/types/portfolio';
import type { PositionDto } from '@/types/overview';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardPortfolio: vi.fn(),
    closePosition: vi.fn(),
  },
}));

import { api } from '@/api/client';

const portfolio: DashboardPortfolio = {
  timestamp: '2026-12-07T12:00:00+00:00',
  environment: 'paper',
  balance: {
    environment: 'paper',
    total_equity: 98_765.43,
    available_balance: 90_000,
    margin_used: 1_234.5,
    unrealized_pnl: 12,
    realized_pnl_today: 3,
    peak_equity: 100_000,
    updated_at: '2026-12-07T12:00:00+00:00',
  },
  analytics: {
    gross_exposure: '15000',
    net_exposure: '5000',
    concentration_hhi: 0.42,
    asset_exposures: [
      { symbol: 'BTC-USDT', net_quantity: '0.1', net_notional: '10000', weight: 0.67, strategy_count: 2 },
    ],
    strategy_exposures: [
      {
        strategy_id: 'sma-cross',
        allocated_weight: 0.5,
        current_weight: 0.6,
        position_count: 2,
        pnl_contribution: '12',
      },
    ],
  },
  positions: [
    {
      id: 'p1',
      environment: 'paper',
      symbol: 'BTC-USDT',
      strategy_id: 'grid-bot',
      side: 'long',
      quantity: 0.1,
      avg_entry_price: 99_000,
      current_price: 100_000,
      unrealized_pnl: 100,
      realized_pnl: -25.5,
      position_type: 'directional',
      opened_at: null,
      updated_at: '2026-12-07T12:00:00+00:00',
    },
  ],
  allocations: [{ strategy_id: 'alloc-strat', allocated_weight: 0.5, current_weight: 0.6, max_weight: 0.7 }],
  snapshots: [
    { total_equity: 98_765.43, snapshot_at: '2026-12-07T12:00:00+00:00' },
    { total_equity: 100_000, snapshot_at: '2026-12-07T11:59:30+00:00' },
  ],
};

function card(title: string): HTMLElement {
  return screen.getByText(title).closest('.card') as HTMLElement;
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <PortfolioPage />
    </QueryClientProvider>,
  );
}

describe('PortfolioPage', () => {
  beforeEach(() => {
    vi.mocked(api.getDashboardPortfolio).mockReset();
  });

  test('renders balance KPIs and every table from the gateway', async () => {
    vi.mocked(api.getDashboardPortfolio).mockResolvedValue(portfolio);

    renderPage();

    expect(await screen.findByText('98,765.43')).toBeInTheDocument();
    expect(screen.getByText('1,234.50')).toBeInTheDocument(); // margin used
    expect(screen.getByText('0.42')).toBeInTheDocument(); // concentration HHI
    expect(screen.getByText('1.23')).toBeInTheDocument(); // drawdown from peak
    expect(within(card('Exposure by Asset')).getByText('BTC-USDT')).toBeInTheDocument();
    expect(screen.getByText('sma-cross')).toBeInTheDocument(); // exposure by strategy
    expect(within(card('P&L Attribution by Strategy')).getByText('grid-bot')).toBeInTheDocument();
    expect(screen.getByText('+20.00%')).toBeInTheDocument(); // allocation drift
    expect(api.getDashboardPortfolio).toHaveBeenCalledWith('paper');
  });

  test('PnL attribution sums realized and unrealized per strategy', async () => {
    vi.mocked(api.getDashboardPortfolio).mockResolvedValue(portfolio);

    renderPage();

    await screen.findByText('P&L Attribution by Strategy');
    const row = (await within(card('P&L Attribution by Strategy')).findByText('grid-bot')).closest('tr');
    expect(row).not.toBeNull();
    const cells = within(row as HTMLElement);
    expect(cells.getByText('-$25.50')).toBeInTheDocument();
    expect(cells.getByText('$100.00')).toBeInTheDocument();
    expect(cells.getByText('$74.50')).toBeInTheDocument();
  });

  test('a failed part shows a dash or an unavailable table, never mock numbers', async () => {
    vi.mocked(api.getDashboardPortfolio).mockResolvedValue({
      ...portfolio,
      balance: { error: 'connection refused' },
      analytics: { error: 'connection refused' },
    });

    renderPage();

    expect(await screen.findAllByText('—')).not.toHaveLength(0);
    expect(screen.queryByText('98,765.43')).not.toBeInTheDocument();
    expect(screen.getAllByText('Unavailable').length).toBeGreaterThan(0);
    expect(within(card('P&L Attribution by Strategy')).getByText('grid-bot')).toBeInTheDocument();
  });

  test('every open position has a Close button; a flat one is not listed', async () => {
    const [held] = portfolio.positions as readonly PositionDto[];
    const flat = { ...held, id: 'p2', strategy_id: 'idle-bot', side: 'flat', quantity: 0 } as PositionDto;
    vi.mocked(api.getDashboardPortfolio).mockResolvedValue({ ...portfolio, positions: [held, flat] });
    vi.mocked(api.closePosition).mockResolvedValue({ verdict: 'approved', paused: true } as never);

    renderPage();

    await screen.findByText('Open positions');
    const open = card('Open positions');
    const row = (await within(open).findByText('grid-bot')).closest('tr') as HTMLElement;
    expect(within(open).queryByText('idle-bot')).toBeNull();
    fireEvent.click(within(row).getByRole('button', { name: 'Close' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Close position' }));

    await waitFor(() => expect(api.closePosition).toHaveBeenCalledWith('grid-bot', 'BTC-USDT', true));
  });

  test('with nothing open, the positions table says where Close will appear', async () => {
    vi.mocked(api.getDashboardPortfolio).mockResolvedValue({ ...portfolio, positions: [] });

    renderPage();

    expect(
      await screen.findByText('No open position. Each one that opens gets a Close button here.'),
    ).toBeInTheDocument();
  });

  test('a failed request shows the error state', async () => {
    vi.mocked(api.getDashboardPortfolio).mockRejectedValue(new Error('API error: 502'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('API error: 502');
  });
});
