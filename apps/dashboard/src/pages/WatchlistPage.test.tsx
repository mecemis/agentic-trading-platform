import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { WatchlistPage } from './WatchlistPage';
import type { WatchlistEntry, WatchlistResponse } from '@/types/watchlist';

vi.mock('@/api/watchlist', () => ({
  watchlistApi: {
    list: vi.fn(),
    add: vi.fn(),
    refresh: vi.fn(),
    remove: vi.fn(),
  },
}));

import { watchlistApi } from '@/api/watchlist';

const btc: WatchlistEntry = {
  entry_id: 'e1',
  owner: 'operator',
  symbol: 'BTC-USDT',
  exchange: 'binance',
  added_at: '2026-07-01T10:00:00+00:00',
  entry_price: 100000,
  entry_price_source: 'candle_1m',
  last_price: 105000,
  last_price_at: '2026-07-07T12:00:00+00:00',
  current_change_pct: 5,
  highest_price_since_added: 110000,
  lowest_price_since_added: 92000,
  max_gain_pct: 10,
  max_drawdown_pct: -8,
  updated_at: '2026-07-07T12:00:00+00:00',
  note: null,
};

const eth: WatchlistEntry = {
  ...btc,
  entry_id: 'e2',
  symbol: 'ETH-USDT',
  added_at: '2026-07-05T10:00:00+00:00',
  entry_price: 3000,
  last_price: 2880,
  current_change_pct: -4,
  highest_price_since_added: 3050,
  lowest_price_since_added: 2850,
  max_gain_pct: 1.67,
  max_drawdown_pct: -5,
};

function listResponse(entries: readonly WatchlistEntry[]): WatchlistResponse {
  return {
    generated_at: '2026-07-07T12:00:00+00:00',
    owner: 'operator',
    count: entries.length,
    entries,
  };
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <WatchlistPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(watchlistApi.list).mockReset();
  vi.mocked(watchlistApi.add).mockReset();
  vi.mocked(watchlistApi.remove).mockReset();
  vi.mocked(watchlistApi.refresh).mockReset();
});

describe('WatchlistPage', () => {
  test('renders entries with computed columns and tone classes', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, eth]));

    renderPage();

    expect(await screen.findByText('BTC-USDT')).toBeInTheDocument();
    expect(screen.getByText('105,000.00')).toBeInTheDocument(); // last price
    expect(screen.getByText('100,000.00')).toBeInTheDocument(); // entry price

    const gain = screen.getByText('+5.00%');
    expect(gain.className).toContain('watchlist__pct--positive');
    const loss = screen.getByText('-4.00%');
    expect(loss.className).toContain('watchlist__pct--negative');

    // extremes: high/max gain and low/max drawdown
    expect(screen.getByText('110,000.00')).toBeInTheDocument();
    expect(screen.getByText('+10.00%')).toBeInTheDocument();
    expect(screen.getByText('92,000.00')).toBeInTheDocument();
    expect(screen.getByText('-8.00%')).toBeInTheDocument();
  });

  test('adds a pair through the form and clears the input', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([]));
    vi.mocked(watchlistApi.add).mockResolvedValue({ created: true, entry: btc });

    renderPage();
    const input = await screen.findByLabelText('Pair to add');
    fireEvent.change(input, { target: { value: 'btc-usdt' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add pair' }));

    await waitFor(() => {
      expect(watchlistApi.add).toHaveBeenCalledWith('BTC-USDT', 'binance', undefined);
    });
    await waitFor(() => {
      expect((input as HTMLInputElement).value).toBe('');
    });
  });

  test('shows the API error when adding an unsupported pair', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([]));
    vi.mocked(watchlistApi.add).mockRejectedValue(
      new Error('watchlist API error: no 1m price data for NOPE-USDT on binance'),
    );

    renderPage();
    const input = await screen.findByLabelText('Pair to add');
    fireEvent.change(input, { target: { value: 'NOPE-USDT' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add pair' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('no 1m price data');
  });

  test('search filters by pair name', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, eth]));

    renderPage();
    await screen.findByText('BTC-USDT');

    fireEvent.change(screen.getByPlaceholderText('Search pair…'), { target: { value: 'eth' } });

    expect(screen.queryByText('BTC-USDT')).not.toBeInTheDocument();
    expect(screen.getByText('ETH-USDT')).toBeInTheDocument();
  });

  test('top gainers sort puts the biggest gainer first', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([eth, btc]));

    renderPage();
    await screen.findByText('BTC-USDT');

    fireEvent.change(screen.getByLabelText('Sort'), { target: { value: 'top_gainers' } });

    const rows = screen.getAllByRole('row').slice(1); // drop header
    expect(rows[0]).toHaveTextContent('BTC-USDT');
    expect(rows[1]).toHaveTextContent('ETH-USDT');
  });

  test('remove flows through the confirm dialog', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc]));
    vi.mocked(watchlistApi.remove).mockResolvedValue(undefined);

    renderPage();
    await screen.findByText('BTC-USDT');

    fireEvent.click(screen.getByTitle('Remove BTC-USDT'));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));

    await waitFor(() => {
      expect(watchlistApi.remove).toHaveBeenCalledWith('e1');
    });
  });

  test('empty watchlist shows the empty state', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([]));

    renderPage();

    expect(await screen.findByText('No crypto pairs watched yet.')).toBeInTheDocument();
  });
});

describe('WatchlistPage market tabs', () => {
  const imvt: WatchlistEntry = {
    ...btc,
    entry_id: 'e3',
    symbol: 'IMVT',
    exchange: 'alpaca',
    entry_price_source: 'candle_1d',
    entry_price: 20,
    last_price: 22,
    current_change_pct: 10,
  };

  beforeEach(() => {
    vi.mocked(watchlistApi.list).mockReset();
    vi.mocked(watchlistApi.add).mockReset();
  });

  function renderAt(route: string) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>
          <WatchlistPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  test('crypto and equities are separated, not mixed into one list', async () => {
    // They trade on different clocks and different bars: a row that updated 30
    // seconds ago sorted beside one that updates once a session reads as the
    // second one being broken.
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, imvt]));
    renderAt('/watchlist');
    expect(await screen.findByText('BTC-USDT')).toBeInTheDocument();
    expect(screen.queryByText('IMVT')).toBeNull();

    fireEvent.click(screen.getByRole('tab', { name: /US equities/i }));
    expect(await screen.findByText('IMVT')).toBeInTheDocument();
    expect(screen.queryByText('BTC-USDT')).toBeNull();
  });

  test('a deep link opens the equity tab directly', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, imvt]));
    renderAt('/watchlist?market=equity');
    expect(await screen.findByText('IMVT')).toBeInTheDocument();
  });

  test('the add form offers only venues that can accept the symbol', async () => {
    // A US ticker sent to a crypto venue is rejected as a malformed pair — the
    // form must not be able to compose that request at all.
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([]));
    renderAt('/watchlist?market=equity');
    await waitFor(() => expect(screen.getByRole('tab', { name: /US equities/i })).toHaveAttribute('aria-selected', 'true'));
    const select = screen.getByRole('combobox', { name: /exchange/i });
    expect(within(select).getByRole('option', { name: 'alpaca' })).toBeInTheDocument();
    expect(within(select).queryByRole('option', { name: 'binance' })).toBeNull();
  });

  test('a daily-tracked row says so rather than looking stale', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([imvt]));
    renderAt('/watchlist?market=equity');
    expect(await screen.findByText('daily')).toBeInTheDocument();
  });

  test('each tab explains its own empty state', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc]));
    renderAt('/watchlist?market=equity');
    expect(await screen.findByText('No US equities watched yet.')).toBeInTheDocument();
  });
});

const ntgaz: WatchlistEntry = {
  ...btc,
  entry_id: 'e-ntgaz',
  symbol: 'NTGAZ',
  exchange: 'bist',
  entry_price: 11.3,
  entry_price_source: 'candle_1d',
  last_price: 11.3,
  current_change_pct: 0,
};

const thyao: WatchlistEntry = {
  ...ntgaz,
  entry_id: 'e-thyao',
  symbol: 'THYAO',
  entry_price: 290,
  last_price: 296,
  current_change_pct: 2.07,
};

describe('WatchlistPage BIST tab', () => {
  test('clicking the BIST tab opens it', async () => {
    // The bug this pins was silent: selectMarket named 'equity' explicitly and
    // DELETED the URL param for anything else, so a third tab fell into the
    // delete branch and the page read back the crypto default. Clicking Borsa
    // İstanbul looked like nothing happened.
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, ntgaz, thyao]));

    renderPage();
    await screen.findByText('BTC-USDT');

    fireEvent.click(screen.getByRole('tab', { name: /Borsa İstanbul/ }));

    expect(await screen.findByText('NTGAZ')).toBeInTheDocument();
    expect(screen.getByText('THYAO')).toBeInTheDocument();
    expect(screen.queryByText('BTC-USDT')).not.toBeInTheDocument();
  });

  test('BIST shares stay off the crypto tab', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, ntgaz]));

    renderPage();

    expect(await screen.findByText('BTC-USDT')).toBeInTheDocument();
    expect(screen.queryByText('NTGAZ')).not.toBeInTheDocument();
  });
});

describe('WatchlistPage bulk removal', () => {
  test('no destructive control appears until a row is ticked', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, eth]));

    renderPage();
    await screen.findByText('BTC-USDT');

    // A permanently visible bulk-delete invites the accident it warns about.
    expect(screen.queryByRole('button', { name: /Remove selected/i })).not.toBeInTheDocument();
  });

  test('removes every ticked row behind one confirmation', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([ntgaz, thyao]));
    vi.mocked(watchlistApi.remove).mockResolvedValue(undefined as never);

    renderPage();
    fireEvent.click(screen.getByRole('tab', { name: /Borsa İstanbul/ }));
    await screen.findByText('NTGAZ');

    fireEvent.click(screen.getByLabelText('Select NTGAZ'));
    fireEvent.click(screen.getByLabelText('Select THYAO'));
    fireEvent.click(screen.getByRole('button', { name: /Remove selected/i }));

    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: /remove|confirm/i }));

    await waitFor(() => expect(vi.mocked(watchlistApi.remove)).toHaveBeenCalledTimes(2));
    const removed = vi.mocked(watchlistApi.remove).mock.calls.map((call) => call[0]).sort();
    expect(removed).toEqual(['e-ntgaz', 'e-thyao']);
  });

  test('select-all takes only the rows currently shown', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, ntgaz, thyao]));

    renderPage();
    fireEvent.click(screen.getByRole('tab', { name: /Borsa İstanbul/ }));
    await screen.findByText('NTGAZ');

    fireEvent.click(screen.getByLabelText('Select every row shown'));

    // The crypto row is on another tab. Sweeping it in would delete something
    // the operator never saw.
    expect(await screen.findByText('2 selected')).toBeInTheDocument();
  });

  test('changing tab clears the selection', async () => {
    vi.mocked(watchlistApi.list).mockResolvedValue(listResponse([btc, ntgaz]));

    renderPage();
    fireEvent.click(screen.getByRole('tab', { name: /Borsa İstanbul/ }));
    await screen.findByText('NTGAZ');
    fireEvent.click(screen.getByLabelText('Select NTGAZ'));
    await screen.findByText('1 selected');

    fireEvent.click(screen.getByRole('tab', { name: /Crypto/i }));

    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /Remove selected/i })).not.toBeInTheDocument(),
    );
  });
});
