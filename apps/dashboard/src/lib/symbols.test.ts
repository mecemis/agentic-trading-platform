import { describe, expect, test } from 'vitest';
import { normalizeSymbol, symbolSearchKey } from './symbols';

describe('normalizeSymbol', () => {
  test('adds the default USDT quote when only a base is given', () => {
    expect(normalizeSymbol('ldo')).toBe('LDO-USDT');
    expect(normalizeSymbol('SUN')).toBe('SUN-USDT');
  });

  test('splits a concatenated Binance symbol on the known quote', () => {
    expect(normalizeSymbol('ldousdt')).toBe('LDO-USDT');
    expect(normalizeSymbol('BTCUSDT')).toBe('BTC-USDT');
    expect(normalizeSymbol('ethbtc')).toBe('ETH-BTC');
  });

  test('prefers the longest matching quote', () => {
    expect(normalizeSymbol('SUNUSDC')).toBe('SUN-USDC');
    expect(normalizeSymbol('xyzfdusd')).toBe('XYZ-FDUSD');
  });

  test('preserves an explicit dash pair and normalizes case/separators', () => {
    expect(normalizeSymbol('LDO-USDT')).toBe('LDO-USDT');
    expect(normalizeSymbol('ldo/usdt')).toBe('LDO-USDT');
    expect(normalizeSymbol(' ldo_usdt ')).toBe('LDO-USDT');
  });

  test('returns null for empty or separator-only input', () => {
    expect(normalizeSymbol('')).toBeNull();
    expect(normalizeSymbol('   ')).toBeNull();
    expect(normalizeSymbol('-')).toBeNull();
    expect(normalizeSymbol('-usdt')).toBeNull();
  });
});

describe('symbolSearchKey', () => {
  test('strips separators and case for filtering', () => {
    expect(symbolSearchKey('btc-usdt')).toBe('BTCUSDT');
    expect(symbolSearchKey(' Eth ')).toBe('ETH');
    expect(symbolSearchKey('ldo/usdt')).toBe('LDOUSDT');
  });
});

describe('normalizeSymbol on equity venues', () => {
  test('a bare ticker stays a bare ticker', () => {
    // The crypto path appends a quote asset to anything without one, which
    // turned every US ticker into an unlistable "TICKER-USDT".
    expect(normalizeSymbol('imvt', 'alpaca')).toBe('IMVT');
    expect(normalizeSymbol(' nvda ', 'alpaca')).toBe('NVDA');
  });

  test('dotted class shares are refused, matching what the ingester carries', () => {
    // A dot breaks NATS candle-subject tokenization, so the equity ingester
    // drops those symbols; offering one here would mint a symbol the platform
    // immediately refuses.
    expect(normalizeSymbol('brk.b', 'alpaca')).toBeNull();
  });

  test('input no US ticker could be is refused, not coerced', () => {
    expect(normalizeSymbol('BTC-USDT', 'alpaca')).toBeNull();
    expect(normalizeSymbol('WAYTOOLONG', 'alpaca')).toBeNull();
    expect(normalizeSymbol('  ', 'alpaca')).toBeNull();
  });

  test('crypto venues and the venue-less call are unchanged', () => {
    expect(normalizeSymbol('ldo', 'binance')).toBe('LDO-USDT');
    expect(normalizeSymbol('BTCUSDT', 'binance_spot')).toBe('BTC-USDT');
    expect(normalizeSymbol('ldo')).toBe('LDO-USDT');
  });
});
