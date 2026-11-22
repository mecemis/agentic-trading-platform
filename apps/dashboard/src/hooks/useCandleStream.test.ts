import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { useCandleStream } from './useCandleStream';
import type { CandleDto, CandlesResponse } from '@/types/market';

vi.mock('@/api/market', () => ({
  marketApi: { getCandles: vi.fn(), getMeta: vi.fn() },
}));

import { marketApi } from '@/api/market';

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  url: string;
  closed = false;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  close() {
    this.closed = true;
  }

  emitOpen() {
    this.onopen?.();
  }

  emitCandle(candle: CandleDto, meta: Record<string, string> = {}) {
    this.onmessage?.({
      data: JSON.stringify({ type: 'candle', exchange: 'binance', symbol: 'BTC-USDT', ...meta, candle }),
    });
  }
}

function candle(t: number, over: Partial<CandleDto> = {}): CandleDto {
  return { t, o: 100, h: 105, l: 95, c: 101, v: 10, qv: 1000, n: 5, ...over };
}

function seedResponse(candles: CandleDto[]): CandlesResponse {
  return {
    symbol: 'BTC-USDT',
    exchange: 'binance',
    interval: '1h',
    from: null,
    to: null,
    source: 'native',
    source_interval: null,
    count: candles.length,
    has_more: false,
    next_before: null,
    candles,
  };
}

// 2026-07-02T10:30:00Z — mid 4h bucket (08:00–12:00)
const NOW_MS = 1782988200000;
const BUCKET_8H = 1782979200; // 08:00Z
const H09 = BUCKET_8H + 3600;
const H10 = BUCKET_8H + 7200;

describe('useCandleStream', () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.useFakeTimers({ now: NOW_MS, toFake: ['Date'] });
    vi.mocked(marketApi.getCandles).mockResolvedValue(seedResponse([]));
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  test('does not connect when disabled', () => {
    const { result } = renderHook(() =>
      useCandleStream({ exchange: 'binance', symbol: 'BTC-USDT', interval: '5m', enabled: false }),
    );
    expect(FakeWebSocket.instances).toHaveLength(0);
    expect(result.current.status).toBe('off');
  });

  test('subscribes to the source interval and seeds the current bucket', async () => {
    vi.mocked(marketApi.getCandles).mockResolvedValue(
      seedResponse([candle(BUCKET_8H, { o: 100, c: 102 }), candle(H09, { h: 110, c: 104 })]),
    );

    const { result } = renderHook(() =>
      useCandleStream({ exchange: 'binance', symbol: 'BTC-USDT', interval: '4h', enabled: true }),
    );

    expect(FakeWebSocket.instances).toHaveLength(1);
    const ws = FakeWebSocket.instances[0];
    expect(ws.url).toContain('/ws/candles?');
    expect(ws.url).toContain('interval=1h'); // 4h streams from stored 1h
    expect(result.current.status).toBe('connecting');

    act(() => ws.emitOpen());
    expect(result.current.status).toBe('live');

    await waitFor(() => expect(result.current.liveBars).toHaveLength(1));
    const bar = result.current.liveBars[0];
    expect(bar.t).toBe(BUCKET_8H);
    expect(bar.o).toBe(100); // first seeded hour's open
    expect(bar.h).toBe(110);
    expect(bar.c).toBe(104); // last seeded hour's close
    expect(bar.v).toBe(20);

    // Seed asked for the source interval from one bucket back.
    expect(marketApi.getCandles).toHaveBeenCalledWith(
      expect.objectContaining({ interval: '1h', from: new Date((BUCKET_8H - 14400) * 1000).toISOString() }),
    );
  });

  test('rolls streamed source candles into the bucket and onto the next one', async () => {
    const { result } = renderHook(() =>
      useCandleStream({ exchange: 'binance', symbol: 'BTC-USDT', interval: '4h', enabled: true }),
    );
    const ws = FakeWebSocket.instances[0];
    act(() => ws.emitOpen());

    act(() => ws.emitCandle(candle(H10, { c: 108, v: 7 })));
    await waitFor(() => expect(result.current.liveBars).toHaveLength(1));
    expect(result.current.liveBars[0]).toMatchObject({ t: BUCKET_8H, c: 108, v: 7 });

    // Duplicate frame is idempotent.
    act(() => ws.emitCandle(candle(H10, { c: 108, v: 7 })));
    expect(result.current.liveBars[0].v).toBe(7);

    // Source candle in the NEXT 4h bucket starts a new bar.
    act(() => ws.emitCandle(candle(BUCKET_8H + 14400, { c: 120 })));
    await waitFor(() => expect(result.current.liveBars).toHaveLength(2));
    expect(result.current.liveBars[1]).toMatchObject({ t: BUCKET_8H + 14400, c: 120 });
  });

  test('native interval passes candles through unchanged', async () => {
    const { result } = renderHook(() =>
      useCandleStream({ exchange: 'binance', symbol: 'BTC-USDT', interval: '1m', enabled: true }),
    );
    const ws = FakeWebSocket.instances[0];
    act(() => ws.emitOpen());

    const bar = candle(Math.floor(NOW_MS / 1000 / 60) * 60, { c: 107 });
    act(() => ws.emitCandle(bar));
    await waitFor(() => expect(result.current.liveBars).toEqual([bar]));
  });

  test('reconnect state resets when selection changes', () => {
    const { rerender } = renderHook(
      (props: { symbol: string }) =>
        useCandleStream({ exchange: 'binance', symbol: props.symbol, interval: '5m', enabled: true }),
      { initialProps: { symbol: 'BTC-USDT' } },
    );
    expect(FakeWebSocket.instances).toHaveLength(1);

    rerender({ symbol: 'ETH-USDT' });

    expect(FakeWebSocket.instances[0].closed).toBe(true);
    expect(FakeWebSocket.instances).toHaveLength(2);
    expect(FakeWebSocket.instances[1].url).toContain('symbol=ETH-USDT');
  });
});
