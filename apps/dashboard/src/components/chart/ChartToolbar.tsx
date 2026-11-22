import { useEffect, useState } from 'react';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { CHART_INTERVALS, exchangeLabel } from '@/lib/candles';
import type { ChartInterval } from '@/types/market';
import { SymbolCombobox } from './SymbolCombobox';

export interface ChartRange {
  readonly from?: string; // ISO 8601 UTC
  readonly to?: string;
}

export type SignalsMode = 'off' | 'live' | 'paper';

const SIGNALS_MODES: readonly SignalsMode[] = ['off', 'live', 'paper'];

// Chart overlay toggles. Each key doubles as its URL search param ("on" when
// active) so overlay state survives reloads and is shareable. All default off.
export const INDICATOR_TOGGLES = [
  { key: 'sma', label: 'SMA 20' },
  { key: 'ema', label: 'EMA 50' },
  { key: 'bb', label: 'BB 20·2' },
  { key: 'vwap', label: 'VWAP' },
  { key: 'atr', label: 'ATR ch' },
  { key: 'rsi', label: 'RSI 14' },
] as const;

export const LEVEL_TOGGLES = [
  { key: 'sr', label: 'S/R' },
  { key: 'zones', label: 'Zones' },
  { key: 'pivots', label: 'Pivots' },
  { key: 'ai', label: 'AI levels' },
  { key: 'outlook', label: 'Outlook' },
] as const;

export type OverlayToggleKey =
  | (typeof INDICATOR_TOGGLES)[number]['key']
  | (typeof LEVEL_TOGGLES)[number]['key'];

export const OVERLAY_TOGGLE_KEYS: readonly OverlayToggleKey[] = [
  ...INDICATOR_TOGGLES.map((t) => t.key),
  ...LEVEL_TOGGLES.map((t) => t.key),
];

export type OverlayToggles = Readonly<Record<OverlayToggleKey, boolean>>;

interface RangePreset {
  readonly label: string;
  readonly seconds: number | null; // null = all history
}

const RANGE_PRESETS: readonly RangePreset[] = [
  { label: '1D', seconds: 86_400 },
  { label: '1W', seconds: 7 * 86_400 },
  { label: '1M', seconds: 30 * 86_400 },
  { label: '3M', seconds: 90 * 86_400 },
  { label: '1Y', seconds: 365 * 86_400 },
  { label: 'All', seconds: null },
];

function isoToInputValue(iso: string | undefined): string {
  return iso !== undefined ? iso.slice(0, 16) : '';
}

function inputValueToIso(value: string): string | undefined {
  // datetime-local has no timezone; the page declares all times UTC.
  return value !== '' ? `${value}:00Z` : undefined;
}

interface ChartToolbarProps {
  readonly exchanges: readonly string[];
  readonly symbols: readonly string[];
  readonly exchange: string;
  readonly symbol: string;
  readonly interval: ChartInterval;
  /** Venue-specific interval set; defaults to every chart interval. */
  readonly intervals?: readonly ChartInterval[];
  /** Overlay keys the current venue has no data for. Rendered disabled with
   *  the reason, rather than hidden: a missing button reads as a missing
   *  feature, while a disabled one says the data is not there. */
  readonly unavailableOverlays?: readonly string[];
  readonly unavailableReason?: string;
  readonly range: ChartRange;
  readonly signalsMode: SignalsMode;
  readonly positionsMode: SignalsMode;
  readonly intentsMode: SignalsMode;
  readonly toggles: OverlayToggles;
  readonly rangeError?: string | null;
  readonly onExchangeChange: (exchange: string) => void;
  readonly onSymbolChange: (symbol: string) => void;
  readonly onIntervalChange: (interval: ChartInterval) => void;
  readonly onRangeChange: (range: ChartRange) => void;
  readonly onSignalsModeChange: (mode: SignalsMode) => void;
  readonly onPositionsModeChange: (mode: SignalsMode) => void;
  readonly onIntentsModeChange: (mode: SignalsMode) => void;
  readonly onToggle: (key: OverlayToggleKey) => void;
}

export function ChartToolbar({
  unavailableOverlays,
  unavailableReason,
  exchanges,
  symbols,
  exchange,
  symbol,
  interval,
  intervals = CHART_INTERVALS,
  range,
  signalsMode,
  positionsMode,
  intentsMode,
  toggles,
  rangeError,
  onExchangeChange,
  onSymbolChange,
  onIntervalChange,
  onRangeChange,
  onSignalsModeChange,
  onPositionsModeChange,
  onIntentsModeChange,
  onToggle,
}: ChartToolbarProps) {
  const { t } = useTranslation('markets');
  const [fromDraft, setFromDraft] = useState(isoToInputValue(range.from));
  const [toDraft, setToDraft] = useState(isoToInputValue(range.to));

  useEffect(() => {
    setFromDraft(isoToInputValue(range.from));
    setToDraft(isoToInputValue(range.to));
  }, [range.from, range.to]);

  const applyPreset = (preset: RangePreset) => {
    if (preset.seconds === null) {
      onRangeChange({});
      return;
    }
    const from = new Date(Date.now() - preset.seconds * 1000);
    onRangeChange({ from: from.toISOString().slice(0, 19) + 'Z' });
  };

  return (
    <div className="chart-toolbar">
      <div className="chart-toolbar__row">
        {/* Deliberately NOT called "Borsa": this picks a candle series, while the
            order panel's picker chooses where an order actually fills. Naming
            both "exchange" is what made a panel labelled "Spot" plausible while
            it was wired to the perp adapter. */}
        <label className="chart-toolbar__field" title={t('toolbar.exchangeHint')}>
          <span className="chart-toolbar__label">{t('toolbar.exchange')}</span>
          <select
            className="chart-toolbar__select"
            value={exchange}
            onChange={(e) => onExchangeChange(e.target.value)}
            aria-describedby="chart-exchange-hint"
          >
            {exchanges.map((ex) => (
              <option key={ex} value={ex}>
                {exchangeLabel(ex)}
              </option>
            ))}
          </select>
          <span className="chart-toolbar__hint" id="chart-exchange-hint">
            {t('toolbar.exchangeHint')}
          </span>
        </label>

        <SymbolCombobox
          exchange={exchange}
          symbols={symbols}
          symbol={symbol}
          marketType={exchange.includes('spot') ? 'spot' : 'perp'}
          onSymbolChange={onSymbolChange}
        />

        <div className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.interval')}</span>
          <div className="chart-toolbar__segments" role="group" aria-label={t('toolbar.ariaCandleInterval')}>
            {intervals.map((iv) => (
              <button
                key={iv}
                type="button"
                className={clsx('chart-toolbar__segment', {
                  'chart-toolbar__segment--active': iv === interval,
                })}
                aria-pressed={iv === interval}
                onClick={() => onIntervalChange(iv)}
              >
                {iv}
              </button>
            ))}
          </div>
        </div>

        <div className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.signals')}</span>
          <div className="chart-toolbar__segments" role="group" aria-label={t('toolbar.ariaStrategySignals')}>
            {SIGNALS_MODES.map((mode) => (
              <button
                key={mode}
                type="button"
                className={clsx('chart-toolbar__segment', {
                  'chart-toolbar__segment--active': mode === signalsMode,
                })}
                aria-pressed={mode === signalsMode}
                onClick={() => onSignalsModeChange(mode)}
              >
                {mode}
              </button>
            ))}
          </div>
        </div>

        <div className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.positions')}</span>
          <div className="chart-toolbar__segments" role="group" aria-label={t('toolbar.ariaOpenPositions')}>
            {SIGNALS_MODES.map((mode) => (
              <button
                key={mode}
                type="button"
                className={clsx('chart-toolbar__segment', {
                  'chart-toolbar__segment--active': mode === positionsMode,
                })}
                aria-pressed={mode === positionsMode}
                onClick={() => onPositionsModeChange(mode)}
              >
                {mode}
              </button>
            ))}
          </div>
        </div>

        <div className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.intents')}</span>
          <div className="chart-toolbar__segments" role="group" aria-label={t('toolbar.ariaRejectedIntents')}>
            {SIGNALS_MODES.map((mode) => (
              <button
                key={mode}
                type="button"
                className={clsx('chart-toolbar__segment', {
                  'chart-toolbar__segment--active': mode === intentsMode,
                })}
                aria-pressed={mode === intentsMode}
                onClick={() => onIntentsModeChange(mode)}
              >
                {mode}
              </button>
            ))}
          </div>
        </div>

        <div className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.indicators')}</span>
          <div className="chart-toolbar__segments" role="group" aria-label={t('toolbar.indicators')}>
            {INDICATOR_TOGGLES.map(({ key, label }) => {
              const unavailable = (unavailableOverlays ?? []).includes(key);
              return (
                <button
                  key={key}
                  type="button"
                  className={clsx('chart-toolbar__segment', {
                    'chart-toolbar__segment--active': toggles[key] && !unavailable,
                  })}
                  aria-pressed={toggles[key] && !unavailable}
                  disabled={unavailable}
                  title={unavailable ? unavailableReason : undefined}
                  onClick={() => onToggle(key)}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.levels')}</span>
          <div className="chart-toolbar__segments" role="group" aria-label={t('toolbar.levels')}>
            {LEVEL_TOGGLES.map(({ key, label }) => (
              <button
                key={key}
                type="button"
                className={clsx('chart-toolbar__segment', {
                  'chart-toolbar__segment--active': toggles[key],
                })}
                aria-pressed={toggles[key]}
                onClick={() => onToggle(key)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="chart-toolbar__row">
        <div className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.rangeUtc')}</span>
          <div className="chart-toolbar__segments" role="group" aria-label={t('toolbar.ariaRangePresets')}>
            {RANGE_PRESETS.map((preset) => (
              <button
                key={preset.label}
                type="button"
                className="chart-toolbar__segment"
                onClick={() => applyPreset(preset)}
              >
                {preset.seconds === null ? t('toolbar.presetAll') : preset.label}
              </button>
            ))}
          </div>
        </div>

        <label className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.from')}</span>
          <input
            type="datetime-local"
            className="chart-toolbar__input"
            value={fromDraft}
            onChange={(e) => setFromDraft(e.target.value)}
          />
        </label>
        <label className="chart-toolbar__field">
          <span className="chart-toolbar__label">{t('toolbar.to')}</span>
          <input
            type="datetime-local"
            className="chart-toolbar__input"
            value={toDraft}
            onChange={(e) => setToDraft(e.target.value)}
          />
        </label>
        <button
          type="button"
          className="chart-toolbar__apply"
          onClick={() =>
            onRangeChange({ from: inputValueToIso(fromDraft), to: inputValueToIso(toDraft) })
          }
        >
          {t('toolbar.apply')}
        </button>

        {rangeError != null && <span className="chart-toolbar__error">{rangeError}</span>}
      </div>
    </div>
  );
}
