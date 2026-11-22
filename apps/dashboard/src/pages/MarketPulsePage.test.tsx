import { render, screen } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { MarketPulsePage } from './MarketPulsePage';
import type { EquityOverview, MarketOverview } from '@/types/marketOverview';
import { MemoryRouter } from 'react-router-dom';

let data: MarketOverview | undefined;
let isError = false;
let equityData: EquityOverview | undefined;

vi.mock('@/hooks/useMarketOverview', () => ({
  useMarketOverview: () => ({ data, isLoading: false, isError, error: new Error('boom') }),
  useEquityOverview: () => ({ data: equityData, isLoading: false, isError: false, error: null }),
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


const EQUITY: EquityOverview = {
  as_of: '2026-07-14T15:00:00Z',
  universe_size: 29,
  session: {
    exchange: 'alpaca',
    as_of: '2026-07-14T15:00:00Z',
    is_24_7: false,
    state: 'open',
    session: {
      trading_date: '2026-07-14',
      open_at: '2026-07-14T13:30:00+00:00',
      close_at: '2026-07-14T20:00:00+00:00',
      is_early_close: false,
    },
    previous_session_close: '2026-07-13T20:00:00+00:00',
    next_session_open: '2026-07-15T13:30:00+00:00',
    data_delay_minutes: 16,
  },
  vix: {
    last: 18.4,
    change_1d_pct: -2.1,
    classification: 'normal',
    updated_at: '2026-07-13',
    history: [17.2, 18.8, 18.4],
  },
  breadth: { above: 20, total: 29, pct: 69 },
  trend: {
    sma20: { period: 20, above: 21, total: 29, pct: 72.4 },
    sma50: { period: 50, above: 18, total: 29, pct: 62.1 },
  },
  movers: {
    gainers: [{ symbol: 'NVDA', pct: 3.4 }],
    losers: [{ symbol: 'KO', pct: -1.2 }],
  },
};

describe('MarketPulsePage — US Equities tab (E2.5)', () => {
  function renderEquity() {
    data = OVERVIEW;
    isError = false;
    equityData = EQUITY;
    render(
      <MemoryRouter initialEntries={['/markets/pulse?market=equity']}>
        <MarketPulsePage />
      </MemoryRouter>,
    );
  }

  test('renders VIX, session, trend breadth and movers', () => {
    renderEquity();

    expect(screen.getByText('VIX (daily close)')).toBeInTheDocument();
    expect(screen.getByText('18.4')).toBeInTheDocument();
    expect(screen.getByText('normal')).toBeInTheDocument();

    expect(screen.getByText('NYSE Session')).toBeInTheDocument();
    expect(screen.getByText('Open')).toBeInTheDocument();
    expect(screen.getByText(/delayed ~16 min \(SIP\)/)).toBeInTheDocument();

    expect(screen.getByText('> SMA20')).toBeInTheDocument();
    expect(screen.getByText('NVDA')).toBeInTheDocument();
    expect(screen.getByText('KO')).toBeInTheDocument();
  });

  test('tab toggle drives the market URL param', () => {
    renderEquity();
    const cryptoTab = screen.getByRole('tab', { name: 'Crypto' });
    const equityTab = screen.getByRole('tab', { name: 'US Equities' });
    expect(equityTab).toHaveAttribute('aria-selected', 'true');
    expect(cryptoTab).toHaveAttribute('aria-selected', 'false');
  });
});
