import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { PriceStatsBar } from './PriceStatsBar';
import type { PriceStats } from '@/lib/priceStats';

const state: { data: PriceStats | null | undefined; isLoading: boolean; isError: boolean } = {
  data: undefined,
  isLoading: false,
  isError: false,
};
vi.mock('@/hooks/useCandles', () => ({
  usePriceStats: () => state,
}));

function renderBar() {
  render(<PriceStatsBar symbol="BTC-USDT" exchange="binance" />);
}

describe('PriceStatsBar', () => {
  beforeEach(() => {
    state.data = undefined;
    state.isLoading = false;
    state.isError = false;
  });

  test('renders the last price and signed change chips', () => {
    state.data = {
      lastPrice: 64000,
      high: 65000,
      low: 63000,
      changes: [
        { label: '1D', pct: 2.5 },
        { label: '7D', pct: -4.0 },
        { label: '30D', pct: null },
        { label: '1Y', pct: 120 },
      ],
    };
    renderBar();

    expect(screen.getByText('64,000.00')).toBeInTheDocument();
    expect(screen.getByText('+2.50%')).toBeInTheDocument();
    expect(screen.getByText('-4.00%')).toBeInTheDocument();
    expect(screen.getByText('+120.00%')).toBeInTheDocument();
  });

  test('shows an em dash when a period has too little history', () => {
    state.data = {
      lastPrice: 1,
      high: 1,
      low: 1,
      changes: [{ label: '1Y', pct: null }],
    };
    renderBar();
    expect(screen.getByText('—')).toBeInTheDocument();
  });

  test('colors gainers green and losers red via chip modifier classes', () => {
    state.data = {
      lastPrice: 10,
      high: 11,
      low: 9,
      changes: [
        { label: '1D', pct: 5 },
        { label: '7D', pct: -5 },
      ],
    };
    const { container } = render(<PriceStatsBar symbol="ETH-USDT" exchange="binance" />);
    expect(container.querySelector('.price-stats__chip--up')).not.toBeNull();
    expect(container.querySelector('.price-stats__chip--down')).not.toBeNull();
  });
});
