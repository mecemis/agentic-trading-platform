import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { MarketsPage } from './MarketsPage';
import type {
  CandlesResponse,
  IntentsResponse,
  MarketMeta,
  PositionsResponse,
  SignalsResponse,
} from '@/types/market';

// lightweight-charts needs a real canvas; replace the chart with a probe.
vi.mock('@/components/chart/CandlestickChart', () => ({
  CandlestickChart: ({
    candles,
    markers,
    positionLines,
  }: {
    candles: readonly unknown[];
    markers?: readonly unknown[];
    positionLines?: readonly unknown[];
  }) => (
    <div
      data-testid="mock-chart"
      data-count={candles.length}
      data-markers={markers?.length ?? 0}
      data-lines={positionLines?.length ?? 0}
    />
  ),
}));

vi.mock('@/api/market', () => ({
  marketApi: {
    getCandles: vi.fn(),
    getMeta: vi.fn(),
    getSignals: vi.fn(),
    getPositions: vi.fn(),
    getIntents: vi.fn(),
  },
}));

// jsdom has no WebSocket; the stream hook has its own unit tests.
vi.mock('@/hooks/useCandleStream', () => ({
  useCandleStream: vi.fn(() => ({ liveBars: [], status: 'off' })),
}));

import { marketApi } from '@/api/market';
import { useCandleStream } from '@/hooks/useCandleStream';

const meta: MarketMeta = {
  generated_at: '2026-07-02T00:00:00+00:00',
  cached: false,
  supported_intervals: [
    { interval: '5m', source: 'native', source_interval: null },
    { interval: '1d', source: 'aggregate', source_interval: '1h' },
  ],
  series: [
    {
      exchange: 'binance',
      symbol: 'BTC-USDT',
      interval: '5m',
      first_open_time: '2026-01-30T06:10:00+00:00',
      last_open_time: '2026-07-01T21:20:00+00:00',
      candle_count: 38754,
    },
  ],
};

function candlesResponse(count: number): CandlesResponse {
  return {
    symbol: 'BTC-USDT',
    exchange: 'binance',
    interval: '5m',
    from: null,
    to: null,
    source: 'native',
    source_interval: null,
    count,
    has_more: false,
    next_before: count > 0 ? '2026-07-01T00:00:00+00:00' : null,
    candles: Array.from({ length: count }, (_, i) => ({
      t: 1_750_000_000 + i * 300,
      o: 100,
      h: 101,
      l: 99,
      c: 100.5,
      v: 10,
      qv: 1000,
      n: 5,
    })),
  };
}

function renderPage(initialEntry = '/markets') {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchInterval: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <MarketsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function signalsResponse(count: number): SignalsResponse {
  return {
    environment: 'live',
    symbol: 'BTC-USDT',
    from: null,
    to: null,
    count,
    signals: Array.from({ length: count }, (_, i) => ({
      t: 1_750_000_000 + i * 300,
      side: i % 2 === 0 ? ('buy' as const) : ('sell' as const),
      status: 'filled',
      price: 60000,
      quantity: 0.5,
      strategy_id: 'example-momentum-v1',
      order_id: `o-${i}`,
    })),
  };
}

function positionsResponse(count: number): PositionsResponse {
  return {
    environment: 'live',
    symbol: 'BTC-USDT',
    count,
    positions: Array.from({ length: count }, (_, i) => ({
      strategy_id: `strategy-${i}`,
      side: 'short' as const,
      quantity: 0.0083,
      avg_entry_price: 59694.9,
      current_price: 61159.6,
      unrealized_pnl: -12.95,
      opened_at: 1779858342,
    })),
  };
}

function intentsResponse(count: number): IntentsResponse {
  return {
    environment: 'live',
    symbol: 'BTC-USDT',
    count,
    intents: Array.from({ length: count }, (_, i) => ({
      t: 1_750_000_000 + i * 300,
      verdict: 'rejected' as const,
      direction: 'long',
      strategy_id: 'example-momentum-v1',
      quantity: null,
      reason: 'max_exposure',
      intent_id: `i-${i}`,
    })),
  };
}

describe('MarketsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear(); // dock collapse state persists by design
    vi.mocked(marketApi.getMeta).mockResolvedValue(meta);
    vi.mocked(marketApi.getCandles).mockResolvedValue(candlesResponse(3));
    vi.mocked(marketApi.getSignals).mockResolvedValue(signalsResponse(0));
    vi.mocked(marketApi.getPositions).mockResolvedValue(positionsResponse(0));
    vi.mocked(marketApi.getIntents).mockResolvedValue(intentsResponse(0));
    vi.mocked(useCandleStream).mockReturnValue({ liveBars: [], status: 'off' });
  });

  // --- Order-entry dock (beside the chart, collapsible) --------------------

  test('the order panel is docked beside the chart, expanded by default', async () => {
    renderPage();
    await screen.findByTestId('mock-chart');

    // Docked, not three sections below the chart.
    const dock = document.querySelector('#chart-trade-dock');
    expect(dock).not.toBeNull();
    expect(dock?.closest('.chart-dock')).not.toBeNull();
    expect(screen.getByRole('button', { name: /Trade/ })).toHaveAttribute('aria-expanded', 'true');
  });

  test('collapsing hides the panel and is remembered across mounts', async () => {
    renderPage();
    await screen.findByTestId('mock-chart');

    fireEvent.click(screen.getByRole('button', { name: /Trade/ }));
    expect(document.querySelector('#chart-trade-dock')).toBeNull();
    expect(screen.getByRole('button', { name: /Trade/ })).toHaveAttribute('aria-expanded', 'false');

    // A layout choice the operator made should survive a reload.
    cleanup();
    renderPage();
    await screen.findByTestId('mock-chart');
    expect(document.querySelector('#chart-trade-dock')).toBeNull();
  });

  test('loads and renders the chart with fetched candles', async () => {
    renderPage();

    expect(screen.getByTestId('chart-loading')).toBeInTheDocument();

    const chart = await screen.findByTestId('mock-chart');
    expect(chart).toHaveAttribute('data-count', '3');
    expect(screen.getByTestId('chart-status')).toHaveTextContent('3 candles');
    expect(marketApi.getCandles).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: 'BTC-USDT', exchange: 'binance', interval: '1h', limit: 600 }),
    );
  });

  test('defaults come from the spec: BTC-USDT / binance / 1h', async () => {
    renderPage();
    await screen.findByTestId('mock-chart');

    const activeInterval = screen.getByRole('button', { name: '1h', pressed: true });
    expect(activeInterval).toBeInTheDocument();
    expect(screen.getByLabelText(/symbol/i)).toHaveValue('BTC-USDT');
    expect(screen.getByLabelText(/exchange/i)).toHaveValue('binance');
  });

  test('reads selection from the URL', async () => {
    vi.mocked(marketApi.getCandles).mockResolvedValue({
      ...candlesResponse(2),
      symbol: 'ETH-USDT',
      interval: '1h',
    });
    renderPage('/markets?symbol=ETH-USDT&interval=1h');
    await screen.findByTestId('mock-chart');

    expect(marketApi.getCandles).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: 'ETH-USDT', interval: '1h' }),
    );
  });

  test('switching interval refetches with the new interval', async () => {
    renderPage();
    await screen.findByTestId('mock-chart');

    fireEvent.click(screen.getByRole('button', { name: '1h' }));

    await waitFor(() => {
      expect(marketApi.getCandles).toHaveBeenCalledWith(
        expect.objectContaining({ interval: '1h' }),
      );
    });
  });

  test('shows the empty state with coverage hint when no candles come back', async () => {
    vi.mocked(marketApi.getCandles).mockResolvedValue(candlesResponse(0));
    renderPage('/markets?interval=5m'); // pin to the 5m series the mock meta covers

    const empty = await screen.findByTestId('chart-empty');
    expect(empty).toHaveTextContent('No candles in this range');
    expect(empty).toHaveTextContent('2026-01-30T06:10:00+00:00');
  });

  test('shows the error state with a retry button on API failure', async () => {
    vi.mocked(marketApi.getCandles).mockRejectedValue(new Error('market API error: 502'));
    renderPage();

    const error = await screen.findByTestId('chart-error');
    expect(error).toHaveTextContent('Failed to load candles');
    expect(error).toHaveTextContent('502');

    vi.mocked(marketApi.getCandles).mockResolvedValue(candlesResponse(1));
    fireEvent.click(screen.getByRole('button', { name: /retry/i }));
    expect(await screen.findByTestId('mock-chart')).toBeInTheDocument();
  });

  test('refuses an absurdly wide explicit range', async () => {
    renderPage('/markets?from=2020-01-01T00:00:00Z&interval=5m');

    await screen.findByTestId('mock-chart');
    expect(screen.getByText(/exceeds the/i)).toBeInTheDocument();
  });

  test('overlays live bars onto the chart and shows the live indicator', async () => {
    const base = candlesResponse(3);
    const liveBar = { ...base.candles[2], t: base.candles[2].t + 300, c: 123.45 };
    vi.mocked(useCandleStream).mockReturnValue({ liveBars: [liveBar], status: 'live' });
    renderPage('/markets?interval=5m'); // live-stream assertion pins to 5m

    const chart = await screen.findByTestId('mock-chart');
    await waitFor(() => {
      // 3 historical + 1 live once the candles query resolves
      expect(chart).toHaveAttribute('data-count', '4');
    });
    expect(screen.getByTestId('stream-status')).toHaveTextContent('live');
    expect(useCandleStream).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: 'BTC-USDT', interval: '5m', enabled: true }),
    );
  });

  test('disables the stream when an explicit upper bound is set', async () => {
    renderPage('/markets?to=2026-06-01T00:00:00Z');
    await screen.findByTestId('mock-chart');

    expect(useCandleStream).toHaveBeenCalledWith(expect.objectContaining({ enabled: false }));
    expect(screen.queryByTestId('stream-status')).not.toBeInTheDocument();
  });

  test('renders signal markers and the overlay legend by default (live)', async () => {
    vi.mocked(marketApi.getSignals).mockResolvedValue(signalsResponse(2));
    renderPage();

    const chart = await screen.findByTestId('mock-chart');
    await waitFor(() => expect(chart).toHaveAttribute('data-markers', '2'));
    expect(screen.getByTestId('signals-status')).toHaveTextContent('2 signals (live)');
    expect(marketApi.getSignals).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: 'BTC-USDT', environment: 'live' }),
    );
  });

  test('signals=off disables the overlay fetch', async () => {
    renderPage('/markets?signals=off');
    await screen.findByTestId('mock-chart');

    expect(marketApi.getSignals).not.toHaveBeenCalled();
    expect(screen.queryByTestId('signals-status')).not.toBeInTheDocument();
  });

  test('signals=paper queries the paper environment', async () => {
    renderPage('/markets?signals=paper');
    await screen.findByTestId('mock-chart');

    await waitFor(() => {
      expect(marketApi.getSignals).toHaveBeenCalledWith(
        expect.objectContaining({ environment: 'paper' }),
      );
    });
  });

  test('renders open positions as entry lines with a status chip (default live)', async () => {
    vi.mocked(marketApi.getPositions).mockResolvedValue(positionsResponse(1));
    renderPage();

    const chart = await screen.findByTestId('mock-chart');
    await waitFor(() => expect(chart).toHaveAttribute('data-lines', '1'));
    expect(screen.getByTestId('positions-status')).toHaveTextContent(
      'SHORT 0.0083 @ 59,694.9 (uPnL -12.95)',
    );
    expect(marketApi.getPositions).toHaveBeenCalledWith({
      symbol: 'BTC-USDT',
      environment: 'live',
    });
  });

  test('positions=off disables the overlay fetch', async () => {
    renderPage('/markets?positions=off');
    await screen.findByTestId('mock-chart');

    expect(marketApi.getPositions).not.toHaveBeenCalled();
    expect(screen.queryByTestId('positions-status')).not.toBeInTheDocument();
  });

  test('shows a no-open-position chip when the book is flat', async () => {
    renderPage();
    await screen.findByTestId('mock-chart');

    expect(await screen.findByTestId('positions-status')).toHaveTextContent('no open position (live)');
  });

  test('renders rejected intents as markers alongside signal markers', async () => {
    vi.mocked(marketApi.getSignals).mockResolvedValue(signalsResponse(2));
    vi.mocked(marketApi.getIntents).mockResolvedValue(intentsResponse(3));
    renderPage();

    const chart = await screen.findByTestId('mock-chart');
    await waitFor(() => expect(chart).toHaveAttribute('data-markers', '5')); // 2 signals + 3 intents
    expect(screen.getByTestId('signals-status')).toHaveTextContent('2 signals (live)');
    expect(screen.getByTestId('intents-status')).toHaveTextContent('3 rejected intents (live)');
    expect(marketApi.getIntents).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: 'BTC-USDT', environment: 'live', verdict: 'rejected' }),
    );
  });

  test('intents=off disables the overlay fetch', async () => {
    renderPage('/markets?intents=off');
    await screen.findByTestId('mock-chart');

    expect(marketApi.getIntents).not.toHaveBeenCalled();
    expect(screen.queryByTestId('intents-status')).not.toBeInTheDocument();
  });

  test('does not render live bars alone while history is still loading', async () => {
    // A live bar arriving before the historical query resolves must not
    // draw a degenerate 1-bar chart (its viewport would then be
    // "preserved" when history prepends).
    vi.mocked(marketApi.getCandles).mockReturnValue(new Promise(() => {}));
    vi.mocked(useCandleStream).mockReturnValue({
      liveBars: [{ t: 1_750_000_000, o: 100, h: 101, l: 99, c: 100.5, v: 10, qv: 1000, n: 5 }],
      status: 'live',
    });
    renderPage();

    expect(await screen.findByTestId('chart-loading')).toBeInTheDocument();
    expect(screen.queryByTestId('mock-chart')).not.toBeInTheDocument();
  });
});
