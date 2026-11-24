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

