import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { MarketPulsePage } from './MarketPulsePage';
import type { MarketOverview } from '@/types/marketOverview';
import { MemoryRouter } from 'react-router-dom';
import i18n from '@/i18n';

let data: MarketOverview | undefined;
let isError = false;

vi.mock('@/hooks/useMarketOverview', () => ({
  useMarketOverview: () => ({ data, isLoading: false, isError, error: new Error('boom') }),
}));

const OVERVIEW: MarketOverview = {
  as_of: '2026-07-12T12:00:00Z',
  universe_size: 10,
  fear_greed: { value: 72, classification: 'Greed', updated_at: '2026-07-12T00:00:00Z', history: [40, 55, 60, 72] },
  funding: {
    mean_annualized_pct: 18.4,
    mean_bps: 0.5,
    sentiment: 'greedy',
    symbols: [
      { symbol: 'BTC-USDT', rate_bps: 0.63, annualized_pct: 6.9 },
      { symbol: 'SOL-USDT', rate_bps: 2.1, annualized_pct: 23.0 },
    ],
  },
  breadth: { above: 7, total: 10, pct: 70 },
  movers: {
    gainers: [{ symbol: 'SOL-USDT', pct: 5.2 }],
    losers: [{ symbol: 'DOGE-USDT', pct: -3.1 }],
  },
  btc: { last: 63850, ret_24h: 1.2, ret_7d: -2.4, realized_vol_30d_pct: 41 },
};

describe('MarketPulsePage', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  test('renders the sentiment gauges', () => {
    data = OVERVIEW;
    isError = false;
    render(<MarketPulsePage />, { wrapper: MemoryRouter });

    // Fear & Greed hero (value is unique; 'Greed' also appears as a scale label)
    expect(screen.getByText('72')).toBeInTheDocument();
    expect(screen.getAllByText('Greed').length).toBeGreaterThanOrEqual(1);
    // Funding tilt
    expect(screen.getByText('greedy')).toBeInTheDocument();
    expect(screen.getByText(/\+18\.40%/)).toBeInTheDocument();
    // Breadth
    expect(screen.getByText('70%')).toBeInTheDocument();
    expect(screen.getByText(/7 of 10 pairs up/)).toBeInTheDocument();
    // BTC + movers
    expect(screen.getByText('$63,850')).toBeInTheDocument();
    expect(screen.getAllByText('SOL').length).toBeGreaterThanOrEqual(1); // funding + movers
    expect(screen.getByText('+5.20%')).toBeInTheDocument();
    expect(screen.getByText('-3.10%')).toBeInTheDocument();
  });

  test('the index class and the funding tilt read in the UI language', async () => {
    await i18n.changeLanguage('tr');
    data = { ...OVERVIEW, fear_greed: { ...OVERVIEW.fear_greed!, value: 10, classification: 'Extreme Fear' } };
    isError = false;
    render(<MarketPulsePage />, { wrapper: MemoryRouter });

    expect(screen.getByText('aşırı korku')).toBeInTheDocument();
    expect(screen.getByText('açgözlü')).toBeInTheDocument();
  });

  test('degrades when the Fear & Greed index is unavailable', () => {
    data = { ...OVERVIEW, fear_greed: null };
    isError = false;
    render(<MarketPulsePage />, { wrapper: MemoryRouter });
    expect(screen.getByText(/Index temporarily unavailable/i)).toBeInTheDocument();
    // the rest of the page still renders
    expect(screen.getByText('70%')).toBeInTheDocument();
  });

  test('shows an error state', () => {
    data = undefined;
    isError = true;
    render(<MarketPulsePage />, { wrapper: MemoryRouter });
    expect(screen.getByText(/Failed to load market pulse/i)).toBeInTheDocument();
  });
});

