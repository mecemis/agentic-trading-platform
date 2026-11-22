/**
 * The wallet, after Holdings was folded into it.
 *
 * Three things decide whether a number here is trustworthy, and each has a test:
 *
 *   1. The portfolio total counts REAL money only. A testnet wallet is play
 *      money the exchange handed out; adding it overstates what the operator has
 *      by whatever the sandbox was seeded with.
 *   2. Picking an exchange moves the whole page — balance, assets AND positions
 *      — to that exchange. That is the reason the two pages became one.
 *   3. An asset the exchange did not value reads as unknown, never as zero.
 */

import { render, screen, fireEvent, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { AccountsPage } from './AccountsPage';
import { accountsApi } from '@/api/accounts';
import type { Holdings, HoldingsVenue } from '@/api/accounts';

vi.mock('@/api/accounts', () => ({ accountsApi: { holdings: vi.fn() } }));

function venue(overrides: Partial<HoldingsVenue> = {}): HoldingsVenue {
  return {
    venue: 'binance-global-perp',
    exchange: 'binance',
    market_type: 'futures',
    network: 'testnet',
    real_money: false,
    is_default: true,
    tradeable: true,
    read_only: false,
    account_scope: 'binance-global-perp',
    counted_in_total: true,
    caps: null,
    balance: {
      total_equity: '4800.00',
      available_balance: '4000.00',
      margin_used: '800.00',
      unrealized_pnl: '-10.00',
    },
    positions: [
      { symbol: 'BTC-USDT', side: 'long', quantity: '0.5', avg_entry_price: '60000', unrealized_pnl: '25' },
    ],
    assets: [{ asset: 'USDT', free: '4800', locked: '0', total: '4800', quote_value: '4800' }],
    error: null,
    configured: true,
    ...overrides,
  };
}

const OKX = venue({
  venue: 'okx-perp',
  exchange: 'okx',
  network: 'mainnet',
  real_money: true,
  is_default: false,
  tradeable: false,
  read_only: true,
  account_scope: 'okx',
  balance: { total_equity: '31754.18', available_balance: '0.42', margin_used: '0', unrealized_pnl: '0' },
  positions: [],
  assets: [{ asset: 'XAUT', free: '7.28', locked: '0.5', total: '7.78', quote_value: '31753.76' }],
});

function renderPage(payload: Partial<Holdings> = {}) {
  vi.mocked(accountsApi.holdings).mockResolvedValue({
    default_venue: 'binance-global-perp',
    quote_total: '31754.18',
    sandbox_total: '4800.00',
    venues: [venue(), OKX],
    equity: null,
    ...payload,
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <AccountsPage />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

/** The exchange row of the picker, so a chip is never confused with a table
 *  cell or with the market row beneath it. */
async function picker(container: HTMLElement) {
  await screen.findByText(/Total, real funds/i);
  return within(container.querySelector('.venue-picker__options') as HTMLElement);
}

/** The market row (Spot / Perp) for whichever exchange is selected. */
function markets(container: HTMLElement) {
  return within(container.querySelector('.venue-picker__markets') as HTMLElement);
}

describe('AccountsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('the portfolio total is real money only', async () => {
    renderPage();

    const card = (await screen.findByText(/Total, real funds/i)).closest('.metric-card');
    expect(card).not.toBeNull();
    // Real total, NOT real + sandbox (which would read 36,554.18).
    expect(within(card as HTMLElement).getByText(/31,754\.18/)).toBeInTheDocument();
  });

  test('sandbox money is shown as its own figure, not folded in', async () => {
    renderPage();

    const card = (await screen.findByText(/Sandbox \(not counted\)/i)).closest('.metric-card');
    expect(within(card as HTMLElement).getByText(/4,800/)).toBeInTheDocument();
  });

  test('no sandbox card when there is no sandbox money', async () => {
    renderPage({ sandbox_total: '0' });

    await screen.findByText(/Total, real funds/i);
    expect(screen.queryByText(/Sandbox \(not counted\)/i)).not.toBeInTheDocument();
  });

  test('the default venue opens first, with its assets and positions', async () => {
    renderPage();

    // Binance testnet is the default: its position and its asset row.
    expect(await screen.findByText('BTC-USDT')).toBeInTheDocument();
    expect(screen.getByText('USDT')).toBeInTheDocument();
  });

  test('picking an exchange moves balance, assets and positions to it', async () => {
    const { container } = renderPage();

    fireEvent.click((await picker(container)).getByRole('button', { name: /OKX/i }));

    expect(await screen.findByText('XAUT')).toBeInTheDocument();
    // The previous venue's position is gone — the page moved, not merged.
    expect(screen.queryByText('BTC-USDT')).not.toBeInTheDocument();
  });

  test('a read-only venue can be selected even though it cannot trade', async () => {
    const { container } = renderPage();

    const chip = (await picker(container)).getByRole('button', { name: /OKX/i });
    expect(chip).not.toBeDisabled();

    fireEvent.click(chip);
    expect(await screen.findByText(/VIEW ONLY/i)).toBeInTheDocument();
  });

  test('an exchange with no credentials stays blocked in the picker', async () => {
    /* Its every market is unreachable, so selecting it would open a venue with
       nothing behind it — empty KPIs read as a zero balance. */
    const { container } = renderPage({
      venues: [
        venue(),
        OKX,
        venue({ venue: 'bybit-spot', exchange: 'bybit', market_type: 'spot', configured: false, balance: null }),
      ],
    });

    expect((await picker(container)).getByRole('button', { name: /Bybit/i })).toBeDisabled();
  });

  test('locked funds show as their own column', async () => {
    const { container } = renderPage();

    fireEvent.click((await picker(container)).getByRole('button', { name: /OKX/i }));

    const row = (await screen.findByText('XAUT')).closest('tr');
    expect(within(row as HTMLElement).getByText('0.5')).toBeInTheDocument();
  });

  test('an asset the exchange could not price reads as unknown, not zero', async () => {
    // Binance TR quotes TRY, which the exchange's USDT ticker cannot price.
    renderPage({
      venues: [
        venue({ assets: [{ asset: 'TRY', free: '14.13', locked: '0', total: '14.13', quote_value: null }] }),
        OKX,
      ],
    });

    const row = (await screen.findByText('TRY')).closest('tr');
    expect(within(row as HTMLElement).getByText(/not valued/i)).toBeInTheDocument();
    // The dangerous rendering: a missing price shown as a real $0.00.
    expect(within(row as HTMLElement).queryByText('$0.00')).not.toBeInTheDocument();
  });

  test('a sandbox venue keeps its not-real-funds caveat', async () => {
    renderPage();

    expect(await screen.findByText(/Not real funds/i)).toBeInTheDocument();
  });

  test('a unified account sibling says it is the same wallet', async () => {
    const { container } = renderPage({
      venues: [venue(), OKX, venue({ ...OKX, venue: 'okx-spot', market_type: 'spot', counted_in_total: false })],
    });

    // Exchange first, then the market inside it.
    fireEvent.click((await picker(container)).getByRole('button', { name: /OKX/i }));
    fireEvent.click(markets(container).getByRole('button', { name: /Spot/i }));

    expect(await screen.findByText(/same okx wallet/i)).toBeInTheDocument();
  });

  test('an unreachable venue says so instead of showing empty KPIs', async () => {
    renderPage({
      venues: [venue({ error: 'TimeoutError: exchange unreachable', balance: null, assets: [] }), OKX],
    });

    expect(await screen.findByText(/exchange unreachable/i)).toBeInTheDocument();
  });

  test('the equities lane shows the paper account and hides the crypto assets table', async () => {
    renderPage({
      equity: {
        environment: 'paper',
        balance: { total_equity: '100000', available_balance: '90000', margin_used: '0', unrealized_pnl: '0' },
        positions: [
          { symbol: 'AAPL', side: 'long', quantity: '10', avg_entry_price: '200', unrealized_pnl: '15' },
        ],
      },
    });

    fireEvent.click(await screen.findByRole('button', { name: /US Equities/i }));

    expect(await screen.findByText('AAPL')).toBeInTheDocument();
    // Crypto-only sections must not bleed into the equity lane.
    expect(screen.queryByText(/Total, real funds/i)).not.toBeInTheDocument();
  });

  test('the assets table states what it adds up to', async () => {
    renderPage();

    // Binance testnet default: 4800 USDT valued at par.
    expect(await screen.findByText(/Assets total \$4,800/i)).toBeInTheDocument();
  });

  test('a sum that disagrees with the exchange balance says so', async () => {
    /* Binance futures with multi-asset margin off: BTC and USDC are held but do
       not count toward the USDT wallet balance, so the exchange's equity is
       genuinely lower than the assets are worth. Both numbers are shown; the
       exchange's is not overridden. */
    renderPage({
      venues: [
        venue({
          balance: {
            total_equity: '4800.00',
            available_balance: '4000.00',
            margin_used: '800.00',
            unrealized_pnl: '0',
          },
          assets: [
            { asset: 'USDT', free: '4800', locked: '0', total: '4800', quote_value: '4800' },
            { asset: 'BTC', free: '0.1', locked: '0', total: '0.1', quote_value: '6000' },
          ],
        }),
        OKX,
      ],
    });

    expect(await screen.findByText(/Assets total \$10,800/i)).toBeInTheDocument();
    expect(screen.getByText(/reports this account's balance as \$4,800/i)).toBeInTheDocument();
  });

  test('rounding dust is not reported as a discrepancy', async () => {
    renderPage({
      venues: [
        venue({
          balance: {
            total_equity: '4800.00',
            available_balance: '4800.00',
            margin_used: '0',
            unrealized_pnl: '0',
          },
          assets: [{ asset: 'USDT', free: '4800.004', locked: '0', total: '4800.004', quote_value: '4800.004' }],
        }),
        OKX,
      ],
    });

    await screen.findByText(/Assets total/i);
    expect(screen.queryByText(/reports this account's balance as/i)).not.toBeInTheDocument();
  });

  test('assets the exchange could not price are counted separately', async () => {
    renderPage({
      venues: [
        venue({
          assets: [
            { asset: 'USDT', free: '4800', locked: '0', total: '4800', quote_value: '4800' },
            { asset: 'TRY', free: '14.13', locked: '0', total: '14.13', quote_value: null },
          ],
        }),
        OKX,
      ],
    });

    expect(await screen.findByText(/1 asset the exchange could not price/i)).toBeInTheDocument();
  });
});
