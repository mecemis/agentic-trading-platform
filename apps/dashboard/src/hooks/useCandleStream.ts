import { useEffect, useRef, useState } from 'react';
import { marketApi } from '@/api/market';
import {
  INTERVAL_SECONDS,
  STREAM_SOURCE_INTERVAL,
  aggregateSourceCandles,
  floorBucketSec,
} from '@/lib/candles';
import type { CandleDto, ChartInterval } from '@/types/market';

export type StreamStatus = 'off' | 'connecting' | 'live';

const RECONNECT_DELAY_MS = 5000;
const MAX_SEED_CANDLES = 50;

export interface CandleStreamParams {
  readonly exchange: string;
  readonly symbol: string;
  readonly interval: ChartInterval;
  readonly enabled: boolean;
}

/**
 * Live bars for the chart's right edge (Phase 2).
 *
 * Subscribes to the gateway's /ws/candles stream of *closed* source
 * candles (1m/5m/1h) and rolls them into chart-interval buckets with
 * the same boundary math the REST aggregation uses. On (re)connect the
 * current + previous bucket are seeded over REST so the forming bucket
 * is complete even when the page loaded mid-bucket or the socket
 * dropped briefly.
 *
 * Returned bars are ascending; the in-progress bucket is last and
 * updates as source candles close. Update cadence equals the source
 * interval — this is closed-candle streaming, not tick data.
 */
export function useCandleStream({ exchange, symbol, interval, enabled }: CandleStreamParams): {
  liveBars: readonly CandleDto[];
  status: StreamStatus;
} {
  const [liveBars, setLiveBars] = useState<readonly CandleDto[]>([]);
  const [status, setStatus] = useState<StreamStatus>('off');
  // bucket start → (source open time → source candle); idempotent per
  // source candle, so seed/stream overlap and duplicate frames are safe.
  const bucketsRef = useRef<Map<number, Map<number, CandleDto>>>(new Map());

  useEffect(() => {
    bucketsRef.current = new Map();
    setLiveBars([]);
    setStatus(enabled ? 'connecting' : 'off');
    if (!enabled || symbol === '') return;

    const source = STREAM_SOURCE_INTERVAL[interval];
    let disposed = false;
    let socket: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;

    const recompute = () => {
      const bars = [...bucketsRef.current.entries()]
        .sort(([a], [b]) => a - b)
        .map(([bucketT, sources]) =>
          aggregateSourceCandles(
            [...sources.values()].sort((a, b) => a.t - b.t),
            bucketT,
          ),
        );
      setLiveBars(bars);
    };

    const addSource = (candle: CandleDto) => {
      const bucketT = floorBucketSec(candle.t, interval);
      const sources = bucketsRef.current.get(bucketT) ?? new Map<number, CandleDto>();
      sources.set(candle.t, candle);
      bucketsRef.current.set(bucketT, sources);
    };

    const seed = async () => {
      // Current bucket + one bucket of lookback (heals short disconnects).
      const nowSec = Math.floor(Date.now() / 1000);
      const fromSec = floorBucketSec(nowSec, interval) - INTERVAL_SECONDS[interval];
      const limit = Math.min(
        MAX_SEED_CANDLES,
        Math.ceil((2 * INTERVAL_SECONDS[interval]) / INTERVAL_SECONDS[source]) + 2,
      );
      try {
        const resp = await marketApi.getCandles({
          symbol,
          exchange,
          interval: source,
          from: new Date(fromSec * 1000).toISOString(),
          limit,
        });
        if (disposed) return;
        resp.candles.forEach(addSource);
        recompute();
      } catch {
        // Seed is best-effort — the stream itself still populates the bucket.
      }
    };

    const connect = () => {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const params = new URLSearchParams({ exchange, symbol, interval: source });
      socket = new WebSocket(`${proto}//${window.location.host}/ws/candles?${params.toString()}`);

      socket.onopen = () => {
        if (disposed) return;
        setStatus('live');
        void seed();
      };
      socket.onmessage = (event: MessageEvent) => {
        try {
          const msg: unknown = JSON.parse(String(event.data));
          if (
            msg !== null &&
            typeof msg === 'object' &&
            (msg as { type?: string }).type === 'candle'
          ) {
            addSource((msg as { candle: CandleDto }).candle);
            recompute();
          }
        } catch {
          // Ignore malformed frames.
        }
      };
      socket.onclose = () => {
        if (disposed) return;
        setStatus('connecting');
        retryTimer = setTimeout(connect, RECONNECT_DELAY_MS);
      };
    };

    connect();

    return () => {
      disposed = true;
      if (retryTimer !== null) clearTimeout(retryTimer);
      socket?.close();
    };
  }, [exchange, symbol, interval, enabled]);

  return { liveBars, status };
}
