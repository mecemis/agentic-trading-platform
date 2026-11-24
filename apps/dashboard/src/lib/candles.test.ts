import { describe, expect, test } from 'vitest';
import {
  CHART_INTERVALS,
  INTERVAL_SECONDS,
  MAX_RANGE_BARS,
  STREAM_SOURCE_INTERVAL,
  aggregateSourceCandles,
  availableExchanges,
  availableSymbols,
  coverageFor,
  estimateBars,
  floorBucketSec,
  intentsToMarkers,
  mergeCandlePages,
  mergeMarkerSpecs,
  positionsToLines,
  signalsToMarkers,
  exchangeLabel,
  intervalsFor,
  isEquityExchange,
  upsertLiveBars,
} from './candles';
import type {
  CandleDto,
  CandlesResponse,
  ChartIntent,
  ChartPosition,
  ChartSignal,
  MarketMeta,
} from '@/types/market';

function candle(t: number): CandleDto {
  return { t, o: 100, h: 101, l: 99, c: 100.5, v: 10, qv: 1000, n: 5 };
}

function page(times: readonly number[], hasMore = false): CandlesResponse {
  return {
    symbol: 'BTC-USDT',
    exchange: 'binance',
    interval: '5m',
    from: null,
    to: null,
    source: 'native',
    source_interval: null,
    count: times.length,
    has_more: hasMore,
    next_before: null,
    candles: times.map(candle),
  };
}

const meta: MarketMeta = {
  generated_at: '2026-07-02T00:00:00+00:00',
  cached: false,
  supported_intervals: [
    { interval: '1m', source: 'native', source_interval: null },
    { interval: '15m', source: 'aggregate', source_interval: '1m' },
  ],
  series: [
    {
      exchange: 'binance',
      symbol: 'BTC-USDT',
      interval: '1m',
      first_open_time: '2024-05-15T08:16:00+00:00',
      last_open_time: '2026-07-01T21:25:00+00:00',
      candle_count: 1097169,
    },
    {
      exchange: 'binance',
      symbol: 'ETH-USDT',
      interval: '1h',
      first_open_time: '2021-05-03T17:00:00+00:00',
      last_open_time: '2026-07-01T20:00:00+00:00',
      candle_count: 44941,
    },
    {
      exchange: 'binance_spot',
      symbol: 'BTC-USDT',
      interval: '1h',
      first_open_time: '2024-05-03T20:00:00+00:00',
      last_open_time: '2026-07-01T20:00:00+00:00',
      candle_count: 18937,
    },
  ],
};

describe('interval registry', () => {
  test('exposes the seven chart intervals in ascending duration', () => {
    expect(CHART_INTERVALS).toEqual(['1m', '5m', '15m', '30m', '1h', '4h', '1d']);
    expect(INTERVAL_SECONDS['5m']).toBe(300);
    expect(INTERVAL_SECONDS['30m']).toBe(1800);
    expect(INTERVAL_SECONDS['1d']).toBe(86400);
  });
});

describe('mergeCandlePages', () => {
  test('concatenates pages oldest-first and keeps candles ascending', () => {
    // useInfiniteQuery order: pages[0] is the newest page, later pages are older
    const newest = page([400, 500, 600]);
    const older = page([100, 200, 300]);
    const merged = mergeCandlePages([newest, older]);
    expect(merged.map((c) => c.t)).toEqual([100, 200, 300, 400, 500, 600]);
  });

  test('deduplicates overlapping candles by open time', () => {
    const merged = mergeCandlePages([page([300, 400]), page([100, 200, 300])]);
    expect(merged.map((c) => c.t)).toEqual([100, 200, 300, 400]);
  });

  test('handles empty input', () => {
    expect(mergeCandlePages([])).toEqual([]);
    expect(mergeCandlePages([page([])])).toEqual([]);
  });
});

describe('estimateBars', () => {
  test('computes bar count for a range', () => {
    expect(estimateBars(0, 3600, '5m')).toBe(12);
    expect(estimateBars(0, 86400 * 365, '5m')).toBeGreaterThan(MAX_RANGE_BARS);
  });
});

describe('live candle helpers', () => {
  test('every chart interval streams from a stored live interval', () => {
    expect(STREAM_SOURCE_INTERVAL).toEqual({
      '1m': '1m',
      '5m': '5m',
      '15m': '1m',
      '30m': '5m',
      '1h': '1h',
      '4h': '1h',
      '1d': '1h',
      '1w': '1h',
    });
  });

  test('floorBucketSec matches server bucket boundaries', () => {
    // 2026-07-02T10:30:00Z = 1782988200
    expect(floorBucketSec(1782988200, '4h')).toBe(1782979200); // 08:00Z
    expect(floorBucketSec(1782988200, '1d')).toBe(1782950400); // 00:00Z
    expect(floorBucketSec(1782988200, '15m')).toBe(1782988200); // already aligned
    expect(floorBucketSec(1782988200 + 61, '1m')).toBe(1782988260);
  });

  test('aggregateSourceCandles builds OHLCV like the server', () => {
    const sources: CandleDto[] = [
      { t: 1000, o: 100, h: 105, l: 98, c: 101, v: 10, qv: 1000, n: 5 },
      { t: 2000, o: 101, h: 110, l: 100, c: 108, v: 20, qv: 2000, n: 7 },
      { t: 3000, o: 108, h: 109, l: 95, c: 96, v: 5, qv: 500, n: 3 },
    ];
    const bar = aggregateSourceCandles(sources, 900);
    expect(bar).toEqual({ t: 900, o: 100, h: 110, l: 95, c: 96, v: 35, qv: 3500, n: 15 });
  });

  test('aggregateSourceCandles with one source is that candle rebased to the bucket', () => {
    const source: CandleDto = { t: 1000, o: 100, h: 105, l: 98, c: 101, v: 10, qv: 1000, n: 5 };
    expect(aggregateSourceCandles([source], 1000)).toEqual(source);
  });

  test('upsertLiveBars appends new bars and overrides overlapping ones', () => {
    const historical = [candle(100), candle(200), candle(300)];
    const liveOverride: CandleDto = { ...candle(300), c: 999 };
    const merged = upsertLiveBars(historical, [liveOverride, candle(400)]);
    expect(merged.map((c) => c.t)).toEqual([100, 200, 300, 400]);
    expect(merged[2].c).toBe(999); // live wins on overlap
  });

  test('upsertLiveBars ignores live bars older than the last historical bar', () => {
    const historical = [candle(100), candle(200), candle(300)];
    const merged = upsertLiveBars(historical, [candle(200)]);
    expect(merged).toEqual(historical);
  });

  test('upsertLiveBars with no history returns the live bars', () => {
    expect(upsertLiveBars([], [candle(100)]).map((c) => c.t)).toEqual([100]);
    expect(upsertLiveBars([candle(100)], [])).toEqual([candle(100)]);
  });
});

describe('signalsToMarkers', () => {
  function signal(t: number, over: Partial<ChartSignal> = {}): ChartSignal {
    return {
      t,
      side: 'buy',
      status: 'filled',
      price: 60000,
      quantity: 0.5,
      strategy_id: 'example-momentum-v1',
      order_id: `o-${t}`,
      ...over,
    };
  }

  test('buckets marker times to the chart interval', () => {
    // 2026-07-02T10:37:00Z inside the 10:30 15m bucket
    const markers = signalsToMarkers([signal(1782988620)], '15m');
    expect(markers).toEqual([{ t: 1782988200, kind: 'buy', order_id: 'o-1782988620' }]);
  });

  test('maps sides and statuses to marker kinds', () => {
    const markers = signalsToMarkers(
      [
        signal(100, { side: 'buy', status: 'filled' }),
        signal(200, { side: 'sell', status: 'partial' }),
        signal(300, { status: 'rejected' }),
        signal(400, { status: 'cancelled' }), // dropped
        signal(500, { status: 'submitted' }), // dropped (not yet a signal on the tape)
      ],
      '1m',
    );
    expect(markers.map((m) => m.kind)).toEqual(['buy', 'sell', 'rejected']);
  });

  test('sorts ascending by bucketed time', () => {
    const markers = signalsToMarkers([signal(600), signal(60)], '1m');
    expect(markers.map((m) => m.t)).toEqual([60, 600]);
  });
});

describe('intentsToMarkers', () => {
  function intent(t: number, verdict: 'approved' | 'rejected'): ChartIntent {
    return {
      t,
      verdict,
      direction: 'long',
      strategy_id: 'example-momentum-v1',
      quantity: null,
      reason: verdict === 'rejected' ? 'max_exposure' : null,
      intent_id: `i-${t}`,
    };
  }

  test('draws rejected intents only, bucketed and sorted', () => {
    const markers = intentsToMarkers(
      [intent(600, 'rejected'), intent(120, 'approved'), intent(60, 'rejected')],
      '1m',
    );
    expect(markers).toEqual([
      { t: 60, kind: 'intent_rejected', order_id: 'i-60' },
      { t: 600, kind: 'intent_rejected', order_id: 'i-600' },
    ]);
  });

  test('buckets to the chart interval', () => {
    const markers = intentsToMarkers([intent(1782988620, 'rejected')], '15m');
    expect(markers[0].t).toBe(1782988200); // 10:37 → 10:30 bucket
  });
});

describe('mergeMarkerSpecs', () => {
  test('combines marker sets time-sorted', () => {
    const merged = mergeMarkerSpecs(
      [{ t: 300, kind: 'buy', order_id: 'a' }],
      [{ t: 100, kind: 'intent_rejected', order_id: 'b' }],
    );
    expect(merged.map((m) => m.t)).toEqual([100, 300]);
  });
});

describe('positionsToLines', () => {
  test('maps open positions to entry-price lines', () => {
    const positions: ChartPosition[] = [
      {
        strategy_id: 'example-tsmom-v1-mop-v1',
        side: 'short',
        quantity: 0.0083,
        avg_entry_price: 59694.9,
        current_price: 61159.6,
        unrealized_pnl: -12.95,
        opened_at: 1779858342,
      },
      {
        strategy_id: 'example-momentum-v1',
        side: 'long',
        quantity: 0.5,
        avg_entry_price: 60000,
        current_price: 61159.6,
        unrealized_pnl: 579.8,
        opened_at: null,
      },
    ];

    expect(positionsToLines(positions)).toEqual([
      { price: 59694.9, side: 'short', label: 'SHORT 0.0083 example-tsmom-v1-mop-v1' },
      { price: 60000, side: 'long', label: 'LONG 0.5 example-momentum-v1' },
    ]);
  });

  test('handles empty input', () => {
    expect(positionsToLines([])).toEqual([]);
  });
});

describe('meta selectors', () => {
  test('availableExchanges returns distinct sorted exchanges', () => {
    expect(availableExchanges(meta)).toEqual(['binance', 'binance_spot']);
  });

  test('availableSymbols filters by exchange', () => {
    expect(availableSymbols(meta, 'binance')).toEqual(['BTC-USDT', 'ETH-USDT']);
    expect(availableSymbols(meta, 'binance_spot')).toEqual(['BTC-USDT']);
  });

  test('coverageFor maps aggregate intervals onto their source interval', () => {
    // 15m is served from stored 1m — coverage must be the 1m series
    const cov = coverageFor(meta, 'binance', 'BTC-USDT', '15m');
    expect(cov?.first_open_time).toBe('2024-05-15T08:16:00+00:00');
  });

  test('coverageFor returns null when the series does not exist', () => {
    expect(coverageFor(meta, 'binance', 'BTC-USDT', '1h')).toBeNull();
    expect(coverageFor(meta, 'kraken', 'BTC-USDT', '1m')).toBeNull();
  });
});

describe('venue-aware helpers (equities lane E2.1/E2.3)', () => {
  test('equities offer only ingested intervals, plus the weekly built on them', () => {
    // 1w aggregates from the STORED 1d, so it is real wherever 1d is native.
    expect(intervalsFor('alpaca')).toEqual(['1h', '1d', '1w']);
  });

  test('BIST offers hourly, daily and weekly — and nothing finer', () => {
    // The source publishes session hours and daily closes; there is no
    // sub-hourly bar to offer, so none is claimed.
    expect(intervalsFor('bist')).toEqual(['1h', '1d', '1w']);
  });

  test('crypto is not offered a weekly, because its daily is itself derived', () => {
    // 1w aggregates from stored 1d rows; for crypto those are sparse, so a
    // weekly bucket would answer with gaps rather than refuse.
    expect(CHART_INTERVALS).not.toContain('1w');
  });

  test('crypto venues keep the full interval set', () => {
    expect(intervalsFor('binance')).toEqual(CHART_INTERVALS);
    expect(intervalsFor('binance_spot')).toEqual(CHART_INTERVALS);
  });

  test('isEquityExchange flags alpaca only', () => {
    expect(isEquityExchange('alpaca')).toBe(true);
    expect(isEquityExchange('binance')).toBe(false);
  });

  test('exchangeLabel maps known venues and passes unknown through', () => {
    expect(exchangeLabel('alpaca')).toBe('Alpaca · US Equities');
    expect(exchangeLabel('binance')).toBe('Binance · Perp');
    expect(exchangeLabel('kraken')).toBe('kraken');
  });
});
