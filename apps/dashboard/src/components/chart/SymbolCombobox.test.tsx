import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { SymbolCombobox } from './SymbolCombobox';

// The add-row validation lookup is advisory; stub it so the widget test stays
// network-free and does not require a QueryClient provider.
const validationState = { data: undefined as unknown, isFetching: false };
vi.mock('@/hooks/useOps', () => ({
  useSymbolValidation: () => validationState,
}));

function renderCombobox(overrides: Partial<Parameters<typeof SymbolCombobox>[0]> = {}) {
  const props = {
    symbols: ['BTC-USDT', 'ETH-USDT', 'SOL-USDT'],
    symbol: 'BTC-USDT',
    marketType: 'perp' as const,
    exchange: 'binance',
    onSymbolChange: vi.fn(),
    ...overrides,
  };
  render(<SymbolCombobox {...props} />);
  return props;
}

describe('SymbolCombobox', () => {
  beforeEach(() => {
    validationState.data = undefined;
  });

  test('shows the current symbol until focused', () => {
    renderCombobox();
    expect(screen.getByRole('combobox')).toHaveValue('BTC-USDT');
  });

  test('filters known symbols by the typed query', () => {
    renderCombobox();
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'eth' } });

    expect(screen.getByRole('option', { name: 'ETH-USDT' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'SOL-USDT' })).not.toBeInTheDocument();
  });

  test('commits a known symbol on click', () => {
    const props = renderCombobox();
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'sol' } });
    fireEvent.click(screen.getByRole('button', { name: 'SOL-USDT' }));

    expect(props.onSymbolChange).toHaveBeenCalledWith('SOL-USDT');
  });

  test('commits the first match on Enter', () => {
    const props = renderCombobox();
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'ETH-USDT' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(props.onSymbolChange).toHaveBeenCalledWith('ETH-USDT');
  });

  test('offers to add an unknown pair, normalized to BASE-QUOTE', () => {
    const props = renderCombobox();
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'ldo' } });

    const addButton = screen.getByRole('button', { name: /Add & chart/i });
    expect(addButton).toHaveTextContent('LDO-USDT');

    fireEvent.click(addButton);
    expect(props.onSymbolChange).toHaveBeenCalledWith('LDO-USDT');
  });

  test('surfaces a not-listed reason from validation', () => {
    validationState.data = { symbol: 'SUN-USDT', valid: false, reason: 'SUN-USDT not listed on Binance perp' };
    renderCombobox();
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'sun' } });

    expect(screen.getByText(/not listed on Binance perp/i)).toBeInTheDocument();
  });
});

describe('SymbolCombobox on an equity venue', () => {
  beforeEach(() => {
    validationState.data = undefined;
  });

  test('a typed ticker stays a ticker instead of growing a quote asset', () => {
    // Regression: crypto normalization turned "IMVT" into "IMVT-USDT", which no
    // venue lists — so the chart stayed empty and the backfill panel, which
    // inherits the page symbol, could never be aimed at the real ticker.
    const props = renderCombobox({ symbols: ['AAPL', 'NVDA'], symbol: 'AAPL', exchange: 'alpaca' });
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'imvt' } });

    fireEvent.click(screen.getByRole('button', { name: /Add & chart/i }));
    expect(props.onSymbolChange).toHaveBeenCalledWith('IMVT');
  });

  test('crypto venues keep the pair form', () => {
    const props = renderCombobox({ exchange: 'binance' });
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'ldo' } });

    fireEvent.click(screen.getByRole('button', { name: /Add & chart/i }));
    expect(props.onSymbolChange).toHaveBeenCalledWith('LDO-USDT');
  });

  test('input a US ticker cannot take is refused rather than coerced', () => {
    renderCombobox({ symbols: ['AAPL'], symbol: 'AAPL', exchange: 'alpaca' });
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'BTC-USDT' } });

    expect(screen.queryByRole('button', { name: /Add & chart/i })).toBeNull();
  });
});
