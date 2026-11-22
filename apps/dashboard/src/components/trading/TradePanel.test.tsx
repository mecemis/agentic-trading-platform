import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { TradePanel } from './TradePanel';
import { tradingApi } from '@/api/trading';
import { accountsApi } from '@/api/accounts';
import type { MarketSessionState } from '@/types/market';

vi.mock('@/api/trading', () => ({ tradingApi: { manualOrder: vi.fn() } }));
vi.mock('@/api/accounts', () => ({
  accountsApi: { balance: vi.fn(), positions: vi.fn(), equityAccount: vi.fn(), venue: vi.fn(), venues: vi.fn() },
}));

// Market session is consumed only on the equity path (crypto ignores it via
// isEquityExchange). A hoisted holder lets each test pick open/closed/absent.
const sess = vi.hoisted(() => ({ current: undefined as MarketSessionState | undefined }));
vi.mock('@/hooks/useCandles', () => ({ useMarketSession: () => ({ data: sess.current }) }));

const OPEN_SESSION: MarketSessionState = {
  exchange: 'alpaca',
  as_of: '2026-07-15T15:00:00Z',
  is_24_7: false,
  state: 'open',
  session: {
    trading_date: '2026-07-15',
    open_at: '2026-07-15T13:30:00Z',
    close_at: '2026-07-15T20:00:00Z',
    is_early_close: false,
  },
  previous_session_close: '2026-07-14T20:00:00Z',
  next_session_open: '2026-07-16T13:30:00Z',
  data_delay_minutes: 16,
};
const CLOSED_SESSION: MarketSessionState = {
  ...OPEN_SESSION,
  state: 'closed',
  session: null,
  next_session_open: '2026-07-15T13:30:00Z',
};

function renderPanel(lastPrice: number | null = 50000) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TradePanel symbol="BTC-USDT" exchange="binance" lastPrice={lastPrice} />
    </QueryClientProvider>,
  );
}

describe('TradePanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sess.current = undefined;
    vi.mocked(accountsApi.balance).mockResolvedValue({
      total_equity: '1000',
      available_balance: '1000',
      margin_used: '0',
      unrealized_pnl: '0',
    });
    vi.mocked(accountsApi.positions).mockResolvedValue([]);
    vi.mocked(accountsApi.equityAccount).mockResolvedValue({
      environment: 'paper',
      balance: { total_equity: '100000', available_balance: '100000', margin_used: '0', unrealized_pnl: '0' },
      positions: [],
    });
    // Matches the deployed default: futures testnet. The panel used to call
    // this "Spot Trade" with a real-funds warning on both counts.
    vi.mocked(accountsApi.venue).mockResolvedValue({
      exchange: 'binance',
      market_type: 'futures',
      network: 'testnet',
      real_money: false,
    });
    // Two venues: the armed-nowhere Binance testnet perp, and an OKX spot venue
    // that is named but has no adapter yet.
    vi.mocked(accountsApi.venues).mockResolvedValue({
      default: 'binance-global-perp',
      venues: [
        {
          venue: 'binance-global-perp',
          exchange: 'binance',
          market_type: 'futures',
          network: 'testnet',
          real_money: false,
          is_default: true,
          tradeable: true,
          caps: {
            armed: false,
            symbol_whitelist: [],
            max_order_notional_quote: 0,
            max_daily_notional_quote: 0,
            spent_today_quote: '0',
          },
        },
        {
          venue: 'okx-spot',
          exchange: 'okx',
          market_type: 'spot',
          network: 'mock',
          real_money: false,
          is_default: false,
          tradeable: false,
          caps: {
            armed: false,
            symbol_whitelist: [],
            max_order_notional_quote: 0,
            max_daily_notional_quote: 0,
            spent_today_quote: '0',
          },
        },
      ],
    });
  });

  test('buy derives base quantity from the quote total and submits', async () => {
    vi.mocked(tradingApi.manualOrder).mockResolvedValue({
      verdict: 'approved',
      intent_id: 'manual-1',
      symbol: 'BTC-USDT',
      direction: 'long',
      environment: 'paper',
    });

    renderPanel(50000);
    fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
    fireEvent.click(screen.getByRole('button', { name: 'Buy BTC' }));

    await waitFor(() =>
      expect(tradingApi.manualOrder).toHaveBeenCalledWith({
        environment: 'paper',
        exchange: 'binance',
        symbol: 'BTC-USDT',
        side: 'buy',
        quantity: '0.01000000', // 500 / 50000
        reference_price: '50000',
        confirm: false,
      }),
    );
    expect(await screen.findByText(/Order approved and sent to paper/)).toBeInTheDocument();
  });

  test('sell 100% fills from available base and submits a sell', async () => {
    vi.mocked(accountsApi.positions).mockResolvedValue([
      { symbol: 'BTC-USDT', side: 'long', quantity: '0.5', avg_entry_price: '0', unrealized_pnl: '0' },
    ]);
    vi.mocked(tradingApi.manualOrder).mockResolvedValue({
      verdict: 'approved',
      intent_id: 'manual-2',
      symbol: 'BTC-USDT',
      direction: 'close_long',
      environment: 'paper',
    });

    renderPanel(50000);
    // Wait for the wallet position to hydrate the Sell avail.
    await screen.findByText('0.5 BTC');
    fireEvent.click(screen.getByRole('button', { name: 'Sell 100%' }));
    fireEvent.click(screen.getByRole('button', { name: 'Sell BTC' }));

    await waitFor(() =>
      expect(tradingApi.manualOrder).toHaveBeenCalledWith(
        expect.objectContaining({ side: 'sell', quantity: '0.50000000', reference_price: '50000' }),
      ),
    );
  });

  test('live order stays disabled until the symbol is typed to confirm', () => {
    renderPanel(50000);
    fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    const buy = screen.getByRole('button', { name: 'Buy BTC' });
    expect(buy).toBeDisabled();

    fireEvent.change(screen.getByLabelText('Type symbol to confirm live order'), {
      target: { value: 'btc-usdt' },
    });
    expect(buy).toBeEnabled();
  });

  test('live names the execution venue instead of implying spot real money', async () => {
    renderPanel(50000);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    // The account the order would actually reach, and the market it trades.
    expect(await screen.findByText('Binance · Perp · TESTNET')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /Perp Trade/ })).toBeInTheDocument();
    // A testnet order spends nothing — do not claim otherwise.
    expect(screen.getByText(/NOT real funds/)).toBeInTheDocument();
    expect(screen.queryByText(/uses real funds/)).not.toBeInTheDocument();
  });

  test('armed mainnet spot keeps the real-funds warning and the spot heading', async () => {
    // /venues is the authoritative source (it names the default and carries
    // caps); /venue is the legacy single read used only until it loads.
    vi.mocked(accountsApi.venues).mockResolvedValue({
      default: 'binance-global-spot',
      venues: [
        {
          venue: 'binance-global-spot',
          exchange: 'binance',
          market_type: 'spot',
          network: 'mainnet',
          real_money: true,
          is_default: true,
          tradeable: true,
          caps: {
            armed: true,
            symbol_whitelist: ['BTC-USDT'],
            max_order_notional_quote: 50,
            max_daily_notional_quote: 200,
            spent_today_quote: '0',
          },
        },
      ],
    });
    vi.mocked(accountsApi.venue).mockResolvedValue({
      exchange: 'binance',
      market_type: 'spot',
      network: 'mainnet',
      real_money: true,
    });

    renderPanel(50000);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    expect(await screen.findByText('Binance · Spot · MAINNET')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /Spot Trade/ })).toBeInTheDocument();
    expect(screen.getByText(/uses real funds/)).toBeInTheDocument();
  });

  test('an unreadable venue keeps the conservative real-funds wording', async () => {
    vi.mocked(accountsApi.venue).mockRejectedValue(new Error('live-execution unreachable'));
    vi.mocked(accountsApi.venues).mockRejectedValue(new Error('live-execution unreachable'));

    renderPanel(50000);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    expect(await screen.findByText('Venue unknown')).toBeInTheDocument();
    expect(screen.getByText(/uses real funds/)).toBeInTheDocument();
  });

  test('paper shows no venue badge — it reaches no exchange', async () => {
    renderPanel(50000);
    await waitFor(() => expect(accountsApi.venue).toHaveBeenCalled());
    expect(screen.queryByText(/TESTNET/)).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: /^Trade BTC-USDT/ })).toBeInTheDocument();
  });

  test('perp position size is not labelled as an available holding', async () => {
    vi.mocked(accountsApi.positions).mockResolvedValue([
      { symbol: 'BTC-USDT', side: 'long', quantity: '0.0022', avg_entry_price: '64982.3', unrealized_pnl: '0' },
    ]);

    renderPanel(64973);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    // "Avail 0.0022 BTC" read as spot coins in the wallet; it is an open long.
    expect(await screen.findByText('Position')).toBeInTheDocument();
  });

  test('surfaces a risk-engine rejection', async () => {
    vi.mocked(tradingApi.manualOrder).mockResolvedValue({
      verdict: 'rejected',
      intent_id: 'manual-3',
      symbol: 'BTC-USDT',
      direction: 'long',
      environment: 'paper',
      reason: 'max_notional exceeded',
    });

    renderPanel(50000);
    fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
    fireEvent.click(screen.getByRole('button', { name: 'Buy BTC' }));

    expect(await screen.findByText(/Rejected by risk engine: max_notional exceeded/)).toBeInTheDocument();
  });

  test('without a live price, both sides are disabled with a hint', () => {
    renderPanel(null);
    expect(screen.getByRole('button', { name: 'Buy BTC' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Sell BTC' })).toBeDisabled();
    expect(screen.getByText(/No live price yet/)).toBeInTheDocument();
  });

  function renderEquity(lastPrice: number | null = 200) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={client}>
        <TradePanel symbol="AAPL" exchange="alpaca" lastPrice={lastPrice} />
      </QueryClientProvider>,
    );
  }

  test('equity buy uses USD and submits with the alpaca venue when the market is open', async () => {
    sess.current = OPEN_SESSION;
    vi.mocked(tradingApi.manualOrder).mockResolvedValue({
      verdict: 'approved',
      intent_id: 'manual-eq-1',
      symbol: 'AAPL',
      direction: 'long',
      environment: 'paper',
    });

    renderEquity(200);
    // Quote label is USD (not USDT) — dollars to spend → shares.
    fireEvent.change(screen.getByLabelText('Buy total (USD)'), { target: { value: '400' } });
    fireEvent.click(screen.getByRole('button', { name: 'Buy AAPL' }));

    await waitFor(() =>
      expect(tradingApi.manualOrder).toHaveBeenCalledWith({
        environment: 'paper',
        exchange: 'alpaca',
        symbol: 'AAPL',
        side: 'buy',
        quantity: '2.00000000', // 400 / 200
        reference_price: '200',
        confirm: false,
      }),
    );
  });

  test('equity order is blocked when the market is closed', () => {
    sess.current = CLOSED_SESSION;
    renderEquity(200);
    expect(screen.getByRole('button', { name: 'Buy AAPL' })).toBeDisabled();
    expect(screen.getByText(/Market closed/)).toBeInTheDocument();
  });

  test('equity live trading is disabled (paper only for now)', () => {
    sess.current = OPEN_SESSION;
    renderEquity(200);
    expect(screen.getByRole('button', { name: 'Live' })).toBeDisabled();
  });

  // --- V4: choosing the execution venue -----------------------------------

  test('live lists the configured venues and preselects the default', async () => {
    renderPanel(50000);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    const binance = await screen.findByRole('button', { name: /Binance · Perp/ });
    expect(binance).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: /OKX · Spot/ })).toBeInTheDocument();
  });

  test('a venue with no adapter yet is shown but disabled', async () => {
    renderPanel(50000);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    // Present rather than hidden: "why isn't OKX here?" is worse than a row
    // that says why.
    const okx = await screen.findByRole('button', { name: /OKX · Spot/ });
    expect(okx).toBeDisabled();
    expect(okx).toHaveTextContent('SOON');
  });

  test('paper shows the picker too, labelled as simulated', async () => {
    // It used to be Live-only, so the operator — who trades on Paper — could
    // never choose an exchange at all. Paper reaches no exchange, but it
    // simulates one, and which one it simulates is the point of rehearsing.
    renderPanel(50000);

    expect(await screen.findByRole('button', { name: /Binance · Perp/ })).toBeInTheDocument();
    expect(screen.getByText('Simulated exchange')).toBeInTheDocument();
  });

  test('live labels the picker as the execution venue, not a simulation', async () => {
    renderPanel(50000);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));

    await screen.findByRole('button', { name: /Binance · Perp/ });
    expect(screen.queryByText('Simulated exchange')).not.toBeInTheDocument();
  });

  test('an exchange with no API key is listed but cannot be picked', async () => {
    // Listing only configured venues left a single option, which reads as "no
    // choice here" when the truth is "the others need a key".
    vi.mocked(accountsApi.venues).mockResolvedValue({
      default: 'binance-global-perp',
      venues: [
        {
          venue: 'binance-global-perp',
          exchange: 'binance',
          market_type: 'futures',
          network: 'testnet',
          real_money: false,
          is_default: true,
          tradeable: true,
          configured: true,
          caps: {
            armed: false,
            symbol_whitelist: [],
            max_order_notional_quote: 0,
            max_daily_notional_quote: 0,
            spent_today_quote: '0',
          },
        },
        {
          venue: 'bybit-perp',
          exchange: 'bybit',
          market_type: 'futures',
          network: 'unconfigured',
          real_money: false,
          is_default: false,
          tradeable: true,
          configured: false,
          caps: null,
        },
      ],
    });

    renderPanel(50000);

    const bybit = await screen.findByRole('button', { name: /Bybit · Perp/ });
    expect(bybit).toBeDisabled();
    // Distinct from SOON: the adapter exists, the credential does not.
    expect(bybit).toHaveTextContent('NO KEY');
  });

  test('the order names the picked venue, not the chart exchange', async () => {
    vi.mocked(accountsApi.venues).mockResolvedValue({
      default: 'binance-global-perp',
      venues: [
        {
          venue: 'binance-global-perp',
          exchange: 'binance',
          market_type: 'futures',
          network: 'testnet',
          real_money: false,
          is_default: true,
          tradeable: true,
          caps: {
            armed: false,
            symbol_whitelist: [],
            max_order_notional_quote: 0,
            max_daily_notional_quote: 0,
            spent_today_quote: '0',
          },
        },
        {
          venue: 'binance-global-spot',
          exchange: 'binance',
          market_type: 'spot',
          network: 'testnet',
          real_money: false,
          is_default: false,
          tradeable: true,
          caps: {
            armed: false,
            symbol_whitelist: [],
            max_order_notional_quote: 0,
            max_daily_notional_quote: 0,
            spent_today_quote: '0',
          },
        },
      ],
    });
    vi.mocked(tradingApi.manualOrder).mockResolvedValue({
      verdict: 'approved',
      intent_id: 'manual-v4',
      symbol: 'BTC-USDT',
      direction: 'long',
      environment: 'live',
    });

    renderPanel(50000);
    fireEvent.click(screen.getByRole('button', { name: 'Live' }));
    fireEvent.click(await screen.findByRole('button', { name: /Binance · Spot/ }));

    // The heading follows the chosen venue's market, not the chart's.
    expect(screen.getByRole('region', { name: /Spot Trade/ })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '100' } });
    fireEvent.change(screen.getByLabelText('Type symbol to confirm live order'), {
      target: { value: 'BTC-USDT' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Buy BTC' }));

    await waitFor(() =>
      expect(tradingApi.manualOrder).toHaveBeenCalledWith(
        expect.objectContaining({ venue: 'binance-global-spot', exchange: 'binance' }),
      ),
    );
  });

  describe('TradePanel protective exits', () => {
    const approved = {
      verdict: 'approved' as const,
      intent_id: 'manual-p1',
      symbol: 'BTC-USDT',
      direction: 'long',
      environment: 'paper',
    };

    const openProtect = () => fireEvent.click(screen.getByLabelText('Protective exits'));

    test('are collapsed by default, so an unprotected order is unchanged', () => {
      renderPanel(50000);
      expect(screen.queryByLabelText('Stop-loss trigger price')).not.toBeInTheDocument();
    });

    test('only the buy side offers them', () => {
      renderPanel(50000);
      // One toggle, not two: a sell closes a position that already has its own.
      expect(screen.getAllByLabelText('Protective exits')).toHaveLength(1);
    });

    test('stop, target and trail ride along with the order', async () => {
      vi.mocked(tradingApi.manualOrder).mockResolvedValue(approved);
      renderPanel(50000);

      fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
      openProtect();
      fireEvent.change(screen.getByLabelText('Stop-loss trigger price'), { target: { value: '47500' } });
      fireEvent.change(screen.getByLabelText('Take-profit trigger price'), { target: { value: '60000' } });
      fireEvent.change(screen.getByLabelText('Trailing stop distance, percent'), { target: { value: '2' } });
      fireEvent.click(screen.getByRole('button', { name: 'Buy BTC' }));

      await waitFor(() =>
        expect(tradingApi.manualOrder).toHaveBeenCalledWith(
          expect.objectContaining({ stop_loss: '47500', take_profit: '60000', trail_pct: '2' }),
        ),
      );
    });

    test('blank fields are omitted rather than sent as empty strings', async () => {
      vi.mocked(tradingApi.manualOrder).mockResolvedValue(approved);
      renderPanel(50000);

      fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
      openProtect();
      fireEvent.change(screen.getByLabelText('Stop-loss trigger price'), { target: { value: '47500' } });
      fireEvent.click(screen.getByRole('button', { name: 'Buy BTC' }));

      await waitFor(() => expect(tradingApi.manualOrder).toHaveBeenCalled());
      const body = vi.mocked(tradingApi.manualOrder).mock.calls[0][0];
      expect(body.stop_loss).toBe('47500');
      expect('take_profit' in body).toBe(false);
      expect('trail_pct' in body).toBe(false);
    });

    test('collapsing the section drops the protection instead of sending it hidden', async () => {
      vi.mocked(tradingApi.manualOrder).mockResolvedValue(approved);
      renderPanel(50000);

      fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
      openProtect();
      fireEvent.change(screen.getByLabelText('Stop-loss trigger price'), { target: { value: '47500' } });
      openProtect(); // collapse again
      fireEvent.click(screen.getByRole('button', { name: 'Buy BTC' }));

      await waitFor(() => expect(tradingApi.manualOrder).toHaveBeenCalled());
      expect('stop_loss' in vi.mocked(tradingApi.manualOrder).mock.calls[0][0]).toBe(false);
    });

    test('a stop above the price blocks the order and says why', () => {
      renderPanel(50000);
      fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
      openProtect();
      fireEvent.change(screen.getByLabelText('Stop-loss trigger price'), { target: { value: '60000' } });

      expect(screen.getByText('Stop must be below the current price.')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Buy BTC' })).toBeDisabled();
    });

    test('a target below the price blocks the order and says why', () => {
      renderPanel(50000);
      fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
      openProtect();
      fireEvent.change(screen.getByLabelText('Take-profit trigger price'), { target: { value: '40000' } });

      expect(screen.getByText('Target must be above the current price.')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Buy BTC' })).toBeDisabled();
    });

    test('an out-of-range trail blocks the order', () => {
      renderPanel(50000);
      fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
      openProtect();
      fireEvent.change(screen.getByLabelText('Trailing stop distance, percent'), { target: { value: '80' } });

      expect(screen.getByText(/Trail must be between/)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Buy BTC' })).toBeDisabled();
    });

    test('valid levels are echoed back as a distance from the price', () => {
      renderPanel(50000);
      openProtect();
      fireEvent.change(screen.getByLabelText('Stop-loss trigger price'), { target: { value: '47500' } });

      expect(screen.getByText(/stop 5.00% below/)).toBeInTheDocument();
    });

    test('the confirmation reports what the SERVER armed, not the form', async () => {
      vi.mocked(tradingApi.manualOrder).mockResolvedValue({
        ...approved,
        stop_loss: '47500',
        trail_distance_bps: 250,
      });
      renderPanel(50000);

      fireEvent.change(screen.getByLabelText('Buy total (USDT)'), { target: { value: '500' } });
      openProtect();
      fireEvent.change(screen.getByLabelText('Stop-loss trigger price'), { target: { value: '47500' } });
      fireEvent.click(screen.getByRole('button', { name: 'Buy BTC' }));

      expect(await screen.findByText(/Protection armed: stop 47500, trail 2.5%/)).toBeInTheDocument();
    });
  });
});
