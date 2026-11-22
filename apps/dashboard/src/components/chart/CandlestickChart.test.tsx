import { render } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { CandleDto } from '@/types/market';

// lightweight-charts drives a real canvas, so the whole module is replaced with
// a recorder. The point of these tests is the seam the reported bug lived in:
// whether the series is actually TOLD what precision to render at. The
// inference itself is covered as a pure function in lib/format.test.ts.
const addSeries = vi.fn();
const applyOptions = vi.fn();
/** Every setData call, tagged with the series kind that received it — the only
 *  way to tell which series a chart handed a given slice of data to. */
const setDataCalls: { kind: string; data: unknown[] }[] = [];

function seriesStub(kind = 'unknown') {
  return {
    applyOptions,
    setData: (data: unknown[]) => setDataCalls.push({ kind, data }),
    update: vi.fn(),
    attachPrimitive: vi.fn(),
    createPriceLine: vi.fn(() => ({})),
    removePriceLine: vi.fn(),
    getPane: () => ({ setHeight: vi.fn(), paneIndex: () => 1 }),
  };
}

vi.mock('lightweight-charts', () => ({
  createChart: vi.fn(() => ({
    addSeries: (...args: unknown[]) => {
      addSeries(...args);
      return seriesStub(String(args[0]));
    },
    priceScale: () => ({ applyOptions: vi.fn() }),
    timeScale: () => ({
      subscribeVisibleLogicalRangeChange: vi.fn(),
      unsubscribeVisibleLogicalRangeChange: vi.fn(),
      getVisibleRange: vi.fn(() => null),
      setVisibleRange: vi.fn(),
    }),
    panes: () => [{}],
    removePane: vi.fn(),
    removeSeries: vi.fn(),
    remove: vi.fn(),
  })),
  createSeriesMarkers: vi.fn(() => ({ setMarkers: vi.fn() })),
  CandlestickSeries: 'candlestick',
  HistogramSeries: 'histogram',
  LineSeries: 'line',
  ColorType: { Solid: 'solid' },
  LineStyle: { Solid: 0, Dotted: 1, Dashed: 2 },
}));

const { CandlestickChart } = await import('./CandlestickChart');

function candle(t: number, price: number): CandleDto {
  return { t, o: price, h: price, l: price, c: price, v: 100 } as CandleDto;
}

/** The priceFormat the price series was last told to use. */
type PriceFormat = { type: string; precision: number; minMove: number };

function appliedFormat(): PriceFormat | undefined {
  const calls = applyOptions.mock.calls
    .map(([opts]) => (opts as { priceFormat?: PriceFormat }).priceFormat)
    .filter((f): f is PriceFormat => f !== undefined);
  return calls.at(-1);
}

describe('CandlestickChart price precision', () => {
  beforeEach(() => {
    addSeries.mockClear();
    setDataCalls.length = 0;
    applyOptions.mockClear();
  });

  test('a sub-cent pair gets enough digits to render at all', () => {
    // 1000PEPE: at the library's default of 2 every candle was "0.00" and the
    // price scale produced no labels whatsoever.
    render(
      <CandlestickChart
        candles={[candle(1, 0.0028157), candle(2, 0.0028469), candle(3, 0.0028126)]}
      />,
    );
    expect(appliedFormat()).toEqual({ type: 'price', precision: 7, minMove: 1e-7 });
  });

  test('an ordinary pair keeps two digits', () => {
    render(<CandlestickChart candles={[candle(1, 63770), candle(2, 63735.4)]} />);
    expect(appliedFormat()).toEqual({ type: 'price', precision: 2, minMove: 0.01 });
  });

  test('overlays are created with the same format as the price series', () => {
    // They share one price scale, so a mismatch would show the same level to
    // different precision depending on which line the crosshair is over.
    render(
      <CandlestickChart
        candles={[candle(1, 0.0028157), candle(2, 0.0028469)]}
        overlays={[{ id: 'sma', color: '#fff', data: [{ time: 1, value: 0.00281571234 }] }]}
      />,
    );
    // By colour, not by position: the chart also creates a line for close-only
    // bars, and it is added first.
    const lineCall = addSeries.mock.calls.find(
      ([kind, opts]) => kind === 'line' && (opts as { color?: string }).color === '#fff',
    );
    expect(lineCall).toBeDefined();
    expect((lineCall?.[1] as { priceFormat: { precision: number } }).priceFormat.precision).toBe(7);
  });

  test('a derived overlay value cannot drag the axis to the cap', () => {
    // A moving average of 0.0028-scale prices carries float noise out to 15+
    // digits; inferring from anything but raw candles would pin every symbol
    // at maximum precision.
    render(
      <CandlestickChart
        candles={[candle(1, 63770), candle(2, 63735.4)]}
        overlays={[{ id: 'sma', color: '#fff', data: [{ time: 1, value: 63752.716666666667 }] }]}
      />,
    );
    expect(appliedFormat()?.precision).toBe(2);
  });
});

describe('close-only bars', () => {
  // The clearing beforeEach lives in the describe above, so this block needs
  // its own — otherwise the spy carries calls in from earlier renders.
  beforeEach(() => {
    addSeries.mockClear();
    setDataCalls.length = 0;
  });

  test('get a body from the previous close instead of drawing as dashes', () => {
    // Borsa Istanbul's history publishes one price per bar. As-is that is
    // open = high = low = close — a dash. Consecutive closes are a real move,
    // so the bar runs from the previous close to this one.
    render(
      <CandlestickChart
        candles={[
          { t: 1, o: 10, h: 10, l: 10, c: 10, v: 0, qv: 0, n: 0 },
          { t: 2, o: 12, h: 12, l: 12, c: 12, v: 0, qv: 0, n: 0 },
        ]}
      />,
    );
    const drawn = setDataCalls.filter((c) => c.kind === 'candlestick').at(-1);
    const bars = drawn?.data as { open: number; high: number; low: number; close: number }[];
    expect(bars).toHaveLength(2);
    expect(bars[1]).toMatchObject({ open: 10, close: 12, high: 12, low: 10 });
  });

  test('nothing is drawn as a line', () => {
    // The operator asked for candles across the whole window; a line series
    // would reintroduce the split this replaced.
    render(
      <CandlestickChart
        candles={[
          { t: 1, o: 10, h: 10, l: 10, c: 10, v: 0, qv: 0, n: 0 },
          { t: 2, o: 12, h: 12, l: 12, c: 12, v: 0, qv: 0, n: 0 },
        ]}
      />,
    );
    const lines = setDataCalls.filter((c) => c.kind === 'line' && c.data.length > 0);
    expect(lines).toHaveLength(0);
  });

  test('a measured bar keeps the shape the source published', () => {
    render(
      <CandlestickChart
        candles={[
          { t: 1, o: 10, h: 10, l: 10, c: 10, v: 0, qv: 0, n: 0 },
          { t: 2, o: 11, h: 14, l: 9, c: 13, v: 500, qv: 0, n: 4 },
        ]}
      />,
    );
    const drawn = setDataCalls.filter((c) => c.kind === 'candlestick').at(-1);
    const bars = drawn?.data as { open: number; high: number; low: number; close: number }[];
    expect(bars[1]).toMatchObject({ open: 11, high: 14, low: 9, close: 13 });
  });
});
