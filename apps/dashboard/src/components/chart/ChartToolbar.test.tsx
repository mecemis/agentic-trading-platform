import { fireEvent, render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, test, vi } from 'vitest';
import { ChartToolbar, OVERLAY_TOGGLE_KEYS, type OverlayToggles } from './ChartToolbar';

function makeToggles(on: readonly string[] = []): OverlayToggles {
  return Object.fromEntries(OVERLAY_TOGGLE_KEYS.map((key) => [key, on.includes(key)])) as OverlayToggles;
}

function renderToolbar(overrides: Partial<Parameters<typeof ChartToolbar>[0]> = {}) {
  const props = {
    exchanges: ['binance', 'binance_spot'],
    symbols: ['BTC-USDT', 'ETH-USDT'],
    exchange: 'binance',
    symbol: 'BTC-USDT',
    interval: '5m' as const,
    range: {},
    signalsMode: 'live' as const,
    positionsMode: 'live' as const,
    intentsMode: 'live' as const,
    toggles: makeToggles(),
    onExchangeChange: vi.fn(),
    onSymbolChange: vi.fn(),
    onIntervalChange: vi.fn(),
    onRangeChange: vi.fn(),
    onSignalsModeChange: vi.fn(),
    onPositionsModeChange: vi.fn(),
    onIntentsModeChange: vi.fn(),
    onToggle: vi.fn(),
    ...overrides,
  };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ChartToolbar {...props} />
    </QueryClientProvider>,
  );
  return props;
}

describe('ChartToolbar', () => {
  test('renders all seven intervals with the active one pressed', () => {
    renderToolbar();
    for (const iv of ['1m', '5m', '15m', '30m', '1h', '4h', '1d']) {
      expect(screen.getByRole('button', { name: iv })).toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: '5m' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '1h' })).toHaveAttribute('aria-pressed', 'false');
  });

  test('fires selection callbacks', () => {
    const props = renderToolbar();

    fireEvent.click(screen.getByRole('button', { name: '4h' }));
    expect(props.onIntervalChange).toHaveBeenCalledWith('4h');

    const symbolInput = screen.getByRole('combobox', { name: /symbol/i });
    fireEvent.focus(symbolInput);
    fireEvent.change(symbolInput, { target: { value: 'ETH-USDT' } });
    fireEvent.keyDown(symbolInput, { key: 'Enter' });
    expect(props.onSymbolChange).toHaveBeenCalledWith('ETH-USDT');

    fireEvent.change(screen.getByLabelText(/exchange/i), { target: { value: 'binance_spot' } });
    expect(props.onExchangeChange).toHaveBeenCalledWith('binance_spot');
  });

  test('applies an explicit UTC range from the datetime inputs', () => {
    const props = renderToolbar();

    fireEvent.change(screen.getByLabelText(/from/i), { target: { value: '2026-06-01T00:00' } });
    fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: '2026-06-15T12:30' } });
    fireEvent.click(screen.getByRole('button', { name: /apply/i }));

    expect(props.onRangeChange).toHaveBeenCalledWith({
      from: '2026-06-01T00:00:00Z',
      to: '2026-06-15T12:30:00Z',
    });
  });

  test('preset buttons set a relative range and All clears it', () => {
    const props = renderToolbar();

    fireEvent.click(screen.getByRole('button', { name: '1W' }));
    const call = vi.mocked(props.onRangeChange).mock.calls[0][0];
    expect(call.from).toMatch(/Z$/);
    expect(call.to).toBeUndefined();

    fireEvent.click(screen.getByRole('button', { name: 'All' }));
    expect(props.onRangeChange).toHaveBeenLastCalledWith({});
  });

  test('shows the range error when provided', () => {
    renderToolbar({ rangeError: 'too many bars' });
    expect(screen.getByText('too many bars')).toBeInTheDocument();
  });

  test('signals control shows modes and fires the callback', () => {
    const props = renderToolbar();
    const group = within(screen.getByRole('group', { name: /strategy signals/i }));

    expect(group.getByRole('button', { name: 'live', pressed: true })).toBeInTheDocument();
    fireEvent.click(group.getByRole('button', { name: 'paper' }));
    expect(props.onSignalsModeChange).toHaveBeenCalledWith('paper');
    fireEvent.click(group.getByRole('button', { name: 'off' }));
    expect(props.onSignalsModeChange).toHaveBeenCalledWith('off');
  });

  test('positions control is independent of the signals control', () => {
    const props = renderToolbar({ positionsMode: 'off' });
    const group = within(screen.getByRole('group', { name: /open positions/i }));

    expect(group.getByRole('button', { name: 'off', pressed: true })).toBeInTheDocument();
    fireEvent.click(group.getByRole('button', { name: 'live' }));
    expect(props.onPositionsModeChange).toHaveBeenCalledWith('live');
    expect(props.onSignalsModeChange).not.toHaveBeenCalled();
  });

  test('indicator toggles fire the keyed callback and reflect pressed state', () => {
    const props = renderToolbar({ toggles: makeToggles(['sma']) });
    const group = within(screen.getByRole('group', { name: /indicators/i }));

    expect(group.getByRole('button', { name: /sma 20/i, pressed: true })).toBeInTheDocument();
    expect(group.getByRole('button', { name: /ema 50/i, pressed: false })).toBeInTheDocument();
    for (const name of [/bb 20/i, /vwap/i, /atr ch/i, /rsi 14/i]) {
      expect(group.getByRole('button', { name, pressed: false })).toBeInTheDocument();
    }

    fireEvent.click(group.getByRole('button', { name: /ema 50/i }));
    expect(props.onToggle).toHaveBeenCalledWith('ema');
    fireEvent.click(group.getByRole('button', { name: /rsi 14/i }));
    expect(props.onToggle).toHaveBeenCalledWith('rsi');
  });

  test('level toggles are their own group and fire the keyed callback', () => {
    const props = renderToolbar({ toggles: makeToggles(['sr', 'zones']) });
    const group = within(screen.getByRole('group', { name: /levels/i }));

    expect(group.getByRole('button', { name: 'S/R', pressed: true })).toBeInTheDocument();
    expect(group.getByRole('button', { name: /zones/i, pressed: true })).toBeInTheDocument();
    expect(group.getByRole('button', { name: /pivots/i, pressed: false })).toBeInTheDocument();

    fireEvent.click(group.getByRole('button', { name: /pivots/i }));
    expect(props.onToggle).toHaveBeenCalledWith('pivots');
  });

  test('intents control fires its own callback', () => {
    const props = renderToolbar();
    const group = within(screen.getByRole('group', { name: /rejected intents/i }));

    expect(group.getByRole('button', { name: 'live', pressed: true })).toBeInTheDocument();
    fireEvent.click(group.getByRole('button', { name: 'off' }));
    expect(props.onIntentsModeChange).toHaveBeenCalledWith('off');
    expect(props.onSignalsModeChange).not.toHaveBeenCalled();
    expect(props.onPositionsModeChange).not.toHaveBeenCalled();
  });
});

describe('overlays a venue has no data for', () => {
  test('disables them with the reason rather than hiding them', () => {
    // A missing button reads as a missing feature; a disabled one says the data
    // is not there. BIST publishes close-only history, so ATR and VWAP would
    // measure nothing and draw it as if they had.
    renderToolbar({
      unavailableOverlays: ['atr', 'vwap'],
      unavailableReason: 'no intrabar range',
    });
    expect(screen.getByRole('button', { name: 'ATR ch' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'VWAP' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'ATR ch' })).toHaveAttribute('title', 'no intrabar range');
    // Everything else stays available: SMA, EMA and Bollinger read closes only.
    expect(screen.getByRole('button', { name: /SMA/ })).toBeEnabled();
  });

  test('never shows a disabled overlay as active, even from a stale URL', () => {
    renderToolbar({
      unavailableOverlays: ['atr'],
      toggles: makeToggles(['atr']),
    });
    expect(screen.getByRole('button', { name: 'ATR ch' })).toHaveAttribute('aria-pressed', 'false');
  });
});
