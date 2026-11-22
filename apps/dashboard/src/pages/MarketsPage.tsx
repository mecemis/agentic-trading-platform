import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { CandlestickChart, type OverlaySpec } from '@/components/chart/CandlestickChart';
import {
  ChartToolbar,
  OVERLAY_TOGGLE_KEYS,
  type ChartRange,
  type OverlayToggleKey,
  type OverlayToggles,
  type SignalsMode,
} from '@/components/chart/ChartToolbar';
import { AddToWatchlistButton } from '@/components/markets/AddToWatchlistButton';
import { BotPanel } from '@/components/bots/BotPanel';
import { TradePanel } from '@/components/trading/TradePanel';
import { MarketAnalysisModal, PAIR_ANALYSIS_QUERY_ROOT } from '@/components/markets/MarketAnalysisModal';
import { OutlookFuseModal, OUTLOOK_FUSE_QUERY_ROOT } from '@/components/markets/OutlookFuseModal';
import { MarketDataBackfillPanel } from '@/components/markets/MarketDataBackfillPanel';
import { readLatestAnalysisCache } from '@/components/narrative/analysis/analysisCache';
import { NewsSynthesisModal, NEWS_SYNTHESIS_QUERY_ROOT } from '@/components/news/NewsSynthesisModal';
import { MarketSessionBadge } from '@/components/markets/MarketSessionBadge';
import { PositionBadge } from '@/components/markets/PositionBadge';
import { PriceStatsBar } from '@/components/markets/PriceStatsBar';
import { RelevantNewsPanel } from '@/components/news/RelevantNewsPanel';
import { EmptyState, LoadingSpinner, SectionHeader } from '@/components/ui';
import { useCandleStream } from '@/hooks/useCandleStream';
import { useCandles, useIntents, useMarketMeta, usePositions, useSignals } from '@/hooks/useCandles';
import { useLevels } from '@/hooks/useLevels';
import { useMarketAnalysisControls } from '@/hooks/useMarketAnalysis';
import { useNewsArticles } from '@/hooks/useNews';
import { useOutlookPrefs } from '@/hooks/useOutlookPrefs';
import { useBackfillJobs } from '@/hooks/useOps';
import { usePersistedFlag } from '@/hooks/usePersistedFlag';
import {
  CHART_INTERVALS,
  MAX_RANGE_BARS,
  availableExchanges,
  availableSymbols,
  coverageFor,
  estimateBars,
  intervalsFor,
  intentsToMarkers,
  mergeCandlePages,
  mergeMarkerSpecs,
  positionsToLines,
  signalsToMarkers,
  upsertLiveBars,
  BIST_UNAVAILABLE_OVERLAYS,
  isBistExchange,
} from '@/lib/candles';
import { LineStyle } from 'lightweight-charts';
import { atrChannel, bollinger, ema, rsiSeries, sma, vwapDaily } from '@/lib/indicators';
import { aiLevelsToLines, aiZonesToSpecs, biasBadge, levelsToLines, pivotsToLines, zonesToSpecs } from '@/lib/levels';
import { botPlanToLines, botPlanToZones } from '@/lib/botPlan';
import { fmtDateTime, fmtQty } from '@/lib/format';
import { directionLabel, horizonLabel, newsToMarkers } from '@/lib/newsFormat';
import { buildProjection, DIRECTION_SCORES, fuseOutlook, type OutlookHorizon } from '@/lib/outlook';
import type { BotTradePlan } from '@/types/chartBots';
import type { ChartInterval, LevelLineSpec, ZoneSpec } from '@/types/market';
import type { FuseOutlookResponse, PairAnalysisResponse } from '@/types/marketAnalysis';
import type { AnalysisDirection } from '@/types/news';
import type { NewsSynthesisResponse } from '@/types/newsSynthesis';

const DEFAULT_SYMBOL = 'BTC-USDT';
const DEFAULT_EXCHANGE = 'binance';
const DEFAULT_INTERVAL: ChartInterval = '1h';

// Ceiling on automatic page loads when an explicit range is applied.
const MAX_AUTO_PAGES = 40;

// Indicator parameters and line colors (distinct from candle green/red).
const SMA_PERIOD = 20;
const EMA_PERIOD = 50;
const BB_PERIOD = 20;
const BB_MULT = 2;
const RSI_PERIOD = 14;
const ATR_EMA_PERIOD = 20;
const ATR_PERIOD = 14;
const ATR_MULT = 1.5;
const SMA_COLOR = '#f59e0b'; // amber
const EMA_COLOR = '#a78bfa'; // purple
const BB_COLOR = '#38bdf8'; // sky
const VWAP_COLOR = '#e879f9'; // fuchsia
const ATR_COLOR = '#fb923c'; // orange
const RSI_COLOR = '#22d3ee'; // cyan (matches the chart's RSI pane line)
const OUTLOOK_COLOR = '#2dd4bf'; // teal — the fused expected-direction cone

function directionArrow(direction: AnalysisDirection): string {
  const score = DIRECTION_SCORES[direction];
  return score > 0 ? '▲' : score < 0 ? '▼' : '◆';
}

function parseInterval(raw: string | null): ChartInterval {
  return CHART_INTERVALS.includes(raw as ChartInterval) ? (raw as ChartInterval) : DEFAULT_INTERVAL;
}

function parseSignalsMode(raw: string | null): SignalsMode {
  return raw === 'off' || raw === 'paper' ? raw : 'live';
}

function toEpochSeconds(iso: string | undefined): number | null {
  if (iso === undefined) return null;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? null : Math.floor(ms / 1000);
}

export function MarketsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const { t } = useTranslation(['markets', 'common']);

  const symbol = searchParams.get('symbol') ?? DEFAULT_SYMBOL;
  const exchange = searchParams.get('exchange') ?? DEFAULT_EXCHANGE;
  const interval = parseInterval(searchParams.get('interval'));
  const from = searchParams.get('from') ?? undefined;
  const to = searchParams.get('to') ?? undefined;
  const signalsMode = parseSignalsMode(searchParams.get('signals'));
  const positionsMode = parseSignalsMode(searchParams.get('positions'));
  const intentsMode = parseSignalsMode(searchParams.get('intents'));
  const newsMarkersOn = searchParams.get('news') === 'on';

  // One URL param per overlay toggle ("sma=on", "sr=on", …), all default off.
  const toggles = useMemo<OverlayToggles>(() => {
    const entries = OVERLAY_TOGGLE_KEYS.map((key) => [key, searchParams.get(key) === 'on'] as const);
    return Object.fromEntries(entries) as Record<OverlayToggleKey, boolean>;
  }, [searchParams]);

  const updateParams = useCallback(
    (updates: Record<string, string | undefined>) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          for (const [key, value] of Object.entries(updates)) {
            if (value === undefined) {
              next.delete(key);
            } else {
              next.set(key, value);
            }
          }
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const meta = useMarketMeta();

  // An explicit range that would span an absurd number of bars is refused
  // up front instead of auto-loading dozens of pages.
  const rangeError = useMemo(() => {
    const fromSec = toEpochSeconds(from);
    if (fromSec === null) return null;
    const toSec = toEpochSeconds(to) ?? Math.floor(Date.now() / 1000);
    const bars = estimateBars(fromSec, toSec, interval);
    if (bars > MAX_RANGE_BARS) {
      return t('rangeError', { bars: fmtQty(bars), interval, limit: fmtQty(MAX_RANGE_BARS) });
    }
    return null;
  }, [from, to, interval, t]);

  const candlesQuery = useCandles({ symbol, exchange, interval, from, to });
  const { data, hasNextPage, isFetchingNextPage, fetchNextPage } = candlesQuery;

  const historical = useMemo(() => mergeCandlePages(data?.pages ?? []), [data]);

  // Live last-candle updates apply only when the chart is pinned to "now"
  // (no explicit upper bound) — a historical range stays historical.
  const { liveBars, status: streamStatus } = useCandleStream({
    exchange,
    symbol,
    interval,
    enabled: to === undefined && rangeError === null,
  });

  // Live bars only overlay onto loaded history — rendering them alone
  // would draw a degenerate 1-2 bar chart whose viewport then gets
  // "preserved" when the historical pages arrive.
  const candles = useMemo(
    () => (historical.length > 0 ? upsertLiveBars(historical, liveBars) : []),
    [historical, liveBars],
  );

  // Indicator overlays computed client-side from the loaded candles.
  const overlays = useMemo<OverlaySpec[]>(() => {
    const specs: OverlaySpec[] = [];
    if (toggles.sma) specs.push({ id: `sma${SMA_PERIOD}`, color: SMA_COLOR, data: sma(candles, SMA_PERIOD) });
    if (toggles.ema) specs.push({ id: `ema${EMA_PERIOD}`, color: EMA_COLOR, data: ema(candles, EMA_PERIOD) });
    if (toggles.bb) {
      const bands = bollinger(candles, BB_PERIOD, BB_MULT);
      specs.push({ id: 'bb-upper', color: BB_COLOR, data: bands.upper });
      specs.push({ id: 'bb-basis', color: BB_COLOR, data: bands.basis });
      specs.push({ id: 'bb-lower', color: BB_COLOR, data: bands.lower });
    }
    // Guarded, not just hidden in the toolbar: a bookmarked ?atr=on would
    // otherwise draw a channel of zero width on flat close-only bars.
    const rangeless = isBistExchange(exchange);
    if (toggles.vwap && !rangeless) specs.push({ id: 'vwap', color: VWAP_COLOR, data: vwapDaily(candles) });
    if (toggles.atr && !rangeless) {
      const channel = atrChannel(candles, ATR_EMA_PERIOD, ATR_PERIOD, ATR_MULT);
      specs.push({ id: 'atr-upper', color: ATR_COLOR, data: channel.upper });
      specs.push({ id: 'atr-lower', color: ATR_COLOR, data: channel.lower });
    }
    return specs;
  }, [toggles.sma, toggles.ema, toggles.bb, toggles.vwap, toggles.atr, candles, exchange]);

  // RSI sub-pane data (drawn by the chart in its own pane when non-empty).
  const rsiData = useMemo(
    () => (toggles.rsi ? rsiSeries(candles, RSI_PERIOD) : []),
    [toggles.rsi, candles],
  );

  // Server-computed levels: S/R lines, zones, pivots and bias. The outlook
  // toggle also needs the bias component, so it keeps the query enabled.
  const levelsEnabled = toggles.sr || toggles.zones || toggles.pivots || toggles.outlook;
  const levelsQuery = useLevels({ symbol, exchange, interval, enabled: levelsEnabled });
  const levelsData = levelsEnabled ? levelsQuery.data : undefined;

  const levelLines = useMemo<LevelLineSpec[]>(() => {
    if (levelsData === undefined) return [];
    const lines: LevelLineSpec[] = [];
    if (toggles.sr) lines.push(...levelsToLines(levelsData.levels));
    if (toggles.pivots) lines.push(...pivotsToLines(levelsData.pivots));
    return lines;
  }, [levelsData, toggles.sr, toggles.pivots]);

  const zones = useMemo(
    () => (toggles.zones && levelsData !== undefined ? zonesToSpecs(levelsData.zones) : []),
    [toggles.zones, levelsData],
  );

  const bias = levelsData !== undefined ? biasBadge(levelsData) : null;

  // Per-pair AI analysis: manual modal + optional "AI levels" chart overlay.
  // Seeded from the persistent analysis cache so a run survives reloads.
  const { backends: aiBackends, aiAvailable, backend: aiBackend, setBackend: setAiBackend } = useMarketAnalysisControls();
  const [aiModalOpen, setAiModalOpen] = useState(false);
  const [aiResult, setAiResult] = useState<PairAnalysisResponse | null>(null);
  useEffect(() => {
    const cached = readLatestAnalysisCache<PairAnalysisResponse>([PAIR_ANALYSIS_QUERY_ROOT, symbol]);
    setAiResult(cached?.data ?? null);
  }, [symbol]);

  const aiAnalysisForPair = aiResult !== null && aiResult.symbol === symbol ? aiResult : null;
  const aiLines = useMemo<LevelLineSpec[]>(
    () => (toggles.ai && aiAnalysisForPair !== null ? aiLevelsToLines(aiAnalysisForPair.analysis) : []),
    [toggles.ai, aiAnalysisForPair],
  );
  const aiZones = useMemo<ZoneSpec[]>(
    () => (toggles.ai && aiAnalysisForPair !== null ? aiZonesToSpecs(aiAnalysisForPair.analysis) : []),
    [toggles.ai, aiAnalysisForPair],
  );

  // Chart-bot plan overlay: the ladder of whichever proposal/active bot is
  // focused in the BotPanel below, drawn in orange so the operator sees where
  // a bot would (or does) buy and sell.
  const [botFocusPlan, setBotFocusPlan] = useState<BotTradePlan | null>(null);
  const botLines = useMemo<LevelLineSpec[]>(() => (botFocusPlan !== null ? botPlanToLines(botFocusPlan) : []), [botFocusPlan]);
  const botZones = useMemo<ZoneSpec[]>(() => (botFocusPlan !== null ? botPlanToZones(botFocusPlan) : []), [botFocusPlan]);

  const allLevelLines = useMemo(() => [...levelLines, ...aiLines, ...botLines], [levelLines, aiLines, botLines]);
  const allZones = useMemo(() => [...zones, ...aiZones, ...botZones], [zones, aiZones, botZones]);

  // Order entry docks beside the chart. Collapsed state is remembered because
  // it is a working-layout choice: an operator reading the chart wants the
  // panel there, an operator studying history wants the full width.
  const [tradeDockOpen, setTradeDockOpen] = usePersistedFlag('markets-trade-dock-open', true);

  // Fused direction outlook: technical AI + news synthesis + indicator bias
  // → teal projection cone from the last candle. Fusion is deterministic by
  // default; Settings can switch to an LLM fusion call (✦ Fuse).
  const { prefs: outlookPrefs } = useOutlookPrefs();
  const asset = symbol.split('-')[0];
  const [synthesisModalOpen, setSynthesisModalOpen] = useState(false);
  const [synthesisResult, setSynthesisResult] = useState<NewsSynthesisResponse | null>(null);
  const [fuseModalOpen, setFuseModalOpen] = useState(false);
  const [llmFuseResult, setLlmFuseResult] = useState<FuseOutlookResponse | null>(null);
  useEffect(() => {
    const cachedSynthesis = readLatestAnalysisCache<NewsSynthesisResponse>([NEWS_SYNTHESIS_QUERY_ROOT, asset]);
    setSynthesisResult(cachedSynthesis?.data ?? null);
    const cachedFuse = readLatestAnalysisCache<FuseOutlookResponse>([OUTLOOK_FUSE_QUERY_ROOT, symbol]);
    setLlmFuseResult(cachedFuse?.data ?? null);
  }, [symbol, asset]);

  const synthesisForAsset = synthesisResult !== null && synthesisResult.asset === asset ? synthesisResult : null;
  const llmFuseForPair = llmFuseResult !== null && llmFuseResult.symbol === symbol ? llmFuseResult : null;

  interface OutlookView {
    readonly score: number;
    readonly direction: AnalysisDirection;
    readonly confidence: number;
    readonly horizon: OutlookHorizon;
    readonly source: 'deterministic' | 'llm';
    readonly detail: string;
  }
  const outlookView = useMemo<OutlookView | null>(() => {
    if (!toggles.outlook) return null;
    if (outlookPrefs.fusionMode === 'llm') {
      if (llmFuseForPair === null) return null;
      const a = llmFuseForPair.analysis;
      return {
        score: DIRECTION_SCORES[a.direction] * a.confidence,
        direction: a.direction,
        confidence: a.confidence,
        horizon: a.horizon,
        source: 'llm',
        detail: `LLM fusion of ${llmFuseForPair.components.join(' + ')}\n${a.rationale}`,
      };
    }
    const read = fuseOutlook({
      technical: aiAnalysisForPair?.analysis ?? null,
      news: synthesisForAsset?.analysis ?? null,
      bias: levelsData?.bias ?? null,
    });
    if (read === null) return null;
    const horizon = (aiAnalysisForPair?.analysis.horizon ?? 'days') as OutlookHorizon;
    const detail = read.parts
      .map((p) => `${p.name}: score ${p.score.toFixed(2)} × conf ${p.confidence.toFixed(2)} @ ${(p.weight * 100).toFixed(0)}%`)
      .join('\n');
    return {
      score: read.score,
      direction: read.direction,
      confidence: read.confidence,
      horizon,
      source: 'deterministic',
      detail,
    };
  }, [toggles.outlook, outlookPrefs.fusionMode, llmFuseForPair, aiAnalysisForPair, synthesisForAsset, levelsData]);

  const outlookOverlays = useMemo<OverlaySpec[]>(() => {
    if (outlookView === null || candles.length === 0) return [];
    const cone = buildProjection(candles, interval, outlookView.score, outlookView.horizon);
    if (cone === null) return [];
    return [
      { id: 'outlook-center', color: OUTLOOK_COLOR, data: cone.center, lineStyle: LineStyle.Dashed, lineWidth: 2 },
      { id: 'outlook-upper', color: OUTLOOK_COLOR, data: cone.upper, lineStyle: LineStyle.Dotted, lineWidth: 1 },
      { id: 'outlook-lower', color: OUTLOOK_COLOR, data: cone.lower, lineStyle: LineStyle.Dotted, lineWidth: 1 },
    ];
  }, [outlookView, candles, interval]);

  const allOverlays = useMemo(() => [...overlays, ...outlookOverlays], [overlays, outlookOverlays]);

  const outlookComponentsBadge =
    `tech${aiAnalysisForPair !== null ? '✓' : '✗'} ` +
    `news${synthesisForAsset !== null ? '✓' : '✗'} ` +
    `bias${levelsData?.bias !== undefined ? '✓' : '✗'}`;

  // Legend entries for the toggled-on indicators (status row under the chart).
  const activeIndicators = useMemo(() => {
    const list: { label: string; color: string }[] = [];
    if (toggles.sma) list.push({ label: `SMA${SMA_PERIOD}`, color: SMA_COLOR });
    if (toggles.ema) list.push({ label: `EMA${EMA_PERIOD}`, color: EMA_COLOR });
    if (toggles.bb) list.push({ label: `BB ${BB_PERIOD}·${BB_MULT}`, color: BB_COLOR });
    if (toggles.vwap) list.push({ label: 'VWAP', color: VWAP_COLOR });
    if (toggles.atr) list.push({ label: `ATR×${ATR_MULT}`, color: ATR_COLOR });
    if (toggles.rsi) list.push({ label: `RSI${RSI_PERIOD}`, color: RSI_COLOR });
    return list;
  }, [toggles]);

  // Signal overlay: executed orders within the loaded candle window.
  const earliestLoadedIso = useMemo(
    () => (historical.length > 0 ? new Date(historical[0].t * 1000).toISOString() : undefined),
    [historical],
  );
  const signalsQuery = useSignals({
    symbol,
    environment: signalsMode === 'off' ? 'live' : signalsMode,
    from: earliestLoadedIso,
    enabled: signalsMode !== 'off' && historical.length > 0,
  });
  const signals = useMemo(
    () => (signalsMode !== 'off' ? (signalsQuery.data?.signals ?? []) : []),
    [signalsMode, signalsQuery.data],
  );
  const signalMarkers = useMemo(() => signalsToMarkers(signals, interval), [signals, interval]);

  // Intent overlay: risk-gate rejections within the loaded window.
  const intentsQuery = useIntents({
    symbol,
    environment: intentsMode === 'off' ? 'live' : intentsMode,
    from: earliestLoadedIso,
    enabled: intentsMode !== 'off' && historical.length > 0,
  });
  const intentMarkers = useMemo(
    () =>
      intentsMode !== 'off'
        ? intentsToMarkers(intentsQuery.data?.intents ?? [], interval)
        : [],
    [intentsMode, intentsQuery.data, interval],
  );

  // News overlay: direct/indirect articles for the pair as chart markers.
  const newsQuery = useNewsArticles({ symbol, includeBroad: true, enabled: newsMarkersOn });
  const newsMarkers = useMemo(
    () => (newsMarkersOn ? newsToMarkers(newsQuery.data?.articles ?? [], interval) : []),
    [newsMarkersOn, newsQuery.data, interval],
  );

  const markers = useMemo(
    () => mergeMarkerSpecs(signalMarkers, intentMarkers, newsMarkers),
    [signalMarkers, intentMarkers, newsMarkers],
  );

  // Position overlay: open positions as entry-price lines.
  const positionsQuery = usePositions({
    symbol,
    environment: positionsMode === 'off' ? 'live' : positionsMode,
    enabled: positionsMode !== 'off',
  });
  const positions = useMemo(
    () => (positionsMode !== 'off' ? (positionsQuery.data?.positions ?? []) : []),
    [positionsMode, positionsQuery.data],
  );
  const positionLines = useMemo(() => positionsToLines(positions), [positions]);

  // Bounded-range mode: keep loading older pages until the range is
  // covered (the API stops at `from`) or the safety cap is hit.
  useEffect(() => {
    if (
      from !== undefined &&
      rangeError === null &&
      hasNextPage &&
      !isFetchingNextPage &&
      (data?.pages.length ?? 0) < MAX_AUTO_PAGES
    ) {
      void fetchNextPage();
    }
  }, [from, rangeError, hasNextPage, isFetchingNextPage, data, fetchNextPage]);

  // Refresh the chart when a backfill job for this symbol finishes, so newly
  // fetched candles appear without a page reload. Tracks each job's status and
  // fires on the transition into a terminal-success state.
  const backfillJobs = useBackfillJobs();
  const seenJobStatus = useRef<Map<string, string>>(new Map());
  useEffect(() => {
    const jobs = backfillJobs.data?.jobs ?? [];
    let justCompleted = false;
    for (const job of jobs) {
      if (job.symbol !== symbol.toUpperCase()) continue;
      const prev = seenJobStatus.current.get(job.job_id);
      const isSuccess = job.status === 'completed' || job.status === 'partial';
      if (isSuccess && prev !== undefined && prev !== job.status) justCompleted = true;
      seenJobStatus.current.set(job.job_id, job.status);
    }
    if (justCompleted) {
      void queryClient.invalidateQueries({ queryKey: ['market-candles', exchange, symbol] });
      void queryClient.invalidateQueries({ queryKey: ['price-stats', exchange, symbol] });
      void queryClient.invalidateQueries({ queryKey: ['market-meta'] });
      void queryClient.invalidateQueries({ queryKey: ['ops-coverage'] });
    }
  }, [backfillJobs.data, symbol, exchange, queryClient]);

  // Default mode: lazy-load older history when the user pans to the left edge.
  const handleReachStart = useCallback(() => {
    if (hasNextPage && !isFetchingNextPage) {
      void fetchNextPage();
    }
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);

  const exchanges = meta.data !== undefined ? availableExchanges(meta.data) : [exchange];
  const intervals = intervalsFor(exchange);
  const symbols = meta.data !== undefined ? availableSymbols(meta.data, exchange) : [symbol];
  const coverage =
    meta.data !== undefined ? coverageFor(meta.data, exchange, symbol, interval) : null;

  const handleExchangeChange = useCallback(
    (nextExchange: string) => {
      const nextSymbols = meta.data !== undefined ? availableSymbols(meta.data, nextExchange) : [];
      const nextSymbol = nextSymbols.includes(symbol) ? symbol : nextSymbols[0];
      // Land on an interval the venue actually ingests (equities: 1h/1d).
      const nextIntervals = intervalsFor(nextExchange);
      const nextInterval = nextIntervals.includes(interval) ? undefined : nextIntervals[0];
      updateParams({ exchange: nextExchange, symbol: nextSymbol, interval: nextInterval });
    },
    [meta.data, symbol, interval, updateParams],
  );

  const handleRangeChange = useCallback(
    (range: ChartRange) => {
      updateParams({ from: range.from, to: range.to });
    },
    [updateParams],
  );

  const handleToggle = useCallback(
    (key: OverlayToggleKey) => {
      updateParams({ [key]: toggles[key] ? undefined : 'on' });
    },
    [toggles, updateParams],
  );

  const lastCandle = candles.length > 0 ? candles[candles.length - 1] : null;
  const firstPage = data?.pages[0];

  return (
    <div className="page-grid">
      <SectionHeader title={t('header.title')} subtitle={t('header.subtitle')} />

      <ChartToolbar
        unavailableOverlays={isBistExchange(exchange) ? BIST_UNAVAILABLE_OVERLAYS : undefined}
        unavailableReason={t('markets.bistNoRange')}
        exchanges={exchanges}
        symbols={symbols}
        exchange={exchange}
        symbol={symbol}
        interval={interval}
        intervals={intervals}
        range={{ from, to }}
        signalsMode={signalsMode}
        positionsMode={positionsMode}
        intentsMode={intentsMode}
        toggles={toggles}
        rangeError={rangeError}
        onExchangeChange={handleExchangeChange}
        onSymbolChange={(next) => updateParams({ symbol: next })}
        onIntervalChange={(next) => updateParams({ interval: next })}
        onRangeChange={handleRangeChange}
        onSignalsModeChange={(mode) => updateParams({ signals: mode })}
        onPositionsModeChange={(mode) => updateParams({ positions: mode })}
        onIntentsModeChange={(mode) => updateParams({ intents: mode })}
        onToggle={handleToggle}
      />

      <MarketSessionBadge exchange={exchange} />

      <div className="chart-actions-row">
        <PriceStatsBar symbol={symbol} exchange={exchange} />
        {positionsMode !== 'off' && (
          <PositionBadge
            positions={positions}
            environment={positionsMode === 'paper' ? 'paper' : 'live'}
          />
        )}
        <AddToWatchlistButton key={`${exchange}:${symbol}`} symbol={symbol} exchange={exchange} />
        <button
          type="button"
          className="nrv-an__bulk-btn"
          disabled={!aiAvailable}
          title={aiAvailable ? t('actions.aiAnalyzeTitle', { symbol }) : t('actions.aiUnavailable')}
          onClick={() => setAiModalOpen(true)}
          data-testid="ai-analyze-button"
        >
          {t('actions.aiAnalyze')}
        </button>
        {outlookPrefs.fusionMode === 'llm' && (
          <button
            type="button"
            className="nrv-an__bulk-btn"
            disabled={!aiAvailable}
            title={aiAvailable ? t('actions.fuseTitle') : t('actions.aiUnavailable')}
            onClick={() => setFuseModalOpen(true)}
            data-testid="outlook-fuse-button"
          >
            {t('actions.fuse')}
          </button>
        )}
      </div>

      <MarketDataBackfillPanel symbol={symbol} exchange={exchange} interval={interval} />

      <div className={`chart-dock ${tradeDockOpen ? '' : 'chart-dock--collapsed'}`}>
      <div className="chart-panel">
        {candlesQuery.isLoading && (
          <div className="chart-panel__overlay" data-testid="chart-loading">
            <LoadingSpinner size="lg" />
          </div>
        )}

        {candlesQuery.isError && (
          <div className="chart-panel__state" data-testid="chart-error">
            <EmptyState
              title={t('chart.failedToLoad')}
              message={candlesQuery.error instanceof Error ? candlesQuery.error.message : t('chart.unknownError')}
            />
            <button type="button" className="chart-panel__retry" onClick={() => void candlesQuery.refetch()}>
              {t('common:actions.retry')}
            </button>
          </div>
        )}

        {!candlesQuery.isLoading && !candlesQuery.isError && candles.length === 0 && (
          <div className="chart-panel__state" data-testid="chart-empty">
            <EmptyState
              title={t('chart.noCandlesTitle')}
              message={
                coverage !== null
                  ? t('chart.coverage', {
                      symbol,
                      interval,
                      first: coverage.first_open_time,
                      last: coverage.last_open_time,
                    })
                  : t('chart.noStoredData', { symbol, exchange, interval })
              }
            />
          </div>
        )}

        {!candlesQuery.isError && candles.length > 0 && (
          <CandlestickChart
            candles={candles}
            markers={markers}
            positionLines={positionLines}
            levelLines={allLevelLines}
            zones={allZones}
            rsiData={rsiData}
            overlays={allOverlays}
            onReachStart={handleReachStart}
          />
        )}
      </div>

        {/* Order entry docked beside the chart: placing an order means reading
            the chart, and the panel used to sit below three other sections. */}
        <aside className="chart-dock__side">
          <button
            type="button"
            className="chart-dock__toggle"
            aria-expanded={tradeDockOpen}
            aria-controls="chart-trade-dock"
            onClick={() => setTradeDockOpen(!tradeDockOpen)}
            title={tradeDockOpen ? t('chart.tradeDockCollapse') : t('chart.tradeDockExpand')}
          >
            <span aria-hidden="true">{tradeDockOpen ? '›' : '‹'}</span>
            <span className="chart-dock__toggle-label">{t('chart.tradeDockLabel')}</span>
          </button>
          {tradeDockOpen && (
            <div className="chart-dock__body" id="chart-trade-dock">
              <TradePanel symbol={symbol} exchange={exchange} lastPrice={lastCandle?.c ?? null} />
            </div>
          )}
        </aside>
      </div>

      <div className="chart-status" data-testid="chart-status">
        {streamStatus !== 'off' && (
          <span
            className={`chart-status__live chart-status__live--${streamStatus}`}
            data-testid="stream-status"
          >
            ● {streamStatus}
          </span>
        )}
        <span className="chart-status__item">
          {t('chart.candleCount', { n: fmtQty(candles.length) })}
          {firstPage !== undefined &&
            ` · ${firstPage.source}${firstPage.source_interval !== null ? ` ${t('chart.aggregatedFrom', { interval: firstPage.source_interval })}` : ''}`}
        </span>
        {lastCandle !== null && (
          <span className="chart-status__item">
            {t('chart.lastOpen', { time: new Date(lastCandle.t * 1000).toISOString().replace('.000Z', 'Z') })}
          </span>
        )}
        {coverage !== null && (
          <span className="chart-status__item">
            {t('chart.historySince', { date: coverage.first_open_time.slice(0, 10) })}
          </span>
        )}
        {signalsMode !== 'off' && (
          <span className="chart-status__item" data-testid="signals-status">
            {t('chart.signalsCount', { n: signalMarkers.length, mode: signalsMode })} ·{' '}
            <span className="text-green">{t('chart.buy')}</span>{' '}
            <span className="text-red">{t('chart.sell')}</span>{' '}
            <span className="chart-status__rejected">{t('chart.rejectedDot')}</span>
          </span>
        )}
        {intentsMode !== 'off' && (
          <span className="chart-status__item" data-testid="intents-status">
            {t('chart.intentsCount', { n: intentMarkers.length, mode: intentsMode })} ·{' '}
            <span className="chart-status__rejected">{t('chart.riskBlocked')}</span>
          </span>
        )}
        {positionsMode !== 'off' && (
          <span className="chart-status__item" data-testid="positions-status">
            {positions.length === 0
              ? t('chart.noOpenPosition', { mode: positionsMode })
              : positions
                  .map((p) =>
                    t('chart.positionSummary', {
                      side: p.side.toUpperCase(),
                      qty: p.quantity,
                      price: fmtQty(p.avg_entry_price),
                      pnl: `${p.unrealized_pnl >= 0 ? '+' : ''}${p.unrealized_pnl.toFixed(2)}`,
                    }),
                  )
                  .join(' · ')}
          </span>
        )}
        {newsMarkersOn && (
          <span className="chart-status__item" data-testid="news-status">
            {t('chart.newsCount', { n: newsMarkers.length })} · <span style={{ color: '#a78bfa' }}>●</span>{' '}
            {t('chart.articlePublished')}
          </span>
        )}
        {activeIndicators.length > 0 && (
          <span className="chart-status__item" data-testid="indicators-status">
            {activeIndicators.map((indicator, i) => (
              <span key={indicator.label}>
                {i > 0 && ' · '}
                <span style={{ color: indicator.color }}>— {indicator.label}</span>
              </span>
            ))}
          </span>
        )}
        {levelsEnabled && levelsQuery.isError && (
          <span className="chart-status__item chart-status__rejected" data-testid="levels-error">
            {t('chart.levelsUnavailable')}
          </span>
        )}
        {toggles.outlook && (
          <span className="chart-status__item" data-testid="outlook-status">
            {outlookView !== null ? (
              <span style={{ color: OUTLOOK_COLOR }} title={outlookView.detail}>
                {t('chart.outlookLabel')} {directionArrow(outlookView.direction)} {directionLabel(outlookView.direction)}{' '}
                {(outlookView.confidence * 100).toFixed(0)}% · {horizonLabel(outlookView.horizon)} · {outlookView.source} ·{' '}
                {outlookComponentsBadge}
              </span>
            ) : outlookPrefs.fusionMode === 'llm' ? (
              t('chart.outlookRunFuse')
            ) : (
              t('chart.outlookNoComponents', { components: outlookComponentsBadge })
            )}
          </span>
        )}
        {toggles.ai && (
          <span className="chart-status__item" data-testid="ai-levels-status">
            {aiAnalysisForPair !== null ? (
              <span style={{ color: '#a78bfa' }}>
                {t('chart.aiLevelsSummary', {
                  lines: aiLines.length,
                  zones: aiZones.length,
                  time: fmtDateTime(aiAnalysisForPair.snapshot_generated_at),
                })}
              </span>
            ) : (
              t('chart.aiLevelsNone')
            )}
          </span>
        )}
        {levelsEnabled && levelsData !== undefined && (
          <span className="chart-status__item" data-testid="levels-status">
            {bias !== null && (
              <span
                title={bias.tooltip}
                className={
                  bias.tone === 'up' ? 'text-green' : bias.tone === 'down' ? 'text-red' : undefined
                }
              >
                {bias.arrow} {bias.text}
              </span>
            )}
            {toggles.sr && ` · ${t('chart.srCount', { n: levelsData.levels.length })}`}
            {toggles.zones && ` · ${t('chart.zonesCount', { n: levelsData.zones.length })}`}
            {toggles.pivots &&
              ` · ${levelsData.pivots !== null ? t('chart.pivotsPeriod', { period: levelsData.pivots.period }) : t('chart.pivotsNA')}`}
          </span>
        )}
        {isFetchingNextPage && <span className="chart-status__item">{t('chart.loadingOlder')}</span>}
        <span className="chart-status__item chart-status__item--muted">UTC</span>
      </div>

      <RelevantNewsPanel
        symbol={symbol}
        showMarkers={newsMarkersOn}
        onShowMarkersChange={(next) => updateParams({ news: next ? 'on' : undefined })}
        onSynthesize={() => setSynthesisModalOpen(true)}
        synthesisAvailable={aiAvailable}
      />

      <BotPanel
        symbol={symbol}
        exchange={exchange}
        interval={interval}
        lastClose={lastCandle?.c ?? null}
        technical={aiAnalysisForPair?.analysis ?? null}
        news={synthesisForAsset?.analysis ?? null}
        fused={llmFuseForPair?.analysis ?? null}
        onFocusPlan={setBotFocusPlan}
      />

      {aiModalOpen && (
        <MarketAnalysisModal
          symbol={symbol}
          exchange={exchange}
          interval={interval}
          backends={aiBackends}
          backend={aiBackend}
          onBackendChange={setAiBackend}
          onClose={() => setAiModalOpen(false)}
          onResult={setAiResult}
        />
      )}

      {synthesisModalOpen && (
        <NewsSynthesisModal
          symbol={symbol}
          windowHours={outlookPrefs.synthesisWindowHours}
          maxArticles={outlookPrefs.synthesisMaxArticles}
          backends={aiBackends}
          backend={aiBackend}
          onBackendChange={setAiBackend}
          onClose={() => setSynthesisModalOpen(false)}
          onResult={setSynthesisResult}
        />
      )}

      {fuseModalOpen && (
        <OutlookFuseModal
          symbol={symbol}
          exchange={exchange}
          technical={aiAnalysisForPair?.analysis ?? null}
          news={synthesisForAsset?.analysis ?? null}
          bias={levelsData?.bias ?? null}
          lastClose={lastCandle?.c ?? null}
          backends={aiBackends}
          backend={aiBackend}
          onBackendChange={setAiBackend}
          onClose={() => setFuseModalOpen(false)}
          onResult={setLlmFuseResult}
        />
      )}
    </div>
  );
}
