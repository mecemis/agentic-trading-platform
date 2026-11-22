/**
 * The venue picker, in both of its shapes.
 *
 * The label logic is the part worth pinning. A read-only venue rendered as
 * "SOON" — telling the operator to wait for something that had already arrived
 * and was showing them real balances. Three states, three different actions:
 *
 *   read-only  → it works; there is no order path
 *   no key     → give it credentials
 *   no adapter → the platform genuinely cannot reach it
 */

import { render, screen, fireEvent, within } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { VenuePicker } from './VenuePicker';
import type { VenueEntry } from '@/api/accounts';

function entry(overrides: Partial<VenueEntry> = {}): VenueEntry {
  return {
    venue: 'binance-global-perp',
    exchange: 'binance',
    market_type: 'futures',
    network: 'testnet',
    real_money: false,
    is_default: true,
    tradeable: true,
    caps: null,
    configured: true,
    ...overrides,
  };
}

const OKX_PERP = entry({
  venue: 'okx-perp',
  exchange: 'okx',
  market_type: 'futures',
  network: 'mainnet',
  real_money: true,
  is_default: false,
  tradeable: false,
  read_only: true,
});
const OKX_SPOT = entry({ ...OKX_PERP, venue: 'okx-spot', market_type: 'spot' });

describe('VenuePicker labels', () => {
  test('a read-only venue says view-only, not "soon"', () => {
    render(<VenuePicker venues={[OKX_PERP]} selected={null} onSelect={vi.fn()} viewOnlyAllowed />);

    expect(screen.getByText(/VIEW ONLY/i)).toBeInTheDocument();
    // The bug: a connected venue showing real balances told to wait.
    expect(screen.queryByText(/SOON/i)).not.toBeInTheDocument();
  });

  test('a venue with no credentials says so, and stays disabled', () => {
    render(
      <VenuePicker
        venues={[entry({ venue: 'bybit-spot', exchange: 'bybit', configured: false })]}
        selected={null}
        onSelect={vi.fn()}
        viewOnlyAllowed
      />,
    );

    expect(screen.getByText(/NO KEY/i)).toBeInTheDocument();
    expect(screen.getByRole('button')).toBeDisabled();
  });

  test('a venue with no adapter still says soon', () => {
    render(
      <VenuePicker
        venues={[entry({ venue: 'bybit-perp', exchange: 'bybit', tradeable: false })]}
        selected={null}
        onSelect={vi.fn()}
      />,
    );

    expect(screen.getByText(/SOON/i)).toBeInTheDocument();
  });

  test('a read-only venue is selectable when viewing is allowed', () => {
    const onSelect = vi.fn();
    render(<VenuePicker venues={[OKX_PERP]} selected={null} onSelect={onSelect} viewOnlyAllowed />);

    fireEvent.click(screen.getByRole('button'));

    expect(onSelect).toHaveBeenCalledWith('okx-perp');
  });

  test('the same venue stays blocked for order routing', () => {
    render(<VenuePicker venues={[OKX_PERP]} selected={null} onSelect={vi.fn()} />);

    expect(screen.getByRole('button')).toBeDisabled();
  });
});

describe('VenuePicker grouped', () => {
  const venues = [entry(), entry({ venue: 'binance-global-spot', market_type: 'spot', network: 'mainnet' }), OKX_PERP, OKX_SPOT];

  function renderGrouped(selected: string | null, onSelect = vi.fn()) {
    const view = render(
      <VenuePicker venues={venues} selected={selected} onSelect={onSelect} viewOnlyAllowed grouped />,
    );
    return { ...view, onSelect };
  }

  test('exchanges are listed once, not once per market', () => {
    const { container } = renderGrouped('binance-global-perp');
    const exchanges = container.querySelector('.venue-picker__options') as HTMLElement;

    expect(within(exchanges).getByRole('button', { name: /Binance/i })).toBeInTheDocument();
    expect(within(exchanges).getByRole('button', { name: /OKX/i })).toBeInTheDocument();
    expect(within(exchanges).getAllByRole('button')).toHaveLength(2);
  });

  test('the market row belongs to the selected exchange', () => {
    const { container } = renderGrouped('okx-perp');
    const markets = container.querySelector('.venue-picker__markets') as HTMLElement;

    expect(within(markets).getAllByRole('button')).toHaveLength(2);
    expect(within(markets).getByRole('button', { name: /Perp/i })).toBeInTheDocument();
    expect(within(markets).getByRole('button', { name: /Spot/i })).toBeInTheDocument();
  });

  test('each market names its own network', () => {
    /* This deployment runs a TESTNET Binance perp beside a MAINNET Binance spot.
       Labelling only the exchange would hide which one is play money. */
    const { container } = renderGrouped('binance-global-perp');
    const markets = container.querySelector('.venue-picker__markets') as HTMLElement;

    expect(within(markets).getByText(/testnet/i)).toBeInTheDocument();
    expect(within(markets).getByText(/mainnet/i)).toBeInTheDocument();
  });

  test('picking an exchange lands on a market that can be opened', () => {
    const { onSelect, container } = renderGrouped('binance-global-perp');
    const exchanges = container.querySelector('.venue-picker__options') as HTMLElement;

    fireEvent.click(within(exchanges).getByRole('button', { name: /OKX/i }));

    expect(onSelect).toHaveBeenCalledWith('okx-perp');
  });

  test('no market row when the exchange has only one market', () => {
    const { container } = render(
      <VenuePicker
        venues={[entry({ venue: 'binance-tr-spot', exchange: 'binance_tr', market_type: 'spot' })]}
        selected="binance-tr-spot"
        onSelect={vi.fn()}
        viewOnlyAllowed
        grouped
      />,
    );

    expect(container.querySelector('.venue-picker__markets')).toBeNull();
  });
});
