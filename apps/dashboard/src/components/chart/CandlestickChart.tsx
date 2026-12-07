import { useEffect, useMemo, useRef } from 'react';
import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type LogicalRange,
  type SeriesMarkerShape,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import { withDerivedBodies } from '@/lib/barShape';
import { priceScaleDigits } from '@/lib/format';
import type { LinePoint } from '@/lib/indicators';
import type {
  CandleDto,
  LevelLineSpec,
  PositionLineSpec,
  SignalMarkerSpec,
  ZoneSpec,
} from '@/types/market';
import { ZonesPrimitive } from './ZonesPrimitive';

/** A moving-average (or other) line drawn over the price series. */
export interface OverlaySpec {
  readonly id: string;
  readonly color: string;
  readonly data: readonly LinePoint[];
  /** Defaults to solid; the outlook cone uses dashed/dotted. */
  readonly lineStyle?: LineStyle;
  readonly lineWidth?: 1 | 2 | 3 | 4;
}

// Matches styles/tokens.css — the chart canvas can't read CSS variables.
const COLORS = {
  background: '#111827', // --bg-surface
  grid: '#162032', // --border-subtle
  border: '#1e293b', // --border-default
  text: '#9ca3af', // --text-secondary
  up: '#10b981', // --color-green
  down: '#ef4444', // --color-red
  upMuted: 'rgba(16, 185, 129, 0.35)',
  downMuted: 'rgba(239, 68, 68, 0.35)',
  rejected: '#f59e0b', // --color-yellow
  news: '#a78bfa', // --color-purple
  pivot: '#94a3b8', // slate — floor pivots
  ai: '#a78bfa', // violet — AI-proposed levels
  bot: '#f97316', // orange — chart-bot plan ladder
  rsi: '#22d3ee', // cyan — RSI sub-pane line
} as const;

// RSI sub-pane sizing and guide levels.
const RSI_PANE_HEIGHT = 110;
const RSI_OVERBOUGHT = 70;
const RSI_OVERSOLD = 30;

function levelLineOptions(spec: LevelLineSpec): {
  color: string;
  lineStyle: LineStyle;
} {
  if (spec.source === 'ai') return { color: COLORS.ai, lineStyle: LineStyle.Dotted };
  if (spec.source === 'bot') return { color: COLORS.bot, lineStyle: LineStyle.Dashed };
  if (spec.kind === 'pivot') return { color: COLORS.pivot, lineStyle: LineStyle.Dashed };
  return {
    color: spec.kind === 'support' ? COLORS.up : COLORS.down,
    lineStyle: LineStyle.Solid,
  };
}

// Bar-anchored markers only (price-anchored variants need a `price`).
const MARKER_STYLES: Record<
  SignalMarkerSpec['kind'],
  { position: 'aboveBar' | 'belowBar'; shape: SeriesMarkerShape; color: string }
> = {
  buy: { position: 'belowBar', shape: 'arrowUp', color: COLORS.up },
  sell: { position: 'aboveBar', shape: 'arrowDown', color: COLORS.down },
  rejected: { position: 'aboveBar', shape: 'circle', color: COLORS.rejected },
  intent_rejected: { position: 'aboveBar', shape: 'square', color: COLORS.rejected },
  news: { position: 'aboveBar', shape: 'circle', color: COLORS.news },
};

// Ask for older history once the user pans within this many bars of the
// left edge of the loaded data.
const LOAD_MORE_THRESHOLD_BARS = 30;

/** Raw OHLC of every loaded bar, without materialising a 4N array.
 *
 * Only the candles feed the precision inference — never overlays. A moving
 * average of 0.0028-scale prices carries float noise out to 15+ digits, and
 * one such value would pin the axis at the cap for every symbol. */
function* candlePrices(candles: readonly CandleDto[]): Generator<number> {
  for (const c of candles) {
    yield c.o;
    yield c.h;
    yield c.l;
    yield c.c;
  }
}

interface CandlestickChartProps {
  readonly candles: readonly CandleDto[];
  /** Strategy signal markers, bucketed to the chart interval. */
  readonly markers?: readonly SignalMarkerSpec[];
  /** Open-position entry prices, drawn as horizontal lines. */
  readonly positionLines?: readonly PositionLineSpec[];
  /** Support/resistance/pivot levels, drawn as styled horizontal lines. */
  readonly levelLines?: readonly LevelLineSpec[];
  /** Accumulation/distribution bands painted behind the candles. */
  readonly zones?: readonly ZoneSpec[];
  /** RSI values; when non-empty an RSI sub-pane is shown below the chart. */
  readonly rsiData?: readonly LinePoint[];
  /** Moving-average (or other) line overlays on the price scale. */
  readonly overlays?: readonly OverlaySpec[];
  /** Fired when the visible range nears the oldest loaded candle. */
  readonly onReachStart?: () => void;
}

export function CandlestickChart({
  candles,
  markers,
  positionLines,
  levelLines,
  zones,
  rsiData,
  overlays,
  onReachStart,
}: CandlestickChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const priceSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const overlaySeriesRef = useRef<Map<string, ISeriesApi<'Line'>>>(new Map());
  const onReachStartRef = useRef<(() => void) | undefined>(onReachStart);
  const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const levelLinesRef = useRef<IPriceLine[]>([]);
  const zonesPrimitiveRef = useRef<ZonesPrimitive | null>(null);
  const rsiSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const earliestTimeRef = useRef<number | null>(null);
  const latestTimeRef = useRef<number | null>(null);
  const countRef = useRef(0);

  onReachStartRef.current = onReachStart;

  // One format for the whole price scale, inferred from the loaded bars. The
  // library defaults to two decimals, which renders a sub-cent perp as a column
  // of "0.00" and leaves the axis with no labels at all.
  const priceDigits = useMemo(() => priceScaleDigits(candlePrices(candles)), [candles]);
  const priceFormat = useMemo(
    () => ({ type: 'price' as const, precision: priceDigits, minMove: 1 / 10 ** priceDigits }),
    [priceDigits],
  );
  // Overlays can be created after this has settled, so their creation path
  // reads the current value rather than waiting for the effect to re-run.
  const priceFormatRef = useRef(priceFormat);
  priceFormatRef.current = priceFormat;

  useEffect(() => {
    const container = containerRef.current;
    if (container === null) return;

    const chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: COLORS.background },
        textColor: COLORS.text,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: COLORS.grid },
        horzLines: { color: COLORS.grid },
      },
      rightPriceScale: { borderColor: COLORS.border },
      timeScale: {
        borderColor: COLORS.border,
        timeVisible: true,
        secondsVisible: false,
      },
      crosshair: { mode: 0 },
    });

    const priceSeries = chart.addSeries(CandlestickSeries, {
      upColor: COLORS.up,
      downColor: COLORS.down,
      borderUpColor: COLORS.up,
      borderDownColor: COLORS.down,
      wickUpColor: COLORS.up,
      wickDownColor: COLORS.down,
    });

    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale('volume').applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });

    const handleRangeChange = (range: LogicalRange | null) => {
      if (range !== null && range.from < LOAD_MORE_THRESHOLD_BARS) {
        onReachStartRef.current?.();
      }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(handleRangeChange);

    const zonesPrimitive = new ZonesPrimitive();
    priceSeries.attachPrimitive(zonesPrimitive);

    chartRef.current = chart;
    priceSeriesRef.current = priceSeries;
    volumeSeriesRef.current = volumeSeries;
    markersPluginRef.current = createSeriesMarkers(priceSeries, []);
    zonesPrimitiveRef.current = zonesPrimitive;
    // The ref holds one Map for the component's life; capture it for cleanup.
    const overlaySeries = overlaySeriesRef.current;

    return () => {
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(handleRangeChange);
      chart.remove();
      chartRef.current = null;
      priceSeriesRef.current = null;
      volumeSeriesRef.current = null;
      overlaySeries.clear();
      markersPluginRef.current = null;
      priceLinesRef.current = [];
      levelLinesRef.current = [];
      zonesPrimitiveRef.current = null;
      rsiSeriesRef.current = null;
      earliestTimeRef.current = null;
      latestTimeRef.current = null;
      countRef.current = 0;
    };
  }, []);

  // Applied to the price series AND every overlay: they share one price scale,
  // so a mismatch would show the same level to different precision depending on
  // which line the crosshair happened to be over.
  useEffect(() => {
    priceSeriesRef.current?.applyOptions({ priceFormat });
    for (const series of overlaySeriesRef.current.values()) {
      series.applyOptions({ priceFormat });
    }
  }, [priceFormat]);

  useEffect(() => {
    const plugin = markersPluginRef.current;
    if (plugin === null) return;
    plugin.setMarkers(
      (markers ?? []).map((marker) => ({
        time: marker.t as UTCTimestamp,
        ...MARKER_STYLES[marker.kind],
      })),
    );
  }, [markers]);

  useEffect(() => {
    const chart = chartRef.current;
    if (chart === null) return;
    const specs = overlays ?? [];
    const present = new Set<string>();

    for (const spec of specs) {
      present.add(spec.id);
      let series = overlaySeriesRef.current.get(spec.id);
      const styleOptions = {
        color: spec.color,
        lineWidth: spec.lineWidth ?? (2 as const),
        lineStyle: spec.lineStyle ?? LineStyle.Solid,
      };
      if (series === undefined) {
        series = chart.addSeries(LineSeries, {
          ...styleOptions,
          priceFormat: priceFormatRef.current,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        overlaySeriesRef.current.set(spec.id, series);
      } else {
        series.applyOptions(styleOptions);
      }
      series.setData(spec.data.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
    }

    for (const [id, series] of overlaySeriesRef.current) {
      if (!present.has(id)) {
        chart.removeSeries(series);
        overlaySeriesRef.current.delete(id);
      }
    }
  }, [overlays]);

  useEffect(() => {
    const priceSeries = priceSeriesRef.current;
    if (priceSeries === null) return;
    for (const line of priceLinesRef.current) {
      priceSeries.removePriceLine(line);
    }
    priceLinesRef.current = (positionLines ?? []).map((spec) =>
      priceSeries.createPriceLine({
        price: spec.price,
        color: spec.side === 'long' ? COLORS.up : COLORS.down,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: spec.label,
      }),
    );
  }, [positionLines]);

  useEffect(() => {
    const priceSeries = priceSeriesRef.current;
    if (priceSeries === null) return;
    for (const line of levelLinesRef.current) {
      priceSeries.removePriceLine(line);
    }
    levelLinesRef.current = (levelLines ?? []).map((spec) =>
      priceSeries.createPriceLine({
        price: spec.price,
        ...levelLineOptions(spec),
        lineWidth: 1,
        axisLabelVisible: true,
        title: spec.label,
      }),
    );
  }, [levelLines]);

  useEffect(() => {
    zonesPrimitiveRef.current?.setZones(zones ?? []);
  }, [zones]);

  // RSI sub-pane: created on demand when data arrives, removed (pane and
  // all) when the toggle goes off so the price pane reclaims the space.
  useEffect(() => {
    const chart = chartRef.current;
    if (chart === null) return;
    const data = rsiData ?? [];

    if (data.length === 0) {
      if (rsiSeriesRef.current !== null) {
        const paneIndex = rsiSeriesRef.current.getPane().paneIndex();
        chart.removeSeries(rsiSeriesRef.current);
        rsiSeriesRef.current = null;
        if (chart.panes().length > paneIndex) chart.removePane(paneIndex);
      }
      return;
    }

    if (rsiSeriesRef.current === null) {
      const series = chart.addSeries(
        LineSeries,
        {
          color: COLORS.rsi,
          lineWidth: 1,
          priceLineVisible: false,
          crosshairMarkerVisible: false,
        },
        1,
      );
      for (const guide of [RSI_OVERBOUGHT, RSI_OVERSOLD]) {
        series.createPriceLine({
          price: guide,
          color: COLORS.pivot,
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: false,
          title: String(guide),
        });
      }
      series.getPane().setHeight(RSI_PANE_HEIGHT);
      rsiSeriesRef.current = series;
    }
    rsiSeriesRef.current.setData(data.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
  }, [rsiData]);

  useEffect(() => {
    const chart = chartRef.current;
    const priceSeries = priceSeriesRef.current;
    const volumeSeries = volumeSeriesRef.current;
    if (chart === null || priceSeries === null || volumeSeries === null) return;

    const toPriceBar = (c: CandleDto) => ({
      time: c.t as UTCTimestamp,
      open: c.o,
      high: c.h,
      low: c.l,
      close: c.c,
    });
    const toVolumeBar = (c: CandleDto) => ({
      time: c.t as UTCTimestamp,
      value: c.v,
      color: c.c >= c.o ? COLORS.upMuted : COLORS.downMuted,
    });

    const prevEarliest = earliestTimeRef.current;
    const prevLatest = latestTimeRef.current;

    // A venue that publishes only closes would otherwise draw as dashes. The
    // body comes from the previous close — a real move — while the wicks stay
    // absent, because the intrabar range was never published.
    const drawn = withDerivedBodies(candles);
    const isDerived = drawn !== candles;

    // Live updates only touch the tail: series.update() leaves the
    // viewport alone (and auto-scrolls when pinned to the right edge),
    // where a full setData would jolt the view on every closed candle.
    const tail = prevLatest !== null ? candles.filter((c) => c.t >= prevLatest) : [];
    const isTailUpdate =
      prevEarliest !== null &&
      candles.length > 0 &&
      candles[0].t === prevEarliest &&
      candles.length - countRef.current === tail.filter((c) => c.t > (prevLatest as number)).length;

    // The incremental path stays exactly as it was for every venue that
    // publishes full bars; a derived series is cheap enough to redraw whole.
    if (isTailUpdate && !isDerived) {
      for (const c of tail) {
        priceSeries.update(toPriceBar(c));
        volumeSeries.update(toVolumeBar(c));
      }
    } else {
      // Prepending older pages shifts logical indices; restoring the
      // time-based visible range keeps the viewport steady under the user.
      const isPrepend =
        prevEarliest !== null && candles.length > 0 && candles[0].t < prevEarliest;
      const previousRange = isPrepend ? chart.timeScale().getVisibleRange() : null;

      priceSeries.setData(drawn.map(toPriceBar));
      volumeSeries.setData(drawn.map(toVolumeBar));

      if (previousRange !== null) {
        chart.timeScale().setVisibleRange(previousRange);
      }
    }

    earliestTimeRef.current = candles.length > 0 ? candles[0].t : null;
    latestTimeRef.current = candles.length > 0 ? candles[candles.length - 1].t : null;
    countRef.current = candles.length;
  }, [candles]);

  return <div ref={containerRef} className="candle-chart" data-testid="candle-chart" />;
}
