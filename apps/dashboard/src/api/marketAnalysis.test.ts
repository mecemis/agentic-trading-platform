// i18n P2: analysis requests must carry the live UI locale as `language`
// so the backend produces prose in the operator's language (and segments
// the prompt_version/cache per language).

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import { marketAnalysisApi } from './marketAnalysis';

function lastRequestBody(fetchMock: ReturnType<typeof vi.fn>): Record<string, unknown> {
  const [, init] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1] as [string, RequestInit];
  return JSON.parse(String(init.body)) as Record<string, unknown>;
}

describe('marketAnalysisApi language plumbing', () => {
  const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(async () => {
    vi.unstubAllGlobals();
    fetchMock.mockClear();
    await i18n.changeLanguage('en'); // restore the test-suite default (D8)
  });

  it('sends language=en under the default locale', async () => {
    await marketAnalysisApi.analyzePair({ symbol: 'BTC-USDT', exchange: 'binance', interval: '1h' });
    expect(lastRequestBody(fetchMock).language).toBe('en');
  });

  it('sends language=tr after the locale switches', async () => {
    await i18n.changeLanguage('tr');
    await marketAnalysisApi.analyzePair({ symbol: 'BTC-USDT', exchange: 'binance', interval: '1h' });
    expect(lastRequestBody(fetchMock).language).toBe('tr');
  });

  it('fuse carries the locale too', async () => {
    await i18n.changeLanguage('tr');
    await marketAnalysisApi.fuse({ symbol: 'BTC-USDT', exchange: 'binance', bias: { direction: 'up' } });
    expect(lastRequestBody(fetchMock).language).toBe('tr');
  });
});

describe('marketAnalysisApi venue plumbing', () => {
  // The server gates the symbol shape on the venue (AAPL vs BTC-USDT), so
  // every request must carry the exchange the chart is showing.
  const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    fetchMock.mockClear();
  });

  it('analyze sends the equity venue', async () => {
    await marketAnalysisApi.analyzePair({ symbol: 'ETH-USDT', exchange: 'binance_spot', interval: '1h' });
    expect(lastRequestBody(fetchMock).exchange).toBe('binance_spot');
  });

  it('fuse sends the venue too', async () => {
    await marketAnalysisApi.fuse({ symbol: 'ETH-USDT', exchange: 'binance_spot', bias: { direction: 'up' } });
    expect(lastRequestBody(fetchMock).exchange).toBe('binance_spot');
  });
});
